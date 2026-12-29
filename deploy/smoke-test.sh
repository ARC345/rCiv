#!/usr/bin/env bash
# Build and start the production stack with temporary data, then test it. Uses its own
# project name, so it does not touch a real installation. Needs no LLM keys: it does not
# test claim resolution or query synthesis.
set -euo pipefail
cd "$(dirname "$0")"

export DOMAIN=localhost RCIV_VERSION=smoke NEO4J_HEAP=512M NEO4J_PAGECACHE=256M
export LLM_MODEL=gemini/none MERGE_CONFIRM_MODEL=gemini/none GEMINI_API_KEY=smoke-test
POSTGRES_PASSWORD=$(openssl rand -hex 16)
NEO4J_PASSWORD=$(openssl rand -hex 16)
CIV_API_KEY=$(openssl rand -hex 16)
export POSTGRES_PASSWORD NEO4J_PASSWORD CIV_API_KEY

# Leave out Caddy (public ports) and publish nothing.
c() { docker compose --env-file /dev/null -p rciv-smoke -f compose.yml --profile civilization "$@"; }
fail() { echo "FAIL: $1" >&2; c logs --tail 60 platform civilization >&2; exit 1; }
trap 'c down -v --remove-orphans >/dev/null 2>&1' EXIT

# status METHOD URL [KEY] [JSON]: prints the HTTP status, from inside the network
status() {
  c exec -T platform python - "$@" <<'PY'
import sys, urllib.error, urllib.request
method, url, key, body = (sys.argv[1:] + ["", "", "", ""])[:4]
headers = {"Content-Type": "application/json"}
if key:
    headers["Authorization"] = f"Bearer {key}"
request = urllib.request.Request(url, body.encode() or None, headers, method=method)
try:
    print(urllib.request.urlopen(request, timeout=30).status)
except urllib.error.HTTPError as e:
    print(e.code)
PY
}
expect() { # expect STATUS METHOD URL [KEY] [JSON]
  local want=$1 got; shift
  got=$(status "$@")
  [ "$got" = "$want" ] || fail "$1 $2 returned $got, not $want"
  echo "ok: $1 $2 -> $got"
}
key() { c exec -T platform python scripts/create_api_key.py --role "$1" --name smoke 2>/dev/null; }

c build platform
c up -d --wait platform || fail "the platform did not become ready"

P=http://127.0.0.1:8000
CLAIM='{"text":"Smoke test claim","source_url":"https://example.com/s","claim_type":"empirical"}'
OWNER=$(key owner); VIEWER=$(key viewer)
expect 200 GET $P/ready
expect 401 GET $P/claims
expect 200 GET $P/claims "$VIEWER"
expect 403 POST $P/claims "$VIEWER" "$CLAIM"
expect 201 POST $P/claims "$OWNER" "$CLAIM"
expect 422 POST $P/webhooks "$OWNER" '{"event_type":"*","url":"https://postgres/x"}'

PLATFORM_API_KEY=$(key admin); export PLATFORM_API_KEY
c up -d --no-deps civilization
for _ in $(seq 30); do [ "$(status GET http://civilization:8100/health 2>/dev/null)" = 200 ] && break; sleep 1; done
BIRTH='{"type":"researcher","domain":"cs.AI"}'
expect 401 POST http://civilization:8100/hospital/birth "" "$BIRTH"

# The data and the service must survive a full restart.
c restart postgres neo4j platform
c up -d --wait platform || fail "the platform did not recover after a restart"
expect 200 GET $P/claims "$VIEWER"

# Unsafe settings must stop the start.
if c run --rm -T --no-deps -e NEO4J_PASSWORD=password platform python -c 'import backend.config' >/dev/null 2>&1; then
  fail "the platform accepted the default password"
fi
echo "smoke test passed"
