"""Единственное сообщение-панель: новый экран заменяет старый, панель всегда внизу чата."""
import threading

from .db import get_setting, set_setting
from .tg import delete, edit, send, send_photo

_lock = threading.Lock()
_ctx = threading.local()  # каждое нажатие обрабатывается в своём потоке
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


def opened_from(mid):
    """Вызывать в начале обработки нажатия кнопки, mid — сообщение, на котором нажали.

    Если это не сама панель (утренний отчёт, алерт…), первое же действие создаёт панель
    заново внизу чата, а старая удаляется. Дальнейшие экраны правятся уже на месте.
    """
    _ctx.source = mid


def _from_other_message():
    """Один раз за обработку нажатия говорит, было ли оно не на панели, и сбрасывает признак."""
    src = getattr(_ctx, "source", None)
    _ctx.source = None
    return src is not None and src != STATE["id"]


def _retire(old):
    """Убирает старую панель; если Telegram не даёт удалить (старше 48 ч) — гасит её кнопки."""
    if old and not delete(old):
        edit(old, "▫️ Старая панель", None)


def put_text(text, markup=None):
    """Редактирует панель на месте; если это невозможно (фото, удалена, нажато на другом
    сообщении) — шлёт новую без звука и убирает старую."""
    with _lock:
        old = STATE["id"]
        moved = _from_other_message()  # вызываем всегда, чтобы признак не «залипал»
        if old and STATE["kind"] == "text" and not moved and edit(old, text, markup):
            return old
        mid = send(text, markup, silent=True)
        if mid:
            _set(mid, "text")
            if old:
                _retire(old)
        return mid


def put_photo(buf, caption="", markup=None):
    with _lock:
        old = STATE["id"]
        _from_other_message()
        mid = send_photo(buf, caption, markup)
        if mid:
            _set(mid, "photo")
            if old:
                _retire(old)
        return mid
