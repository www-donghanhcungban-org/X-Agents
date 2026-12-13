"""Local-only dashboard. One process, one provisioning job."""
import os, json, pathlib, subprocess, sys, threading, secrets, hmac, html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from worker import validate, summary, launch_inputs, check_allowance as validate_cost
from account import account_stage
import modes, payment, capacity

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
        validate(config)
        modes.gate(ROOT,config)
        if read_state().get("status") in ("submitted","uncertain","stopped"): raise ValueError("Reconcile terminal state in OCI Console before restarting")
        validate_cost(config)
        launch_inputs(config, ROOT)
        with (ROOT/"worker.log").open("a") as log:
            PROCESS=subprocess.Popen([sys.executable,"-u",str(SCRIPT),"--apply"],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)

def check_allowance():
    """Read-only OCI check; writes the computed remaining allowance into config.json."""
    with LOCK:
        if PROCESS and PROCESS.poll() is None: raise ValueError("Pause the worker before refreshing the allowance")
        r=subprocess.run([sys.executable,str(SCRIPT.with_name("allowance.py")),"--config","config.json","--write-config"],cwd=ROOT,capture_output=True,text=True,timeout=180)
    if r.returncode!=0: raise ValueError((r.stdout+r.stderr).strip()[-1500:] or "Allowance check failed")
    return json.loads(r.stdout)

def stop():
    with LOCK:
        if PROCESS and PROCESS.poll() is None: PROCESS.terminate()

def reconcile():
    """Read OCI and adopt one matching tagged instance; never launch."""
    with LOCK:
        if PROCESS and PROCESS.poll() is None: raise ValueError("Stop the worker before reconciliation")
        r = subprocess.run([sys.executable, str(SCRIPT), '--reconcile'], cwd=ROOT,
                           capture_output=True, text=True, timeout=180)
        if r.returncode: raise ValueError('Reconciliation failed; check worker configuration and OCI access')
        return json.loads(r.stdout)

PAGE=pathlib.Path(__file__).with_name("dashboard.html").read_text()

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
        path=urlsplit(self.path).path
        if path=="/": return self.send(200,PAGE,"text/html")
        if not self.authorized(): return self.send(401,'{"error":"Unauthorized"}')
        if path=="/api/capacity":
            shape=parse_qs(urlsplit(self.path).query).get('shape',['2-12'])[0]
            try: return self.send(200,json.dumps(capacity.load_stats(ROOT,shape=shape)))
            except ValueError: return self.send(400,'{"error":"Invalid shape"}')
        if path=="/api/card":
            q=parse_qs(urlsplit(self.path).query)
            try: return self.send(200,json.dumps(payment.assess((q.get("kind") or [""])[0],(q.get("pin") or ["0"])[0]=="1")))
            except ValueError as e: return self.send(400,json.dumps({"error":str(e)}))
        if path=="/api/mode": return self.send(200,json.dumps(modes.describe(ROOT)))
        if path=="/api/status":
            return self.send(200,json.dumps({"state":summary(read_state()),"running":bool(PROCESS and PROCESS.poll() is None),"logs":tail()}))
        self.send(404,"{}")
    def do_POST(self):
        if not self.authorized(): return self.send(401,'{"error":"Unauthorized"}')
        u=urlsplit(self.path); q=parse_qs(u.query)
        try:
            if u.path == "/api/account":
                try: stage = verify_account()
                except FileNotFoundError: return self.send(503, json.dumps({"error":"Không tìm thấy cấu hình OCI hoặc config.json trên máy dashboard."}))
                except Exception as e: return self.send(503, json.dumps({"error":"Không xác minh được OCI. Kiểm tra profile, quyền đọc subscription và kết nối.", "error_type":type(e).__name__}))
                return self.send(200, json.dumps({"stage": stage}))
            if u.path=="/api/prepare":
                with LOCK:
                    if PROCESS and PROCESS.poll() is None:
                        raise ValueError("Pause the worker first")
                    result = subprocess.run([sys.executable, str(SCRIPT), "--prepare-existing"],
                                            cwd=ROOT, capture_output=True, text=True, timeout=180)
                    if result.returncode:
                        raise ValueError("Kiểm tra profile OCI, quyền đọc, subnet, image, khóa SSH và trạng thái cũ. Chạy worker.py --prepare-existing để xem chi tiết.")
                    return self.send(200, json.dumps(json.loads(result.stdout)))
            if u.path=="/api/start": start()
            elif u.path=="/api/stop": stop()
            elif u.path=="/api/reconcile": return self.send(200,json.dumps(reconcile()))
            elif u.path=="/api/mode": modes.select(ROOT,(q.get("mode") or [""])[0])
            elif u.path=="/api/step": modes.complete_manual(ROOT,(q.get("id") or [""])[0])
            elif u.path=="/api/allowance": return self.send(200,json.dumps(check_allowance()))
            else: return self.send(404,"{}")
            self.send(200,'{"ok":true}')
        except (ValueError,OSError,KeyError,subprocess.SubprocessError) as e: self.send(400,json.dumps({"error":str(e)}))

if __name__=="__main__":
    if not os.environ.get("DASHBOARD_TOKEN"): print("Local dashboard token:",TOKEN,flush=True)
    ThreadingHTTPServer((os.environ.get("DASHBOARD_BIND","127.0.0.1"),8080),Handler).serve_forever()
