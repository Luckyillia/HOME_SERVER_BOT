"""Docker: контейнеры, нагрузка, логи (в т.ч. live), управление и проверка обновлений образов.

Заменяет Dozzle (логи, live-логи, поиск по логам, нагрузка контейнеров)
и Diun (уведомления о новых версиях образов) + кнопку «обновить».
"""
import collections
import json
import re
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

from .config import DOCKER_IGNORE, IMAGE_CHECK_HOURS, IMAGE_IGNORE, LOG_BLOCKLIST
from .db import ex, q
from . import panel
from .tg import edit, send
from .util import esc, fit_tail, fmt_ts, run, strip_ansi

ERR_RE = re.compile(r"\b(error|err|fatal|panic|exception|traceback|critical|fail(ed|ure)?|warn(ing)?)\b",
                    re.I)


# ------------------------------------------------------------ контейнеры

def containers():
    r = run(["docker", "ps", "-a", "--format", "{{json .}}"])
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or "docker error")
    out = []
    for line in r.stdout.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        out.append({"name": d["Names"], "state": d["State"], "status": d["Status"],
                    "image": d["Image"], "ports": d.get("Ports", "")})
    return sorted(out, key=lambda c: c["name"])


def health(c):
    low = c["status"].lower()
    if c["state"] == "exited" and "(0)" in low:
        return "off"  # остановлен штатно (например, игровой сервер) — не авария
    if c["state"] == "running" and "unhealthy" not in low and "starting" not in low:
        return "ok"
    if c["state"] in ("running", "restarting"):
        return "warn"
    return "down"


def mark(c):
    return {"ok": "🟢", "warn": "🟡", "down": "🔴", "off": "⚪"}[health(c)]


def inspect(name):
    r = run(["docker", "inspect", name], timeout=20)
    data = json.loads(r.stdout or "[]")
    if not data:
        raise RuntimeError(f"нет контейнера {name}")
    return data[0]


def stats(name=None):
    cmd = ["docker", "stats", "--no-stream", "--format", "{{json .}}"] + ([name] if name else [])
    r = run(cmd, timeout=40)
    res = {}
    for line in r.stdout.splitlines():
        try:
            d = json.loads(line)
            res[d["Name"]] = d
        except (ValueError, KeyError):
            pass
    return res


def docker_summary():
    cs = containers()
    running = sum(1 for c in cs if c["state"] == "running")
    bad = [c for c in cs if health(c) not in ("ok", "off") and c["name"] not in DOCKER_IGNORE]
    return len(cs), running, bad


def docker_text():
    """Возвращает (текст, список контейнеров)."""
    cs = containers()
    lines = ["<b>🐳 Контейнеры</b>", ""]
    for c in cs:
        lines.append(f"{mark(c)} <b>{esc(c['name'])}</b> — {esc(c['status'])}")
    if not cs:
        lines.append("Контейнеров нет")
    lines += ["", "Нажми на контейнер: логи, перезапуск, обновление."]
    return "\n".join(lines), cs


def dstats_text():
    st = stats()
    if not st:
        return "<b>📊 Нагрузка контейнеров</b>\n\nНет запущенных контейнеров."

    def cpu_of(d):
        try:
            return float(d["CPUPerc"].strip("%"))
        except ValueError:
            return 0.0
    rows = sorted(st.values(), key=cpu_of, reverse=True)
    lines = [f"{'контейнер':<20} {'CPU':>6} {'RAM':>9}"]
    for d in rows:
        lines.append(f"{d['Name'][:20]:<20} {d['CPUPerc']:>6} {d['MemUsage'].split('/')[0].strip():>9}")
    return "<b>📊 Нагрузка контейнеров</b>\n<pre>" + esc("\n".join(lines)) + "</pre>"


