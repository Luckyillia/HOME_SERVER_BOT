"""Экраны, кнопки и команды для Minecraft-сервера. Данные берутся из minecraft.py."""
import time

from . import backups, dockerx, minecraft, panel
from .kb import B, rows_of
from .util import ago, dur, esc, fmt_ts, hb

NOT_FOUND = ("🎮 <b>Minecraft</b>\n\nНе нашёл контейнер с сервером. Бот ищет образ "
             "<code>itzg/minecraft-server</code>; имя можно задать вручную: "
             "<code>MC_CONTAINER=имя</code> в <code>~/tgbot/.env</code>.")
DIFF = {"0": "мирный", "peaceful": "мирный", "1": "лёгкий", "easy": "лёгкий", "2": "нормальный",
        "normal": "нормальный", "3": "сложный", "hard": "сложный"}
MODES = {"survival": "выживание", "creative": "творческий", "adventure": "приключение",
         "spectator": "наблюдатель"}
PROPS = (("motd", "MOTD"), ("max-players", "Максимум игроков"), ("difficulty", "Сложность"),
         ("gamemode", "Режим"), ("pvp", "PvP"), ("view-distance", "Дальность прорисовки"),
         ("simulation-distance", "Дальность симуляции"), ("online-mode", "Лицензионный вход"),
         ("white-list", "Whitelist"), ("enforce-whitelist", "Принудительный whitelist"),
         ("level-name", "Папка мира"), ("server-port", "Порт"), ("spawn-protection", "Защита спавна"),
         ("allow-flight", "Полёт разрешён"), ("enable-command-block", "Командные блоки"))
KIND_FILTERS = {"all": ("Все", None), "join": ("Входы", ("join", "leave")), "death": ("Смерти", ("death",)),
                "adv": ("Достижения", ("adv",)), "chat": ("Чат", ("chat",))}


def _find(arg):
    name = (arg or "").split(",")[0]
    return minecraft.pick(name)


def _badge(snap):
    c = snap["container"]
    if not snap["running"]:
        return ("⚪", "выключен") if c and dockerx.health(c) == "off" else ("🔴", "остановлен")
    if snap["slp"]:
        return "🟢", "онлайн"
    up = time.time() - (snap.get("uptime_from") or time.time())
    return ("🟡", "запускается") if up < 600 else ("🟡", "не отвечает")


def _tps_icon(tps):
    return "🟢" if tps >= 18 else "🟡" if tps >= 15 else "🔴"


def _chooser(current):
    names = [c["name"] for c in minecraft.servers()]
    if len(names) < 2:
        return []
    return [[B(("• " if n == current else "") + n, f"s:mc:{n}") for n in names]]


# ------------------------------------------------------------ экран «Minecraft»

