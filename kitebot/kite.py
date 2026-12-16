"""A logged-in KiteConnect, on the laptop or on the server.

Laptop: every Kite call goes through the SSH tunnel (python -m kitebot.tunnel) so Kite sees
the server's whitelisted IP; today's login is read from the server over SSH.
Server (KITEBOT_SERVER=1): calls go direct; today's login is read from the local token file.

    from kitebot.kite import get_kite
    kite = get_kite()

Check the tunnel and today's login:  python -m kitebot.kite
"""
import json
import subprocess

import requests

from .settings import (KITE_API_KEY, LOCAL_PORT, ON_SERVER, SSH_KEY, VPS_IP, VPS_USER,
                       NotLoggedIn, is_current, read_token_file)

PROXY = f"socks5h://127.0.0.1:{LOCAL_PORT}"   # socks5h = DNS also resolved via the server
PROXIES = {"http": PROXY, "https": PROXY}
SERVER_TOKEN_PATH = "kitebot/data/access_token.json"   # on the server, relative to its home
NOT_LOGGED_IN = "Not logged in to Kite today. Tap the button in Telegram (or send /login to your bot)."


def egress_ip() -> str:
    """Public IP that Kite sees for requests sent through the tunnel."""
    return requests.get("https://api.ipify.org", proxies=PROXIES, timeout=10).text.strip()


def check_tunnel() -> str:
    try:
        ip = egress_ip()
    except Exception as e:
        raise RuntimeError(f"Tunnel not reachable on 127.0.0.1:{LOCAL_PORT}. "
                           f"Start python -m kitebot.tunnel first. ({type(e).__name__}: {e})") from None
    if ip != VPS_IP:
        raise RuntimeError(f"Traffic exits from {ip}, expected whitelisted {VPS_IP}")
    return ip


def _fetch_server_token() -> dict | None:
    cmd = ["ssh", "-i", SSH_KEY, "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
           f"{VPS_USER}@{VPS_IP}", f"cat {SERVER_TOKEN_PATH} 2>/dev/null || true"]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if out.returncode != 0:
        raise RuntimeError(f"Could not reach the server over SSH: {out.stderr.strip()[-300:]}")
    return json.loads(out.stdout) if out.stdout.strip() else None


def todays_access_token() -> str:
    rec = read_token_file() if ON_SERVER else _fetch_server_token()
    if not is_current(rec):
        raise NotLoggedIn(NOT_LOGGED_IN)
    return rec["access_token"]


def get_kite(check: bool = True):
    """KiteConnect with today's login. On the laptop it routes via the tunnel (checked first)."""
    from kiteconnect import KiteConnect

    if ON_SERVER:
        kite = KiteConnect(api_key=KITE_API_KEY)
    else:
        if check:
            check_tunnel()
        kite = KiteConnect(api_key=KITE_API_KEY, proxies=PROXIES)
    kite.set_access_token(todays_access_token())
    return kite


if __name__ == "__main__":
    if not ON_SERVER:
        print("Exit IP via tunnel:", check_tunnel(), "- OK, matches the Kite whitelist")
    try:
        todays_access_token()
        print("Today's Kite login: OK")
    except NotLoggedIn as e:
        print("Today's Kite login:", e)