def container_card(name):
    """Возвращает (текст, dict контейнера или None). В dict добавлены outdated и compose."""
    c = next((x for x in containers() if x["name"] == name), None)
    if not c:
        return f"❌ Нет контейнера <code>{esc(name)}</code>", None
    info = inspect(name)
    st = info.get("State", {})
    lines = [f"{mark(c)} <b>{esc(name)}</b>", f"<code>{esc(c['image'])}</code>", "",
             f"Статус: {esc(c['status'])}"]
    if st.get("Health"):
        lines.append(f"Health: {esc(st['Health']['Status'])}")
    if st.get("Status") == "exited":
        lines.append(f"Код выхода: {st.get('ExitCode')}" + (" (OOM)" if st.get("OOMKilled") else ""))
    policy = info.get("HostConfig", {}).get("RestartPolicy", {}).get("Name") or "no"
    lines.append(f"Рестартов: {info.get('RestartCount', 0)} · политика: {esc(policy)}")
    if c["state"] == "running":
        s = stats(name).get(name)
        if s:
            lines.append(f"CPU {esc(s['CPUPerc'])} · RAM {esc(s['MemUsage'].split('/')[0].strip())} "
                         f"({esc(s['MemPerc'])})")
            lines.append(f"Сеть ↓↑ {esc(s['NetIO'])} · диск {esc(s['BlockIO'])}")
    if c["ports"]:
        lines.append(f"Порты: <code>{esc(c['ports'][:200])}</code>")
    row = q("SELECT outdated FROM image_state WHERE image=?", (info["Config"]["Image"],))
    c["outdated"] = bool(row and row[0][0])
    labels = info["Config"].get("Labels") or {}
    c["compose"] = bool(labels.get("com.docker.compose.service")
                        and labels.get("com.docker.compose.project.working_dir"))
    if c["outdated"]:
        lines += ["", "⬆️ <b>Есть новая версия образа</b>"]
    return "\n".join(lines), c


# ------------------------------------------------------------ логи (Dozzle)

def fetch_logs(name, lines=25, errors=False, grep=None):
    filtering = errors or bool(grep)
    r = subprocess.run(["docker", "logs", "--tail", str(3000 if filtering else lines), name],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                       errors="replace", timeout=30)
    rows = strip_ansi(r.stdout).splitlines()
    if errors:
        rows = [l for l in rows if ERR_RE.search(l)]
    if grep:
        rows = [l for l in rows if grep.lower() in l.lower()]
    return "\n".join(rows[-lines:])


def check_log_access(name):
    """None, если можно показывать логи, иначе текст-причина."""
    if name in LOG_BLOCKLIST:
        return "🔒 Логи этого контейнера отключены в настройках бота."
    names = [c["name"] for c in containers()]
    if name not in names:
        return (f"❌ Нет контейнера <code>{esc(name)}</code>.\nЕсть: "
                + ", ".join(f"<code>{esc(n)}</code>" for n in names))
    return None


def logs_html(name, lines=25, errors=False, grep=None):
    denied = check_log_access(name)
    if denied:
        return denied
    text = fetch_logs(name, lines, errors, grep)
    flt = (" · только ошибки/warn" if errors else "") + (f" · «{esc(grep)}»" if grep else "")
    return (f"<b>📜 {esc(name)}</b> · {lines} строк{flt}\n"
            f"<pre>{fit_tail(text or '(ничего не найдено)')}</pre>")


def logs_file(name, lines=5000):
    """Возвращает (bytes, имя файла) или (None, причина)."""
    denied = check_log_access(name)
    if denied:
        return None, denied
    text = fetch_logs(name, lines)
    return text.encode("utf-8", "replace"), f"{name}-{time.strftime('%Y%m%d-%H%M')}.log"


FOLLOWS = {}  # message_id -> {"stop": Event, "silent": bool}


def cancel_follows():
    """Пользователь ушёл на другой экран: live-логи молча прекращаются."""
    for f in list(FOLLOWS.values()):
        f["silent"] = True
        f["stop"].set()


