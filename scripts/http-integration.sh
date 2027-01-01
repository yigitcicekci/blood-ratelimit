#!/usr/bin/env bash
set -euo pipefail
: "${HTTP_DEMO:?path to native demo}"
: "${REDIS_PID:?PID of owned disposable server}"
tmp="$(mktemp -d)"
pids=()
cleanup() {
  for pid in "${pids[@]}"; do kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; done
  rm -rf "$tmp"
}
trap cleanup EXIT
export BLOOD_DEMO_SCOPE="socket-test-$$"
for port in 18080 18081; do
  if curl -fsS --max-time 1 "http://127.0.0.1:$port/health" >/dev/null 2>&1; then
    echo "HTTP fixture port is occupied"; exit 1
  fi
  "$HTTP_DEMO" "$port" >"$tmp/$port.log" 2>&1 &
  pid=$!
  pids+=("$pid")
  ready=0
  for _ in $(seq 1 100); do
    kill -0 "$pid" 2>/dev/null || { cat "$tmp/$port.log"; exit 1; }
    if curl -fsS --max-time 1 "http://127.0.0.1:$port/health" | grep -qx healthy; then ready=1; break; fi
    sleep 0.1
  done
  [[ "$ready" == 1 ]] || { cat "$tmp/$port.log"; exit 1; }
done
first=$(curl -sS --max-time 4 -o "$tmp/first.body" -w '%{http_code}' http://127.0.0.1:18080/limited)
second=$(curl -sS --max-time 4 -D "$tmp/second.headers" -o "$tmp/second.body" -w '%{http_code}' http://127.0.0.1:18081/limited)
[[ "$first" == 200 && "$second" == 429 ]]
grep -qx 'protected handler ran' "$tmp/first.body"
grep -q 'RATE_LIMITED' "$tmp/second.body"
grep -iEq '^retry-after: [1-9][0-9]*' "$tmp/second.headers"
kill "$REDIS_PID"
for _ in $(seq 1 100); do kill -0 "$REDIS_PID" 2>/dev/null || break; sleep 0.1; done
unavailable=$(curl -sS --max-time 4 -o "$tmp/outage.body" -w '%{http_code}' http://127.0.0.1:18081/limited)
health=$(curl -sS --max-time 4 -o /dev/null -w '%{http_code}' http://127.0.0.1:18081/health)
[[ "$unavailable" == 503 && "$health" == 200 ]]
grep -q 'RATE_LIMIT_UNAVAILABLE' "$tmp/outage.body"
echo "HTTP real sockets: instance A 200, instance B 429, Redis outage 503, liveness 200"
