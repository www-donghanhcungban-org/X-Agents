"""Optional SMTP and Telegram submission notification; secrets from environment."""
import os, smtplib, ssl, json, urllib.request
from email.message import EmailMessage

def notify(message):
    if os.getenv("SMTP_HOST") and os.getenv("SMTP_TO") and os.getenv("SMTP_FROM"):
        msg=EmailMessage(); msg["From"]=os.environ["SMTP_FROM"]; msg["To"]=os.environ["SMTP_TO"]; msg["Subject"]="OCI Auto VPS: request submitted"; msg.set_content(message)
        try:
            with smtplib.SMTP_SSL(os.environ["SMTP_HOST"],int(os.getenv("SMTP_PORT","465")),context=ssl.create_default_context(),timeout=15) as smtp:
                if os.getenv("SMTP_USER"): smtp.login(os.environ["SMTP_USER"],os.environ["SMTP_PASSWORD"])
                smtp.send_message(msg)
        except Exception: print("SMTP notification failed",flush=True)
    if os.getenv("TELEGRAM_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"):
        try:
            req=urllib.request.Request("https://api.telegram.org/bot"+os.environ["TELEGRAM_TOKEN"]+"/sendMessage",data=json.dumps({"chat_id":os.environ["TELEGRAM_CHAT_ID"],"text":message}).encode(),headers={"Content-Type":"application/json"})
            with urllib.request.urlopen(req,timeout=15): pass
        except Exception: print("Telegram notification failed",flush=True)
