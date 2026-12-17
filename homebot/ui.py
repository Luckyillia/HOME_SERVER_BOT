"""Интерфейс: экраны с inline-кнопками (одно сообщение редактируется на месте), команды, ввод текста."""
import os
import socket
import threading
import time

import psutil

from . import dockerx, integrations, kettle, mcui, minecraft, monitors, network, panel, system, tools
from .config import DISKS, LOG_BLOCKLIST
from .db import get_setting, set_setting
from .kb import B, rows_of
from .tg import answer_callback, delete, send, send_document
from .util import dur, esc, icon, norm

# ------------------------------------------------------------ клавиатуры

MAIN_KB = {"keyboard": [["🏠 Главная", "📊 Статус", "🐳 Docker"],
                        ["🔔 Мониторинг", "📜 Логи", "🎮 Minecraft", "🧰 Ещё"]],
           "resize_keyboard": True, "is_persistent": True}
BUTTONS = {norm(label): key for label, key in [
    ("🏠 Главная", "home"), ("📊 Статус", "status"), ("🐳 Docker", "docker"),
    ("🔔 Мониторинг", "monitors"), ("📜 Логи", "lg"), ("🎮 Minecraft", "mc"), ("🧰 Ещё", "more")]}


def nav(rows, key, arg):
    foot = [B("🔄 Обновить", f"s:{key}:{arg}")]
    if key != "home":
        foot.append(B("🏠 Главная", "s:home:"))
    return {"inline_keyboard": rows + [foot]}


# ------------------------------------------------------------ экраны
# Каждый экран: функция(arg) -> (html-текст, ряды кнопок). Кнопка «s:<экран>:<arg>» открывает экран.

SCREENS = dict(mcui.SCREENS)  # экраны Minecraft живут в mcui.py


def screen(name):
    def deco(fn):
        SCREENS[name] = fn
        return fn
    return deco


def render(key, arg=""):
    fn = SCREENS.get(key)
    if not fn:
        return "🤷 Неизвестный экран", nav([], "home", "")
    try:
        text, rows = fn(arg)
    except Exception as e:
        text, rows = f"❌ Ошибка: {esc(e)}", []
    return text[:4000], nav(rows, key, arg)


def show(key, arg=""):
    text, markup = render(key, arg)
    panel.put_text(text, markup)


HOME_KB = {"inline_keyboard": [[{"text": "🏠 Главная", "callback_data": "s:home:"}]]}


def reply(text, markup=None):
    """Любой ответ бота заменяет панель (с кнопкой «Главная»)."""
    panel.put_text(text, markup or HOME_KB)


def plain_screen(name, text_fn, rows=None):
    SCREENS[name] = lambda arg: (text_fn(), rows or [])


@screen("home")
def s_home(arg):
    cpu = psutil.cpu_percent(interval=0.3)
    ram = psutil.virtual_memory()
    t = system.cpu_temp()
    lines = [f"🏠 <b>{esc(socket.gethostname())}</b>", "",
             f"{icon(cpu)} CPU {cpu:.0f}% · {icon(ram.percent)} RAM {ram.percent:.0f}%"
             + (f" · {icon(t, 60, 80)} {t:.0f} °C" if t is not None else "")]
    disks = [f"{p} {psutil.disk_usage(p).percent:.0f}%" for p in DISKS if os.path.ismount(p)]
    if disks:
        lines.append("💾 " + " · ".join(disks))
    try:
        ms = monitors.load(True)
        down = [m for m in ms if m["state"] == 0]
        up = sum(1 for m in ms if m["state"] == 1)
        lines.append(f"🔔 Сервисы: {up}/{len(ms)} работают" if not down else
                     f"🔴 Не работают: {esc(', '.join(m['name'] for m in down))}")
    except Exception:
        pass
    try:
        total, running, bad = dockerx.docker_summary()
        lines.append(f"🐳 Контейнеры: {running}/{total} запущено"
                     + (f" · 🔴 {esc(', '.join(c['name'] for c in bad))}" if bad else ""))
    except Exception:
        lines.append("🐳 Docker недоступен")
    try:
        mc_line = minecraft.summary_line()
        if mc_line:
            lines.append(mc_line)
    except Exception:
        pass
    try:
        lines.append(f"📦 Обновления: система {len(system.upgradable())} · образы {dockerx.outdated_count()}")
    except Exception:
        pass
    d, h, m = system.uptime_parts()
    lines.append(f"⏱ Аптайм: {d} д {h} ч {m} мин")
    rows = [[B("📊 Статус", "s:status:"), B("🐳 Docker", "s:docker:"), B("🔔 Мониторинг", "s:monitors:")],
            [B("📜 Логи", "s:lg:"), B("⬆️ Образы", "s:images:"), B("📦 Система", "s:updates:")],
            [B("🔗 Сервисы", "s:services:"), B("🖥 Устройства", "s:devices:"), B("🧰 Ещё", "s:more:")],
            [B("🎮 Minecraft", "s:mc:")]]
    return "\n".join(lines), rows


