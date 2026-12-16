"""
SOCKS5 tunnel to the Oracle server so Kite calls leave from its whitelisted IP (laptop only).

Run in its own terminal and leave it open:
    python -m kitebot.tunnel

Opens  socks5://127.0.0.1:1080  ->  ubuntu@<VPS_IP>  (settings from .env)
and restarts automatically if it drops (Wi-Fi change, sleep, etc). Stop with Ctrl+C.
"""
import os
import subprocess
import sys
import time
from .settings import ENV_FILE, LOCAL_PORT, SSH_KEY, VPS_IP, VPS_USER, log

RESTART_DELAY = 5  # seconds


def ssh_command():
    return [
        "ssh",
        "-i", SSH_KEY,
        "-N",                                   # no remote shell, tunnel only
        "-D", f"127.0.0.1:{LOCAL_PORT}",        # SOCKS5 proxy on localhost only
        "-o", "ExitOnForwardFailure=yes",       # fail fast if port 1080 is taken
        "-o", "ServerAliveInterval=15",         # detect dead connections quickly
        "-o", "ServerAliveCountMax=3",
        "-o", "ConnectTimeout=15",
        "-o", "StrictHostKeyChecking=accept-new",
        f"{VPS_USER}@{VPS_IP}",
    ]


def main():
    if not VPS_IP:
        sys.exit(f"Set VPS_IP in {ENV_FILE}")
    if not os.path.exists(SSH_KEY):
        sys.exit(f"SSH key not found: {SSH_KEY}")
    log(f"Tunnel: socks5://127.0.0.1:{LOCAL_PORT} -> {VPS_USER}@{VPS_IP}  (Ctrl+C to stop)")
    while True:
        started = time.time()
        proc = subprocess.Popen(ssh_command())
        log("tunnel up")
        try:
            code = proc.wait()
        except KeyboardInterrupt:
            proc.terminate()
            log("stopped")
            return
        log(f"tunnel dropped (exit {code}) after {int(time.time() - started)}s, restarting in {RESTART_DELAY}s")
        try:
            time.sleep(RESTART_DELAY)
        except KeyboardInterrupt:
            log("stopped")
            return


if __name__ == "__main__":
    main()
