"""Local-only dashboard. One process, one provisioning job."""
import os, json, pathlib, subprocess, sys, threading, secrets, hmac, html, importlib.util, hashlib, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from worker import save, validate, summary, launch_inputs, check_allowance as validate_cost
from account import account_stage
import modes, payment, capacity
import tempfile
import http.client
from contextlib import closing

AI_SLOT = threading.Lock()


SUB_CLI = ("codex", "agy", "grok")


def ask_subscription(provider, prompt):
    # Never forward dashboard, cloud, API key or proxy environment variables.
    env = {key: os.environ[key] for key in ("HOME", "USER", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")
           if key in os.environ}
    env["PATH"] = "/usr/local/bin:/usr/bin:/bin"
    script = pathlib.Path(__file__).with_name("ai-sub.sh").resolve()
    with tempfile.TemporaryFile() as output:
        subprocess.run(["bash", str(script), provider, "ask"], input=prompt.encode(),
                       env=env, cwd="/", stdout=output, stderr=subprocess.DEVNULL,
                       timeout=125, check=True)
        output.seek(0)
        answer = output.read(65537)
        if len(answer) > 65536 or not answer.strip():
            raise ValueError
        return answer.decode().strip()


def ask_local(data):
    question = data.get("question") if isinstance(data, dict) else None
    if not isinstance(question, str) or not 1 <= len(question.strip()) <= 600:
        raise ValueError("Nhập câu hỏi từ 1 đến 600 ký tự.")
    backend = os.getenv("LOCAL_AI")
    provider = data.get("provider", "local")
    if provider in SUB_CLI:
        if provider not in os.getenv("AI_SUBS", "").split(","):
            return 503, {"error": "CLI chưa bật. Kiểm tra AI_SUBS và hướng dẫn đăng nhập."}
        if data.get("share") is not True:
            raise ValueError("Cần đồng ý gửi câu hỏi và trạng thái đến nhà cung cấp.")
    elif provider not in ("local", "claude"):
        raise ValueError("Nhà cung cấp không hợp lệ.")
    elif provider == "local" and backend not in ("1", "loopback"):
        return 503, {"error": "AI chưa bật. Xem hướng dẫn compose.ai.yaml trong README."}
    if not AI_SLOT.acquire(blocking=False):
        return 429, {"error": "AI đang trả lời. Vui lòng thử lại sau."}
    try:
        state = read_state()
        status = state.get("status")
        attempts = state.get("attempts")
        reason = state.get("pause_reason")
        context = {
            "status": status if status in ("not_started", "ready", "paused", "waiting",
                                            "uncertain", "submitted", "stopped") else "unknown",
            "attempts": attempts if type(attempts) is int else None,
            "pause_reason": reason if reason in ("verification_or_token_expired",
                                                  "plan_or_inventory_check_failed") else None,
            "dashboard_worker_running": bool(PROCESS and PROCESS.poll() is None),
        }
        system = (
            "Bạn là trợ lý chỉ đọc của X-Agents. Trả lời ngắn bằng tiếng Việt. "
            "Chỉ có dữ liệu cục bộ sau, không biết giá, quota, IP hay chỗ trống trực tiếp. "
            "Không yêu cầu bí mật, không thực thi lệnh. Chỉ tạo ở Home Region. "
            "waiting là chờ thử lại, chỉ tiếp tục tự động khi worker chạy. "
            "uncertain cần đối soát trước, không tạo lại. submitted chưa xác nhận máy chạy. "
            "paused cần kiểm tra hạn mức, trạng thái và xác nhận chi phí trước khi tiếp tục. "
            + json.dumps(context)
        )
        prompt = system + "\nCâu hỏi: " + question.strip()
        if provider == "claude":
            return 200, {"prompt": prompt}
        if provider in SUB_CLI:
            try:
                answer = ask_subscription(provider, prompt)
            except (OSError, ValueError, subprocess.SubprocessError):
                return 503, {"error": "CLI không trả lời. Kiểm tra cài đặt, đăng nhập và hạn mức. Không chuyển dịch vụ."}
            return 200, {"answer": answer, "context": context}
        payload = {"model": "qwen3:1.7b", "stream": False, "think": False,
                   "options": {"num_ctx": 2048, "num_predict": 256, "temperature": 0.2},
                   "messages": [{"role": "system", "content": system},
                                {"role": "user", "content": question.strip()}]}
        host = "127.0.0.1" if backend == "loopback" else "ollama"
        with closing(http.client.HTTPConnection(host, 11434, timeout=120)) as conn:
            conn.request("POST", "/api/chat", json.dumps(payload),
                         {"Content-Type": "application/json"})
            response = conn.getresponse()
            if response.status != 200:
                raise ValueError
            answer = json.loads(response.read(65536))["message"]["content"]
            if not isinstance(answer, str) or not answer.strip():
                raise ValueError
            return 200, {"answer": answer.strip(), "context": context}
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, AttributeError):
        return 503, {"error": "Không đọc được trạng thái hoặc AI chưa sẵn sàng. Kiểm tra Ollama và model qwen3:1.7b."}
    finally:
        AI_SLOT.release()