@screen("more")
def s_more(arg):
    rows = [[B("📸 Immich", "s:immich:"), B("🕳 Pi-hole", "s:pihole:"), B("📈 График", "x:graph:6")],
            [B("📝 Заметки", "s:notes:"), B("✅ Задачи", "s:todos:"), B("⏰ Напоминания", "s:reminders:")],
            [B("💽 SMART", "s:smart:"), B("🌡 Температуры", "s:temp:"), B("🔑 Входы", "s:logins:")],
            [B("💻 CPU", "s:cpu:"), B("🧠 RAM", "s:ram:"), B("💾 Диски", "s:disk:"), B("🌐 Сеть", "s:net:")],
            [B("⏱ Аптайм", "s:uptime:"), B("💡 Включить ПК", "x:wake"), B("⌨️ Кнопки", "x:kb:toggle")],
            [B("☕ Чайник", "s:kettle:"), B("❓ Помощь", "s:help:")]]
    return "🧰 <b>Ещё</b>\nВсе разделы бота.", rows


@screen("status")
def s_status(arg):
    rows = [[B("💻 CPU", "s:cpu:"), B("🧠 RAM", "s:ram:")],
            [B("🌡 Температуры", "s:temp:"), B("🌐 Сеть", "s:net:")],
            [B("📈 График 6 ч", "x:graph:6"), B("💽 SMART", "s:smart:")]]
    return system.status_text(), rows


for _name, _fn in (("cpu", system.cpu_text), ("ram", system.ram_text), ("disk", system.disk_text),
                   ("temp", system.temp_text), ("net", system.net_text), ("uptime", system.uptime_text),
                   ("smart", system.smart_text), ("logins", system.logins_text),
                   ("devices", network.devices_text), ("immich", integrations.immich_text),
                   ("pihole", integrations.pihole_text), ("services", monitors.services_text)):
    plain_screen(_name, _fn)


@screen("updates")
def s_updates(arg):
    return system.updates_text(), [[B("⬆️ Образы Docker", "s:images:")]]


# ---- Docker

@screen("docker")
def s_docker(arg):
    text, cs = dockerx.docker_text()
    rows = rows_of([B(f"{dockerx.mark(c)} {c['name']}", f"s:c:{c['name']}") for c in cs], 2)
    rows.append([B("📊 Нагрузка", "s:dstats:"), B("📜 Логи", "s:lg:"), B("⬆️ Образы", "s:images:")])
    return text, rows


@screen("dstats")
def s_dstats(arg):
    return dockerx.dstats_text(), [[B("🐳 Docker", "s:docker:")]]