def follow_logs(name, seconds=180):
    """Live-логи: одно сообщение обновляется каждые 3 секунды."""
    denied = check_log_access(name)
    if denied:
        panel.put_text(denied, {"inline_keyboard": [[{"text": "🏠 Главная", "callback_data": "s:home:"}]]})
        return
    stop_kb = {"inline_keyboard": [[{"text": "⏹ Стоп", "callback_data": "x:fs"}]]}
    head = f"📡 <b>{esc(name)}</b> · live, до {seconds // 60} мин\n"
    mid = panel.put_text(head + "<pre>…</pre>", stop_kb)
    stop = threading.Event()
    FOLLOWS[mid] = {"stop": stop, "silent": False}
    buf = collections.deque(maxlen=20)
    p = subprocess.Popen(["docker", "logs", "-f", "--tail", "10", name],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         errors="replace", bufsize=1)

    def reader():
        for line in p.stdout:
            buf.append(strip_ansi(line.rstrip())[:300])
    threading.Thread(target=reader, daemon=True).start()
    end, last = time.time() + seconds, None
    try:
        while not stop.is_set() and time.time() < end and p.poll() is None:
            stop.wait(3)
            snap = "\n".join(buf)
            if snap != last:
                last = snap
                edit(mid, head + f"<pre>{fit_tail(snap or '…', 3300)}</pre>", stop_kb)
    finally:
        p.terminate()
        f = FOLLOWS.pop(mid, {})
        back = {"inline_keyboard": [[{"text": "◀️ Контейнер", "callback_data": f"s:c:{name}"}]]}
        if not f.get("silent"):
            edit(mid, f"⏹ Live-логи <b>{esc(name)}</b> остановлены\n"
                      f"<pre>{fit_tail(chr(10).join(buf) or '(пусто)', 3300)}</pre>", back)


# ------------------------------------------------------------ управление

def container_action(name, action):
    if action not in ("start", "stop", "restart"):
        return "❌ Неизвестное действие"
    c = next((x for x in containers() if x["name"] == name), None)
    if not c:
        return f"❌ Нет контейнера {esc(name)}"
    cmd, wait = ["docker", action, name], 120
    if action in ("stop", "restart") and c["state"] == "running" and "minecraft-server" in c["image"].lower():
        # Minecraft: сохраняем мир и даём до 3 минут на остановку (Docker по умолчанию убивает Java через 10 с)
        try:
            run(["docker", "exec", name, "rcon-cli", "save-all", "flush"], timeout=90)
        except subprocess.TimeoutExpired:
            pass
        cmd, wait = ["docker", action, "-t", "180", name], 240
    r = run(cmd, timeout=wait)
    verb = {"start": "запущен", "stop": "остановлен", "restart": "перезапущен"}[action]
    if r.returncode == 0:
        return f"✅ <b>{esc(name)}</b> {verb}"
    return f"❌ {esc(name)}: {esc(r.stderr.strip()[-300:])}"


def compose_info(name):
    labels = inspect(name)["Config"].get("Labels") or {}
    wd = labels.get("com.docker.compose.project.working_dir")
    svc = labels.get("com.docker.compose.service")
    if not (wd and svc):
        return None
    files = [f for f in (labels.get("com.docker.compose.project.config_files") or "").split(",") if f]
    return {"dir": wd, "service": svc, "project": labels.get("com.docker.compose.project"),
            "files": files}


def update_container(name, whole_project=False):
    """docker compose pull + up -d для сервиса (или всего проекта), потом чистка старых образов."""
    ci = compose_info(name)
    if not ci:
        return "❌ Контейнер создан не через docker compose — обновить кнопкой нельзя."
    base = ["docker", "compose", "--project-directory", ci["dir"]]
    if ci["project"]:
        base += ["-p", ci["project"]]
    for f in ci["files"]:
        base += ["-f", f]
    target = [] if whole_project else [ci["service"]]
    what = "проект" if whole_project else f"сервис {ci['service']}"
    r = run(base + ["pull", *target], timeout=1200)
    if r.returncode != 0:
        return f"❌ pull ({what}) не удался:\n<pre>{fit_tail(r.stderr or r.stdout, 800)}</pre>"
    r = run(base + ["up", "-d", *target], timeout=600)
    if r.returncode != 0:
        return f"❌ up -d ({what}) не удался:\n<pre>{fit_tail(r.stderr or r.stdout, 800)}</pre>"
    run(["docker", "image", "prune", "-f"], timeout=120)
    try:
        check_images(notify=False)
    except Exception as e:
        print("recheck error:", e)
    return f"✅ Обновлён: <b>{esc(what)}</b>"


