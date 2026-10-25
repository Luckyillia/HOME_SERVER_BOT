"""Мелкие общие функции."""
import datetime
import html
import re
import socket
import subprocess
import time

from .config import LAN_PREFIX


def esc(s):
    return html.escape(str(s))


def strip_ansi(s):
    return re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", s)


def norm(s):
    return (s or "").replace("\ufe0f", "").strip()


def hb(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def bar(pct, width=10):
    pct = max(0, min(100, pct))
    filled = round(width * pct / 100)
    return "█" * filled + "░" * (width - filled)


def icon(pct, warn=70, crit=90):
    if pct < warn:
        return "🟢"
    return "🟡" if pct < crit else "🔴"


def run(cmd, timeout=15):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                          errors="replace")


def fmt_ts(ts):
    return datetime.datetime.fromtimestamp(ts).strftime("%d.%m %H:%M")


def ago(ts, now=None):
    if not ts:
        return "давно"
    s = max(0, (now or time.time()) - ts)
    if s < 3600:
        return f"{int(s // 60)} мин назад"
    if s < 86400:
        return f"{int(s // 3600)} ч назад"
    return f"{int(s // 86400)} дн назад"


def dur(sec):
    sec = int(max(0, sec))
    d, r = divmod(sec, 86400)
    h, r = divmod(r, 3600)
    m, s = divmod(r, 60)
    if d:
        return f"{d} д {h} ч"
    if h:
        return f"{h} ч {m} мин"
    if m:
        return f"{m} мин"
    return f"{s} с"


def fit_tail(text, limit=3300):
    """Берёт хвост текста так, чтобы его экранированный вид влез в limit символов."""
    cut = len(text) > limit
    text = text[-limit:]
    lines = text.splitlines()
    if cut and len(lines) > 1:
        lines = lines[1:]  # первая строка могла быть обрезана посередине
    while len(lines) > 1 and len(esc("\n".join(lines))) > limit:
        lines.pop(0)
    out = esc("\n".join(lines))
    return out[-limit:] if len(out) > limit else out


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((LAN_PREFIX + "1", 9))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def default_gateway():
    try:
        out = run(["ip", "route", "show", "default"]).stdout.split()
        return out[out.index("via") + 1]
    except Exception:
        return ""