@screen("c")
def s_container(arg):
    text, c = dockerx.container_card(arg)
    if not c:
        return text, [[B("🐳 Docker", "s:docker:")]]
    rows = []
    if arg not in LOG_BLOCKLIST:
        rows.append([B("📜 Логи", f"s:lg:{arg},25,"), B("⚠️ Ошибки", f"s:lg:{arg},100,e"),
                     B("📡 Live", f"x:live:{arg}")])
    ctl = [B("🔄 Рестарт", f"x:a:restart:{arg}")]
    ctl.append(B("⏹ Стоп", f"x:a:stop:{arg}") if c["state"] == "running" else B("▶️ Старт", f"x:a:start:{arg}"))
    rows.append(ctl)
    if c["outdated"] and c["compose"]:
        rows.append([B("⬆️ Обновить сервис", f"x:ua:s:{arg}"), B("⬆️ Весь проект", f"x:ua:p:{arg}")])
    rows.append([B("🐳 Docker", "s:docker:")])
    return text, rows


@screen("lg")
def s_logs(arg):
    if not arg:
        cs = [c for c in dockerx.containers() if c["name"] not in LOG_BLOCKLIST]
        rows = rows_of([B(f"{dockerx.mark(c)} {c['name']}", f"s:lg:{c['name']},25,") for c in cs], 2)
        return ("📜 <b>Логи</b>\nВыбери контейнер.\n\nПоиск: <code>/logs имя 100 текст</code>\n"
                "Live: <code>/follow имя</code>"), rows
    parts = arg.split(",")
    name = parts[0]
    n = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 25
    errors = len(parts) > 2 and parts[2] == "e"
    rows = [[B(("• " if n == k else "") + str(k), f"s:lg:{name},{k},{'e' if errors else ''}")
             for k in (25, 50, 100, 200)],
            [B("📃 Все строки" if errors else "⚠️ Только ошибки", f"s:lg:{name},{n},{'' if errors else 'e'}")],
            [B("📡 Live", f"x:live:{name}"), B("📎 Файл", f"x:lfile:{name}")],
            [B("◀️ Контейнер", f"s:c:{name}"), B("📜 Другой", "s:lg:")]]
    return dockerx.logs_html(name, n, errors), rows


@screen("images")
def s_images(arg):
    text, upd = dockerx.images_report()
    rows = [[B("🔍 Проверить сейчас", "x:imgcheck"), B("🧹 Убрать старые", "x:prune")]]
    rows += rows_of([B(f"⬆️ {n}", f"x:ua:s:{n}") for n in upd], 2)
    return text, rows


# ---- Мониторинг

@screen("monitors")
def s_monitors(arg):
    text, ms = monitors.monitors_text()
    rows = rows_of([B(f"{monitors.mark(m)} {m['name']}", f"s:m:{m['id']}") for m in ms], 2)
    rows.append([B("➕ Добавить", "x:madd"), B("🔗 Сервисы", "s:services:")])
    return text, rows


@screen("m")
def s_monitor(arg):
    text, m = monitors.monitor_card(int(arg))
    if not m:
        return text, [[B("🔔 Мониторинг", "s:monitors:")]]
    return text, [[B("▶️ Включить" if not m["enabled"] else "⏸ Пауза", f"x:mt:{m['id']}"),
                   B("🗑 Удалить", f"x:md:{m['id']}")],
                  [B("🔔 Мониторинг", "s:monitors:")]]


# ---- Заметки / задачи / напоминания

def _add_row(kind):
    return [B("➕ Добавить", f"x:ask:{kind}")]


@screen("notes")
def s_notes(arg):
    text, ids = tools.notes_view()
    return text, rows_of([B(f"🗑 #{i}", f"x:dn:{i}") for i in ids], 4) + [_add_row("note")]


@screen("todos")
def s_todos(arg):
    text, ids = tools.todos_view()
    return text, rows_of([B(f"✔ #{i}", f"x:done:{i}") for i in ids], 4) + [_add_row("todo")]


@screen("reminders")
def s_reminders(arg):
    text, ids = tools.reminders_view()
    return text, rows_of([B(f"🗑 #{i}", f"x:dr:{i}") for i in ids], 4) + [_add_row("remind")]


# ---- Чайник (Home Assistant)

def _kback():
    return [B("☕ Чайник", "s:kettle:")]


