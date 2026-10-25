"""Состояние системы: CPU/RAM/диски/температуры/сеть, SMART, apt, метрики и графики."""
import datetime
import io
import json
import os
import socket
import threading
import time

import matplotlib
import psutil

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402

from .config import ALERT_DISK, ALERT_RAM, ALERT_TEMP, DISKS, IGNORED_IFACES  # noqa: E402
from .db import ex, q  # noqa: E402
from . import panel
from .tg import alert  # noqa: E402
from .util import bar, esc, hb, icon, run  # noqa: E402

GRAPH_KB = {"inline_keyboard": [[
    {"text": "1 ч", "callback_data": "x:graph:1"},
    {"text": "6 ч", "callback_data": "x:graph:6"},
    {"text": "24 ч", "callback_data": "x:graph:24"},
    {"text": "7 дн", "callback_data": "x:graph:168"},
], [{"text": "🏠 Главная", "callback_data": "s:home:"}]]}


# ------------------------------------------------------------ базовые показатели

def cpu_temp():
    try:
        t = psutil.sensors_temperatures()
        for name in ("coretemp", "cpu_thermal", "acpitz"):
            if t.get(name):
                return max(s.current for s in t[name])
    except Exception:
        pass
    return None


def uptime_parts():
    up = int(time.time() - psutil.boot_time())
    return up // 86400, up % 86400 // 3600, up % 3600 // 60


def top_processes():
    procs = list(psutil.process_iter(["name"]))
    for p in procs:
        try:
            p.cpu_percent(None)
        except Exception:
            pass
    time.sleep(1)
    rows = []
    for p in procs:
        try:
            rows.append((p.info["name"] or "?", p.cpu_percent(None), p.memory_percent()))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return rows


def disk_block():
    lines = []
    for p in DISKS:
        if os.path.ismount(p):
            u = psutil.disk_usage(p)
            lines.append(
                f"{icon(u.percent, 70, 85)} <b>{esc(p)}</b>  {u.percent:.0f}%  "
                f"({hb(u.used)} / {hb(u.total)})\n<code>{bar(u.percent)}</code>")
        else:
            lines.append(f"⚪ <b>{esc(p)}</b>  не подключён")
    return lines


def status_text():
    cpu = psutil.cpu_percent(interval=1)
    load = os.getloadavg()
    ram = psutil.virtual_memory()
    swap = psutil.swap_memory()
    t = cpu_temp()
    d, h, m = uptime_parts()
    lines = [
        "<b>📊 Состояние сервера</b>", "",
        f"{icon(cpu)} <b>CPU</b>  {cpu:.0f}%  (load {load[0]:.2f})\n<code>{bar(cpu)}</code>",
        f"{icon(ram.percent)} <b>RAM</b>  {ram.percent:.0f}%  "
        f"({hb(ram.total - ram.available)} / {hb(ram.total)})\n<code>{bar(ram.percent)}</code>",
    ]
    if swap.total:
        lines.append(f"🔁 <b>Swap</b>  {swap.percent:.0f}%")
    if t is not None:
        lines.append(f"{icon(t, 60, 80)} <b>Температура</b>  {t:.0f} °C")
    lines += [""] + disk_block()
    lines += ["", f"⏱ Аптайм: {d} д {h} ч {m} мин",
              f"🕒 Обновлено: {datetime.datetime.now():%H:%M:%S}"]
    return "\n".join(lines)


def cpu_text():
    psutil.cpu_percent(percpu=True)
    rows = top_processes()
    cores = psutil.cpu_percent(percpu=True)
    total = sum(cores) / len(cores)
    freq = psutil.cpu_freq()
    lines = ["<b>💻 Процессор</b>", "", f"{icon(total)} Общая нагрузка: <b>{total:.0f}%</b>"]
    if freq:
        lines.append(f"⚡ Частота: {freq.current:.0f} МГц")
    lines += ["", "<pre>" + "\n".join(
        f"C{i:<2} {bar(c)} {c:>3.0f}%" for i, c in enumerate(cores)) + "</pre>",
        "<b>🔥 Топ по CPU</b>"]
    rows.sort(key=lambda r: r[1], reverse=True)
    for name, cpu, _ in rows[:5]:
        lines.append(f"• <code>{esc(name)}</code> — {cpu:.0f}%")
    return "\n".join(lines)


