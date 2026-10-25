"""Единственное сообщение-панель: новый экран заменяет старый, панель всегда внизу чата."""
import threading

from .db import get_setting, set_setting
from .tg import delete, edit, send, send_photo

_lock = threading.Lock()
STATE = {"id": None, "kind": "text"}


def load():
    v = get_setting("panel")
    if v and ":" in v:
        i, k = v.split(":", 1)
        if i.isdigit():
            STATE.update(id=int(i), kind=k)


def _set(mid, kind):
    STATE.update(id=mid, kind=kind)
    set_setting("panel", f"{mid}:{kind}")


def put_text(text, markup=None):
    """Редактирует панель на месте; если это невозможно (фото, удалена) — шлёт новую и убирает старую."""
    with _lock:
        old = STATE["id"]
        if old and STATE["kind"] == "text" and edit(old, text, markup):
            return old
        mid = send(text, markup)
        if mid:
            _set(mid, "text")
            if old:
                delete(old)
        return mid


def put_photo(buf, caption="", markup=None):
    with _lock:
        old = STATE["id"]
        mid = send_photo(buf, caption, markup)
        if mid:
            _set(mid, "photo")
            if old:
                delete(old)
        return mid