def prune_images():
    r = run(["docker", "image", "prune", "-f"], timeout=120)
    last = (r.stdout.strip().splitlines() or ["ничего не удалено"])[-1]
    return f"🧹 {esc(last)}"


# ------------------------------------------------------------ обновления образов (Diun)

ACCEPT = ", ".join([
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
])


def parse_image(ref):
    """'louislam/uptime-kuma:2' -> ('registry-1.docker.io', 'louislam/uptime-kuma', '2')."""
    ref = ref.split("@")[0]
    if ":" in ref.rsplit("/", 1)[-1]:
        ref, tag = ref.rsplit(":", 1)
    else:
        tag = "latest"
    parts = ref.split("/")
    if len(parts) > 1 and ("." in parts[0] or ":" in parts[0] or parts[0] == "localhost"):
        registry, repo = parts[0], "/".join(parts[1:])
    else:
        registry, repo = "docker.io", ref
    if registry == "lscr.io":  # LinuxServer: просто перенаправление на ghcr.io
        registry = "ghcr.io"
    if registry in ("docker.io", "index.docker.io"):
        registry = "registry-1.docker.io"
        if "/" not in repo:
            repo = "library/" + repo
    return registry, repo, tag


def _token(challenge):
    p = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
    if "realm" not in p:
        return None
    r = requests.get(p["realm"], params={k: p[k] for k in ("service", "scope") if k in p}, timeout=15)
    r.raise_for_status()
    j = r.json()
    return j.get("token") or j.get("access_token")


def remote_digest(registry, repo, tag):
    url = f"https://{registry}/v2/{repo}/manifests/{tag}"
    headers = {"Accept": ACCEPT, "User-Agent": "homebot"}
    r = requests.head(url, headers=headers, timeout=15)
    if r.status_code == 401:
        token = _token(r.headers.get("WWW-Authenticate", ""))
        if token:
            headers["Authorization"] = "Bearer " + token
            r = requests.head(url, headers=headers, timeout=15)
    if r.status_code == 405:  # реестр не умеет HEAD
        r = requests.get(url, headers=headers, timeout=15, stream=True)
        r.close()
    r.raise_for_status()
    digest = r.headers.get("Docker-Content-Digest")
    if not digest:
        raise RuntimeError("реестр не вернул digest")
    return digest


def local_digests(image_id):
    r = run(["docker", "image", "inspect", "--format", "{{json .RepoDigests}}", image_id])
    try:
        return {d.split("@")[-1] for d in (json.loads(r.stdout) or [])}
    except ValueError:
        return set()


def watched_images():
    """{ссылка на образ: {'id': id образа, 'containers': [имена]}}"""
    names = run(["docker", "ps", "-a", "--format", "{{.Names}}"]).stdout.split()
    if not names:
        return {}
    data = json.loads(run(["docker", "inspect", *names], timeout=30).stdout or "[]")
    imgs = {}
    for d in data:
        ref = d["Config"]["Image"]
        if ref.startswith("sha256:") or "@sha256:" in ref or ref in IMAGE_IGNORE:
            continue
        e = imgs.setdefault(ref, {"id": d["Image"], "containers": []})
        e["containers"].append(d["Name"].lstrip("/"))
    return imgs


def _check_one(item):
    ref, info = item
    try:
        registry, repo, tag = parse_image(ref)
        remote = remote_digest(registry, repo, tag)
        local = local_digests(info["id"])
        if not local:
            return ref, None, None, "локальный образ, в реестре его нет"
        return ref, remote, remote not in local, None
    except Exception as e:
        return ref, None, None, str(e)[:100]