def ram_text():
    ram = psutil.virtual_memory()
    swap = psutil.swap_memory()
    grouped = {}
    for name, _, mem in top_processes():
        grouped[name] = grouped.get(name, 0) + mem
    top = sorted(grouped.items(), key=lambda kv: kv[1], reverse=True)[:5]
    lines = [
        "<b>🧠 Память</b>", "",
        f"{icon(ram.percent)} Занято: <b>{ram.percent:.0f}%</b>  "
        f"({hb(ram.total - ram.available)} / {hb(ram.total)})",
        f"<code>{bar(ram.percent)}</code>",
        f"✅ Доступно: {hb(ram.available)}",
    ]
    if swap.total:
        lines.append(f"🔁 Swap: {hb(swap.used)} / {hb(swap.total)} ({swap.percent:.0f}%)")
    lines += ["", "<b>🏋️ Топ по памяти</b> (процессы с одним именем суммируются)"]
    lines += [f"• <code>{esc(n)}</code> — {m:.1f}%" for n, m in top]
    return "\n".join(lines)


def disk_text():
    return "\n".join(["<b>💾 Диски</b>", ""] + disk_block())


def temp_text():
    try:
        temps = psutil.sensors_temperatures()
    except Exception:
        temps = {}
    if not temps:
        return "🌡 Датчики температуры недоступны."
    lines = ["<b>🌡 Температуры</b>", ""]
    for name, entries in temps.items():
        for e in entries:
            lines.append(f"{icon(e.current, 60, 80)} {esc(e.label or name)}: "
                         f"<b>{e.current:.0f} °C</b>")
    return "\n".join(lines)


def net_text():
    lines = ["<b>🌐 Сеть</b>", ""]
    for name, addrs in psutil.net_if_addrs().items():
        if name.startswith(IGNORED_IFACES):
            continue
        for a in addrs:
            if a.family == socket.AF_INET:
                lines.append(f"• <b>{esc(name)}</b>: <code>{esc(a.address)}</code>")
    a = psutil.net_io_counters()
    time.sleep(1)
    b = psutil.net_io_counters()
    lines += ["",
              f"⬇️ Приём: <b>{hb(b.bytes_recv - a.bytes_recv)}/с</b>",
              f"⬆️ Отдача: <b>{hb(b.bytes_sent - a.bytes_sent)}/с</b>",
              f"📥 Всего принято: {hb(b.bytes_recv)}",
              f"📤 Всего отправлено: {hb(b.bytes_sent)}"]
    return "\n".join(lines)


def uptime_text():
    d, h, m = uptime_parts()
    boot = datetime.datetime.fromtimestamp(psutil.boot_time())
    return (f"<b>⏱ Время работы</b>\n\nРаботает: <b>{d} д {h} ч {m} мин</b>\n"
            f"Запущен: {boot:%d.%m.%Y %H:%M}")


# ------------------------------------------------------------ SMART
# Нужен /etc/sudoers.d/bot-smart:  USER ALL=(root) NOPASSWD: /usr/sbin/smartctl

def smart_run(args):
    r = run(["sudo", "-n", "smartctl", *args, "-j"], timeout=30)
    return json.loads(r.stdout or "{}")  # код возврата smartctl — битовые флаги, игнорируем


def smart_devices():
    return [x["name"] for x in smart_run(["--scan"]).get("devices", [])]