def s_mc(arg):
    c = _find(arg)
    if not c:
        return NOT_FOUND, []
    name = c["name"]
    snap = minecraft.snapshot(name)
    mark, label = _badge(snap)
    lines = [f"🎮 <b>{esc(name)}</b> {mark} {label}"]
    slp, pl, tps = snap["slp"], snap["players"], snap["tps"]
    if slp:
        if slp["motd"]:
            lines.append(f"<i>{esc(slp['motd'][:120])}</i>")
        lines.append(f"Версия: {esc(slp['version'])}")
    if not snap["running"]:
        info = snap["info"] or {}
        st = info.get("State", {})
        if st.get("Status") == "exited":
            lines.append(f"Код выхода: {st.get('ExitCode')}" + (" (нехватка памяти)" if st.get("OOMKilled") else ""))
    if pl or slp:
        online, mx, names = (pl[0], pl[1], pl[2]) if pl else (slp["online"], slp["max"], slp["sample"])
        lines.append(f"\n👥 Игроки: <b>{online}/{mx}</b>" + (": " + esc(", ".join(names[:15])) if names else ""))
    if slp:
        lines.append(f"📶 Пинг: {slp['latency_ms']} мс")
    if tps:
        lines.append(f"{_tps_icon(tps['tps'])} TPS <b>{tps['tps']:.1f}</b> · тик {tps['mspt']:.1f} мс")
    if snap.get("uptime_from"):
        lines.append(f"⏱ Работает: {dur(time.time() - snap['uptime_from'])}")
    s = snap.get("stats")
    if s:
        mem = s["MemUsage"].split("/")[0].strip()
        limit = (snap.get("env") or {}).get("MAX_MEMORY") or (snap.get("env") or {}).get("MEMORY")
        lines.append(f"🧠 RAM {esc(mem)}" + (f" (Java до {esc(limit)})" if limit else "")
                     + f" · CPU {esc(s['CPUPerc'])}")
    extra = []
    if snap.get("world_size"):
        extra.append(f"💾 Мир {hb(snap['world_size'])}")
    if snap.get("disk_free"):
        extra.append(f"свободно на диске {hb(snap['disk_free'])}")
    if extra:
        lines.append(" · ".join(extra))
    mods = snap.get("mods") or (slp or {}).get("mods")
    if mods:
        lines.append(f"🧩 Модов: {mods}")
    env = snap.get("env") or {}
    pack = " · ".join(filter(None, [env.get("CF_SLUG"), f"файл {env['CF_FILE_ID']}" if env.get("CF_FILE_ID") else "",
                                    env.get("TYPE"), env.get("VERSION")]))
    if pack:
        lines.append(f"📦 Сборка: {esc(pack)}")
    if snap.get("errors") is not None:
        n_err, _ = snap["errors"]
        lines.append(f"{'🟢' if not n_err else '⚠️'} Ошибок в логе (500 строк): {n_err}")
    crash = snap.get("crash")
    if crash and crash[0]:
        lines.append(f"💥 Краш-отчётов: {crash[0]} (последний {fmt_ts(crash[1])})")
    if snap.get("today"):
        n, peak, total = snap["today"]
        lines.append(f"\n📈 Сегодня: игроков {n}, пик {peak}, суммарно {dur(total)}")
    try:
        bl = backups.summary_line()
    except Exception:
        bl = ""
    if bl:
        lines.append(bl)
    if snap["running"] and not snap.get("ddir"):
        lines.append("\nℹ️ Папка /data не видна боту — настройки, мир и моды недоступны. "
                     "Смонтируй её как <code>./data:/data</code> или задай <code>MC_DATA_DIR</code>.")
    rows = _chooser(name)
    rows.append([B("👥 Игроки", f"s:mcp:{name}"), B("📜 События", f"s:mcl:{name},all"),
                 B("⚙️ Настройки", f"s:mcs:{name}")])
    if snap["running"]:
        rows.append([B("💾 Сохранить мир", f"x:mcsave:{name}"), B("📣 Сказать", f"x:mcsay:{name}"),
                     B("⌨️ Команда", f"x:mcc:{name}")])
        rows.append([B("⏹ Стоп", f"x:mcA:stop:{name}"), B("🔄 Рестарт", f"x:mcA:restart:{name}")])
    else:
        rows.append([B("▶️ Старт", f"x:mcA:start:{name}")])
    rows.append([B("📦 Бэкапы", f"s:mcb:{name}"), B("🔔 Следить", f"x:mcmon:{name}")])
    rows.append([B("📜 Логи", f"s:lg:{name},25,"), B("📡 Live", f"x:live:{name}"),
                 B("🐳 Контейнер", f"s:c:{name}")])
    return "\n".join(lines), rows


# ------------------------------------------------------------ игроки

