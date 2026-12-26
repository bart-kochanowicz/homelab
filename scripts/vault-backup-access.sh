#!/usr/bin/env bash
# Let the Vault backup pod sign in and take Raft snapshots, and nothing else.
# Run it once, and again whenever the cluster's service account key changes.
set -euo pipefail

readonly context="${KUBE_CONTEXT:-homelab-prod}"
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
readonly root

# Vault checks tokens with the cluster's public key, so it needs no route to
# the Kubernetes API.
config="$(kubectl --context "$context" get --raw /openid/v1/jwks | uv run --locked --project "$root" python -c '
import base64
import json
import sys

from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicNumbers
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat


def number(value):
    return int.from_bytes(base64.urlsafe_b64decode(value + "=="), "big")


keys = [
    RSAPublicNumbers(number(key["e"]), number(key["n"]))
    .public_key()
    .public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    .decode()
    for key in json.load(sys.stdin)["keys"]
]
if not keys:
    sys.exit("The cluster published no service account keys")
print(
    json.dumps(
        {
            "bound_issuer": "https://kubernetes.default.svc",
            "jwt_validation_pubkeys": keys,
        }
    )
)
')"

# shellcheck disable=SC2016 # Expanded inside the Vault container.
readonly remote='
set -eu
IFS= read -r VAULT_TOKEN
IFS= read -r config
export VAULT_TOKEN VAULT_TLS_SERVER_NAME=vault.thecavespace.net

mounts="$(vault auth list -format=json)"
case "$mounts" in
  *\"kubernetes-backup/\"*) ;;
  *) vault auth enable -path=kubernetes-backup \
    -description="Vault backup pod" jwt ;;
esac
printf "%s" "$config" | vault write auth/kubernetes-backup/config -
printf "%s" "path \"sys/storage/raft/snapshot\" { capabilities = [\"read\"] }" |
  vault policy write raft-snapshot -
vault write auth/kubernetes-backup/role/raft-snapshot \
  role_type=jwt \
  user_claim=sub \
  bound_audiences=vault \
  bound_subject=system:serviceaccount:vault-backup:backup-reader \
  token_policies=raft-snapshot \
  token_no_default_policy=true \
  token_type=batch \
  token_ttl=5m \
  token_max_ttl=5m
'

IFS= read -rsp "Vault administrator token: " token
echo >&2
[[ -n "$token" ]] || { echo "No token entered" >&2; exit 1; }

# The token travels on standard input: never in arguments, files or output.
printf '%s\n%s\n' "$token" "$config" |
  kubectl --context "$context" -n vault exec -i vault-0 -- sh -c "$remote"
echo "The backup pod can now take Vault snapshots."