def _kettle_state(title):
    """(состояние, None) или (None, (текст ошибки, кнопки)) для экранов чайника."""
    try:
        return kettle.read(), None
    except kettle.KettleError as e:
        return None, (f"{title}\n\n❌ {esc(e)}", [_kback()])


@screen("kettle")
def s_kettle(arg):
    try:
        k = kettle.read()
    except kettle.KettleError as e:
        return f"☕ <b>Чайник</b>\n\n❌ {esc(e)}", []
    rows = []
    if k["online"]:
        if k["busy"]:
            rows.append([B("⏹ Стоп", "x:kstop")])
        else:
            rows.append([B("▶️ Запустить как настроено", "x:kgo")])
            temps = [t for t in kettle.PRESETS if k["tmin"] <= t <= k["tmax"]]
            rows += rows_of([B(f"🔥 {t} °C", f"x:kst:{t}") for t in temps], 3)
        rows.append([B("⚙️ Режим", "s:kmode:"), B("🎯 Температуры", "s:ktemp:"), B("♨️ Тепло", "s:kkeep:")])
    rows.append([B("🔎 Все параметры", "s:kall:")])
    return kettle.screen_text(k), rows


@screen("kmode")
def s_kmode(arg):
    k, err = _kettle_state("⚙️ <b>Режим работы</b>")
    if err:
        return err
    cur = k["mode"]
    lines = ["⚙️ <b>Режим работы</b>", "", f"Сейчас: <b>{kettle.mode_label(cur)}</b>", "",
             "Режим применяется кнопкой «▶️ Запустить как настроено». Кнопки температур на главном экране "
             "сами включают «нагрев до заданной». Как именно работает каждый режим, решает сам чайник."]
    rows = [[B(("• " if m == cur else "") + (kettle.MODES.get(m) or m), f"x:kmode:{m}")]
            for m in k["mode_options"]]
    rows.append(_kback())
    return "\n".join(lines), rows


@screen("ktemp")
def s_ktemp(arg):
    k, err = _kettle_state("🎯 <b>Температуры</b>")
    if err:
        return err
    lines, rows = ["🎯 <b>Температуры</b>", ""], []
    for name, spec in kettle.NUMBERS.items():
        n = k["nums"].get(name)
        if spec["screen"] != "ktemp" or not n:
            continue
        lines.append(f"{spec['icon']} {spec['label']}: <b>{kettle.fmt_n(n['value'])} {spec['unit']}</b>")
        vals = [v for v in spec["presets"]
                if (n["min"] is None or v >= n["min"]) and (n["max"] is None or v <= n["max"])]
        rows += rows_of([B(("• " if n["value"] == v else "") + f"{spec['icon']} {v}", f"x:kset:{name}:{v}")
                         for v in vals], 3)
    q = k["quick"]
    if q:
        spec = kettle.SELECTS["quick_heat_temperature"]
        shown = q["value"] if q["value"] in q["options"] else "не задана"
        lines.append(f"{spec['icon']} {spec['label']}: <b>{esc(shown)}</b>")
        rows += rows_of([B(("• " if q["value"] == o else "") + f"{spec['icon']} {o}",
                           f"x:ksel:quick_heat_temperature:{o}") for o in q["options"]], 3)
    lines += ["", "Кнопки только задают параметры, чайник они не включают."]
    rows.append(_kback())
    return "\n".join(lines), rows


@screen("kkeep")
def s_kkeep(arg):
    k, err = _kettle_state("♨️ <b>Поддержание тепла</b>")
    if err:
        return err
    spec = kettle.NUMBERS["heat_preservation_time"]
    n = k["nums"].get("heat_preservation_time")
    lines = ["♨️ <b>Поддержание тепла</b>", "", f"Сейчас: <b>{'включено' if k['keep'] else 'выключено'}</b>"]
    rows = []
    if k["keep_known"]:
        rows.append([B("⏸ Выключить" if k["keep"] else "▶️ Включить", "x:kkeep")])
    if n:
        lines.append(f"Время: <b>{kettle.fmt_n(n['value'])} {spec['unit']}</b>")
        vals = [v for v in spec["presets"]
                if (n["min"] is None or v >= n["min"]) and (n["max"] is None or v <= n["max"])]

        def label(v):
            return f"{v // 60} ч" if v >= 60 else f"{v} мин"
        rows += rows_of([B(("• " if n["value"] == v else "") + label(v), f"x:kset:heat_preservation_time:{v}")
                         for v in vals], 3)
    lines += ["", "Время задаётся в минутах."]
    rows.append(_kback())
    return "\n".join(lines), rows


