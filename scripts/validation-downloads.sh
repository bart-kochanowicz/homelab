#!/usr/bin/env bash
# Download the third-party files `make validate` checks against and print their
# path. Downloads are retried, then kept in .cache/downloads under the pinned
# version they came from, so later runs need no network.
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
downloads=.cache/downloads

retry() {
  local delay
  for delay in "${delays[@]}"; do
    "$@" && return 0
    printf 'retrying in %ss: %s\n' "$delay" "$*" >&2
    sleep "$delay"
  done
  "$@"
}

# One commit is fetched, so Git verifies every file against the pinned hash. A
# file missing from the result is missing upstream, never a failed download.
fetch_schemas() {
  local clone=$1
  git init --quiet "$clone" &&
    git -C "$clone" config remote.origin.url "$SCHEMAS_REPOSITORY" &&
    git -C "$clone" sparse-checkout set --no-cone "/$SCHEMAS_DIRECTORY/" &&
    git -C "$clone" fetch --quiet --depth 1 --filter=tree:0 origin "$SCHEMAS_COMMIT" &&
    git -C "$clone" checkout --quiet --force "$SCHEMAS_COMMIT"
}

export GIT_TERMINAL_PROMPT=0
cd "$(dirname "${BASH_SOURCE[0]}")/.."

case "${1:-} $#" in
  'crds 2')
    # Only kustomization.yaml identifies the result: these directories may not
    # use other local files (tests/test_ci.py checks this).
    version=$(kustomize version)
    key=$({ printf '%s\n' "$version"; cat "$2/kustomization.yaml"; } | git hash-object --stdin)
    result=$downloads/crds/$(basename "$2")-$key.yaml
    if [[ ! -s $result ]]; then
      mkdir -p "$downloads/crds"
      retry kustomize build "$2" --output "$result.partial"
      mv "$result.partial" "$result"
    fi
    ;;
  'schemas 1')
    result=$downloads/schemas/$SCHEMAS_COMMIT
    if [[ ! -d $result ]]; then
      # The clone is twice the size of the schemas; leave it to the system's
      # temporary file cleanup.
      clone=$(mktemp -d)
      retry fetch_schemas "$clone"
      mkdir -p "$result.partial"
      cp -R "$clone/$SCHEMAS_DIRECTORY/." "$result.partial/"
      mv "$result.partial" "$result"
    fi
    ;;
  *)
    echo "usage: $0 crds DIR | schemas" >&2
    exit 2
    ;;
esac
printf '%s\n' "$result"
