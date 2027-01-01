"""Drop an actual committed script response on owned disposable Redis only."""
import argparse
import socket
import socketserver
import subprocess
import tempfile
import threading
import time
from contextlib import closing

def frame(f):
    line = f.readline()
    if not line:
        raise EOFError
    kind = line[:1]
    raw = line
    value = line[1:-2]
    if kind in b"$!=":
        n = int(value)
        if n >= 0:
            body = f.read(n+2)
            if len(body) != n+2:
                raise EOFError
            raw += body
            value = body[:-2]
    elif kind in b"*%~>":
        n = int(value)
        value = []
        for _ in range(max(n,0)*(2 if kind==b"%" else 1)):
            subraw, subvalue = frame(f)
            raw += subraw
            value.append(subvalue)
    return raw, value

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--backend", required=True)
    p.add_argument("--cli", required=True)
    p.add_argument("--binary", required=True)
    a=p.parse_args()
    with tempfile.TemporaryDirectory() as tmp, closing(socket.socket()) as reservation:
        reservation.bind(('127.0.0.1',0)); redis_port=reservation.getsockname()[1]; reservation.close()
        server=subprocess.Popen([a.backend,'--bind','127.0.0.1','--port',str(redis_port),'--save','','--appendonly','no','--dir',tmp],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        cli=[a.cli,'-h','127.0.0.1','-p',str(redis_port)]
        try:
            for _ in range(100):
                try:
                    status=subprocess.check_output(cli+['INFO','server'],text=True,stderr=subprocess.DEVNULL)
                    if f'process_id:{server.pid}' in status.splitlines(): break
                except subprocess.CalledProcessError: pass
                time.sleep(.02)
            else: raise RuntimeError("owned backend failed to start")
            url=f"redis://127.0.0.1:{redis_port}/0"
            # Cold/warm script behavior; backend statistics show NOSCRIPT handling.
            # Test committed responses lost on both a cached execution and the
            # one permitted NOSCRIPT fallback. Every fixture is privately owned.
            for cache, mode in ((c, m) for c in ("warm", "cold") for m in ("disconnect", "timeout")):
                if cache == "cold":
                    subprocess.check_call(cli + ["SCRIPT", "FLUSH", "SYNC"], stdout=subprocess.DEVNULL)
                else:
                    subprocess.check_call([a.binary, url, f"warm-cache-{mode}", "fixed"], stdout=subprocess.DEVNULL)
                drop_command = b"EVAL" if cache == "cold" else b"EVALSHA"
                records=[]; script_sizes={}; dropped=threading.Event(); lock=threading.Lock()
                class Relay(socketserver.BaseRequestHandler):
                    def handle(self):
                        try:
                            with socket.create_connection(('127.0.0.1',redis_port),timeout=2) as upstream:
                                self.request.settimeout(2)
                                with self.request.makefile('rb') as caller, upstream.makefile('rb') as backend:
                                    while True:
                                        raw, args=frame(caller)
                                        command=args[0].upper()
                                        with lock:
                                            records.append(command.decode())
                                            if command in (b"EVAL", b"EVALSHA"):
                                                script_sizes[command.decode()] = len(raw)
                                        upstream.sendall(raw)
                                        reply,_=frame(backend)
                                        if command == drop_command and not dropped.is_set():
                                            if not reply.startswith(b'*'):
                                                raise AssertionError(f'unexpected Redis response {reply[:56]!r}')
                                            dropped.set()
                                            if mode=="timeout":
                                                # Wait longer than the client's explicitly short read timeout.
                                                # No response bytes are sent; continue reading to detect a retry.
                                                time.sleep(.8)
                                                continue
                                            return
                                        self.request.sendall(reply)
                        except (EOFError,OSError): pass
                class Proxy(socketserver.ThreadingTCPServer):
                    daemon_threads=True
                    allow_reuse_address=True
                with Proxy(('127.0.0.1',0),Relay) as proxy:
                    threading.Thread(target=proxy.serve_forever,daemon=True).start()
                    pp=proxy.server_address[1]
                    scope=f"response-loss-{cache}-{mode}"
                    proxy_url=f"redis://127.0.0.1:{pp}/0?connect_timeout_ms=1000&read_timeout_ms=250&write_timeout_ms=1000"
                    proc=subprocess.run([a.binary,proxy_url,scope,"fixed"],capture_output=True,text=True,timeout=8)
                    time.sleep(.9)
                    proxy.shutdown()
                    key=f"blood-rl:v1:{len(scope)}:{scope}:10:60000:same"
                    count=subprocess.check_output(cli+["GET",key],text=True).strip()
                    if not dropped.is_set() or proc.returncode == 0:
                        raise RuntimeError(f"Expected failed native request after committed write: {mode}, {records}")
                    if count != "1" or records.count("EVALSHA") != 1 or records.count("EVAL") != (1 if cache == "cold" else 0):
                        raise RuntimeError(f"Ambiguous-write replay or invalid count: {mode}, {count}, {records}")
                    print(f"{cache}/{mode}: client exit={proc.returncode} commands={records} exact counter={count}; request bytes={script_sizes}; no replay",flush=True)
        finally:
            server.terminate(); server.wait(timeout=10)
if __name__=="__main__": main()