try: import registration  # absent in the Docker image: signup assistant needs a desktop browser
except ImportError: registration=None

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


def validate_start(config):
    validate(config)
    modes.gate(ROOT, config)
    if read_state().get("status") in ("submitted", "uncertain", "stopped"):
        raise ValueError("Reconcile terminal state in OCI Console before restarting")
    validate_cost(config)
    launch_inputs(config, ROOT)


def spawn_worker(expected_digest=None):
    global PROCESS
    args = [sys.executable, "-u", str(SCRIPT), "--apply"]
    if expected_digest is not None:
        args += ["--config-sha256", expected_digest]
    with (ROOT / "worker.log").open("a") as log:
        PROCESS = subprocess.Popen(args, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)


def start():
    with LOCK:
        if PROCESS and PROCESS.poll() is None:
            raise ValueError("Worker already running")
        config = json.loads((ROOT / "config.json").read_text())
        validate_start(config)
        spawn_worker()


def review_target(approval=None, *, begin=False):
    """Approve only the exact prepared configuration displayed to this operator."""
    with LOCK:
        path = ROOT / "config.json"
        raw = path.read_bytes()
        config = json.loads(raw)
        if not config.get("prepared_target") or (PROCESS and PROCESS.poll() is None):
            raise ValueError("Cần chuẩn bị tài khoản và dừng worker trước.")
        digest = hashlib.sha256(raw).hexdigest()
        flag = modes.MODES[config["mode"]]["confirm"]
        if approval is None:
            fields = ("profile", "mode", "name", "ocpus", "memory_gb", "boot_gb",
                      "availability_domain", "fallback_ads", "compartment_id", "subnet_id",
                      "image_id", "verified_at_utc", "retry_seconds", "max_attempts")
            return {"target": {k: config.get(k) for k in fields}, "digest": digest}
        if approval != digest or config.get(flag) is not False:
            raise ValueError("Cấu hình đã đổi hoặc đã duyệt. Hãy kiểm tra lại.")
        config[flag] = True
        if begin:
            validate_start(config)
        else:
            validate_cost(config)
            launch_inputs(config, ROOT)
        save(path, config)
        if begin:
            # Bind worker admission to the bytes we saved, not a later reread.
            approved = json.dumps(config, indent=2, allow_nan=False).encode("utf-8")
            spawn_worker(hashlib.sha256(approved).hexdigest())
        return {"ok": True}


def check_allowance():
    """Read-only OCI check; writes the computed remaining allowance into config.json."""
    with LOCK:
        if PROCESS and PROCESS.poll() is None: raise ValueError("Pause the worker before refreshing the allowance")
        r=subprocess.run([sys.executable,str(SCRIPT.with_name("allowance.py")),"--config","config.json","--write-config"],cwd=ROOT,capture_output=True,text=True,timeout=180)
    if r.returncode == 2:
        raise ValueError(", ".join(json.loads(r.stdout)["problems"]))
    if r.returncode:
        raise ValueError("Kiểm tra cấu hình OCI, quyền đọc tài nguyên và vùng gốc.")
    return json.loads(r.stdout)

REG_ENV=(registration.PRIVATE/".env.registration") if registration else None
REG_HISTORY=(registration.PRIVATE/"registration-history.json") if registration else None
HISTORY_MAX=10
REG_PROC=None
REG_FIELDS=("FIRST_NAME","LAST_NAME","EMAIL","PHONE","ADDRESS1","ADDRESS2","WARD","CITY","STATE","POSTAL_CODE","ACCOUNT_NAME","HOME_REGION")

def reg_text(v):
    v=str(v or "").strip()
    if len(v)>200 or any(ord(c)<32 or ord(c)==127 for c in v): raise ValueError("Giá trị nhập không hợp lệ (quá dài hoặc có ký tự điều khiển)")
    return v