def s_players(arg):
    c = _find(arg)
    if not c:
        return NOT_FOUND, []
    name = c["name"]
    snap = minecraft.snapshot(name, quick=True)
    pl = snap["players"] or ((snap["slp"]["online"], snap["slp"]["max"], snap["slp"]["sample"], False)
                             if snap["slp"] else None)
    online = pl[2] if pl else []
    lines = [f"👥 <b>Игроки · {esc(name)}</b>", ""]
    if not snap["running"]:
        lines.append("Сервер выключен.")
    elif pl:
        lines.append(f"🟢 Онлайн <b>{pl[0]}/{pl[1]}</b>" + (": " + esc(", ".join(online)) if online else ""))
    known = []
    ddir = minecraft.data_dir(snap["info"] or {})
    if ddir:
        known = minecraft.known_players(ddir, minecraft.server_props(ddir))
        lines += ["", "<b>Известные игроки</b>"]
        for p in known[:15]:
            bits = ["🟢 сейчас в игре" if p["name"] in online else f"был {ago(p['last_seen'])}"]
            if p["playtime_h"] is not None:
                bits.append(f"{p['playtime_h']:.1f} ч")
            if p["deaths"]:
                bits.append(f"💀 {p['deaths']}")
            if p["advancements"]:
                bits.append(f"🏆 {p['advancements']}")
            lines.append(f"• <b>{esc(p['name'])}</b> — " + " · ".join(bits))
        if not known:
            lines.append("Пока никого.")
    else:
        lines.append("\nℹ️ Список известных игроков доступен, если папка /data видна боту.")
    names = list(dict.fromkeys(online + [p["name"] for p in known]))[:12]
    rows = rows_of([B(("🟢 " if n in online else "") + n, f"s:mcpl:{name},{n}") for n in names], 3)
    rows.append([B("➕ Whitelist", f"x:mcwa:{name}"), B("📋 Списки", f"s:mcw:{name}"),
                 B("🎮 Сервер", f"s:mc:{name}")])
    return "\n".join(lines), rows


def s_player(arg):
    parts = arg.split(",")
    c = _find(arg)
    if not c or len(parts) < 2:
        return NOT_FOUND, []
    name, player = c["name"], parts[1]
    snap = minecraft.snapshot(name, quick=True)
    online = (snap["players"][2] if snap["players"] else (snap["slp"] or {}).get("sample", []))
    is_online = player in online
    lines = [f"👤 <b>{esc(player)}</b> · {esc(name)}", ""]
    spent, sessions, last_join = minecraft.player_history(name, player)
    ddir = minecraft.data_dir(snap["info"] or {})
    stats, wl, ops, bans = None, None, None, None
    if ddir:
        props = minecraft.server_props(ddir)
        uuid = next((u for u, n in minecraft.uuid_names(ddir).items() if n == player), None)
        stats = minecraft.player_stats(ddir, props, uuid) if uuid else None
        wl = player in minecraft.listed_names(ddir, "whitelist.json")
        ops = player in minecraft.listed_names(ddir, "ops.json")
        bans = player in [b[0] for b in minecraft.banned(ddir)]
    if is_online:
        lines.append("Статус: 🟢 в игре" + (f" (с {fmt_ts(last_join)})" if last_join else ""))
    else:
        seen = (stats or {}).get("last_seen") or last_join
        lines.append("Статус: ⚪ не в сети" + (f" · был {ago(seen)}" if seen else ""))
    if stats and stats["playtime_h"] is not None:
        lines.append(f"🕒 Время игры: {stats['playtime_h']:.1f} ч (по статистике сервера)")
    if sessions:
        lines.append(f"📒 По данным бота: {dur(spent)} за {sessions} сесс.")
    if stats:
        extra = [f"💀 смертей {stats['deaths']}" if stats["deaths"] is not None else "",
                 f"⚔️ мобов убито {stats['mob_kills']}" if stats["mob_kills"] is not None else "",
                 f"🥾 пройдено {stats['walk_km']:.1f} км" if stats["walk_km"] is not None else "",
                 f"🏆 достижений {stats['advancements']}" if stats["advancements"] is not None else ""]
        extra = [x for x in extra if x]
        if extra:
            lines.append(" · ".join(extra))
    flags = [f"Whitelist: {'✅' if wl else '❌'}" if wl is not None else "",
             f"Оператор: {'да' if ops else 'нет'}" if ops is not None else "",
             "🚫 в бане" if bans else ""]
    flags = [x for x in flags if x]
    if flags:
        lines.append(" · ".join(flags))
    if not (stats or sessions):
        lines.append("Данных об игроке пока нет.")
    rows = []
    if is_online:
        rows.append([B("🥾 Кик", f"x:mck:{name},{player}")])
    if wl is True:
        rows.append([B("➖ Убрать из whitelist", f"x:mcwr:{name},{player}")])
    elif wl is False:
        rows.append([B("➕ В whitelist", f"x:mcwadd:{name},{player}")])
    rows.append([B("👥 Игроки", f"s:mcp:{name}")])
    return "\n".join(lines), rows


