"""Резервные копии мира Minecraft: контейнер itzg/mc-backup с методом restic.

Бот ничего не копирует сам: он спрашивает restic внутри контейнера `mc-backup` (docker exec), показывает копии,
запускает `backup now` и достаёт файлы из копии в папку mc-restore. Замену мира делает человек командами,
которые бот выводит готовыми: так нельзя случайно затереть живой мир.
"""
import datetime
import json
import os
import re
import subprocess
import time

from . import dockerx, mcping, minecraft
from .config import BACKUP_KEEP, BACKUP_PRUNE_HOUR, BACKUP_STALE_HOURS, MC_BACKUP_CONTAINER
from .db import get_setting, q, set_setting
from .tg import alert, send
from .util import ago, esc, hb, run

DIMS = {"overworld": "", "nether": "DIM-1", "end": "DIM1"}
REGION_DIRS = ("region", "entities", "poi")
SNAP_RE = re.compile(r"^[0-9a-f]{6,64}$")
MOUNT_HELP = ("В контейнере <code>mc-backup</code> нет папки <code>/restore</code>. Добавь ему в compose "
              "<code>- ./mc-restore:/restore</code> и пересоздай контейнер.")
SETUP_HELP = ("Контейнер <code>mc-backup</code> не найден. Установка описана в README (раздел «Бэкапы»): сервис "
              "<code>itzg/mc-backup</code> с <code>BACKUP_METHOD: restic</code>. Другое имя контейнера задаётся "
              "переменной <code>MC_BACKUP_CONTAINER</code> в <code>~/tgbot/.env</code>.")


class BackupError(Exception):
    pass


_CACHE = {"snaps": (0, []), "size": (0, None)}


def container():
    return next((c for c in dockerx.containers() if c["name"] == MC_BACKUP_CONTAINER), None)