def reg_quote(v): return '"'+v.replace("\\","\\\\").replace('"','\\"')+'"'

def private_write(path,text):
    """Atomic write, directory 0700 and file 0600 (owner-only), for personal data."""
    path.parent.mkdir(parents=True,mode=0o700,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(text)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
        finally:
            pathlib.Path(tmp.name).unlink(missing_ok=True)


def history_load():
    try: rows=json.loads(REG_HISTORY.read_text())
    except (AttributeError,OSError,ValueError): return []
    return [r for r in rows if isinstance(r,dict) and isinstance(r.get("fields"),dict) and isinstance(r.get("id"),str)] if isinstance(rows,list) else []

def history_add(fields):
    """Newest first; identical content is kept once (timestamp refreshed); capped at HISTORY_MAX."""
    rid=hashlib.sha256(json.dumps(fields,sort_keys=True).encode()).hexdigest()[:12]
    rows=[r for r in history_load() if r["id"]!=rid]
    rows.insert(0,{"id":rid,"saved_at":datetime.datetime.now(datetime.timezone.utc).isoformat(),"fields":fields})
    private_write(REG_HISTORY,json.dumps(rows[:HISTORY_MAX],ensure_ascii=False,indent=1))

def history_delete(rid):
    if REG_HISTORY is None: return
    if rid=="all": REG_HISTORY.unlink(missing_ok=True); return
    rows=history_load()
    if not any(r["id"]==rid for r in rows): raise ValueError("Không tìm thấy mục lịch sử")
    rest=[r for r in rows if r["id"]!=rid]
    if rest: private_write(REG_HISTORY,json.dumps(rest,ensure_ascii=False,indent=1))
    else: REG_HISTORY.unlink(missing_ok=True)

def reg_save(data):
    """Validate with the assistant's own rules, then store the owner's profile locally (0600)."""
    if registration is None: raise ValueError("Trợ lý điền form chỉ có khi chạy dashboard trên máy cá nhân, không dùng Docker")
    if data.get("owner_confirmed") is not True: raise ValueError("Cần xác nhận bạn là chủ tài khoản và đủ điều kiện")
    env={"OCI_REG_"+k:reg_text(data.get(k.lower())) for k in REG_FIELDS}
    env.update(OCI_REG_COUNTRY="Vietnam",OCI_REG_OWNER_CONFIRMED="true")
    registration.prepare(env)
    private_write(REG_ENV,"# Written by the local dashboard for the owner. Never include PAN/CVV/OTP/password.\n"+"".join("%s=%s\n"%(k,reg_quote(v)) for k,v in env.items()))
    history_add({k.lower():env["OCI_REG_"+k] for k in REG_FIELDS})

def reg_info():
    why=None
    if registration is None or os.path.exists("/.dockerenv"): why="Chỉ dùng được khi dashboard chạy trên máy cá nhân (không phải Docker)."
    elif sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")): why="Không thấy màn hình đồ họa (DISPLAY/WAYLAND_DISPLAY)."
    else:
        missing=[m for m in ("playwright","dotenv") if importlib.util.find_spec(m) is None]
        if missing: why="Thiếu thư viện: pip install playwright python-dotenv && python -m playwright install chromium"
    stage=None
    try: stage=json.loads(registration.STATE.read_text()).get("observed_stage")
    except (AttributeError,OSError,ValueError): pass
    return {"saved":bool(REG_ENV and REG_ENV.exists()),"can_launch":why is None,"reason":why,"running":bool(REG_PROC and REG_PROC.poll() is None),"stage":stage}

def reg_launch():
    global REG_PROC
    with LOCK:
        info=reg_info()
        if not info["can_launch"]: raise ValueError(info["reason"])
        if not info["saved"]: raise ValueError("Chưa lưu hồ sơ")
        if info["running"]: raise ValueError("Trợ lý đang chạy: dùng cửa sổ Chromium đã mở")
        with (ROOT/"registration.log").open("a") as log:
            REG_PROC=subprocess.Popen([sys.executable,"-u",str(SCRIPT.with_name("registration.py")),"--auto-fill","--env",str(REG_ENV)],cwd=ROOT,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT)

def reg_delete():
    if REG_ENV: REG_ENV.unlink(missing_ok=True)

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
        if path=="/api/registration/history": return self.send(200,json.dumps({"entries":history_load()},ensure_ascii=False))
        if path=="/api/registration": return self.send(200,json.dumps(reg_info()))
        if path=="/api/capacity":
            shape=parse_qs(urlsplit(self.path).query).get('shape',['2-12'])[0]
            try: return self.send(200,json.dumps(capacity.load_stats(ROOT,shape=shape)))
            except ValueError: return self.send(400,'{"error":"Invalid shape"}')
        if path=="/api/card":
            q=parse_qs(urlsplit(self.path).query)
            try: return self.send(200,json.dumps(payment.assess((q.get("kind") or [""])[0],(q.get("pin") or ["0"])[0]=="1")))
            except ValueError as e: return self.send(400,json.dumps({"error":str(e)}))
        if path=="/api/mode":
            info = modes.describe(ROOT)
            try:
                config = json.loads((ROOT / "config.json").read_text())
                modes.gate(ROOT, config)
                validate_cost(config)
                status = read_state()["status"]
                info["can_start"] = status in ("ready", "not_started", "waiting", "paused") and not (
                    PROCESS and PROCESS.poll() is None)
            except (OSError, ValueError, KeyError, TypeError):
                info["can_start"] = False
            return self.send(200,json.dumps(info))
        if path=="/api/status":
            return self.send(200,json.dumps({"state":summary(read_state()),"running":bool(PROCESS and PROCESS.poll() is None),"logs":tail()}))
        self.send(404,"{}")
    def do_POST(self):
        if not self.authorized(): return self.send(401,'{"error":"Unauthorized"}')
        u=urlsplit(self.path); q=parse_qs(u.query)
        try:
            if u.path == "/api/review":
                return self.send(200, json.dumps(review_target()))
            if u.path == "/api/approve":
                return self.send(200, json.dumps(review_target(q.get("digest", [""])[0])))
            if u.path == "/api/approve-and-start":
                return self.send(200, json.dumps(review_target(q.get("digest", [""])[0], begin=True)))
            if u.path == "/api/ai":
                size = int(self.headers.get("Content-Length") or 0)
                if not 0 < size <= 8192:
                    raise ValueError("Kích thước câu hỏi không hợp lệ.")
                code, result = ask_local(json.loads(self.rfile.read(size)))
                return self.send(code, json.dumps(result))
            if u.path=="/api/registration/profile":
                n=int(self.headers.get("Content-Length") or 0)
                if not 0 <= n <= 16384: raise ValueError("Dữ liệu quá lớn")
                data=json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(data,dict): raise ValueError("Dữ liệu không hợp lệ")
                with LOCK: reg_save(data)
                return self.send(200,'{"ok":true}')
            if u.path=="/api/registration/launch": reg_launch(); return self.send(200,'{"ok":true}')
            if u.path=="/api/registration/history/delete":
                with LOCK: history_delete((q.get("id") or [""])[0])
                return self.send(200,'{"ok":true}')
            if u.path=="/api/registration/delete":
                with LOCK: reg_delete()
                return self.send(200,'{"ok":true}')
            if u.path == "/api/account":
                try: stage = verify_account()
                except FileNotFoundError: return self.send(503, json.dumps({"error":"Không tìm thấy cấu hình OCI hoặc config.json trên máy dashboard."}))
                except Exception as e: return self.send(503, json.dumps({"error":"Không xác minh được OCI. Kiểm tra profile, quyền đọc subscription và kết nối.", "error_type":type(e).__name__}))
                return self.send(200, json.dumps({"stage": stage}))
            if u.path=="/api/prepare":
                preset = q.get("preset", [None])[0]
                args = [sys.executable, str(SCRIPT), "--prepare-existing"]
                if preset is not None:
                    if preset != "a1-2-12-100":
                        raise ValueError("Cấu hình này chưa được phép tạo trong giới hạn chi phí hiện tại.")
                    args.extend(["--preset", preset])
                with LOCK:
                    if PROCESS and PROCESS.poll() is None:
                        raise ValueError("Pause the worker first")
                    result = subprocess.run(args,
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
    PORT=int(os.environ.get("DASHBOARD_PORT","8080"))
    if not os.environ.get("DASHBOARD_TOKEN"):
        print("Local dashboard token:",TOKEN,flush=True)
        print("Open (token is in the # fragment, never sent to the server): http://127.0.0.1:%d/#token=%s"%(PORT,TOKEN),flush=True)
    ThreadingHTTPServer((os.environ.get("DASHBOARD_BIND","127.0.0.1"),PORT),Handler).serve_forever()