def check_images(notify=True, only=None):
    imgs = watched_images()
    if only:
        imgs = {k: v for k, v in imgs.items() if k in only}
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(_check_one, imgs.items()))
    now = int(time.time())
    fresh = []
    for ref, remote, outdated, err in results:
        ex("INSERT INTO image_state(image,remote,notified,checked,outdated,error) "
           "VALUES(?,?,NULL,?,?,?) ON CONFLICT(image) DO UPDATE SET remote=excluded.remote, "
           "checked=excluded.checked, outdated=excluded.outdated, error=excluded.error",
           (ref, remote, now, None if outdated is None else int(outdated), err))
        if outdated and notify:
            row = q("SELECT notified FROM image_state WHERE image=?", (ref,))
            if row[0][0] != remote:
                fresh.append(ref)
                ex("UPDATE image_state SET notified=? WHERE image=?", (remote, ref))
    if fresh:
        _notify_images(fresh, imgs)
    return results


def _notify_images(refs, imgs):
    lines = ["⬆️ <b>Вышли новые версии образов</b>", ""]
    buttons = []
    for ref in refs:
        names = imgs[ref]["containers"]
        lines.append(f"• <code>{esc(ref)}</code>\n   {esc(', '.join(names))}")
        for n in names:
            try:
                if compose_info(n):
                    buttons.append({"text": f"⬆️ {n}", "callback_data": f"x:ua:s:{n}"})
            except Exception:
                pass
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.append([{"text": "📋 Все образы", "callback_data": "s:images:"}])
    send("\n".join(lines), {"inline_keyboard": rows})


def images_report():
    """Возвращает (текст, список контейнеров с доступным обновлением)."""
    imgs = watched_images()
    state = {r[0]: r for r in q("SELECT image,outdated,checked,error FROM image_state")}
    lines = ["<b>⬆️ Образы Docker</b>", ""]
    upd, last = [], 0
    for ref, info in sorted(imgs.items()):
        r = state.get(ref)
        if not r or r[2] is None:
            m, note = "⚪", "ещё не проверялся"
        elif r[3]:
            m, note = "⚪", esc(r[3])
            last = max(last, r[2])
        elif r[1]:
            m, note = "🟡", "<b>есть обновление</b>"
            upd += info["containers"]
            last = max(last, r[2])
        else:
            m, note = "🟢", "актуален"
            last = max(last, r[2])
        lines.append(f"{m} <code>{esc(ref)}</code>\n   {esc(', '.join(info['containers']))} — {note}")
    if not imgs:
        lines.append("Образов нет")
    if last:
        lines += ["", f"Проверено: {fmt_ts(last)} (авто — раз в {IMAGE_CHECK_HOURS} ч)"]
    return "\n".join(lines), upd


def image_watch():
    time.sleep(120)
    while True:
        try:
            check_images()
        except Exception as e:
            print("image watch error:", e)
        time.sleep(IMAGE_CHECK_HOURS * 3600)


def outdated_count():
    return q("SELECT COUNT(*) FROM image_state WHERE outdated=1")[0][0]


# ------------------------------------------------------------ алерты о падении контейнеров

def docker_watch():
    bad_count, alerted = {}, set()
    while True:
        try:
            for c in containers():
                name = c["name"]
                if name in DOCKER_IGNORE:
                    continue
                if health(c) in ("ok", "off"):
                    bad_count[name] = 0
                    if name in alerted:
                        alerted.discard(name)
                        send(f"🟢 Контейнер <b>{esc(name)}</b> снова работает")
                else:
                    bad_count[name] = bad_count.get(name, 0) + 1
                    if bad_count[name] >= 2 and name not in alerted:
                        alerted.add(name)
                        send(f"🔴 <b>Проблема с контейнером {esc(name)}</b>\n{esc(c['status'])}",
                             {"inline_keyboard": [[
                                 {"text": "📜 Логи", "callback_data": f"s:lg:{name},50,e"},
                                 {"text": "🔄 Рестарт", "callback_data": f"x:a:restart:{name}"}]]})
        except Exception as e:
            print("docker watch error:", e)
        time.sleep(30)
