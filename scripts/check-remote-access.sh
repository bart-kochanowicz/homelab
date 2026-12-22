#!/usr/bin/env bash
# Check from the internet that a public name refuses clients without a certificate.
#
#   check-remote-access.sh HOSTNAME
#
# Run it outside the home network. A name that does not exist exposes nothing and passes
# with a notice.
set -euo pipefail

if [[ $# -ne 1 ]]; then
  sed -n '2,7p' "$0" >&2
  exit 2
fi
host=$1
headers=$(mktemp)
trap 'rm -f "$headers"' EXIT
failed=0

# curl also reports a broken resolver as "could not resolve", so ask a second one. For a
# missing name in a signed zone, Cloudflare answers success (0) without records.
name_does_not_exist() {
  curl --silent --show-error --fail --max-time 20 --retry 2 \
    --header 'accept: application/dns-json' \
    "https://cloudflare-dns.com/dns-query?name=$host&type=A" |
    jq --exit-status '(.Status == 0 or .Status == 3) and (has("Answer") | not)' >/dev/null
}

# probe URL required|optional: an optional entry point may also refuse or reset the
# connection. A timeout proves nothing and fails.
probe() {
  local url=$1 need=$2 status=0 code
  code=$(curl --silent --show-error --location --proto-redir '=https' --max-time 20 \
    --retry 2 --output /dev/null --dump-header "$headers" --write-out '%{http_code}' \
    "$url") || status=$?
  if [[ $status -eq 6 ]] && name_does_not_exist; then
    echo "::notice::$host does not exist in public DNS, so nothing is exposed"
    exit "$failed"
  elif [[ $need == optional && $status =~ ^(7|35|52|56)$ ]]; then
    echo "ok: $url refuses the connection (curl exit $status)"
  elif [[ $status -ne 0 ]]; then
    echo "::error::$url could not be checked (curl exit $status)"
    failed=1
  elif [[ $code != 403 ]]; then
    echo "::error::$url answered $code without a client certificate instead of 403"
    failed=1
  elif grep -qi '^cf-mitigated: *challenge' "$headers"; then
    # A bot challenge is also a 403, but a browser can pass it without a certificate.
    echo "::error::$url answered with a challenge, which does not prove the certificate rule works"
    failed=1
  else
    echo "ok: $url answered 403"
  fi
}

probe "https://$host/" required
probe "https://$host/api/webhook/check" required
probe "https://$host/api/image_proxy/image.check" required
probe "https://$host:8443/" optional
probe "http://$host/" optional
exit "$failed"
