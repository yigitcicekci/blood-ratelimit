"""Drop actual committed script or reset responses on owned disposable Redis only."""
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
            for cache, mode in ((c, m) for c in ("warm", "cold", "reset", "dynamic-reset-warm", "dynamic-reset-cold") for m in ("disconnect", "timeout")):
                scope = f"response-loss-{cache}-{mode}"
                key = f"blood-rl:v1:{len(scope)}:{scope}:10:60000:same"
                dynamic_reset = cache.startswith("dynamic-reset")
                cold = cache.endswith("cold")
                if dynamic_reset:
                    policy_key = f"blood-rl:v4:policy:{len(scope)}:{scope}:same"
                    key = f"blood-rl:v4:fixed:{len(scope)}:{scope}:4:same:same"
                    subprocess.check_call([a.binary, url, scope, "dynamic-config"], stdout=subprocess.DEVNULL)
                    subprocess.check_call([a.binary, url, scope, "dynamic"], stdout=subprocess.DEVNULL)
                    if subprocess.check_output(cli + ["GET", key], text=True).strip() != "5":
                        raise RuntimeError("Dynamic reset fixture missing committed quota")
                    if cold:
                        subprocess.check_call(cli + ["SCRIPT", "FLUSH", "SYNC"], stdout=subprocess.DEVNULL)
                elif cache == "cold":
                    subprocess.check_call(cli + ["SCRIPT", "FLUSH", "SYNC"], stdout=subprocess.DEVNULL)
                elif cache == "reset":
                    subprocess.check_call([a.binary, url, scope, "fixed"], stdout=subprocess.DEVNULL)
                    if subprocess.check_output(cli + ["GET", key], text=True).strip() != "5":
                        raise RuntimeError("Reset fixture missing committed quota")
                else:
                    subprocess.check_call([a.binary, url, f"warm-cache-{mode}", "fixed"], stdout=subprocess.DEVNULL)
                drop_command = b"DEL" if cache == "reset" else (b"EVAL" if cold else b"EVALSHA")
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
                                        reply, reply_value=frame(backend)
                                        if command == drop_command and not dropped.is_set():
                                            if cache == "reset" or dynamic_reset:
                                                if dynamic_reset:
                                                    if reply_value != [b"1", b"1"]:
                                                        raise AssertionError("Unexpected revision-guarded dynamic reset reply")
                                                elif args[1].decode() != key or reply != b":1\r\n":
                                                    raise AssertionError("Unexpected exact DEL response")
                                                # Real new admissions after committed reset, before reply delivery.
                                                subprocess.check_call([a.binary, url, scope, "dynamic" if dynamic_reset else "fixed"], stdout=subprocess.DEVNULL, timeout=5)
                                                if subprocess.check_output(cli + ["GET", key], text=True).strip() != "5":
                                                    raise AssertionError("New quota not committed after reset")
                                            elif not reply.startswith(b'*'):
                                                raise AssertionError("Unexpected script reply type")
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
                    proxy_url=f"redis://127.0.0.1:{pp}/0?connect_timeout_ms=1000&read_timeout_ms=250&write_timeout_ms=1000"
                    proc=subprocess.run([a.binary,proxy_url,scope,"dynamic-reset" if dynamic_reset else ("reset" if cache == "reset" else "fixed")],capture_output=True,text=True,timeout=8)
                    time.sleep(.9)
                    proxy.shutdown()
                    count=subprocess.check_output(cli+["GET",key],text=True).strip()
                    if not dropped.is_set() or proc.returncode == 0:
                        raise RuntimeError(f"Expected failed native request after committed write: {mode}, {records}")
                    if cache == "reset":
                        if count != "5" or records.count("DEL") != 1 or records.count("EVALSHA") or records.count("EVAL"):
                            raise RuntimeError(f"Ambiguous reset replay destroyed new quota: {mode}, {count}, {records}")
                    elif dynamic_reset:
                        if count != "5" or records.count("EVALSHA") != 1 or records.count("EVAL") != (1 if cold else 0) or subprocess.check_output(cli + ["GET", policy_key], text=True).strip() != "1:10:60000":
                            raise RuntimeError(f"Ambiguous dynamic reset replay or changed policy: {mode}, {count}, {records}")
                    elif count != "1" or records.count("EVALSHA") != 1 or records.count("EVAL") != (1 if cold else 0):
                        raise RuntimeError(f"Ambiguous-write replay or invalid count: {mode}, {count}, {records}")
                    print(f"{cache}/{mode}: client exit={proc.returncode} commands={records} exact counter={count}; request bytes={script_sizes}; no replay",flush=True)
        finally:
            server.terminate(); server.wait(timeout=10)
if __name__=="__main__": main()
