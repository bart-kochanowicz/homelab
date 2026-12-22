#!/bin/bash
# Starts OpenVINO Model Server with the TensorFlow model kept on the person-detector-model
# volume. An empty or damaged volume is filled from the TensorFlow model archive first.
# A failed download is retried here instead of ending the container: a container that
# keeps restarting makes the pod not ready and takes Home Assistant off the gateway.
set -uo pipefail
trap 'exit 0' TERM INT

name=faster_rcnn_inception_v2_coco_2018_01_28
url=https://storage.googleapis.com/download.tensorflow.org/models/object_detection/$name.tar.gz
sha256=fa2cef2ed0543933f132539bd037fa9b66a73d9a33c660cedf68961a880a068f
model=/models/person/1/frozen_inference_graph.pb
partial=/models/download.partial

verify() {
    echo "$sha256  $1" | sha256sum --check --status - 2>/dev/null
}

download() {
    mkdir -p "${model%/*}" &&
        curl --fail --silent --show-error --location --proto '=https' --connect-timeout 20 --max-time 900 "$url" |
        tar --extract --gzip --to-stdout "$name/frozen_inference_graph.pb" > "$partial" &&
        verify "$partial" &&
        mv "$partial" "$model"
}

until verify "$model"; do
    echo "Downloading the person detection model"
    # In the background, so that a stop does not wait for the download.
    download &
    wait $! && continue
    rm -f "$partial"
    echo "The download failed or its checksum is wrong; trying again in a minute" >&2
    sleep 60 &
    wait $!
done

# The pod is on the host network: only the REST API is started (no --port, so no gRPC),
# and only on the loopback.
exec /ovms/bin/ovms \
    --model_name person \
    --model_path /models/person \
    --rest_bind_address 127.0.0.1 \
    --rest_port 8089 \
    --rest_workers 2 \
    --nireq 1 \
    --plugin_config '{"INFERENCE_NUM_THREADS": 2}' \
    --file_system_poll_wait_seconds 0
