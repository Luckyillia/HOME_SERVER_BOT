"""Minecraft-сервер (itzg/minecraft-server в Docker): статус, игроки, TPS, история событий, управление.

Источники данных, без паролей и внешних сервисов:
  * Server List Ping (порт сервера) — версия, MOTD, игроки онлайн, пинг, число модов;
  * `docker exec <контейнер> rcon-cli ...` — точный список игроков, TPS, команды;
  * docker inspect / stats / logs — аптайм, нагрузка, события из лога;
  * файлы сервера (если папка /data смонтирована на хост) — настройки, мир, моды, статистика игроков.
"""
import datetime
import json
import os
import re
import shutil
import subprocess
import time

from . import dockerx, mcping
from .config import (MC_CONTAINER, MC_DATA_DIR, MC_HOST, MC_LOG_CHAT, MC_NOTIFY_ADV, MC_NOTIFY_DEATH,
                     MC_NOTIFY_JOIN, MC_POLL, MC_PORT, MC_TPS_WARN)
from .db import ex, get_setting, q, set_setting
from .tg import alert, send
from .util import dur, esc, run

CACHE = {}   # имя сервера -> последний снимок (пишет mc_watch, читает экран «Главная»)
STATE = {}   # имя сервера -> счётчики наблюдателя
NAME_RE = re.compile(r"^\w{3,16}$")
MC_ERR_RE = re.compile(r"/(ERROR|FATAL)\]|\bException\b")
# безопасные переменные окружения контейнера: остальные (ключи CurseForge, пароль RCON) не показываем
SAFE_ENV = ("VERSION", "TYPE", "CF_SLUG", "CF_FILE_ID", "MODPACK_PLATFORM", "MEMORY", "INIT_MEMORY",
            "MAX_MEMORY", "DIFFICULTY", "MODE", "MAX_PLAYERS", "VIEW_DISTANCE", "SIMULATION_DISTANCE",
            "ONLINE_MODE", "ENABLE_WHITELIST", "OPS", "SERVER_NAME")


# ------------------------------------------------------------ контейнеры

def is_mc_image(image):
    return "minecraft-server" in (image or "").lower()


def servers():
    cs = dockerx.containers()
    if MC_CONTAINER:
        return [c for c in cs if c["name"] == MC_CONTAINER]
    return [c for c in cs if is_mc_image(c["image"])]


def pick(name=""):
    """Нужный сервер: по имени, иначе первый запущенный, иначе первый из найденных."""
    ss = servers()
    if name:
        return next((c for c in ss if c["name"] == name), None)
    running = [c for c in ss if c["state"] == "running"]
    return (running or ss or [None])[0]


def address(info):
    if MC_HOST or MC_PORT:
        return MC_HOST or "127.0.0.1", int(MC_PORT or 25565)
    net = info.get("NetworkSettings") or {}
    published = (net.get("Ports") or {}).get("25565/tcp") or []
    if published:
        return "127.0.0.1", int(published[0]["HostPort"])
    for n in (net.get("Networks") or {}).values():
        if n.get("IPAddress"):
            return n["IPAddress"], 25565
    return "127.0.0.1", 25565


def data_dir(info):
    path = MC_DATA_DIR or {m.get("Destination"): m.get("Source") for m in info.get("Mounts", [])}.get("/data")
    return path if path and os.path.isdir(path) and os.access(path, os.R_OK) else None


def safe_env(info):
    env = {}
    for item in (info.get("Config") or {}).get("Env") or []:
        k, _, v = item.partition("=")
        if k in SAFE_ENV and v:
            env[k] = v
    return env


def started_at(info):
    ns, _ = mcping.split_docker_ts((info.get("State") or {}).get("StartedAt", "") + " ")
    return ns / 1e9 if ns else None


# ------------------------------------------------------------ RCON