# ------------------------------------------------------------ события

def _event_line(ts, kind, player, detail):
    t, p, d = fmt_ts(ts), esc(player), esc(detail)
    if kind == "join":
        return f"{t} 🟢 {p} зашёл" + (f" <i>({d})</i>" if detail else "")
    if kind == "leave":
        return f"{t} ⚪ {p} вышел" + (f" ({dur(int(detail))})" if detail.isdigit() and int(detail) else "")
    return {"death": f"{t} 💀 {p} {d}", "adv": f"{t} 🏆 {p}: {d}", "chat": f"{t} 💬 {p}: {d}",
            "start": f"{t} 🚀 сервер запущен за {d} с", "stop": f"{t} ⏹ сервер остановлен"}.get(kind, f"{t} {kind}")


def s_events(arg):
    c = _find(arg)
    if not c:
        return NOT_FOUND, []
    name = c["name"]
    parts = arg.split(",")
    kind = parts[1] if len(parts) > 1 and parts[1] in KIND_FILTERS else "all"
    events = minecraft.recent_events(name, KIND_FILTERS[kind][1], 25)
    lines = [f"📜 <b>События · {esc(name)}</b> · {KIND_FILTERS[kind][0]}", ""]
    lines += [_event_line(*e) for e in reversed(events)] or ["Пока ничего нет. События появятся, когда игроки зайдут на сервер."]
    rows = [[B(("• " if k == kind else "") + label, f"s:mcl:{name},{k}") for k, (label, _) in KIND_FILTERS.items()]]
    rows.append([B("🎮 Сервер", f"s:mc:{name}")])
    return "\n".join(lines), rows


# ------------------------------------------------------------ настройки и списки

def s_settings(arg):
    c = _find(arg)
    if not c:
        return NOT_FOUND, []
    name = c["name"]
    snap = minecraft.snapshot(name, quick=True)
    info = snap["info"] or {}
    lines = [f"⚙️ <b>Настройки · {esc(name)}</b>", f"<code>{esc(c['image'])}</code>", ""]
    ddir = minecraft.data_dir(info)
    if ddir:
        props = minecraft.server_props(ddir)
        for key, label in PROPS:
            if key in props and props[key] != "":
                val = {"difficulty": DIFF, "gamemode": MODES}.get(key, {}).get(props[key], props[key])
                lines.append(f"{label}: <code>{esc(val[:80])}</code>")
    else:
        lines.append("ℹ️ Папка /data не видна боту, поэтому server.properties показать нельзя.")
    env = minecraft.safe_env(info)
    if env:
        lines += ["", "<b>Переменные контейнера</b>"] + [f"{esc(k)}=<code>{esc(v[:60])}</code>" for k, v in env.items()]
    host = info.get("HostConfig", {})
    stop_t = (info.get("Config") or {}).get("StopTimeout")
    lines += ["", f"Политика перезапуска: {esc((host.get('RestartPolicy') or {}).get('Name') or 'no')}",
              f"Время на остановку: {stop_t or 10} с" + (" ⚠️ мало для большого мира" if (stop_t or 10) < 60 else "")]
    if (stop_t or 10) < 60:
        lines.append("Добавь в compose <code>stop_grace_period: 120s</code> (бот при остановке сам ждёт до 3 минут).")
    return "\n".join(lines), [[B("📋 Whitelist и баны", f"s:mcw:{name}"), B("🎮 Сервер", f"s:mc:{name}")]]


