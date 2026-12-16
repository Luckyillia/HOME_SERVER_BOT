"""Telegram Bot API: отправка, редактирование, файлы, алерты с антиспамом."""
import html
import json
import re
import time

import requests

from .config import ALERT_COOLDOWN, API, CHAT_ID


def tg(method, **payload):
    return requests.post(f"{API}/{method}", json=payload, timeout=20)


def chunks(text, limit=4000):
    out = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        cut = cut if cut > limit // 2 else limit
        out.append(text[:cut])
        text = text[cut:].lstrip("\n")
    out.append(text)
    return out


def _plain(text):
    return html.unescape(re.sub(r"<[^>]+>", "", text))


def send(text, markup=None, silent=False):
    """Отправляет сообщение (длинное режет на части). Возвращает message_id последней части.

    silent=True — без звука и вибрации (так пересоздаётся панель)."""
    mid = None
    parts = chunks(text)
    for i, part in enumerate(parts):
        payload = dict(chat_id=CHAT_ID, text=part, parse_mode="HTML",
                       disable_web_page_preview=True)
        if silent:
            payload["disable_notification"] = True
        if markup and i == len(parts) - 1:
            payload["reply_markup"] = markup
        r = tg("sendMessage", **payload)
        if r.status_code != 200:  # кривая HTML-разметка → пробуем простым текстом
            payload.pop("parse_mode")
            payload["text"] = _plain(part)[:4000]
            r = tg("sendMessage", **payload)
        if r.status_code == 200:
            mid = r.json()["result"]["message_id"]
    return mid


def edit(mid, text, markup=None):
    """Редактирует сообщение. markup=None убирает inline-кнопки."""
    payload = dict(chat_id=CHAT_ID, message_id=mid, text=text[:4096], parse_mode="HTML",
                   disable_web_page_preview=True,
                   reply_markup=markup or {"inline_keyboard": []})
    r = tg("editMessageText", **payload)
    if r.status_code == 200:
        return True
    try:
        desc = r.json().get("description", "")
    except ValueError:
        desc = ""
    if "not modified" in desc:
        return True
    payload.pop("parse_mode")
    payload["text"] = _plain(text)[:4000]
    return tg("editMessageText", **payload).status_code == 200


def answer_callback(cb_id, text=None):
    payload = {"callback_query_id": cb_id}
    if text:
        payload["text"] = text
    tg("answerCallbackQuery", **payload)


def send_photo(buf, caption="", markup=None):
    data = {"chat_id": CHAT_ID, "caption": caption, "parse_mode": "HTML"}
    if markup:
        data["reply_markup"] = json.dumps(markup)
    r = requests.post(f"{API}/sendPhoto", data=data,
                      files={"photo": ("graph.png", buf, "image/png")}, timeout=60)
    try:
        return r.json()["result"]["message_id"]
    except (ValueError, KeyError):
        return None


def delete(mid):
    """True, если сообщение удалено. Telegram не удаляет сообщения старше 48 часов."""
    try:
        return tg("deleteMessage", chat_id=CHAT_ID, message_id=mid).status_code == 200
    except requests.RequestException:
        return False


def send_document(content, filename, caption=""):
    requests.post(f"{API}/sendDocument",
                  data={"chat_id": CHAT_ID, "caption": caption, "parse_mode": "HTML"},
                  files={"document": (filename, content)}, timeout=120)


def set_commands(commands):
    tg("setMyCommands",
       commands=[{"command": c, "description": d} for c, d in commands],
       scope={"type": "chat", "chat_id": CHAT_ID})


LAST_ALERT = {}


def alert(key, text, cooldown=ALERT_COOLDOWN):
    """Шлёт сообщение не чаще раза в cooldown секунд для данного ключа."""
    now = time.time()
    if now - LAST_ALERT.get(key, 0) >= cooldown:
        LAST_ALERT[key] = now
        send(text)
