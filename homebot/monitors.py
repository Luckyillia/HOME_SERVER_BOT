"""Мониторинг сервисов (замена Uptime Kuma): http / tcp / ping / docker, история, аптайм, инциденты, SSL."""
import re
import socket
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import requests
import urllib3

from . import mcping
from .config import (MONITOR_INTERVAL, MONITOR_RETRIES, SSL_WARN_DAYS, STARTUP_GRACE)
from .db import ex, get_setting, q, set_setting
from .dockerx import containers, health
from .tg import alert, send
from .util import default_gateway, dur, esc, fmt_ts, lan_ip, run

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

START = time.time()
KINDS = ("http", "tcp", "ping", "docker", "mc")
COLS = "id,name,kind,target,link,enabled,state,since,fails,ssl_days"
USAGE = ("Использование:\n"
         "<code>/monitor add http http://127.0.0.1:3000 Имя</code>\n"
         "<code>/monitor add tcp 127.0.0.1:5432 Postgres</code>\n"
         "<code>/monitor add ping 192.168.100.1 Роутер</code>\n"
         "<code>/monitor add mc 127.0.0.1:25565 Minecraft</code>\n"
         "<code>/monitor add docker имя_контейнера</code>\n"
         "<code>/monitor del|pause|resume номер</code>")


# ------------------------------------------------------------ данные

def load(only_enabled=False):
    sql = f"SELECT {COLS} FROM monitors" + (" WHERE enabled=1" if only_enabled else "") + " ORDER BY id"
    return [dict(zip(COLS.split(","), r)) for r in q(sql)]


def get(mid):
    rows = q(f"SELECT {COLS} FROM monitors WHERE id=?", (mid,))
    return dict(zip(COLS.split(","), rows[0])) if rows else None


def seed_monitors():
    """Один раз создаёт стартовый набор. Удалённые позже не возвращаются."""
    if get_setting("monitors_seeded") or q("SELECT COUNT(*) FROM monitors")[0][0]:
        set_setting("monitors_seeded", 1)
        return
    ip = lan_ip()
    items = [
        ("Immich", "http", "http://127.0.0.1:2283/api/server/ping", f"http://{ip}:2283"),
        ("Vaultwarden", "http", "http://127.0.0.1:8080/alive", f"http://{ip}:8080"),
        ("Pi-hole", "http", "http://127.0.0.1:8081/admin/", f"http://{ip}:8081/admin/"),
        ("Интернет", "tcp", "1.1.1.1:443", ""),
    ]
    gw = default_gateway()
    if gw:
        items.append(("Роутер", "ping", gw, ""))
    for name, kind, target, link in items:
        ex("INSERT INTO monitors(name,kind,target,link) VALUES (?,?,?,?)", (name, kind, target, link))
    set_setting("monitors_seeded", 1)


# ------------------------------------------------------------ проверки

def _ms(t0):
    return int((time.time() - t0) * 1000)


def check(m, dc):
    kind, target, t0 = m["kind"], m["target"], time.time()
    try:
        if kind == "http":
            r = requests.get(target, timeout=8, verify=False, stream=True,
                             headers={"User-Agent": "homebot-monitor"})
            code = r.status_code
            r.close()
            return code < 400, _ms(t0), f"HTTP {code}"
        if kind == "tcp":
            host, port = target.rsplit(":", 1)
            with socket.create_connection((host, int(port)), timeout=5):
                pass
            return True, _ms(t0), "TCP OK"
        if kind == "mc":
            host, port = target.rsplit(":", 1)
            st = mcping.slp(host, int(port), timeout=6)
            return True, st["latency_ms"], f"{st['online']}/{st['max']} игроков"
        if kind == "ping":
            r = run(["ping", "-c", "1", "-W", "2", target], timeout=6)
            mt = re.search(r"time[=<]([\d.]+)", r.stdout)
            ok = r.returncode == 0
            return ok, int(float(mt.group(1))) if (ok and mt) else _ms(t0), "ping OK" if ok else "нет ответа"
        if kind == "docker":
            c = dc.get(target)
            if not c:
                return False, 0, "контейнер не найден"
            return health(c) == "ok", 0, c["status"]
        return False, 0, f"неизвестный тип {kind}"
    except Exception as e:
        return False, _ms(t0), str(e)[:150]