def s_lists(arg):
    c = _find(arg)
    if not c:
        return NOT_FOUND, []
    name = c["name"]
    snap = minecraft.snapshot(name, quick=True)
    ddir = minecraft.data_dir(snap["info"] or {})
    lines = [f"📋 <b>Списки · {esc(name)}</b>", ""]
    wl = []
    if ddir:
        wl = minecraft.listed_names(ddir, "whitelist.json")
        ops = minecraft.listed_names(ddir, "ops.json")
        bans = minecraft.banned(ddir)
        lines.append(f"✅ Whitelist ({len(wl)}): " + (esc(", ".join(wl)) if wl else "пусто"))
        lines.append(f"👑 Операторы ({len(ops)}): " + (esc(", ".join(ops)) if ops else "нет"))
        lines.append(f"🚫 Баны ({len(bans)}): " + (esc(", ".join(f"{n}" + (f" ({r})" if r and r != "Banned by an operator." else "")
                                                                  for n, r in bans)) if bans else "нет"))
    elif snap["running"]:
        ok, out = minecraft.rcon(name, "whitelist", "list")
        wl = minecraft.mcping.parse_names(out) if ok else []
        lines.append(f"✅ Whitelist ({len(wl)}): " + (esc(", ".join(wl)) if wl else "пусто"))
        lines.append("\nℹ️ Операторы и баны видны, если папка /data доступна боту.")
    else:
        lines.append("Сервер выключен, а папка /data не видна боту.")
    rows = rows_of([B(f"➖ {n}", f"x:mcwr:{name},{n}") for n in wl[:12]], 2)
    rows.append([B("➕ Добавить в whitelist", f"x:mcwa:{name}"), B("🎮 Сервер", f"s:mc:{name}")])
    return "\n".join(lines), rows


def s_backups(arg):
    c = _find(arg)
    name = c["name"] if c else ""
    back = [[B("🎮 Сервер", f"s:mc:{name}")]] if name else []
    if not backups.container():
        return f"📦 <b>Бэкапы мира</b>\n\n{backups.SETUP_HELP}", back
    try:
        snaps = backups.snapshots(ttl=0)
    except Exception as e:
        return f"📦 <b>Бэкапы мира</b>\n\n⚠️ restic не отвечает: {esc(str(e)[:200])}", back
    lines = ["📦 <b>Бэкапы мира</b>", "", f"Копий: <b>{len(snaps)}</b> · в хранилище {backups.size_text(backups.repo_size())}"]
    if snaps:
        stale = time.time() - snaps[0]["_ts"] > backups.BACKUP_STALE_HOURS * 3600
        lines.append(f"{'🟡' if stale else '🟢'} Последняя: {ago(snaps[0]['_ts'])} ({fmt_ts(snaps[0]['_ts'])})")
        if stale:
            lines.append("<i>Копии могут ждать игроков (пока на сервере пусто, они не делаются).</i>")
        lines += ["", "<b>Последние копии</b>"]
        for s in snaps[:8]:
            added = (s.get("summary") or {}).get("data_added_packed")
            lines.append(f"• {fmt_ts(s['_ts'])} · <code>{esc(s['short_id'])}</code>" + (f" · +{hb(added)}" if added else ""))
    else:
        lines.append("Копий пока нет. Первую можно сделать кнопкой ниже.")
    rows = [[B("📦 Создать копию сейчас", f"x:mcbnow:{name}"), B("🧹 Очистка", f"s:mcbc:{name}")]]
    rows += rows_of([B(f"{fmt_ts(s['_ts'])} · {s['short_id'][:6]}", f"s:mcbs:{name},{s['short_id']}")
                     for s in snaps[:8]], 2)
    return "\n".join(lines), rows + back


