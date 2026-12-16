"""Settings shared by everything: .env, file paths, Indian time, Kite login validity.

The same code runs on the laptop and on the server. The server's .env has KITEBOT_SERVER=1
(added by deploy/install.sh); that switches Kite calls from "via the tunnel" to "direct".
"""
import json
import re
import os
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_FILE = os.path.join(ROOT, ".env")


def _load_env(path=ENV_FILE):
    """KEY=VALUE lines into os.environ (no extra library). The real environment wins.
    A ' #' after the value starts a comment."""
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                v = re.split(r"\s+#", v, maxsplit=1)[0]
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env()

DATA_DIR = os.path.join(ROOT, "data")
TOKEN_FILE = os.path.join(DATA_DIR, "access_token.json")      # written by the login bot (server)
ON_SERVER = os.environ.get("KITEBOT_SERVER") == "1"

KITE_API_KEY = os.environ.get("KITE_API_KEY", "")
KITE_API_SECRET = os.environ.get("KITE_API_SECRET", "")        # server only
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

VPS_IP = os.environ.get("VPS_IP", "")
VPS_USER = os.environ.get("VPS_USER", "ubuntu")
SSH_KEY = os.path.expanduser(os.environ.get("SSH_KEY", "~/.ssh/oracle_kite"))
LOCAL_PORT = int(os.environ.get("LOCAL_PORT", "1080"))

IST = timezone(timedelta(hours=5, minutes=30))   # India has no daylight saving


class NotLoggedIn(RuntimeError):
    pass


def now_ist() -> datetime:
    return datetime.now(IST)


def log(msg: str) -> None:
    """Print with an Indian-time timestamp (shows up in journalctl on the server)."""
    print(f"[{now_ist():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def session_start(now: datetime | None = None) -> datetime:
    """Kite logins expire at 06:00 IST, so a login is valid if made after the latest 06:00."""
    now = now or now_ist()
    six = now.replace(hour=6, minute=0, second=0, microsecond=0)
    return six if now >= six else six - timedelta(days=1)


def is_current(rec: dict | None, now: datetime | None = None) -> bool:
    return bool(rec) and datetime.fromisoformat(rec["created"]) >= session_start(now)


def read_token_file(path: str = TOKEN_FILE) -> dict | None:
    """Today's login record from the token file, or None if missing or expired."""
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        rec = json.load(f)
    return rec if is_current(rec) else None
