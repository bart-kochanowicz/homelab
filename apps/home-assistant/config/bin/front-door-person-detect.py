"""Asks the person detector about one archived front-door snapshot.

Started by the front_door_person_detect shell command with the file as the only
argument; Home Assistant runs a templated shell command without a shell. Prints
{"detections": [{"label": "person", "confidence": 97.1}]}, with an empty list when
nobody is found. Exit codes: 2 = not an archive file name, 3 = the file did not
appear, 1 = the detector did not answer.
"""

import json
import re
import sys
import time
import urllib.request
from pathlib import Path

ARCHIVE = Path("/config/media/front-door")
FILE_NAME = re.compile(r"\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}\.jpg", re.ASCII)
URL = "http://127.0.0.1:8089/v2/models/person/infer"
MINIMUM_CONFIDENCE = 0.5
# Tensor names of the TensorFlow graph, which the model server keeps, and the
# number of the person class in the COCO labels.
IMAGE = "image_tensor:0"
SCORES = (
    "SecondStagePostprocessor/BatchMultiClassNonMaxSuppression"
    "/map/TensorArrayStack_1/TensorArrayGatherV3:0"
)
CLASSES = "add:0"
PERSON = 1


def archived_file(argument: str) -> Path | None:
    """The path, when the argument names a file directly in the archive."""
    name = argument.removeprefix(f"{ARCHIVE}/")
    if name == argument or not FILE_NAME.fullmatch(name):
        return None
    return ARCHIVE / name


def wait_for_file(path: Path, seconds: float = 10) -> bool:
    """Waits until the archive automation has written the file and its size is stable."""
    deadline = time.monotonic() + seconds
    size = 0
    while time.monotonic() < deadline:
        previous, size = size, path.stat().st_size if path.is_file() else 0
        if size and size == previous:
            return True
        time.sleep(0.1)
    return size > 0


def infer_request(width: int, height: int, pixels: bytes) -> urllib.request.Request:
    """One RGB picture as raw bytes behind a JSON header (KServe v2 binary input)."""
    header = json.dumps(
        {
            "inputs": [
                {"name": IMAGE, "shape": [1, height, width, 3], "datatype": "UINT8"}
            ]
        }
    ).encode()
    return urllib.request.Request(
        URL,
        data=header + pixels,
        headers={
            "Content-Type": "application/octet-stream",
            "Inference-Header-Content-Length": str(len(header)),
        },
    )


def people(answer: dict) -> list[dict]:
    outputs = {item["name"]: item["data"] for item in answer["outputs"]}
    return [
        {"label": "person", "confidence": round(score * 100, 1)}
        for score, label in zip(outputs[SCORES], outputs[CLASSES], strict=True)
        if label == PERSON and score >= MINIMUM_CONFIDENCE
    ]


def main(arguments: list[str]) -> int:
    path = archived_file(arguments[0]) if len(arguments) == 1 else None
    if path is None:
        return 2
    if not wait_for_file(path):
        return 3

    # Part of the Home Assistant image. An infrared picture may have one channel.
    from PIL import Image

    with Image.open(path) as picture:
        picture = picture.convert("RGB")
    request = infer_request(picture.width, picture.height, picture.tobytes())
    with urllib.request.urlopen(request, timeout=30) as response:
        detections = people(json.load(response))
    print(json.dumps({"detections": detections}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
