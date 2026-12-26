#!/usr/bin/env bash
# Download the third-party files `make validate` checks against and print their
# path. Downloads are retried, then kept in .cache/downloads, so later runs need
# no network until a pinned version changes.
#
#   validation-downloads.sh crds DIR   render a kustomization of remote CRDs
#   validation-downloads.sh schemas    fetch the Kubernetes JSON schemas
set -euo pipefail

# Validation skips kinds without a schema, so update this commit before using
# an API newer than it (see tests/README.md).
SCHEMAS_REPOSITORY=https://github.com/yannh/kubernetes-json-schema
SCHEMAS_COMMIT=d1c4696e4196b30341bd6831f1eaead0585ce936
SCHEMAS_DIRECTORY=master-standalone-strict

read -ra delays <<< "${VALIDATION_RETRY_DELAYS:-5 10 20 40 80}"

retry() {
  local delay
  for delay in "${delays[@]}"; do
    "$@" && return 0
    printf 'retrying in %ss: %s\n' "$delay" "$*" >&2
    sleep "$delay"
  done
  "$@"
}

digest() {
  (cd "$1" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 shasum -a 256 | shasum -a 256)
}

# An incomplete schema directory would make kubeconform skip checks. Use stored
# files only while they match the version and content recorded after download.
current() {
  [[ -d $result && -f $result.record ]] &&
    [[ $(< "$result.record") == "$version $(digest "$result")" ]]
}

# Move the files downloaded to $work/files into place, then record them.
store() {
  local sum
  sum=$(digest "$work/files")
  # Another run may have finished first and be using its result.
  if current; then return 0; fi
  if [[ -e $result ]]; then mv "$result" "$work/replaced"; fi
  mkdir -p "$(dirname "$result")"
  mv "$work/files" "$result"
  printf '%s %s\n' "$version" "$sum" > "$result.record"
  current || { echo "$result changed while it was being stored" >&2; exit 1; }
}

# Kustomize waits forever for a server that stops answering. macOS has no
# timeout command, so stop the build from a background process.
build_crds() {
  local build watchdog status=0
  kustomize build "$1" --output "$2" &
  build=$!
  (sleep "${VALIDATION_BUILD_TIMEOUT:-60}" && kill "$build") > /dev/null 2>&1 &
  watchdog=$!
  wait "$build" || status=$?
  kill "$watchdog" 2> /dev/null || true
  wait "$watchdog" 2> /dev/null || true
  if [[ $status -eq 143 ]]; then echo "stopped a stalled build of $1" >&2; fi
  return "$status"
}

# One commit is fetched, so Git verifies every file against the pinned hash. A
# file missing from the result is missing upstream, never a failed download.
fetch_schemas() {
  local clone=$work/clone
  git init --quiet "$clone" &&
    git -C "$clone" config remote.origin.url "$SCHEMAS_REPOSITORY" &&
    git -C "$clone" config http.lowSpeedLimit 1000 &&
    git -C "$clone" config http.lowSpeedTime 30 &&
    git -C "$clone" sparse-checkout set --no-cone "/$SCHEMAS_DIRECTORY/" &&
    git -C "$clone" fetch --quiet --depth 1 --filter=tree:0 origin "$SCHEMAS_COMMIT" &&
    git -C "$clone" checkout --quiet --force "$SCHEMAS_COMMIT"
}

# Hooks and `git rebase --exec` export GIT_DIR, which would point the commands
# above at the caller's repository.
while IFS= read -r variable; do
  unset "$variable"
done < <(git rev-parse --local-env-vars)
export GIT_TERMINAL_PROMPT=0

cd "$(dirname "${BASH_SOURCE[0]}")/.."

# Work directories are left to the system's temporary file cleanup.
case "${1:-} $#" in
  'crds 2')
    # Only kustomization.yaml identifies the result: these directories may not
    # use other local files (tests/test_ci.py checks this).
    kustomize_version=$(kustomize version)
    version=$({ printf '%s\n' "$kustomize_version"; cat "$2/kustomization.yaml"; } | shasum -a 256)
    result=.cache/downloads/$(basename "$2")
    if ! current; then
      work=$(mktemp -d "${TMPDIR:-/tmp}/validation-downloads.XXXXXX")
      mkdir "$work/files"
      retry build_crds "$2" "$work/files/crds.yaml"
      store
    fi
    printf '%s\n' "$result/crds.yaml"
    ;;
  'schemas 1')
    version=$SCHEMAS_COMMIT
    result=.cache/downloads/schemas
    if ! current; then
      work=$(mktemp -d "${TMPDIR:-/tmp}/validation-downloads.XXXXXX")
      retry fetch_schemas
      mv "$work/clone/$SCHEMAS_DIRECTORY" "$work/files"
      store
    fi
    printf '%s\n' "$result"
    ;;
  *)
    echo "usage: $0 crds DIR | schemas" >&2
    exit 2
    ;;
esac
