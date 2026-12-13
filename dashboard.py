"""Local-only dashboard. One process, one provisioning job."""
import os, json, pathlib, subprocess, sys, threading, secrets, hmac, html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs
from account import account_stage
from worker import check_allowance, launch_inputs, summary

ROOT=pathlib.Path(os.environ.get("OCI_DATA_DIR",".")).resolve()
ROOT.mkdir(parents=True,exist_ok=True)
TOKEN=os.environ.get("DASHBOARD_TOKEN") or secrets.token_urlsafe(32)
if len(TOKEN)<32 or TOKEN.startswith("replace-"): raise SystemExit("Set a unique dashboard token of at least 32 characters")
LOCK=threading.Lock()
PROCESS=None
SCRIPT=pathlib.Path(__file__).with_name("worker.py").resolve()

def read_state():
    try: return json.loads((ROOT/"state.json").read_text())
    except FileNotFoundError: return {"status":"not_started"}

def tail():
    p=ROOT/"worker.log"
    if not p.exists(): return ""
    with p.open("rb") as f:
        f.seek(max(0,p.stat().st_size-32768))
        return "\n".join(f.read().decode(errors="replace").splitlines()[-50:])

def verify_account():
    import oci
    with LOCK:
        if PROCESS and PROCESS.poll() is None:
            raise ValueError("Worker already running")
        config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        cfg = oci.config.from_file(profile_name=config.get("profile", "DEFAULT"))
        return account_stage(oci, cfg, ROOT, record_free=True)


def start():
    global PROCESS
    with LOCK:
        if PROCESS and PROCESS.poll() is None: raise ValueError("Worker already running")
        config=json.loads((ROOT/"config.json").read_text())
        check_allowance(config)
        launch_inputs(config, ROOT)
        state=read_state()
        if state.get("status") != "not_started" and state.get("version") != 2: raise ValueError("Legacy state: reconcile in OCI Console before starting")
        if state.get("status") in ("submitted","uncertain","stopped"): raise ValueError("Reconcile terminal state in OCI Console before restarting")
        with (ROOT/"worker.log").open("a") as log:
            PROCESS=subprocess.Popen([sys.executable,"-u",str(SCRIPT),"--config",str(ROOT/"config.json"),"--apply"],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)

def stop():
    with LOCK:
        if PROCESS and PROCESS.poll() is None: PROCESS.terminate()

PAGE=pathlib.Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def authorized(self):
        return hmac.compare_digest(self.headers.get("Authorization",""),"Bearer "+TOKEN)
    def send(self,status,body,typ="application/json"):
        self.send_response(status); self.send_header("Content-Type",typ+"; charset=utf-8")
        self.send_header("Cache-Control","no-store"); self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy","default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers(); self.wfile.write(body.encode())
    def do_GET(self):
        if self.path=="/": return self.send(200,PAGE,"text/html")
        if not self.authorized(): return self.send(401,'{"error":"Unauthorized"}')
        if self.path=="/api/status":
            return self.send(200,json.dumps({"state":summary(read_state()),"running":bool(PROCESS and PROCESS.poll() is None),"logs":tail()}))
        self.send(404,"{}")
    def do_POST(self):
        if not self.authorized(): return self.send(401,'{"error":"Unauthorized"}')
        try:
            if self.path == "/api/account":
                try:
                    stage = verify_account()
                except Exception:
                    return self.send(503, '{"error":"Không xác minh được. Kiểm tra config.json, profile OCI, quyền đọc subscription và kết nối."}')
                return self.send(200, json.dumps({"stage": stage}))
            if self.path=="/api/start": start()
            elif self.path=="/api/stop": stop()
            else: return self.send(404,"{}")
            self.send(200,'{"ok":true}')
        except (ValueError,OSError,KeyError) as e: self.send(400,json.dumps({"error":str(e)}))

if __name__=="__main__":
    if not os.environ.get("DASHBOARD_TOKEN"): print("Local dashboard token:",TOKEN,flush=True)
    ThreadingHTTPServer((os.environ.get("DASHBOARD_BIND","127.0.0.1"),8080),Handler).serve_forever()