@screen("kall")
def s_kall(arg):
    try:
        text = kettle.all_text()
    except kettle.KettleError as e:
        text = f"🔎 <b>Параметры чайника</b>\n\n❌ {esc(e)}"
    return text, [_kback()]


# ------------------------------------------------------------ команды

COMMANDS = [
    ("home", "🏠 Главное меню"), ("status", "📊 Состояние сервера"), ("docker", "🐳 Контейнеры"),
    ("logs", "📜 Логи: /logs имя [строк] [фильтр]"), ("follow", "📡 Live-логи: /follow имя"),
    ("restart", "🔄 Перезапуск: /restart имя"), ("dstats", "📊 Нагрузка контейнеров"),
    ("images", "⬆️ Новые версии образов"), ("monitors", "🔔 Мониторинг сервисов"),
    ("monitor", "⚙️ /monitor add|del|pause|resume"), ("services", "🔗 Ссылки на сервисы"),
    ("updates", "📦 Обновления системы (apt)"), ("immich", "📸 Сводка по Immich"),
    ("pihole", "🕳 Сводка по Pi-hole"), ("cpu", "💻 Процессор и топ процессов"),
    ("ram", "🧠 Память и топ процессов"), ("disk", "💾 Диски"), ("temp", "🌡 Температуры"),
    ("net", "🌐 Сеть и скорость"), ("smart", "💽 SMART дисков"),
    ("smarttest", "🧪 /smarttest sda short|long"), ("graph", "📈 График: /graph [часов]"),
    ("devices", "🖥 Устройства в сети"), ("name", "🏷 /name IP или MAC имя"),
    ("logins", "🔑 Последние входы"), ("uptime", "⏱ Время работы"),
    ("note", "📝 /note текст"), ("notes", "📝 Заметки"), ("delnote", "🗑 /delnote номер"),
    ("todo", "✅ /todo текст"), ("todos", "✅ Задачи"), ("done", "✔ /done номер"),
    ("remind", "⏰ /remind 30m текст"), ("reminders", "⏰ Напоминания"),
    ("delremind", "🗑 /delremind номер"), ("wake", "💡 Включить ПК (Wake-on-LAN)"),
    ("keyboard", "⌨️ Нижние кнопки: /keyboard on|off"), ("ping", "🏓 Проверка связи"),
    ("mc", "🎮 Minecraft-сервер: /mc [имя]"), ("mcsay", "📣 /mcsay текст игрокам"),
    ("mcc", "⌨️ /mcc RCON-команда"),
    ("kettle", "☕ Чайник"), ("dice", "🎲 Кубик"), ("coin", "🪙 Орёл или решка"), ("cancel", "✖ Отменить ввод"),
    ("help", "❓ Список команд"),
]

CMD_SCREENS = {k: k for k in ("status", "docker", "dstats", "images", "monitors", "services", "updates",
                              "immich", "pihole", "cpu", "ram", "disk", "temp", "net", "smart",
                              "devices", "logins", "uptime", "notes", "todos", "reminders", "more", "kettle")}
WITH_ARGS = {
    "note": tools.note_cmd, "delnote": tools.delnote_cmd, "todo": tools.todo_cmd,
    "done": tools.done_cmd, "remind": tools.remind_cmd, "delremind": tools.delremind_cmd,
    "name": network.name_cmd, "smarttest": lambda a: system.smarttest_text(*a[:2]),
    "mcsay": mcui.cmd_say, "mcc": mcui.cmd_rcon,
}


