"""Interactive local launcher for an activated OCI account."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tkinter as tk
from tkinter import messagebox, ttk
import webbrowser

from onboarding import setup


def form(title):
    window = tk.Tk()
    window.title(title)
    window.minsize(540, 170)
    frame = ttk.Frame(window, padding=18)
    frame.pack(fill="both", expand=True)
    return window, frame


def read_preview(public_key, fingerprint):
    window, frame = form("Kết nối Oracle Cloud")
    ttk.Label(frame, text="Trong Oracle Console, mở hồ sơ → API Keys → Add API Key.").pack(anchor="w")
    ttk.Button(frame, text="Mở Oracle Console", command=lambda: webbrowser.open("https://cloud.oracle.com/")).pack(anchor="w")
    ttk.Label(frame, text="Tải lên tệp khóa công khai sau:").pack(anchor="w")
    path = tk.StringVar(value=str(public_key))
    ttk.Entry(frame, textvariable=path, state="readonly", width=72).pack(fill="x")
    def copy_public_key():
        window.clipboard_clear()
        window.clipboard_append(public_key.read_text())
    ttk.Button(frame, text="Sao chép khóa công khai để dán vào Oracle", command=copy_public_key).pack(anchor="w")
    ttk.Label(frame, text="Dán Configuration File Preview có phần [DEFAULT] vào đây:").pack(anchor="w", pady=(12, 3))
    field = tk.Text(frame, height=8, width=72)
    field.pack(fill="both", expand=True)
    result = None

    def accept():
        nonlocal result
        result = field.get("1.0", "end").strip()
        window.destroy()

    ttk.Button(frame, text="Kết nối", command=accept).pack(anchor="e", pady=8)
    window.mainloop()
    return result


def approve(plan):
    window, frame = form("Chạy Hunter")
    ttk.Label(frame, text=f"{plan['mode']}  ·  A1  ·  {plan['ocpus']} OCPU  ·  {plan['memory_gb']} GB RAM  ·  {plan['boot_gb']} GB đĩa").pack(anchor="w")
    ttk.Label(frame, text=f"Miền khả dụng: {plan['availability_domain']}").pack(anchor="w")
    ttk.Label(frame, text="Kiểm tra hạn mức và chi phí trong Oracle Console. Khi bạn bấm chạy, Hunter có thể tạo một VM bằng tài khoản này.", wraplength=520).pack(anchor="w", pady=12)
    accepted = False

    def start():
        nonlocal accepted
        accepted = True
        window.destroy()

    ttk.Button(frame, text="Chạy Hunter", command=start).pack(anchor="e")
    window.mainloop()
    return accepted


def main():
    root = Path.cwd()
    folder = Path.home() / ".config/oci-auto-vps/keys"
    config = root / "config.json"
    if (root / "state.json").exists():
        raw = config.read_bytes()
        plan = json.loads(raw)
        state = json.loads((root / "state.json").read_text())
        if state.get("status") in {"submitted", "uncertain", "stopped"}:
            messagebox.showinfo("Hunter", f"Tác vụ hiện tại: {state.get('status')}. Xem kết quả trong dashboard trước khi tiếp tục.")
            return
        digest = hashlib.sha256(raw).hexdigest()
        if approve(plan):
            subprocess.run([sys.executable, str(Path(__file__).with_name("worker.py")), "--apply", "--config-sha256", digest], check=True)
        return
    setup(root, folder, Path.home() / ".oci/config", read_preview=read_preview, approve=approve)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        messagebox.showerror("Hunter", f"Chưa thể chạy Hunter. Kiểm tra hồ sơ OCI và thông báo ở cửa sổ khởi chạy.\n{error}")
        raise SystemExit(1)