def smart_one(dev):
    d = smart_run(["-a", dev])
    name = d.get("model_name", dev)
    ok = d.get("smart_status", {}).get("passed")
    temp = d.get("temperature", {}).get("current")
    hours = d.get("power_on_time", {}).get("hours")
    head = {True: "🟢", False: "🔴", None: "⚪"}[ok]
    lines = [f"{head} <b>{esc(dev)}</b> {esc(name)}",
             f"   Состояние: {'PASSED' if ok else 'FAILED' if ok is False else 'н/д'}"]
    if temp is not None:
        lines.append(f"   🌡 {temp} °C")
    if hours is not None:
        lines.append(f"   ⏱ Наработка: {hours} ч (~{hours // 24} дн)")
    nv = d.get("nvme_smart_health_information_log")
    if nv:
        lines.append(f"   Износ: {nv.get('percentage_used')}%, резерв: {nv.get('available_spare')}%")
        lines.append(f"   Ошибки носителя: {nv.get('media_errors')}, "
                     f"записано: {hb(nv.get('data_units_written', 0) * 512000)}")
    bad = [f"{a['name']}={a['raw']['value']}"
           for a in d.get("ata_smart_attributes", {}).get("table", [])
           if a["id"] in (5, 187, 188, 197, 198) and a["raw"]["value"] > 0]
    if bad:
        lines.append("   ⚠️ " + ", ".join(esc(b) for b in bad))
    st = d.get("ata_smart_self_test_log", {}).get("standard", {}).get("table", [])
    if st:
        lines.append(f"   Последний тест: {esc(st[0]['type']['string'])} — "
                     f"{esc(st[0]['status']['string'])}")
    return "\n".join(lines)


def smart_text():
    try:
        devs = smart_devices()
        if not devs:
            return "❌ Диски не найдены (проверь sudoers для smartctl)"
        return ("<b>💽 SMART</b>\n\n" + "\n\n".join(smart_one(d) for d in devs)
                + "\n\nТест: /smarttest sda short|long")
    except Exception as e:
        return f"❌ SMART: {esc(e)}"


def smarttest_text(dev=None, kind="short"):
    if not dev or kind not in ("short", "long"):
        return "Используй: /smarttest sda short|long"
    try:
        dev = "/dev/" + dev.replace("/dev/", "")
        if dev not in smart_devices():
            return "❌ Нет такого диска"
        msgs = smart_run(["-t", kind, dev]).get("smartctl", {}).get("messages", [])
        return (f"🧪 Тест {kind} на {esc(dev)} запущен.\n"
                + esc(" ".join(m["string"] for m in msgs)) + "\nРезультат смотри в /smart позже.")
    except Exception as e:
        return f"❌ SMART: {esc(e)}"


def smart_watch():
    while True:
        try:
            for dev in smart_devices():
                d = smart_run(["-a", dev])
                nv = d.get("nvme_smart_health_information_log", {})
                bad = d.get("smart_status", {}).get("passed") is False
                bad |= nv.get("critical_warning", 0) > 0
                bad |= any(a["id"] in (5, 197, 198) and a["raw"]["value"] > 0
                           for a in d.get("ata_smart_attributes", {}).get("table", []))
                if bad:
                    alert(f"smart:{dev}", f"🔴 <b>SMART: проблема с {esc(dev)}</b>\n/smart",
                          cooldown=86400)
        except Exception as e:
            print("smart error:", e)
        time.sleep(86400)


# ------------------------------------------------------------ apt, входы

_UPG = {"ts": 0, "lines": []}


def upgradable(max_age=1800):
    """Список обновляемых пакетов; результат кэшируется на max_age секунд."""
    if time.time() - _UPG["ts"] >= max_age:
        r = run(["apt", "list", "--upgradable"], timeout=60)
        _UPG["lines"] = [l for l in r.stdout.splitlines() if "/" in l and "upgradable" in l]
        _UPG["ts"] = time.time()
    return _UPG["lines"]