def s_backup_snapshot(arg):
    server, _, sid = arg.partition(",")
    back = [[B("⬅ К списку", f"s:mcb:{server}")]]
    try:
        snap = backups.find(sid)
    except Exception as e:
        return f"⚠️ restic не отвечает: {esc(str(e)[:200])}", back
    if not snap:
        return "❌ Копия не найдена: возможно, restic уже удалил её по правилам хранения.", back
    summary = snap.get("summary") or {}
    lines = [f"📦 <b>Копия {esc(snap['short_id'])}</b>", "",
             f"Время: {fmt_ts(snap['_ts'])} ({ago(snap['_ts'])})",
             f"Что сохранено: <code>{esc(', '.join(snap.get('paths', [])))}</code>"]
    if snap.get("tags"):
        lines.append(f"Метки: {esc(', '.join(snap['tags']))}")
    if summary.get("total_bytes_processed"):
        lines.append(f"Размер данных: {hb(summary['total_bytes_processed'])}"
                     + (f" · новых в этой копии {hb(summary['data_added_packed'])}" if summary.get("data_added_packed") else ""))
    lines.append("\nДостать файлы можно, не трогая живой мир: они попадут в папку <code>mc-restore</code>, "
                 "а бот покажет готовые команды замены.")
    rows = [[B("📤 Достать мир целиком", f"x:mcbx:{server},{snap['short_id']}")],
            [B("🗺 Достать район по координатам", f"x:mcbr:{server},{snap['short_id']}")],
            [B("🗑 Удалить эту копию", f"x:mcbd:{server},{snap['short_id']}")]]
    return "\n".join(lines), rows + back


def _mode_args(mode):
    """'rules' → правила хранения, '7' → копии старше 7 дней. None — непонятный режим."""
    if mode == "rules":
        return backups.with_safety(backups.retention()[0])
    if mode.isdigit() and 1 <= int(mode) <= 365:
        return backups.age_policy(int(mode))
    return None


def s_cleanup(arg):
    c = _find(arg)
    name = c["name"] if c else ""
    back = [[B("⬅ К копиям", f"s:mcb:{name}")]]
    if not backups.container():
        return f"🧹 <b>Очистка копий</b>\n\n{backups.SETUP_HELP}", back
    try:
        snaps = backups.snapshots(ttl=0)
        args, source = backups.retention()
        remove, keep = backups.forget_plan(backups.with_safety(args))
    except Exception as e:
        return f"🧹 <b>Очистка копий</b>\n\n⚠️ {esc(str(e)[:200])}", back
    auto = backups.autoprune_enabled()
    lines = ["🧹 <b>Очистка копий</b>", "", f"Копий: <b>{len(snaps)}</b> · в хранилище {backups.size_text(backups.repo_size())}",
             f"Правила хранения ({source}):", f"<code>{esc(' '.join(args))}</code>",
             "Три самые новые копии не удаляются никогда.", ""]
    if remove:
        lines.append(f"По правилам можно удалить: <b>{len(remove)}</b> (самая старая от {fmt_ts(remove[0]['_ts'])}), "
                     f"останется {len(keep)}.")
    else:
        lines.append("По правилам удалять нечего: все копии нужны.")
    lines.append(f"\n🤖 Автоочистка раз в сутки в {backups.BACKUP_PRUNE_HOUR}:00: "
                 + ("🟢 включена" if auto else "⚪ выключена"))
    rows = [[B(f"🧹 Применить правила ({len(remove)})", f"x:mcbc:{name},rules")]] if remove else []
    rows.append([B("🗓 Старше 7 дн", f"x:mcbc:{name},7"), B("14 дн", f"x:mcbc:{name},14"),
                 B("30 дн", f"x:mcbc:{name},30")])
    rows.append([B("🤖 Автоочистка: " + ("выключить" if auto else "включить"), f"x:mcba:{name}")])
    return "\n".join(lines), rows + back


SCREENS = {"mcbc": s_cleanup, "mcb": s_backups, "mcbs": s_backup_snapshot, "mc": s_mc, "mcp": s_players, "mcpl": s_player, "mcl": s_events, "mcs": s_settings, "mcw": s_lists}