def restic(*args, timeout=60):
    """restic внутри контейнера mc-backup (там уже заданы репозиторий и пароль). -> (успех, stdout, stderr)."""
    try:
        r = run(["docker", "exec", MC_BACKUP_CONTAINER, "restic", *args], timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "", "restic не ответил вовремя"
    err = (r.stderr or "").strip()
    if r.returncode == 11 and "lock" not in err.lower():
        err = "repository is locked (код 11)"
    return r.returncode == 0, r.stdout or "", err


def parse_time(s):
    m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?(Z|[+-]\d\d:\d\d)$", s or "")
    if not m:
        raise ValueError(f"непонятное время копии: {s!r}")
    tz = "+00:00" if m.group(3) == "Z" else m.group(3)
    return datetime.datetime.fromisoformat(m.group(1) + (m.group(2) or "")[:7] + tz).timestamp()


def snapshots(ttl=60):
    """Копии, свежие первыми. Результат кешируется на минуту, чтобы экраны открывались быстро."""
    now, hit = time.time(), _CACHE["snaps"]
    if hit[1] and now - hit[0] < ttl:
        return hit[1]
    ok, out, err = restic("snapshots", "--json", "--no-lock")
    if not ok:
        raise BackupError((err or "restic не отработал")[-300:])
    snaps = json.loads(out or "[]")
    for s in snaps:
        s["_ts"] = parse_time(s["time"])
    snaps.sort(key=lambda s: s["_ts"], reverse=True)
    _CACHE["snaps"] = (now, snaps)
    return snaps


def repo_size(ttl=600):
    now, (ts, val) = time.time(), _CACHE["size"]
    if val is not None and now - ts < ttl:
        return val
    ok, out, _ = restic("stats", "--mode", "raw-data", "--json", "--no-lock", timeout=120)
    try:
        val = json.loads(out)["total_size"] if ok else None
    except (ValueError, KeyError):
        val = None
    _CACHE["size"] = (now, val)
    return val


def forget_cache():
    _CACHE["snaps"], _CACHE["size"] = (0, []), (0, None)


def backup_now():
    """Запускает копию вне расписания (`backup now` в контейнере). -> (успех, хвост вывода)."""
    try:
        r = run(["docker", "exec", MC_BACKUP_CONTAINER, "backup", "now"], timeout=1800)
    except subprocess.TimeoutExpired:
        return False, "копия не завершилась за 30 минут (возможно, ещё идёт)"
    forget_cache()
    return r.returncode == 0, mcping.clean((r.stdout or "") + (r.stderr or ""))[-300:]


def restore_root():
    """Папка на хосте, смонтированная в контейнер как /restore."""
    try:
        info = dockerx.inspect(MC_BACKUP_CONTAINER)
    except Exception:
        return None
    return next((m.get("Source") for m in info.get("Mounts", []) if m.get("Destination") == "/restore"), None)


def find(snap_id):
    return next((s for s in snapshots() if s["id"].startswith(snap_id)), None)


def region_includes(prefix, level, x, z, dim="overworld"):
    """Файлы района (region, entities, poi), в котором лежит блок (x, z)."""
    base = f"{prefix}/{level}" + (f"/{DIMS[dim]}" if DIMS[dim] else "")
    name = f"r.{int(x) >> 9}.{int(z) >> 9}.mca"
    return [f"{base}/{d}/{name}" for d in REGION_DIRS]


def _owner(ddir):
    try:
        st = os.stat(ddir)
        return st.st_uid, st.st_gid
    except (OSError, TypeError):
        return 1000, 1000


def extract(snap, includes, label, ddir):
    """Достаёт файлы из копии в mc-restore/<label>. -> (успех, текст ошибки или хост-папка)."""
    root = restore_root()
    if not root:
        return False, MOUNT_HELP
    label = re.sub(r"[^A-Za-z0-9_.-]", "_", label)[:40]
    args = ["restore", snap["id"], "--target", f"/restore/{label}"]
    for p in includes:
        args += ["--include", p]
    ok, out, err = restic(*args, timeout=1800)
    if not ok:
        return False, (err or out)[-300:] or "restic не смог восстановить файлы"
    uid, gid = _owner(ddir)
    run(["docker", "exec", MC_BACKUP_CONTAINER, "chown", "-R", f"{uid}:{gid}", f"/restore/{label}"], timeout=300)
    return True, os.path.join(root, label)


def _fmt(ts):
    return datetime.datetime.fromtimestamp(ts).strftime("%d.%m %H:%M")


def extract_world_text(server, snap_id):
    c = minecraft.pick(server)
    snap = find(snap_id)
    if not c or not snap:
        return "❌ Не нашёл сервер или копию. Открой раздел заново."
    ddir = minecraft.ddir_of(c["name"])
    props = minecraft.server_props(ddir) if ddir else {}
    level = props.get("level-name", "world")
    prefix = snap["paths"][0].rstrip("/")
    ok, res = extract(snap, [f"{prefix}/{level}"], f"world-{snap['short_id']}", ddir)
    if not ok:
        return f"❌ {res}"
    when = datetime.datetime.now().strftime("%Y%m%d_%H%M")
    data = ddir or "ПАПКА_ДАННЫХ"
    return (f"✅ Мир из копии <b>{_fmt(snap['_ts'])}</b> ({esc(snap['short_id'])}) достан сюда:\n"
            f"<code>{esc(res)}{esc(prefix)}/{esc(level)}</code>\n\n"
            "Чтобы <b>заменить</b> им текущий мир (всё, что сделано после копии, пропадёт), выполни по SSH:\n"
            f"<pre>docker stop -t 180 {esc(c['name'])}\ncd {esc(data)}\n"
            f"mv {esc(level)} {esc(level)}_before_restore_{when}\n"
            f"mv {esc(res)}{esc(prefix)}/{esc(level)} {esc(level)}\n"
            f"docker start {esc(c['name'])}</pre>\n"
            f"Старый мир останется в <code>{esc(level)}_before_restore_{when}</code>, пока сам не удалишь.")


def extract_region_text(arg, words):
    server, _, snap_id = arg.partition(",")
    nums = [w for w in words if re.fullmatch(r"-?\d+", w)]
    dim = next((w.lower() for w in words if w.lower() in DIMS), "overworld")
    if len(nums) < 2:
        return "Нужны два числа: X и Z блока, например <code>-1200 350</code> или <code>40 -80 nether</code>."
    c = minecraft.pick(server)
    snap = find(snap_id)
    if not c or not snap:
        return "❌ Не нашёл сервер или копию. Открой раздел заново."
    ddir = minecraft.ddir_of(c["name"])
    props = minecraft.server_props(ddir) if ddir else {}
    level = props.get("level-name", "world")
    prefix = snap["paths"][0].rstrip("/")
    x, z = int(nums[0]), int(nums[1])
    includes = region_includes(prefix, level, x, z, dim)
    ok, res = extract(snap, includes, f"region-{snap['short_id']}-{x}_{z}", ddir)
    if not ok:
        return f"❌ {res}"
    def rel(p):  # путь внутри папки данных
        return p[len(prefix) + 1:]
    found = [p for p in includes if os.path.exists(os.path.join(res, prefix.lstrip("/"), rel(p)))]
    if not found:
        return "❌ В этой копии нет файлов такого района (там ещё не было построено или район другой)."
    data = ddir or "ПАПКА_ДАННЫХ"
    cmds = [f"docker stop -t 180 {c['name']}", f"mkdir -p {data}/restore_saved"]
    for p in found:
        src = os.path.join(res, prefix.lstrip("/"), rel(p))
        dst = f"{data}/{rel(p)}"
        cmds.append(f"cp -a {dst} {data}/restore_saved/ 2>/dev/null   # копия того, что заменяем")
        cmds.append(f"cp -a {src} {dst}")
    cmds.append(f"docker start {c['name']}")
    return (f"✅ Район <code>{esc(os.path.basename(found[0]))}</code> ({esc(dim)}) из копии <b>{_fmt(snap['_ts'])}</b> достан в "
            f"<code>{esc(res)}</code>. Он охватывает квадрат 512×512 блоков: всё, что в нём изменилось после "
            "копии, вернётся к тому состоянию.\n\nЗамена на остановленном сервере:\n"
            f"<pre>{esc(chr(10).join(cmds))}</pre>")


# ------------------------------------------------------------ состояние и оповещения

def summary_line():
    """Строка для экрана Minecraft: когда была последняя копия. Пусто, если контейнера нет."""
    if not container():
        return ""
    try:
        snaps = snapshots()
    except (BackupError, ValueError) as e:
        return f"📦 Копии: ⚠️ restic не отвечает ({esc(str(e)[:60])})"
    if not snaps:
        return "📦 Копии: ⚠️ ни одной копии пока нет"
    return f"📦 Последняя копия: {ago(snaps[0]['_ts'])} · всего {len(snaps)}"


def check_stale():
    """Фоновая проверка: давно нет копии, хотя игроки заходили (при PAUSE_IF_NO_PLAYERS копии ждут игроков)."""
    if not container():
        return
    try:
        snaps = snapshots(ttl=0)
    except (BackupError, ValueError) as e:
        alert("mc-backup-error", f"📦 Копии мира: restic не отвечает: {esc(str(e)[:200])}", cooldown=6 * 3600)
        return
    last = snaps[0]["_ts"] if snaps else 0
    played = q("SELECT 1 FROM mc_sessions WHERE left IS NULL OR left > ? LIMIT 1", (int(last),))
    if not snaps and played:
        alert("mc-backup-stale", "📦 Копий мира ещё нет, а игроки уже играют. Проверь контейнер mc-backup.",
              cooldown=6 * 3600)
    elif snaps and played and time.time() - last > BACKUP_STALE_HOURS * 3600:
        alert("mc-backup-stale", f"📦 Последняя копия мира была {ago(last)}, а игроки с тех пор играли. "
                                 "Проверь контейнер mc-backup (/mc, раздел «Бэкапы»).", cooldown=6 * 3600)


# ------------------------------------------------------------ очистка старых копий

KEEP_FLAG = re.compile(r"^--keep-(last|hourly|daily|weekly|monthly|yearly|within(-hourly|-daily|-weekly|-monthly|-yearly)?)$")
KEEP_VALUE = re.compile(r"^(\d+|(\d+[ymdh])+)$")
SAFETY = ["--keep-last", "3"]  # три самые новые копии не удаляются никогда


def parse_policy(text):
    """'--keep-daily 7 --keep-within 3d' -> список аргументов, или None, если там что-то кроме правил хранения."""
    tokens = (text or "").split()
    if not tokens or len(tokens) % 2:
        return None
    for flag, value in zip(tokens[::2], tokens[1::2]):
        if not KEEP_FLAG.match(flag) or not KEEP_VALUE.match(value):
            return None
    return tokens


def retention():
    """Правила хранения и откуда они взяты: из контейнера mc-backup или из config.py."""
    try:
        env = dockerx.inspect(MC_BACKUP_CONTAINER).get("Config", {}).get("Env") or []
    except Exception:
        env = []
    for item in env:
        k, _, v = item.partition("=")
        if k == "PRUNE_RESTIC_RETENTION" and parse_policy(v):
            return parse_policy(v), "из mc-backup"
    return parse_policy(BACKUP_KEEP) or ["--keep-last", "10"], "по умолчанию"


def with_safety(args):
    return list(args) if "--keep-last" in args else list(args) + SAFETY


def age_policy(days):
    return ["--keep-within", f"{int(days)}d"] + SAFETY


def _busy_or(err):
    if "lock" in (err or "").lower():
        return "хранилище занято (идёт копия): повтори через минуту"
    return (err or "restic не отработал")[-300:]


def forget_plan(args):
    """Что удалит restic по правилам (ничего не меняя): (удалить, оставить), у каждой копии есть _ts."""
    ok, out, err = restic("forget", "--dry-run", "--json", *args, timeout=180)
    if not ok:
        raise BackupError(_busy_or(err))
    groups = json.loads(out or "[]")
    remove = [s for g in groups for s in (g.get("remove") or [])]
    keep = [s for g in groups for s in (g.get("keep") or [])]
    for s in remove + keep:
        s["_ts"] = parse_time(s["time"])
    return sorted(remove, key=lambda s: s["_ts"]), keep


def prune(args):
    """Удаляет копии и освобождает место (forget --prune). -> (удалено копий, освобождено байт или None)."""
    n0, size0 = len(snapshots(ttl=0)), repo_size(ttl=0)
    ok, out, err = restic("forget", *args, "--prune", timeout=3600)
    forget_cache()
    if not ok:
        raise BackupError(_busy_or(err or out))
    n1, size1 = len(snapshots(ttl=0)), repo_size(ttl=0)
    return n0 - n1, (size0 - size1 if size0 and size1 else None)


def delete_snapshot(snap_id):
    """Удаляет одну копию. Самую новую и последние две не трогает."""
    snaps = snapshots(ttl=0)
    snap = next((s for s in snaps if s["id"].startswith(snap_id)), None)
    if not snap:
        raise BackupError("копия не найдена (возможно, уже удалена)")
    if snap["id"] == snaps[0]["id"]:
        raise BackupError("самую новую копию удалять нельзя")
    if len(snaps) <= 2:
        raise BackupError("осталось две копии: их удалять нельзя")
    return prune([snap["id"]])


def autoprune_enabled():
    return get_setting("backup_autoprune") == "1"


def set_autoprune(on):
    set_setting("backup_autoprune", "1" if on else "0")


def auto_prune_once():
    """Ежесуточная очистка по правилам хранения. None — выключена, иначе число удалённых копий."""
    if not autoprune_enabled() or not container():
        return None
    args = with_safety(retention()[0])
    remove, _keep = forget_plan(args)
    if not remove:
        return 0
    n, freed = prune(args)
    send(f"🧹 Автоочистка копий мира: удалено {n}" + (f", освобождено {hb(freed)}" if freed and freed > 0 else ""),
         silent=True)
    return n


def backups_watch():
    time.sleep(120)
    pruned_on = None
    while True:
        try:
            check_stale()
            now = datetime.datetime.now()
            if now.hour == BACKUP_PRUNE_HOUR and pruned_on != now.date():
                pruned_on = now.date()
                auto_prune_once()
        except Exception as e:
            print("backups_watch error:", e)
        time.sleep(600)


def size_text(n):
    return hb(n) if n else "?"
