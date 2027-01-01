#!/usr/bin/env bash
# Disposable TLS server; generated CA and keys stay in a temporary directory.
set -euo pipefail
: "${TLS_PROBE:?set TLS_PROBE to the native tls-probe binary}"
: "${REDIS_SERVER:?set REDIS_SERVER to a TLS-enabled Redis or Valkey server}"
: "${REDIS_CLI:?set REDIS_CLI to its CLI}"
port="${TLS_TEST_PORT:-16380}"
case "$port" in ''|*[!0-9]*) exit 2;; esac
(( port >= 1024 && port <= 65535 )) || exit 2
tmp="$(mktemp -d)"
pid=""
cleanup() {
  if [[ -n "$pid" ]]; then kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi
  rm -rf "$tmp"
}
trap cleanup EXIT
umask 077
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=RateLimit-Test-CA -addext 'basicConstraints=critical,CA:TRUE' -addext 'keyUsage=critical,keyCertSign,cRLSign' -keyout "$tmp/ca.key" -out "$tmp/ca.pem" >/dev/null 2>&1
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=Untrusted-Test-CA -addext 'basicConstraints=critical,CA:TRUE' -addext 'keyUsage=critical,keyCertSign,cRLSign' -keyout "$tmp/wrong.key" -out "$tmp/wrong.pem" >/dev/null 2>&1
openssl req -new -newkey rsa:2048 -nodes -subj /CN=localhost -keyout "$tmp/server.key" -out "$tmp/server.csr" >/dev/null 2>&1
cat > "$tmp/leaf.ext" <<'EXT'
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=DNS:localhost
EXT
openssl x509 -req -in "$tmp/server.csr" -CA "$tmp/ca.pem" -CAkey "$tmp/ca.key" -CAcreateserial -days 1 -extfile "$tmp/leaf.ext" -out "$tmp/server.pem" >/dev/null 2>&1
"$REDIS_SERVER" --bind 127.0.0.1 ::1 --protected-mode yes --port 0 --tls-port "$port" --tls-cert-file "$tmp/server.pem" --tls-key-file "$tmp/server.key" --tls-ca-cert-file "$tmp/ca.pem" --tls-auth-clients no --tls-protocols TLSv1.3 --save "" --appendonly no --dir "$tmp" >"$tmp/server.log" 2>&1 &
pid=$!
ready=0
for _ in $(seq 1 100); do
  kill -0 "$pid" 2>/dev/null || { cat "$tmp/server.log"; exit 1; }
  if "$REDIS_CLI" --tls --cacert "$tmp/ca.pem" -h localhost -p "$port" INFO server 2>/dev/null | tr -d '\r' | grep -qx "process_id:$pid"; then ready=1; break; fi
  sleep 0.1
done
[[ "$ready" == 1 ]] || { cat "$tmp/server.log"; exit 1; }
openssl s_client -brief -connect "127.0.0.1:$port" -servername localhost -verify_hostname localhost -verify_return_error -CAfile "$tmp/ca.pem" </dev/null >/dev/null 2>&1
query='connect_timeout_ms=1000&read_timeout_ms=1000&write_timeout_ms=1000'
valid="rediss://localhost:$port/0?tls=verify-full&$query"
"$TLS_PROBE" "$valid" "$tmp/ca.pem"
expect_fail() {
  local label="$1"; shift
  set +e
  "$TLS_PROBE" "$@" >"$tmp/result.log" 2>&1
  local code=$?
  set -e
  if [[ "$code" == 0 ]]; then echo "Unexpected TLS success: $label"; exit 1; fi
  if [[ "$code" != 1 ]]; then cat "$tmp/result.log"; echo "Unexpected exit status $code: $label"; exit 1; fi
  echo "Rejected: $label (exit $code)"
}
expect_fail wrong-ca "$valid" "$tmp/wrong.pem"
expect_fail wrong-hostname "rediss://127.0.0.1:$port/0?$query" "$tmp/ca.pem"
expect_fail plaintext "redis://localhost:$port/0?$query" "$tmp/ca.pem"
expect_fail unbounded-timeouts "rediss://localhost:$port/0?tls=verify-full" "$tmp/ca.pem"
count=$("$REDIS_CLI" --tls --cacert "$tmp/ca.pem" -h localhost -p "$port" GET 'blood-rl:v1:8:tls-test:1000:60000:opaque')
[[ "$count" == '1' ]] || { echo "Unexpected TLS counter: $count"; exit 1; }
echo "Only verified connection consumed quota: $count"
