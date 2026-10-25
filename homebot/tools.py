"""Заметки, задачи, напоминания."""
import datetime
import re
import time

from .db import ex, q
from .tg import send
from .util import esc, fmt_ts


def parse_id(args):
    if args and args[0].lstrip("#").isdigit():
        return int(args[0].lstrip("#"))
    return None


# ------------------------------------------------------------ заметки

def note_cmd(args):
    text = " ".join(args).strip()
    if not text:
        return "Используй: /note текст"
    nid, _ = ex("INSERT INTO notes(ts,text) VALUES (?,?)", (int(time.time()), text))
    return f"📝 Заметка <b>#{nid}</b> сохранена"


def notes_view():
    """(текст, список id)"""
    rows = q("SELECT id,ts,text FROM notes ORDER BY id DESC LIMIT 12")
    if not rows:
        return "📝 Заметок нет", []
    text = "<b>📝 Заметки</b>\n\n" + "\n".join(
        f"<b>#{i}</b> <i>{fmt_ts(ts)}</i>\n{esc(t[:400])}\n" for i, ts, t in rows)
    return text, [r[0] for r in rows]


def delnote_cmd(args):
    i = parse_id(args)
    if i is None:
        return "Используй: /delnote номер"
    return "🗑 Удалено" if ex("DELETE FROM notes WHERE id=?", (i,))[1] else "❌ Нет такой заметки"


# ------------------------------------------------------------ задачи

def todo_cmd(args):
    text = " ".join(args).strip()
    if not text:
        return "Используй: /todo текст"
    tid, _ = ex("INSERT INTO todos(ts,text) VALUES (?,?)", (int(time.time()), text))
    return f"✅ Задача <b>#{tid}</b> добавлена"


def todos_view():
    """(текст, id невыполненных задач)"""
    rows = q("SELECT id,text,done FROM todos ORDER BY done, id LIMIT 30")
    if not rows:
        return "✅ Задач нет", []
    lines = ["<b>✅ Задачи</b>", ""]
    for i, t, d in rows:
        t = esc(t[:200])
        lines.append(f"{'✔' if d else '⬜'} <b>#{i}</b> {'<s>' + t + '</s>' if d else t}")
    return "\n".join(lines), [r[0] for r in rows if not r[2]]


def done_cmd(args):
    i = parse_id(args)
    if i is None:
        return "Используй: /done номер"
    return "✔ Готово" if ex("UPDATE todos SET done=1 WHERE id=?", (i,))[1] else "❌ Нет такой задачи"


# ------------------------------------------------------------ напоминания

def parse_when(s):
    m = re.fullmatch(r"(\d+)([smhd])", s.lower())
    if m:
        return int(time.time()) + int(m.group(1)) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", s)
    if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
        now = datetime.datetime.now()
        t = now.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
        if t <= now:
            t += datetime.timedelta(days=1)
        return int(t.timestamp())
    return None


def remind_cmd(args):
    if len(args) < 2:
        return "Используй: /remind 30m текст  (s/m/h/d) или /remind 18:30 текст"
    due = parse_when(args[0])
    if due is None:
        return "❌ Не понял время. Примеры: 30m, 2h, 1d, 18:30"
    rid, _ = ex("INSERT INTO reminders(due,text) VALUES (?,?)", (due, " ".join(args[1:])))
    return f"⏰ Напоминание <b>#{rid}</b> на {fmt_ts(due)}"


def reminders_view():
    """(текст, список id)"""
    rows = q("SELECT id,due,text FROM reminders WHERE sent=0 ORDER BY due LIMIT 30")
    if not rows:
        return "⏰ Активных напоминаний нет", []
    text = "<b>⏰ Напоминания</b>\n\n" + "\n".join(
        f"<b>#{i}</b> {fmt_ts(d)} — {esc(t[:200])}" for i, d, t in rows)
    return text, [r[0] for r in rows]


def delremind_cmd(args):
    i = parse_id(args)
    if i is None:
        return "Используй: /delremind номер"
    return "🗑 Удалено" if ex("DELETE FROM reminders WHERE id=?", (i,))[1] else "❌ Нет такого напоминания"


def reminders_watch():
    while True:
        try:
            for i, text in q("SELECT id,text FROM reminders WHERE sent=0 AND due<=?", (int(time.time()),)):
                send(f"⏰ <b>Напоминание</b>\n{esc(text)}")
                ex("UPDATE reminders SET sent=1 WHERE id=?", (i,))
        except Exception as e:
            print("reminders error:", e)
        time.sleep(10)
