#!/usr/bin/env bash
# Runs real plaintext and TLS tests on freshly started disposable servers.
set -euo pipefail
: "${REDIS_SERVER:?absolute path to TLS-enabled redis-server or valkey-server}"
: "${REDIS_CLI:?absolute path to redis-cli or valkey-cli}"
export BLOOD_NO_VERDICT_CACHE=1
export BLOOD_RATELIMIT_REDIS_URL=redis://127.0.0.1:16379/0
tmp="$(mktemp -d)"
pid=""
cleanup() {
  if [[ -n "$pid" ]]; then kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi
  rm -rf "$tmp"
}
trap cleanup EXIT
# Refuse to run integration checks against any pre-existing server at the fixture port.
if "$REDIS_CLI" -h 127.0.0.1 -p 16379 ping 2>/dev/null | grep -qx PONG; then
  echo "Test Redis port is occupied"; exit 1
fi
"$REDIS_SERVER" --bind 127.0.0.1 --protected-mode yes --port 16379 --save "" --appendonly no --dir "$tmp" >"$tmp/server.log" 2>&1 &
pid=$!
ready=0
for _ in $(seq 1 100); do
  kill -0 "$pid" 2>/dev/null || { cat "$tmp/server.log"; exit 1; }
  if "$REDIS_CLI" -h 127.0.0.1 -p 16379 INFO server 2>/dev/null | tr -d '\r' | grep -qx "process_id:$pid"; then ready=1; break; fi
  sleep 0.1
done
[[ "$ready" == 1 ]] || { cat "$tmp/server.log"; exit 1; }
export BLOOD_DEMO_SCOPE="native-test-$$"
blood test --engine native --frozen
python3 tests/integration/multiprocess.py --binary build/load-probe --redis-cli "$REDIS_CLI" --redis-pid "$pid"
HTTP_DEMO="$PWD/build/http-demo" REDIS_PID="$pid" bash tests/integration/http-integration.sh
wait "$pid" || true
pid=""
TLS_PROBE="$PWD/build/tls-probe" bash tests/integration/tls-integration.sh

python3 tests/integration/response-loss.py --backend "$REDIS_SERVER" --cli "$REDIS_CLI" --binary "$PWD/build/load-probe"

# Separate bounded v5 fixture owns its own loopback datastores and test probe.
mkdir -p build
blood build load_probe.exact_sliding.main --release -o build/exact-sliding-probe --frozen
python3 tests/integration/exact-sliding-integration.py --backend "$REDIS_SERVER" --cli "$REDIS_CLI" --binary "$PWD/build/exact-sliding-probe"

# The v6 guarded fixture owns its own loopback datastore and native probe.
blood build load_probe.guarded.main --release -o build/guarded-probe --frozen
python3 tests/integration/guarded-integration.py --backend "$REDIS_SERVER" --cli "$REDIS_CLI" --binary "$PWD/build/guarded-probe"

# The v7 fixture owns its own datastore and independently contending clients.
blood build load_probe.dynamic_extended.main --release -o build/dynamic-extended-probe --frozen
python3 tests/integration/dynamic-extended-integration.py --backend "$REDIS_SERVER" --cli "$REDIS_CLI" --binary "$PWD/build/dynamic-extended-probe"

# An isolated persistence/reconnect fixture owns disposable processes and AOF files.
blood build load_probe.recovery.main --release -o build/recovery-probe --frozen
python3 tests/integration/recovery-integration.py --backend "$REDIS_SERVER" --cli "$REDIS_CLI" --binary "$PWD/build/recovery-probe"