def record(m, ok, ms, msg):
    now, mid, name = int(time.time()), m["id"], esc(m["name"])
    ex("INSERT INTO heartbeats VALUES (?,?,?,?,?)", (mid, now, int(ok), ms, msg[:200]))
    state, fails = m["state"], m["fails"] or 0
    if ok:
        if state == 0:
            down_for = now - (m["since"] or now)
            ex("UPDATE incidents SET end=? WHERE monitor_id=? AND end IS NULL", (now, mid))
            ex("UPDATE monitors SET state=1, fails=0, since=? WHERE id=?", (now, mid))
            send(f"🟢 <b>{name}</b> снова доступен\nПростой: {dur(down_for)}")
        elif state != 1:
            ex("UPDATE monitors SET state=1, fails=0, since=? WHERE id=?", (now, mid))
        elif fails:
            ex("UPDATE monitors SET fails=0 WHERE id=?", (mid,))
        return
    if time.time() - START < STARTUP_GRACE:
        return  # сервисы ещё поднимаются после загрузки
    fails += 1
    if state != 0 and fails >= MONITOR_RETRIES:
        ex("UPDATE monitors SET state=0, fails=?, since=? WHERE id=?", (fails, now, mid))
        ex("INSERT INTO incidents(monitor_id,start,msg) VALUES (?,?,?)", (mid, now, msg[:200]))
        send(f"🔴 <b>{name}</b> недоступен\n<code>{esc(m['target'])}</code>\n{esc(msg)}",
             {"inline_keyboard": [[{"text": "🔔 Подробнее", "callback_data": f"s:m:{mid}"}]]})
    else:
        ex("UPDATE monitors SET fails=? WHERE id=?", (fails, mid))