# ------------------------------------------------------------ действия (кнопки x:...)

VERBS = {"start": "запустить", "stop": "остановить (мир сохранится, ждём до 3 минут)",
         "restart": "перезапустить (мир сохранится, ждём до 3 минут)"}
ASK_PROMPTS = {"mcbreg": "🗺 Отправь X и Z любого блока района и при желании измерение, например "
                        "<code>-1200 350</code> или <code>40 -80 nether</code> (или /cancel)",
               "mcsay": "📣 Отправь сообщение для игроков (или /cancel)",
               "mcc": "⌨️ Отправь RCON-команду без слэша, например <code>list</code> (или /cancel)",
               "mcwa": "➕ Отправь ник игрока для whitelist (или /cancel)"}


def action(p):
    """Обрабатывает кнопку x:<p[0]>:... Возвращает инструкцию для ui или None, если кнопка не наша.

    ("screen", экран, аргумент, префикс) | ("text", текст, разметка) | ("ask", вид, имя_сервера)
    """
    cmd = p[0]
    arg = p[1] if len(p) > 1 else ""
    if (cmd in ("mck", "mcky", "mcwr", "mcwadd", "mcbx", "mcbr", "mcbc", "mcbcy", "mcbd", "mcbdy") and "," not in arg) or (cmd in ("mcA", "mcY") and len(p) < 3):
        return "text", "❌ Эта кнопка устарела. Открой раздел заново.", None
    if cmd == "mcsave":
        panel.put_text("⏳ Сохраняю мир…")
        return "screen", "mc", arg, minecraft.save_world(arg)
    if cmd == "mcA":  # подтверждение старта/остановки/перезапуска
        act, name = p[1], p[2]
        return "text", f"❓ Сервер <b>{esc(name)}</b>: {VERBS[act]}?", {"inline_keyboard": [[
            B("✅ Да", f"x:mcY:{act}:{name}"), B("✖ Отмена", f"s:mc:{name}")]]}
    if cmd == "mcY":
        act, name = p[1], p[2]
        panel.put_text(f"⏳ {esc(name)}: выполняю… сохранение мира может занять до пары минут")
        res = dockerx.container_action(name, act)
        time.sleep(3)
        return "screen", "mc", name, res
    if cmd in ("mcsay", "mcc", "mcwa"):
        return "ask", cmd, arg
    if cmd == "mck":
        name, player = arg.split(",", 1)
        return "text", f"❓ Выгнать <b>{esc(player)}</b> с сервера?", {"inline_keyboard": [[
            B("✅ Кик", f"x:mcky:{arg}"), B("✖ Отмена", f"s:mcpl:{arg}")]]}
    if cmd == "mcky":
        name, player = arg.split(",", 1)
        return "screen", "mcp", name, minecraft.kick(name, player)
    if cmd == "mcwr":
        name, player = arg.split(",", 1)
        return "screen", "mcw", name, minecraft.whitelist(name, "remove", player)
    if cmd == "mcwadd":
        name, player = arg.split(",", 1)
        return "screen", "mcpl", arg, minecraft.whitelist(name, "add", player)
    if cmd == "mcbnow":
        panel.put_text("⏳ Делаю копию мира… это может занять несколько минут")
        ok, msg = backups.backup_now()
        return "screen", "mcb", arg, ("✅ Копия сделана" if ok else f"❌ {esc(msg or 'не удалось сделать копию')}")
    if cmd == "mcbx":
        panel.put_text("⏳ Достаю мир из копии…")
        return "text", backups.extract_world_text(*arg.split(",", 1)), {"inline_keyboard": [[
            B("⬅ К копии", f"s:mcbs:{arg}")]]}
    if cmd == "mcbr":
        return "ask", "mcbreg", arg
    if cmd in ("mcbc", "mcbcy"):  # очистка: сначала подтверждение, потом удаление
        name, mode = arg.split(",", 1)
        args = _mode_args(mode)
        if args is None:
            return "text", "❌ Непонятный режим очистки.", {"inline_keyboard": [[B("⬅ Назад", f"s:mcbc:{name}")]]}
        try:
            remove, keep = backups.forget_plan(args)
            if cmd == "mcbc":
                if not remove:
                    return "screen", "mcbc", name, "Удалять нечего: под это правило ничего не попадает."
                return "text", (f"❓ Удалить <b>{len(remove)}</b> копий (от {fmt_ts(remove[0]['_ts'])} до "
                                f"{fmt_ts(remove[-1]['_ts'])})? Останется {len(keep)}, три самые новые остаются в любом "
                                "случае.\nЭто нельзя отменить."), {"inline_keyboard": [[
                                    B(f"✅ Удалить {len(remove)}", f"x:mcbcy:{arg}"), B("✖ Отмена", f"s:mcbc:{name}")]]}
            panel.put_text("⏳ Удаляю старые копии и освобождаю место…")
            n, freed = backups.prune(args)
        except backups.BackupError as e:
            return "screen", "mcbc", name, f"❌ {esc(str(e))}"
        return "screen", "mcbc", name, f"✅ Удалено копий: {n}" + (f", освобождено {hb(freed)}" if freed and freed > 0 else "")
    if cmd == "mcba":
        on = not backups.autoprune_enabled()
        backups.set_autoprune(on)
        return "screen", "mcbc", arg, ("🤖 Автоочистка включена: каждый день в "
                                       f"{backups.BACKUP_PRUNE_HOUR}:00 по правилам хранения" if on else "🤖 Автоочистка выключена")
    if cmd in ("mcbd", "mcbdy"):
        server, sid = arg.split(",", 1)
        if cmd == "mcbd":
            snaps = backups.snapshots(ttl=0)
            snap = next((s for s in snaps if s["id"].startswith(sid)), None)
            if not snap:
                return "screen", "mcb", server, "❌ Копия не найдена"
            if snaps and snap["id"] == snaps[0]["id"]:
                return "screen", "mcbs", arg, "❌ Самую новую копию удалять нельзя"
            return "text", f"❓ Удалить копию <b>{fmt_ts(snap['_ts'])}</b> ({esc(snap['short_id'])})?\nЭто нельзя отменить.", {
                "inline_keyboard": [[B("✅ Удалить", f"x:mcbdy:{arg}"), B("✖ Отмена", f"s:mcbs:{arg}")]]}
        panel.put_text("⏳ Удаляю копию…")
        try:
            n, freed = backups.delete_snapshot(sid)
        except backups.BackupError as e:
            return "screen", "mcb", server, f"❌ {esc(str(e))}"
        return "screen", "mcb", server, "✅ Копия удалена" + (f", освобождено {hb(freed)}" if freed and freed > 0 else "")
    if cmd == "mcmon":
        return "screen", "mc", arg, minecraft.ensure_monitor(arg)
    return None


# ------------------------------------------------------------ ввод текста и команды

def _need_server():
    c = minecraft.pick("")
    return c["name"] if c else None


def _pending_say(words, arg):
    return minecraft.say(arg or _need_server() or "", " ".join(words))


def _pending_rcon(words, arg):
    return minecraft.rcon_text(arg or _need_server() or "", " ".join(words))


def _pending_whitelist(words, arg):
    return minecraft.whitelist(arg or _need_server() or "", "add", words[0] if words else "")


PENDING_FUNCS = {"mcbreg": lambda words, arg: backups.extract_region_text(arg, words), "mcsay": _pending_say, "mcc": _pending_rcon, "mcwa": _pending_whitelist}


def cmd_say(args):
    name = _need_server()
    return "Использование: /mcsay текст" if not args else (minecraft.say(name, " ".join(args)) if name else NOT_FOUND)


def cmd_rcon(args):
    name = _need_server()
    if not name:
        return NOT_FOUND
    return "Использование: /mcc команда (например /mcc list)" if not args else minecraft.rcon_text(name, " ".join(args))