def updates_text():
    try:
        lines = upgradable(0)
    except Exception as e:
        return f"❌ Не удалось получить список обновлений: {esc(e)}"
    sec = [l for l in lines if "-security" in l]
    out = ["<b>📦 Обновления системы</b>", ""]
    if not lines:
        out.append("🟢 Всё актуально")
    else:
        out.append(f"{'🟡' if sec else '🟢'} Доступно пакетов: <b>{len(lines)}</b> "
                   f"(безопасность: <b>{len(sec)}</b>)\n")
        out += [f"• <code>{esc(l.split('/')[0])}</code>" for l in lines[:10]]
        if len(lines) > 10:
            out.append(f"… и ещё {len(lines) - 10}")
    out += ["", "🔁 Нужна перезагрузка" if os.path.exists("/var/run/reboot-required")
            else "✅ Перезагрузка не требуется",
            "\nУстановка вручную по SSH:\n<code>sudo apt update &amp;&amp; sudo apt full-upgrade</code>"]
    return "\n".join(out)


def logins_text():
    try:
        r = run(["last", "-n", "8", "-w"], timeout=10)
    except Exception as e:
        return f"❌ Ошибка: {esc(e)}"
    lines = [l for l in r.stdout.splitlines()
             if l.strip() and not l.startswith(("wtmp", "btmp"))]
    return "<b>🔑 Последние входы</b>\n<pre>" + esc("\n".join(lines) or "нет данных") + "</pre>"


# ------------------------------------------------------------ метрики, алерты, графики

GRAPH_LOCK = threading.Lock()


def metrics_watch():
    psutil.cpu_percent(None)
    while True:
        try:
            cpu = psutil.cpu_percent(interval=None)
            ram = psutil.virtual_memory().percent
            t = cpu_temp()
            disk = psutil.disk_usage("/").percent
            ex("INSERT OR REPLACE INTO metrics VALUES (?,?,?,?,?)",
               (int(time.time()), cpu, ram, t, disk))
            ex("DELETE FROM metrics WHERE ts < ?", (int(time.time()) - 8 * 86400,))
            if ram >= ALERT_RAM:
                alert("ram", f"🔴 <b>Память заполнена на {ram:.0f}%</b>")
            if t is not None and t >= ALERT_TEMP:
                alert("temp", f"🔴 <b>Высокая температура: {t:.0f} °C</b>")
            for p in DISKS:
                if os.path.ismount(p):
                    pct = psutil.disk_usage(p).percent
                    if pct >= ALERT_DISK:
                        alert(f"disk:{p}", f"🔴 <b>Диск {esc(p)} заполнен на {pct:.0f}%</b>")
        except Exception as e:
            print("metrics error:", e)
        time.sleep(60)


def make_graph(hours):
    since = int(time.time()) - hours * 3600
    rows = q("SELECT ts,cpu,ram,temp,disk FROM metrics WHERE ts>=? ORDER BY ts", (since,))
    if len(rows) < 2:
        return None
    nan = float("nan")
    xs = [datetime.datetime.fromtimestamp(r[0]) for r in rows]
    with GRAPH_LOCK:
        fig, (a1, a2) = plt.subplots(2, 1, figsize=(9, 6), sharex=True)
        a1.plot(xs, [r[1] for r in rows], label="CPU %")
        a1.plot(xs, [r[2] for r in rows], label="RAM %")
        a1.plot(xs, [r[4] for r in rows], label="Диск /, %")
        a1.set_ylim(0, 100)
        a1.legend(loc="upper left")
        a1.grid(alpha=0.3)
        a2.plot(xs, [r[3] if r[3] is not None else nan for r in rows],
                color="tab:red", label="Темп., °C")
        a2.legend(loc="upper left")
        a2.grid(alpha=0.3)
        a2.xaxis.set_major_formatter(mdates.DateFormatter("%d.%m %H:%M" if hours > 24 else "%H:%M"))
        fig.autofmt_xdate()
        fig.tight_layout()
        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=110)
        plt.close(fig)
    buf.seek(0)
    return buf


def send_graph(hours):
    hours = max(1, min(int(hours), 168))
    buf = make_graph(hours)
    label = f"{hours} ч" if hours < 48 else f"{hours // 24} дн"
    if buf is None:
        panel.put_text("📈 Пока мало данных для графика, подожди пару минут.",
                       {"inline_keyboard": [[{"text": "🏠 Главная", "callback_data": "s:home:"}]]})
    else:
        panel.put_photo(buf, f"📈 Нагрузка за {label}", GRAPH_KB)