def ssl_days(url):
    u = urlparse(url)
    try:
        with socket.create_connection((u.hostname, u.port or 443), timeout=5) as s:
            with ssl.create_default_context().wrap_socket(s, server_hostname=u.hostname) as ss:
                cert = ss.getpeercert()
        return int((ssl.cert_time_to_seconds(cert["notAfter"]) - time.time()) // 86400)
    except Exception:
        return None  # самоподписанный/недоступный — не проверяем


def check_ssl():
    for m in load(True):
        if m["kind"] == "http" and m["target"].startswith("https"):
            days = ssl_days(m["target"])
            ex("UPDATE monitors SET ssl_days=? WHERE id=?", (days, m["id"]))
            if days is not None and days < SSL_WARN_DAYS:
                alert(f"ssl:{m['id']}", f"🔐 SSL-сертификат <b>{esc(m['name'])}</b> истекает через {days} дн.",
                      cooldown=86400)


def run_checks(pool):
    ms = load(True)
    if not ms:
        return
    dc = {}
    if any(m["kind"] == "docker" for m in ms):
        try:
            dc = {c["name"]: c for c in containers()}
        except Exception:
            dc = {}
    futs = [(m, pool.submit(check, m, dc)) for m in ms]
    for m, fut in futs:
        try:
            ok, ms_, msg = fut.result(timeout=30)
        except Exception as e:
            ok, ms_, msg = False, 0, str(e)[:150]
        record(m, ok, ms_, msg)


def monitor_loop():
    seed_monitors()
    pool = ThreadPoolExecutor(8)
    last_ssl = last_clean = 0
    while True:
        t = time.time()
        try:
            run_checks(pool)
            if t - last_ssl > 6 * 3600:
                last_ssl = t
                check_ssl()
            if t - last_clean > 86400:
                last_clean = t
                ex("DELETE FROM heartbeats WHERE ts < ?", (int(t) - 35 * 86400,))
                ex("DELETE FROM incidents WHERE start < ?", (int(t) - 90 * 86400,))
        except Exception as e:
            print("monitor error:", e)
        time.sleep(max(5, MONITOR_INTERVAL - (time.time() - t)))


# ------------------------------------------------------------ отображение

def mark(m):
    if not m["enabled"]:
        return "⏸"
    return {1: "🟢", 0: "🔴"}.get(m["state"], "⚪")


def uptime_pct(mid, secs):
    avg, cnt = q("SELECT AVG(ok), COUNT(*) FROM heartbeats WHERE monitor_id=? AND ts>=?",
                 (mid, int(time.time()) - secs))[0]
    return None if not cnt else avg * 100


def pct(v):
    if v is None:
        return "—"
    return "100%" if v >= 99.995 else f"{v:.2f}%"


def avg_ms(mid):
    v = q("SELECT AVG(ms) FROM heartbeats WHERE monitor_id=? AND ok=1 AND ms>0 AND ts>=?",
          (mid, int(time.time()) - 86400))[0][0]
    return None if v is None else int(v)


def last_ms(mid):
    r = q("SELECT ms FROM heartbeats WHERE monitor_id=? AND ok=1 ORDER BY ts DESC LIMIT 1", (mid,))
    return r[0][0] if r and r[0][0] else None


def beats(mid, n=10):
    rows = q("SELECT ok FROM heartbeats WHERE monitor_id=? ORDER BY ts DESC LIMIT ?", (mid, n))
    return "".join("🟩" if ok else "🟥" for (ok,) in reversed(rows))


def monitors_text():
    """Возвращает (текст, список мониторов)."""
    ms = load()
    if not ms:
        return "🔔 <b>Мониторинг</b>\n\nМониторов нет.\n\n" + USAGE, ms
    live = [m for m in ms if m["enabled"]]
    up = sum(1 for m in live if m["state"] == 1)
    down = sum(1 for m in live if m["state"] == 0)
    head = f"🔔 <b>Мониторинг</b>   🟢 {up} · 🔴 {down}" + (f" · ⏸ {len(ms) - len(live)}" if len(live) < len(ms) else "")
    lines = [head, ""]
    for m in ms:
        ms_ = last_ms(m["id"])
        extra = f"{ms_} мс · " if ms_ and m["state"] == 1 else ""
        lines.append(f"{mark(m)} <b>{esc(m['name'])}</b> — {extra}24ч {pct(uptime_pct(m['id'], 86400))}")
        b = beats(m["id"])
        if b:
            lines.append(f"   {b}")
    return "\n".join(lines), ms


def monitor_card(mid):
    """Возвращает (текст, монитор или None)."""
    m = get(mid)
    if not m:
        return "❌ Нет такого монитора", None
    lines = [f"{mark(m)} <b>{esc(m['name'])}</b>  <i>#{m['id']} · {m['kind']}</i>",
             f"<code>{esc(m['target'])}</code>", ""]
    if not m["enabled"]:
        lines.append("⏸ Приостановлен")
    elif m["state"] is not None and m["since"]:
        lines.append(f"{'Работает' if m['state'] == 1 else 'Не работает'} уже {dur(time.time() - m['since'])}")
    cur, avg = last_ms(mid), avg_ms(mid)
    if cur:
        lines.append(f"⚡ Отклик: {cur} мс (среднее за сутки {avg} мс)")
    lines.append(f"📊 Доступность: 24ч <b>{pct(uptime_pct(mid, 86400))}</b> · "
                 f"7д <b>{pct(uptime_pct(mid, 7 * 86400))}</b> · 30д <b>{pct(uptime_pct(mid, 30 * 86400))}</b>")
    if m["ssl_days"] is not None:
        lines.append(f"🔐 SSL: осталось {m['ssl_days']} дн.")
    b = beats(mid, 20)
    if b:
        lines += ["", b]
    inc = q("SELECT start,end,msg FROM incidents WHERE monitor_id=? ORDER BY id DESC LIMIT 5", (mid,))
    if inc:
        lines += ["", "<b>Последние инциденты</b>"]
        for start, end, msg in inc:
            tail = f"{dur(end - start)}" if end else "<b>идёт сейчас</b>"
            lines.append(f"• {fmt_ts(start)} — {tail} · {esc((msg or '')[:60])}")
    return "\n".join(lines), m


def services_text():
    """Страница-ссылки (замена Homepage): сервисы с адресами и состоянием."""
    ms = [m for m in load() if m["link"]]
    lines = ["<b>🔗 Сервисы</b>", ""]
    for m in ms:
        ms_ = last_ms(m["id"])
        extra = f" — {ms_} мс" if ms_ and m["state"] == 1 else ""
        lines.append(f"{mark(m)} <a href=\"{esc(m['link'])}\">{esc(m['name'])}</a>{extra}")
    if not ms:
        lines.append("Пока нет сервисов со ссылками.\nДобавь: /monitor add http http://адрес Имя")
    return "\n".join(lines)


def daily_summary():
    out = []
    for m in load(True):
        p = uptime_pct(m["id"], 86400)
        out.append(f"{mark(m)} {esc(m['name'])} — {pct(p)}")
    return out


# ------------------------------------------------------------ команда /monitor

def _default_name(kind, target):
    return (urlparse(target).netloc or target) if kind == "http" else target


def monitor_cmd(args):
    """Возвращает текст ответа или None (тогда показываем экран мониторинга)."""
    if not args:
        return None
    sub, rest = args[0].lower(), args[1:]
    if sub == "add":
        if not rest:
            return USAGE
        kind = rest[0].lower()
        if kind in KINDS:
            rest = rest[1:]
        elif kind.startswith("http"):
            kind = "http"
        else:
            return USAGE
        if not rest:
            return USAGE
        target, name = rest[0], " ".join(rest[1:]) or None
        if kind == "http" and not target.startswith("http"):
            target = "http://" + target
        if kind in ("tcp", "mc") and (":" not in target or not target.rsplit(":", 1)[1].isdigit()):
            return "❌ Для tcp и mc нужен адрес вида host:port"
        mid, _ = ex("INSERT INTO monitors(name,kind,target,link) VALUES (?,?,?,?)",
                    (name or _default_name(kind, target), kind, target, target if kind == "http" else ""))
        return f"✅ Монитор <b>#{mid}</b> добавлен. Первая проверка — в течение минуты."
    if sub in ("del", "pause", "resume") and rest and rest[0].isdigit():
        mid = int(rest[0])
        if not get(mid):
            return "❌ Нет такого монитора"
        if sub == "del":
            delete(mid)
            return "🗑 Монитор удалён"
        ex("UPDATE monitors SET enabled=? WHERE id=?", (int(sub == "resume"), mid))
        return "▶️ Монитор включён" if sub == "resume" else "⏸ Монитор приостановлен"
    return USAGE


def toggle(mid):
    ex("UPDATE monitors SET enabled=1-enabled WHERE id=?", (mid,))


def delete(mid):
    for t, col in (("heartbeats", "monitor_id"), ("incidents", "monitor_id"), ("monitors", "id")):
        ex(f"DELETE FROM {t} WHERE {col}=?", (mid,))
