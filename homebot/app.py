"""Запуск: фоновые наблюдатели, утренний отчёт, long polling Telegram."""
import datetime
import threading
import time

import requests

from . import backups, dockerx, minecraft, monitors, network, panel, system, tools, ui
from .config import API, CHAT_ID, REPORT_HOUR
from .db import init_db
from .tg import send, set_commands


def morning_report():
    parts = ["☀️ <b>Утренний отчёт</b>\n\n" + ui.s_home("")[0]]
    summary = monitors.daily_summary()
    if summary:
        parts.append("<b>🔔 Доступность за сутки</b>\n" + "\n".join(summary))
    return "\n\n".join(parts)


def report_watch():
    last = None
    while True:
        now = datetime.datetime.now()
        if now.hour == REPORT_HOUR and last != now.date():
            last = now.date()
            try:
                system.upgradable(0)
                send(morning_report(), {"inline_keyboard": [[ui.B("🏠 Открыть панель", "s:home:")]]})
            except Exception as e:
                print("report error:", e)
        time.sleep(60)


def handle_update(u):
    if "message" in u:
        msg = u["message"]
        if msg.get("chat", {}).get("id") == CHAT_ID:
            ui.handle_message(msg)
    elif "callback_query" in u:
        cb = u["callback_query"]
        if cb.get("message", {}).get("chat", {}).get("id") == CHAT_ID:
            ui.handle_callback(cb)


def poll():
    offset = None
    while True:
        try:
            payload = {"timeout": 30, "allowed_updates": ["message", "callback_query"]}
            if offset:
                payload["offset"] = offset
            data = requests.post(f"{API}/getUpdates", json=payload, timeout=40).json()
            if not data.get("ok"):
                print("getUpdates:", data)
                time.sleep(5)
                continue
            for u in data.get("result", []):
                offset = u["update_id"] + 1
                threading.Thread(target=handle_update, args=(u,), daemon=True).start()
        except Exception as e:
            print("poll error:", e)
            time.sleep(5)


def main():
    init_db()
    panel.load()
    network.load_oui()
    set_commands(ui.COMMANDS)
    for fn in (system.metrics_watch, system.smart_watch, dockerx.docker_watch, dockerx.image_watch,
               monitors.monitor_loop, network.devices_watch, network.ssh_watch,
               network.ssh_flush_loop, tools.reminders_watch, report_watch, minecraft.mc_watch,
               backups.backups_watch):
        threading.Thread(target=fn, daemon=True).start()
    if ui.keyboard_enabled():
        send("🟢 Бот запущен. Нажми «🏠 Главная»", ui.MAIN_KB)
    else:
        send("🟢 Бот запущен. /home — главное меню")
    threading.Thread(target=ui.show, args=("home",), daemon=True).start()  # свежая панель внизу чата
    poll()
