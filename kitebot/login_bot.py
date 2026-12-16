"""
Tap-to-login for Kite Connect, running on the Oracle server.

You still log in yourself every day (password + 2FA on Kite's own page), as the rules
require. This removes everything around that:

  * Telegram message at 09:05 IST on weekdays with a "Log in to Kite" button
    (skipped if you already logged in, e.g. with /login)
  * Kite redirects to  https://<server>/kite/callback  after you log in
  * the bot swaps the request_token for today's access token (the API secret never
    leaves the server) and saves it to data/access_token.json
  * Telegram confirms the login; laptop and server code read the saved token (kitebot/kite.py)

Telegram commands (only from your chat): /login  /status  /help

Usage (on the server, in ~/kitebot):
  venv/bin/python -m kitebot.login_bot serve            # web callback + Telegram bot (systemd)
  venv/bin/python -m kitebot.login_bot notify morning   # login button unless logged in (test)
  venv/bin/python -m kitebot.login_bot notify reminder  # same, sent by the 09:05 weekday timer
  venv/bin/python -m kitebot.login_bot chatid           # chat ids that messaged the bot

Needs in .env: KITE_API_KEY, KITE_API_SECRET, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, PUBLIC_URL.
"""
import html
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from kiteconnect import KiteConnect

from . import telegram
from .settings import (DATA_DIR, ENV_FILE, KITE_API_KEY, KITE_API_SECRET, TELEGRAM_CHAT_ID,
                       TOKEN_FILE, log, now_ist, read_token_file)

LISTEN = ("127.0.0.1", 8000)  # Caddy terminates HTTPS and proxies /kite/* here


# ---------- token ----------

def save_token(session: dict) -> dict:
    now = now_ist()
    rec = {
        "access_token": session["access_token"],
        "user_id": session.get("user_id"),
        "user_name": session.get("user_name"),
        "created": now.isoformat(timespec="seconds"),
        "date": str(now.date()),
    }
    os.makedirs(DATA_DIR, exist_ok=True)
    fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(rec, f)
    return rec


def login_url() -> str:
    return KiteConnect(api_key=KITE_API_KEY).login_url()


# ---------- telegram ----------

def send(text: str, button=None):
    return telegram.send(text, button=button, html=True)


def status_text() -> str:
    rec = read_token_file()
    if rec:
        return (f"✅ Logged in as <b>{html.escape(str(rec.get('user_name') or rec.get('user_id')))}</b> "
                f"at {rec['created'][11:16]} IST. Valid till 06:00 tomorrow.")
    return "❌ Not logged in for today."


def send_login_button(prefix: str):
    send(f"{prefix}\nTap the button, then enter your password and TOTP on Kite's page.",
         button=("🔐 Log in to Kite", login_url()))


def notify(kind: str):
    if read_token_file():
        log(f"notify {kind}: already logged in, skipping")
        return
    if kind == "morning":
        send_login_button("☀️ <b>Good morning!</b> Time to log in to Kite for today.")
    else:
        send_login_button("⏰ <b>Reminder:</b> you haven't logged in to Kite yet. Market opens at 09:15.")


def handle_command(chat_id, text: str):
    if str(chat_id) != str(TELEGRAM_CHAT_ID):
        log(f"ignored message from chat {chat_id}")
        return
    cmd = text.strip().split()[0].split("@")[0].lower() if text.strip() else ""
    if cmd in ("/login", "/start"):
        if read_token_file():
            send(status_text() + "\nSend /login again after 06:00 tomorrow.")
        else:
            send_login_button("🔐 Log in to Kite")
    elif cmd == "/status":
        send(status_text())
    else:
        send("Commands:\n/login – get the Kite login button\n/status – is today's login done?")


def bot_loop():
    offset = None
    while True:
        try:
            for u in telegram.updates(offset):
                offset = u["update_id"] + 1
                msg = u.get("message") or {}
                if "text" in msg:
                    handle_command(msg["chat"]["id"], msg["text"])
        except Exception as e:
            log(f"bot loop error: {e}")
            time.sleep(5)


# ---------- web callback ----------

PAGE = """<!doctype html><meta name=viewport content="width=device-width,initial-scale=1">
<title>Kite login</title><body style="font-family:system-ui;max-width:28rem;margin:3rem auto;padding:0 1rem;text-align:center">
<div style="font-size:3rem">{icon}</div><h2>{title}</h2><p>{body}</p></body>"""


class Handler(BaseHTTPRequestHandler):
    def _page(self, code, icon, title, body):
        out = PAGE.format(icon=icon, title=html.escape(title), body=html.escape(body)).encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(out)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/kite/health":
            return self._page(200, "👍", "OK", "Service is running.")
        if url.path != "/kite/callback":
            return self._page(404, "🤷", "Not found", "")
        q = parse_qs(url.query)
        token = (q.get("request_token") or [""])[0]
        if (q.get("status") or [""])[0] != "success" or not token:
            return self._page(400, "⚠️", "Login not completed", "Kite did not send a request token. Try /login again.")
        try:
            kite = KiteConnect(api_key=KITE_API_KEY)
            rec = save_token(kite.generate_session(token, api_secret=KITE_API_SECRET))
        except Exception as e:
            log(f"generate_session failed: {e}")
            send(f"⚠️ Kite login failed: {html.escape(str(e))}\nSend /login to try again.")
            return self._page(500, "⚠️", "Login failed", f"{e}. Send /login in Telegram to try again.")
        log(f"logged in as {rec['user_id']}")
        send(status_text())
        return self._page(200, "✅", "Logged in to Kite", "You can close this page. Your scripts will pick up today's login automatically.")

    def log_message(self, fmt, *args):  # keep request_token out of logs
        log(f"{self.command} {urlparse(self.path).path} -> {args[1] if len(args) > 1 else ''}")


def serve():
    missing = [k for k in ("KITE_API_KEY", "KITE_API_SECRET", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")
               if not os.environ.get(k)]
    if missing:
        sys.exit(f"Missing in {ENV_FILE}: {', '.join(missing)}")
    threading.Thread(target=bot_loop, daemon=True).start()
    log(f"listening on http://{LISTEN[0]}:{LISTEN[1]}  (public: {os.environ.get('PUBLIC_URL', '?')}/kite/callback)")
    ThreadingHTTPServer(LISTEN, Handler).serve_forever()


def print_chat_ids():
    seen = {}
    for u in telegram.updates(timeout=0):
        chat = (u.get("message") or {}).get("chat")
        if chat:
            seen[chat["id"]] = chat.get("username") or chat.get("first_name")
    for cid, name in seen.items():
        print(cid, name)
    if not seen:
        print("No messages yet. Open the bot in Telegram and press Start, then run this again.")


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["serve"]:
        serve()
    elif args[:1] == ["notify"] and len(args) == 2 and args[1] in ("morning", "reminder"):
        notify(args[1])
    elif args[:1] == ["chatid"]:
        print_chat_ids()
    else:
        sys.exit(__doc__)
