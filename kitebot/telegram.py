"""Telegram Bot API: one place for the login bot and the paper run."""
import requests

from .settings import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, log

API = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}"


def call(method: str, timeout: int = 35, **params) -> dict:
    """POST a Bot API method. Logs (doesn't raise) when Telegram says no."""
    data = requests.post(f"{API}/{method}", json=params, timeout=timeout).json()
    if not data.get("ok"):
        log(f"telegram {method} failed: {data}")
    return data


def send(text: str, button: tuple | None = None, html: bool = False, chat_id=None) -> dict:
    """Message your chat. button = (label, url). Without a bot token it only prints."""
    if not TELEGRAM_BOT_TOKEN or not (chat_id or TELEGRAM_CHAT_ID):
        print(text)
        return {}
    params = {"chat_id": chat_id or TELEGRAM_CHAT_ID, "text": text,
              "disable_web_page_preview": True}
    if html:
        params["parse_mode"] = "HTML"
    if button:
        params["reply_markup"] = {"inline_keyboard": [[{"text": button[0], "url": button[1]}]]}
    return call("sendMessage", **params)


def updates(offset=None, timeout: int = 30) -> list:
    r = requests.get(f"{API}/getUpdates", params={"timeout": timeout, "offset": offset},
                     timeout=timeout + 10).json()
    return r.get("result", [])
