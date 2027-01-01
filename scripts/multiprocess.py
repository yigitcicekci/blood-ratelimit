"""Run native Blood workers against a disposable Redis-compatible server.
No request is mocked. Use redis-cli or valkey-cli for independent counter verification.
"""
import argparse
import concurrent.futures
import os
import statistics
import subprocess
import threading
import time
import uuid
from urllib.parse import urlsplit

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True)
    parser.add_argument("--redis-cli", required=True)
    parser.add_argument("--url", default="redis://127.0.0.1:16379/0")
    args = parser.parse_args()
    url = urlsplit(args.url)
    if url.scheme != "redis" or url.hostname not in {"127.0.0.1", "localhost"} or url.username or url.password or url.path not in {"", "/0"}:
        parser.error("Use a disposable local plaintext Redis-compatible instance, database 0")
    binary = os.path.abspath(args.binary)
    for workers in (20, 100):
        gate = threading.Barrier(workers)
        scope = uuid.uuid4().hex
        def run(_):
            gate.wait(timeout=15)
            start = time.perf_counter()
            proc = subprocess.run([binary, args.url, scope], capture_output=True, text=True, timeout=15, check=True)
            admitted = int(proc.stdout.strip())
            if admitted < 0 or admitted > 5:
                raise RuntimeError("Invalid native worker result")
            return admitted, (time.perf_counter() - start) * 1000
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            result = list(pool.map(run, range(workers)))
        accepted = sum(r[0] for r in result)
        key = f"blood-rl:v1:{len(scope)}:{scope}:10:60000:same"
        counter = subprocess.check_output([args.redis_cli, "-h", url.hostname, "-p", str(url.port or 6379), "GET", key], text=True).strip()
        if accepted != 10 or counter != "10":
            raise RuntimeError(f"Quota invariant violated: accepted={accepted}, counter={counter}")
        elapsed = sorted(r[1] for r in result)
        print(f"processes={workers}, requests={workers*5}, admitted={accepted}, denied={workers*5-accepted}, Redis counter={counter}, process-p50={statistics.median(elapsed):.2f} ms, process-p95={elapsed[int(.95*(len(elapsed)-1))]:.2f} ms")
if __name__ == "__main__":
    main()