def help_text():
    return ("<b>❓ Команды</b>\n\nВсё можно делать кнопками: нажми «🏠 Главная».\n\n"
            + "\n".join(f"/{c} — {esc(d)}" for c, d in COMMANDS))


plain_screen("help", help_text)

VERBS = {"restart": "перезапустить", "stop": "остановить", "start": "запустить"}


def confirm_action(act, name):
    return (f"❓ {VERBS[act].capitalize()} контейнер <b>{esc(name)}</b>?",
            {"inline_keyboard": [[B("✅ Да", f"x:y:{act}:{name}"), B("✖ Отмена", f"s:c:{name}")]]})


def set_keyboard(on):
    set_setting("kb", "on" if on else "off")
    if on:
        send("⌨️ Кнопки включены", MAIN_KB)
    else:
        send("🙈 Кнопки скрыты. Вернуть: /keyboard on", {"remove_keyboard": True})
    show("home")


def keyboard_enabled():
    return get_setting("kb", "on") != "off" and get_setting("kb", "on") != "hidden"


def handle_command(cmd, args):
    if cmd in ("start", "home", "menu"):
        show("home")
    elif cmd == "cancel":
        PENDING.clear()
        reply("✖ Отменено")
    elif cmd == "mc":
        show("mc", args[0] if args else "")
    elif cmd in CMD_SCREENS:
        show(CMD_SCREENS[cmd])
    elif cmd == "help":
        show("help")
    elif cmd == "graph":
        system.send_graph(int(args[0]) if args and args[0].isdigit() else 6)
    elif cmd == "logs":
        if not args:
            show("lg")
            return
        n = int(args[1]) if len(args) > 1 and args[1].isdigit() else 25
        grep = " ".join(args[2:] if len(args) > 1 and args[1].isdigit() else args[1:]) or None
        n = max(1, min(n, 500))
        if grep:
            reply(dockerx.logs_html(args[0], n, grep=grep))
        else:
            show("lg", f"{args[0]},{n},")
    elif cmd == "follow":
        if args:
            dockerx.follow_logs(args[0])
        else:
            reply("Используй: /follow имя_контейнера")
    elif cmd == "restart":
        if args:
            panel.put_text(*confirm_action("restart", args[0]))
        else:
            reply("Используй: /restart имя_контейнера")
    elif cmd == "monitor":
        res = monitors.monitor_cmd(args)
        reply(res) if res else show("monitors")
    elif cmd == "keyboard":
        if args and args[0].lower() in ("on", "off"):
            set_keyboard(args[0].lower() == "on")
        else:
            set_keyboard(not keyboard_enabled())
    elif cmd in ("mini", "hide"):
        set_keyboard(cmd == "mini")
    elif cmd == "wake":
        reply(network.wake_text())
    elif cmd == "ping":
        reply(f"🏓 Pong! Бот работает, аптайм сервера {dur(time.time() - psutil.boot_time())}")
    elif cmd == "dice":
        import random
        reply(f"🎲 Выпало: <b>{random.randint(1, 6)}</b>")
    elif cmd == "coin":
        import random
        reply(f"🪙 {random.choice(['Орёл', 'Решка'])}")
    elif cmd in WITH_ARGS:
        reply(WITH_ARGS[cmd](args))
    else:
        reply("🤷 Неизвестная команда. /help")


# ------------------------------------------------------------ ввод текста после кнопки «➕ Добавить»

PENDING = {}
ASK_PROMPTS = {"note": "📝 Отправь текст заметки (или /cancel)",
               "todo": "✅ Отправь текст задачи (или /cancel)",
               "remind": "⏰ Отправь время и текст, например: <code>30m выпить воды</code> или "
                         "<code>18:30 созвон</code> (или /cancel)"}
ASK_PROMPTS.update(mcui.ASK_PROMPTS)