def rcon(name, *cmd, timeout=15):
    """Команда через rcon-cli внутри контейнера. Возвращает (успех, текст ответа)."""
    if not cmd or cmd[0].startswith("-"):
        return False, "пустая или недопустимая команда"
    try:
        r = run(["docker", "exec", name, "rcon-cli", *cmd], timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "RCON не ответил вовремя"
    return r.returncode == 0, mcping.clean((r.stdout or "") + (r.stderr or ""))


def players_now(name, status=None):
    """(онлайн, максимум, имена, список_полный). Сначала RCON, иначе образец из статуса сервера."""
    ok, out = rcon(name, "list", timeout=10)
    parsed = mcping.parse_list(out) if ok else None
    if parsed:
        return parsed[0], parsed[1], parsed[2], True
    if status:
        return status["online"], status["max"], status["sample"], len(status["sample"]) >= status["online"]
    return None


TPS_CMD = {}


def read_tps(name):
    order = [TPS_CMD[name]] if name in TPS_CMD else [("neoforge", "tps"), ("forge", "tps"), ("tick", "query")]
    for cmd in order:
        ok, out = rcon(name, *cmd, timeout=10)
        t = mcping.parse_tps(out) if ok else None
        if t:
            TPS_CMD[name] = cmd
            return t
    TPS_CMD.pop(name, None)
    return None


# ------------------------------------------------------------ файлы сервера

def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def server_props(ddir):
    props = {}
    try:
        with open(os.path.join(ddir, "server.properties"), encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, _, v = line.partition("=")
                    props[k.strip()] = v.strip()
    except OSError:
        pass
    return props


def world_dir(ddir, props):
    return os.path.join(ddir, props.get("level-name", "world"))


_SIZES = {}


def dir_size(path, ttl=900):
    """Размер папки в байтах (du), результат кешируется на 15 минут."""
    now, hit = time.time(), _SIZES.get(path)
    if hit and now - hit[0] < ttl:
        return hit[1]
    try:
        r = run(["du", "-sb", path], timeout=25)
        size = int(r.stdout.split()[0])
    except (subprocess.TimeoutExpired, ValueError, IndexError):
        size = hit[1] if hit else None
    _SIZES[path] = (now, size)
    return size


def mods_count(ddir):
    try:
        return len([f for f in os.listdir(os.path.join(ddir, "mods")) if f.endswith(".jar")])
    except OSError:
        return None


def crash_reports(ddir):
    d = os.path.join(ddir, "crash-reports")
    try:
        files = sorted(os.path.getmtime(os.path.join(d, f)) for f in os.listdir(d) if f.endswith(".txt"))
    except OSError:
        return 0, None
    return len(files), (files[-1] if files else None)


def listed_names(ddir, filename):
    return sorted((e.get("name", "?") for e in read_json(os.path.join(ddir, filename), []) or []
                   if isinstance(e, dict)), key=str.lower)


def banned(ddir):
    return [(e.get("name", "?"), e.get("reason", "")) for e in
            read_json(os.path.join(ddir, "banned-players.json"), []) or [] if isinstance(e, dict)]


def uuid_names(ddir):
    m = {}
    for fn in ("usercache.json", "whitelist.json", "ops.json", "banned-players.json"):
        for e in read_json(os.path.join(ddir, fn), []) or []:
            if isinstance(e, dict) and e.get("uuid") and e.get("name"):
                m[e["uuid"]] = e["name"]
    return m


def player_stats(ddir, props, uuid):
    world = world_dir(ddir, props)
    res = {"last_seen": None, "playtime_h": None, "deaths": None, "mob_kills": None,
           "walk_km": None, "advancements": None}
    try:
        res["last_seen"] = os.path.getmtime(os.path.join(world, "playerdata", uuid + ".dat"))
    except OSError:
        pass
    st = read_json(os.path.join(world, "stats", uuid + ".json"))
    if st:
        custom = (st.get("stats") or {}).get("minecraft:custom", {})
        ticks = custom.get("minecraft:play_time", custom.get("minecraft:play_one_minute"))
        if ticks is not None:
            res["playtime_h"] = ticks / 72000
        res["deaths"] = custom.get("minecraft:deaths")
        res["mob_kills"] = custom.get("minecraft:mob_kills")
        if custom.get("minecraft:walk_one_cm") is not None:
            res["walk_km"] = custom["minecraft:walk_one_cm"] / 100000
    adv_path = os.path.join(world, "advancements", uuid + ".json")
    try:
        if os.path.getsize(adv_path) < 5_000_000:
            adv = read_json(adv_path, {})
            res["advancements"] = sum(1 for k, v in adv.items()
                                      if isinstance(v, dict) and v.get("done") and "recipes/" not in k)
    except OSError:
        pass
    return res


def known_players(ddir, props):
    """Все игроки, которых знает сервер: [{name, uuid, last_seen, playtime_h, ...}], свежие первыми."""
    out = []
    for uuid, name in uuid_names(ddir).items():
        s = player_stats(ddir, props, uuid)
        if s["last_seen"] or s["playtime_h"] is not None:
            out.append({"name": name, "uuid": uuid, **s})
    return sorted(out, key=lambda p: p["last_seen"] or 0, reverse=True)


# ------------------------------------------------------------ история (БД)

def log_event(server, ts, kind, player="", detail=""):
    ex("INSERT INTO mc_events VALUES (?,?,?,?,?)", (int(ts), server, kind, player, detail))


def open_session(server, player, ts):
    if not q("SELECT 1 FROM mc_sessions WHERE server=? AND player=? AND left IS NULL", (server, player)):
        ex("INSERT INTO mc_sessions(server,player,joined) VALUES (?,?,?)", (server, player, int(ts)))


def close_session(server, player, ts):
    """Закрывает сессию, возвращает её длительность в секундах (или None)."""
    r = q("SELECT joined FROM mc_sessions WHERE server=? AND player=? AND left IS NULL", (server, player))
    if not r:
        return None
    ex("UPDATE mc_sessions SET left=? WHERE server=? AND player=? AND left IS NULL", (int(ts), server, player))
    return max(0, int(ts) - r[0][0])


def close_all_sessions(server, ts):
    ex("UPDATE mc_sessions SET left=? WHERE server=? AND left IS NULL", (int(ts), server))


def open_players(server):
    return [r[0] for r in q("SELECT player FROM mc_sessions WHERE server=? AND left IS NULL ORDER BY joined",
                            (server,))]


def today_stats(server):
    """(игроков за сегодня, пик одновременно, суммарное время игры в секундах)."""
    now = int(time.time())
    midnight = int(datetime.datetime.combine(datetime.date.today(), datetime.time()).timestamp())
    rows = q("SELECT player, joined, COALESCE(left, ?) FROM mc_sessions "
             "WHERE server=? AND COALESCE(left, ?) >= ?", (now, server, now, midnight))
    names, total, marks = set(), 0, []
    for player, joined, left in rows:
        joined = max(joined, midnight)
        names.add(player)
        total += max(0, left - joined)
        marks += [(joined, 1), (max(left, joined + 1), -1)]  # сессия короче секунды всё равно считается
    cur = peak = 0
    for _, delta in sorted(marks):  # при равных метках сначала выходы
        cur += delta
        peak = max(peak, cur)
    return len(names), peak, total


def player_history(server, player):
    """(суммарно секунд по сессиям, число сессий, последний вход)."""
    r = q("SELECT COALESCE(SUM(COALESCE(left, ?) - joined), 0), COUNT(*), MAX(joined) FROM mc_sessions "
          "WHERE server=? AND player=?", (int(time.time()), server, player))[0]
    return int(r[0] or 0), r[1], r[2]


def recent_events(server, kinds=None, limit=25):
    sql, params = "SELECT ts, kind, player, detail FROM mc_events WHERE server=?", [server]
    if kinds:
        sql += f" AND kind IN ({','.join('?' * len(kinds))})"
        params += list(kinds)
    return q(sql + " ORDER BY ts DESC, rowid DESC LIMIT ?", tuple(params) + (limit,))


# ------------------------------------------------------------ снимок состояния

def log_errors(name, tail=500):
    """(число ошибок в последних строках лога, последние три строки)."""
    try:
        r = run(["docker", "logs", "--tail", str(tail), name], timeout=25)
    except subprocess.TimeoutExpired:
        return 0, []
    lines = [mcping.clean(x) for x in ((r.stdout or "") + (r.stderr or "")).splitlines()]
    bad = [x for x in lines if MC_ERR_RE.search(x)]
    return len(bad), [x[-200:] for x in bad[-3:]]


def snapshot(name, quick=False):
    """Всё, что можно узнать о сервере. quick=True — только быстрые источники (для фонового опроса)."""
    c = next((x for x in dockerx.containers() if x["name"] == name), None)
    snap = {"name": name, "container": c, "running": bool(c and c["state"] == "running"),
            "info": None, "slp": None, "slp_error": "", "players": None, "tps": None}
    try:
        snap["info"] = dockerx.inspect(name)
    except Exception as e:
        snap["slp_error"] = str(e)[:80]
        return snap
    if not snap["running"]:
        return snap
    info = snap["info"]
    snap["uptime_from"] = started_at(info)
    host, port = address(info)
    try:
        snap["slp"] = mcping.slp(host, port, timeout=3 if quick else 5)
    except Exception as e:
        snap["slp_error"] = (str(e) or type(e).__name__)[:80]
    if snap["slp"]:
        snap["players"] = players_now(name, snap["slp"])
        snap["tps"] = read_tps(name)
    if quick:
        return snap
    snap["env"] = safe_env(info)
    snap["ddir"] = data_dir(info)
    if snap["ddir"]:
        ddir = snap["ddir"]
        props = server_props(ddir)
        snap["props"] = props
        snap["world_size"] = dir_size(world_dir(ddir, props))
        snap["mods"] = mods_count(ddir)
        snap["crash"] = crash_reports(ddir)
        try:
            snap["disk_free"] = shutil.disk_usage(ddir).free
        except OSError:
            pass
    snap["stats"] = dockerx.stats(name).get(name)
    snap["errors"] = log_errors(name)
    snap["today"] = today_stats(name)
    return snap


# ------------------------------------------------------------ управление

def save_world(name):
    ok, out = rcon(name, "save-all", "flush", timeout=120)
    return "💾 Мир сохранён" if ok else f"❌ {esc(out[:200] or 'не удалось сохранить')}"


def say(name, text):
    text = " ".join(text.split())[:200]
    if not text:
        return "Напиши текст сообщения."
    ok, out = rcon(name, "say", text)
    return "📣 Отправлено игрокам" if ok else f"❌ {esc(out[:200])}"


def kick(name, player, reason="Кик из Telegram"):
    if not NAME_RE.match(player):
        return "❌ Недопустимое имя игрока"
    ok, out = rcon(name, "kick", player, reason)
    return f"🥾 {esc(out[:200] or 'Готово')}" if ok else f"❌ {esc(out[:200])}"


def whitelist(name, op, player):
    if op not in ("add", "remove") or not NAME_RE.match(player):
        return "❌ Недопустимое имя игрока"
    ok, out = rcon(name, "whitelist", op, player)
    return ("✅ " if ok else "❌ ") + esc(out[:200] or "Готово")


def rcon_text(name, text):
    ok, out = rcon(name, *text.split(), timeout=30)
    shown = out[-1500:] or ("(пустой ответ)" if ok else "ошибка")
    return f"{'⌨️' if ok else '❌'} <code>{esc(text[:100])}</code>\n<pre>{esc(shown)}</pre>"


def ensure_monitor(name):
    info = dockerx.inspect(name)
    host, port = address(info)
    target = f"{host}:{port}"
    if q("SELECT 1 FROM monitors WHERE kind='mc' AND target=?", (target,)):
        return "🔔 Монитор уже есть (раздел «Мониторинг»)"
    ex("INSERT INTO monitors(name,kind,target,link) VALUES (?,?,?,?)", (f"Minecraft {name}", "mc", target, ""))
    return "🔔 Монитор добавлен: бот напишет, если сервер перестанет отвечать"


# ------------------------------------------------------------ фоновый наблюдатель

_DDIR = {}


def ddir_of(name, ttl=600):
    """Папка данных сервера на хосте (кешируется, чтобы не вызывать docker inspect каждый опрос)."""
    now, hit = time.time(), _DDIR.get(name)
    if hit and now - hit[0] < ttl:
        return hit[1]
    try:
        ddir = data_dir(dockerx.inspect(name))
    except Exception:
        ddir = None
    _DDIR[name] = (now, ddir)
    return ddir


def known_names(name):
    names = {r[0] for r in q("SELECT DISTINCT player FROM mc_sessions WHERE server=?", (name,))}
    names |= set(CACHE.get(name, {}).get("names", []))
    ddir = ddir_of(name)
    if ddir:
        names |= set(uuid_names(ddir).values())
    return names


def handle_event(name, ts, kind, player, detail):
    quiet = time.time() - ts > 180  # событие из прошлого (бот был выключен) — без уведомления
    if kind == "join":
        open_session(name, player, ts)
        log_event(name, ts, kind, player)
        if MC_NOTIFY_JOIN and not quiet:
            send(f"🟢 <b>{esc(player)}</b> зашёл на <b>{esc(name)}</b> · онлайн {len(open_players(name))}",
                 silent=True)
    elif kind == "leave":
        spent = close_session(name, player, ts)
        log_event(name, ts, kind, player, str(spent or ""))
        if MC_NOTIFY_JOIN and not quiet:
            send(f"⚪ <b>{esc(player)}</b> вышел с <b>{esc(name)}</b>"
                 + (f" · играл {dur(spent)}" if spent else "") + f" · онлайн {len(open_players(name))}",
                 silent=True)
    elif kind == "start":
        log_event(name, ts, kind, "", detail)
        if not quiet:
            send(f"🟢 Сервер <b>{esc(name)}</b> запущен за {esc(detail)} с")
    elif kind == "stop":
        close_all_sessions(name, ts)
        log_event(name, ts, kind)
    elif kind == "death":
        log_event(name, ts, kind, player, detail)
        if MC_NOTIFY_DEATH and not quiet:
            send(f"💀 <b>{esc(player)}</b> {esc(detail)}", silent=True)
    elif kind == "adv":
        log_event(name, ts, kind, player, detail)
        if MC_NOTIFY_ADV and not quiet:
            send(f"🏆 <b>{esc(player)}</b>: {esc(detail)}", silent=True)
    elif kind == "chat" and MC_LOG_CHAT:
        log_event(name, ts, kind, player, detail[:300])


def process_logs(name):
    """Читает новые строки лога контейнера и превращает их в события."""
    key = f"mc_last:{name}"
    last = get_setting(key)
    if last is None:  # первый запуск: историю не разбираем
        set_setting(key, int(time.time() * 1e9))
        return
    last = int(last)
    since = max(last // 1_000_000_000 - 1, int(time.time()) - 6 * 3600)
    stamp = datetime.datetime.fromtimestamp(since, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    r = run(["docker", "logs", "--timestamps", "--since", stamp, name], timeout=40)
    known, newest, fresh = known_names(name), last, []
    for line in ((r.stdout or "") + "\n" + (r.stderr or "")).splitlines():
        ts, rest = mcping.split_docker_ts(line)
        if ts is not None and ts > last:
            newest = max(newest, ts)
            fresh.append((ts, rest))

    def parse(names):
        return [(ts / 1e9,) + ev for ts, rest in fresh if (ev := mcping.parse_event(rest, names))]
    events = parse(known)
    joined = {e[2] for e in events if e[1] == "join"} - known
    if joined:  # игрок зашёл впервые и сразу умер в этой же порции лога — повторный разбор с его именем
        events = parse(known | joined)
    for ts, kind, player, detail in sorted(events, key=lambda e: e[0]):
        handle_event(name, ts, kind, player, detail)
    if newest > last:
        set_setting(key, newest)


def reconcile(name, players):
    """Подгоняет открытые сессии под фактический список игроков онлайн."""
    if not players:
        return
    online, _max, names, complete = players
    now, have = time.time(), set(open_players(name))
    for p in set(names) - have:
        open_session(name, p, now)
        log_event(name, now, "join", p, "найден при опросе")
    if complete:
        for p in have - set(names):
            close_session(name, p, now)


def poll(name, state, cycle):
    st = STATE.setdefault(name, {"running": None, "fails": 0, "alerted": False, "low": 0})
    if state != "running":
        if st["running"]:
            close_all_sessions(name, time.time())
        st.update(running=False, fails=0, alerted=False, low=0)
        CACHE[name] = {"ts": time.time(), "running": False}
        return
    st["running"] = True
    process_logs(name)
    snap = snapshot(name, quick=True)
    slp, players, tps = snap["slp"], snap["players"], snap["tps"]
    if slp:
        reconcile(name, players)
        if st["alerted"]:
            send(f"🟢 Сервер <b>{esc(name)}</b> снова отвечает")
        st.update(fails=0, alerted=False)
    else:
        st["fails"] += 1
        up = time.time() - (snap.get("uptime_from") or time.time())
        if st["fails"] >= 3 and up > 600 and not st["alerted"]:
            st["alerted"] = True
            send(f"🟡 Сервер <b>{esc(name)}</b> работает, но не отвечает на статус: "
                 f"{esc(snap['slp_error'])}\nВозможны зависание или сильные лаги.",
                 {"inline_keyboard": [[{"text": "🎮 Открыть", "callback_data": f"s:mc:{name}"}]]})
    if tps:
        st["low"] = st["low"] + 1 if tps["tps"] < MC_TPS_WARN else 0
        if st["low"] >= 3:
            alert(f"mc-tps:{name}", f"🐢 <b>{esc(name)}</b>: TPS {tps['tps']:.1f}, тик {tps['mspt']:.0f} мс. "
                                    f"Сервер тормозит.", cooldown=1800)
    CACHE[name] = {"ts": time.time(), "running": True, "slp_ok": bool(slp),
                   "online": (players[0] if players else (slp or {}).get("online", 0)),
                   "max": (players[1] if players else (slp or {}).get("max", 0)),
                   "names": players[2] if players else [], "tps": tps["tps"] if tps else None,
                   "latency": (slp or {}).get("latency_ms")}


def mc_watch():
    time.sleep(20)  # дать боту и серверу подняться
    cycle, last_clean = 0, 0
    while True:
        try:
            ss = servers()
            CACHE["_servers"] = [c["name"] for c in ss]
            for c in ss:
                poll(c["name"], c["state"], cycle)
            if time.time() - last_clean > 86400:
                ex("DELETE FROM mc_events WHERE ts < ?", (int(time.time()) - 90 * 86400,))
                ex("DELETE FROM mc_sessions WHERE left IS NOT NULL AND left < ?", (int(time.time()) - 365 * 86400,))
                last_clean = time.time()
        except Exception as e:
            print("mc_watch error:", e)
        cycle += 1
        time.sleep(MC_POLL)


def summary_line():
    """Строка для «Главной» из кеша, без обращений к серверу."""
    parts = []
    for n in (CACHE.get("_servers") or [])[:2]:
        c = CACHE.get(n)
        if not c:
            continue
        if not c.get("running"):
            parts.append(f"{esc(n)}: ⚪ выключен")
        elif c.get("slp_ok"):
            parts.append(f"{esc(n)}: {c['online']}/{c['max']} онлайн"
                         + (f" · TPS {c['tps']:.0f}" if c.get("tps") is not None else ""))
        else:
            parts.append(f"{esc(n)}: 🟡 запускается")
    return "🎮 " + " · ".join(parts) if parts else ""