def handle_pending(text):
    kind, arg = PENDING.pop("kind"), PENDING.pop("arg", "")
    if kind in mcui.PENDING_FUNCS:  # ввод для Minecraft: сообщение, RCON-команда, ник
        reply(mcui.PENDING_FUNCS[kind](text.split(), arg))
        return
    fn = {"note": tools.note_cmd, "todo": tools.todo_cmd, "remind": tools.remind_cmd}[kind]
    res = fn(text.split())
    if res.startswith("❌") or res.startswith("Используй"):
        PENDING["kind"] = kind  # не понял — просим ещё раз
    reply(res)


def handle_message(msg):
    text = (msg.get("text") or "").strip()
    if not text:
        return
    dockerx.cancel_follows()
    try:
        if text.startswith("/"):
            parts = text.split()
            cmd = parts[0][1:].split("@")[0].lower()
            if cmd != "cancel":
                PENDING.clear()
            handle_command(cmd, parts[1:])
        elif norm(text) in BUTTONS:
            PENDING.clear()
            show(BUTTONS[norm(text)])
        elif PENDING.get("kind"):
            handle_pending(text)
    except Exception as e:
        print("command error:", text, e)
        reply(f"❌ Ошибка: {esc(e)}")
    finally:
        if msg.get("message_id"):
            delete(msg["message_id"])  # чат остаётся чистым: видна только панель


# ------------------------------------------------------------ нажатия на inline-кнопки

def refresh(mid, key, arg="", prefix=""):
    text, markup = render(key, arg)
    panel.put_text((prefix + "\n\n" if prefix else "") + text, markup)


def handle_action(mid, cb_id, data):
    p = data.split(":")
    cmd = p[0]
    mc = mcui.action(p)  # кнопки Minecraft обрабатывает mcui.py
    if mc:
        if mc[0] == "screen":
            refresh(mid, mc[1], mc[2], mc[3])
        elif mc[0] == "text":
            panel.put_text(mc[1], mc[2])
        elif mc[0] == "ask":
            PENDING["kind"], PENDING["arg"] = mc[1], mc[2]
            reply(mcui.ASK_PROMPTS[mc[1]])
        return
    if cmd == "a":  # подтверждение действия над контейнером
        text, markup = confirm_action(p[1], p[2])
        panel.put_text(text, markup)
    elif cmd == "y":
        panel.put_text(f"⏳ {esc(p[2])}: {VERBS[p[1]]}…")
        res = dockerx.container_action(p[2], p[1])
        time.sleep(1.5)
        refresh(mid, "c", p[2], res)
    elif cmd == "ua":  # подтверждение обновления образа
        scope = "весь проект" if p[1] == "p" else "сервис"
        panel.put_text(f"⬆️ Обновить <b>{esc(p[2])}</b> ({scope})?\n"
                  "Будет выполнено <code>docker compose pull</code> и <code>up -d</code>; "
                  "контейнер кратко перезапустится.",
             {"inline_keyboard": [[B("✅ Обновить", f"x:uy:{p[1]}:{p[2]}"), B("✖ Отмена", f"s:c:{p[2]}")]]})
    elif cmd == "uy":
        panel.put_text(f"⏳ Обновляю <b>{esc(p[2])}</b>… это может занять несколько минут")
        res = dockerx.update_container(p[2], whole_project=(p[1] == "p"))
        refresh(mid, "c", p[2], res)
    elif cmd == "imgcheck":
        panel.put_text("⏳ Проверяю образы в реестрах…")
        dockerx.check_images(notify=False)
        refresh(mid, "images")
    elif cmd == "prune":
        refresh(mid, "images", "", dockerx.prune_images())
    elif cmd == "live":
        threading.Thread(target=dockerx.follow_logs, args=(p[1],), daemon=True).start()
    elif cmd == "fs":
        f = dockerx.FOLLOWS.get(mid)
        if f:
            f["stop"].set()
    elif cmd == "lfile":
        content, name = dockerx.logs_file(p[1])
        if content is None:
            reply(name)
        else:
            send_document(content, name, f"📎 Логи <b>{esc(p[1])}</b>")
    elif cmd == "graph":
        system.send_graph(int(p[1]))
    elif cmd == "mt":
        monitors.toggle(int(p[1]))
        refresh(mid, "m", p[1])
    elif cmd == "md":
        panel.put_text("🗑 Удалить монитор и всю его историю?",
             {"inline_keyboard": [[B("✅ Удалить", f"x:mdy:{p[1]}"), B("✖ Отмена", f"s:m:{p[1]}")]]})
    elif cmd == "mdy":
        monitors.delete(int(p[1]))
        refresh(mid, "monitors", "", "🗑 Монитор удалён")
    elif cmd == "madd":
        reply(monitors.USAGE)
    elif cmd == "done":
        tools.done_cmd([p[1]])
        refresh(mid, "todos")
    elif cmd == "dn":
        tools.delnote_cmd([p[1]])
        refresh(mid, "notes")
    elif cmd == "dr":
        tools.delremind_cmd([p[1]])
        refresh(mid, "reminders")
    elif cmd == "ask":
        PENDING["kind"] = p[1]
        reply(ASK_PROMPTS[p[1]])
    elif cmd == "wake":
        reply(network.wake_text())
    elif cmd == "kst":  # чайник: нагрев до температуры, сначала подтверждение
        try:
            t = kettle.check_temp(p[1] if len(p) > 1 else "")
        except kettle.KettleError as e:
            refresh(mid, "kettle", "", f"❌ {esc(e)}")
        else:
            panel.put_text(f"❓ Включить чайник и нагреть до <b>{t} °C</b>?\n"
                           "⚠️ Проверь, что в нём есть вода.",
                           {"inline_keyboard": [[B("✅ Включить", f"x:ksy:{t}"), B("✖ Отмена", "s:kettle:")]]})
    elif cmd == "ksy":
        refresh(mid, "kettle", "", kettle.safe(kettle.start, p[1] if len(p) > 1 else ""))
    elif cmd == "kgo":  # чайник: запуск с текущими настройками, сначала подтверждение
        try:
            k = kettle.go_check()
        except kettle.KettleError as e:
            refresh(mid, "kettle", "", f"❌ {esc(e)}")
        else:
            panel.put_text("❓ Запустить чайник?\n" + kettle.go_summary(k) + "\n⚠️ Проверь, что в нём есть вода.",
                           {"inline_keyboard": [[B("✅ Запустить", "x:kgy"), B("✖ Отмена", "s:kettle:")]]})
    elif cmd == "kgy":
        refresh(mid, "kettle", "", kettle.safe(kettle.go))
    elif cmd == "kstop":
        refresh(mid, "kettle", "", kettle.safe(kettle.stop))
    elif cmd == "kmode":
        refresh(mid, "kmode", "", kettle.safe(kettle.set_mode, p[1] if len(p) > 1 else ""))
    elif cmd == "kset":
        name = p[1] if len(p) > 1 else ""
        back = kettle.NUMBERS.get(name, {}).get("screen", "ktemp")
        refresh(mid, back, "", kettle.safe(kettle.set_number, name, p[2] if len(p) > 2 else ""))
    elif cmd == "ksel":
        refresh(mid, "ktemp", "", kettle.safe(kettle.set_select, p[1] if len(p) > 1 else "",
                                              p[2] if len(p) > 2 else ""))
    elif cmd == "kkeep":
        refresh(mid, "kkeep", "", kettle.safe(kettle.toggle_keep))
    elif cmd == "kb":
        set_keyboard(not keyboard_enabled())


def handle_callback(cb):
    data = cb.get("data", "")
    mid = cb["message"]["message_id"]
    answer_callback(cb["id"])
    panel.opened_from(mid)  # нажато на отчёте/алерте → панель пересоздастся внизу чата
    if data != "x:fs" and not data.startswith("x:live:"):
        dockerx.cancel_follows()
    try:
        if data.startswith("s:"):
            _, key, arg = (data.split(":", 2) + [""])[:3]
            refresh(mid, key, arg)
        elif data.startswith("x:"):
            handle_action(mid, cb["id"], data[2:])
    except Exception as e:
        print("callback error:", data, e)
        reply(f"❌ Ошибка: {esc(e)}")
