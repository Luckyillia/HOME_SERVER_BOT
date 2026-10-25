"""Интеграции с локальными сервисами: Immich и Pi-hole."""
import requests

from .config import IMMICH_KEY, IMMICH_URL, PIHOLE_PASSWORD, PIHOLE_URL
from .dockerx import containers, mark, stats
from .util import esc, hb, icon


# ------------------------------------------------------------ Immich

def immich_get(path):
    r = requests.get(f"{IMMICH_URL}/api{path}", headers={"x-api-key": IMMICH_KEY}, timeout=10)
    r.raise_for_status()
    return r.json()


def immich_jobs():
    """(активные, в очереди, с ошибками). Поддерживает /jobs (старый API) и /queues (новый)."""
    for path in ("/jobs", "/queues"):
        try:
            data = immich_get(path)
        except Exception:
            continue
        items = data.values() if isinstance(data, dict) else data
        act = wait = fail = 0
        for j in items:
            c = j.get("jobCounts") or j.get("statistics") or {}
            act += c.get("active", 0)
            wait += c.get("waiting", 0)
            fail += c.get("failed", 0)
        return act, wait, fail
    return None


def immich_text():
    if not IMMICH_KEY:
        return "❌ Не задан IMMICH_KEY (Immich → Account Settings → API Keys)"
    lines = ["<b>📸 Immich</b>", ""]
    try:
        v = immich_get("/server/version")
        lines.append(f"Версия: <b>{v['major']}.{v['minor']}.{v['patch']}</b>")
    except Exception as e:
        return f"❌ Immich API недоступен: {esc(e)}"
    try:
        s = immich_get("/server/statistics")
        lines += ["", f"🖼 Фото: <b>{s['photos']}</b>  ({hb(s.get('usagePhotos', 0))})",
                  f"🎞 Видео: <b>{s['videos']}</b>  ({hb(s.get('usageVideos', 0))})",
                  f"💾 Всего: <b>{hb(s['usage'])}</b>"]
        for u in s.get("usageByUser", []):
            lines.append(f"   👤 {esc(u['userName'])}: {u['photos']} фото, "
                         f"{u['videos']} видео, {hb(u['usage'])}")
    except Exception as e:
        lines.append(f"Статистика: ошибка {esc(e)}")
    try:
        st = immich_get("/server/storage")
        pct = st.get("diskUsagePercentage", 0)
        lines += ["", f"{icon(pct, 70, 85)} Диск библиотеки: {st['diskUse']} / {st['diskSize']} "
                      f"({pct:.0f}%), свободно {st['diskAvailable']}"]
    except Exception:
        pass
    try:
        jobs = immich_jobs()
        if jobs:
            act, wait, fail = jobs
            lines += ["", f"⚙️ Задачи: активных {act}, в очереди {wait}, "
                          f"{'🔴' if fail else '🟢'} ошибок {fail}"]
    except Exception:
        pass
    try:
        cont = [c for c in containers() if "immich" in c["name"].lower()]
        st = stats()
        lines += ["", "<b>🐳 Контейнеры</b>"]
        for c in cont:
            d = st.get(c["name"], {})
            lines.append(f"{mark(c)} <code>{esc(c['name'])}</code> CPU {esc(d.get('CPUPerc', '-'))}, "
                         f"RAM {esc(d.get('MemUsage', '-').split('/')[0].strip())}")
    except Exception as e:
        lines.append(f"Docker: {esc(e)}")
    return "\n".join(lines)


# ------------------------------------------------------------ Pi-hole

def _pihole_v6(base):
    headers = {}
    if PIHOLE_PASSWORD:
        r = requests.post(f"{base}/api/auth", json={"password": PIHOLE_PASSWORD}, timeout=8)
        r.raise_for_status()
        headers["sid"] = r.json()["session"]["sid"]
    try:
        r = requests.get(f"{base}/api/stats/summary", headers=headers, timeout=8)
        if r.status_code != 200:
            return None
        d = r.json()
        return {"total": d["queries"]["total"], "blocked": d["queries"]["blocked"],
                "pct": d["queries"]["percent_blocked"],
                "domains": d.get("gravity", {}).get("domains_being_blocked"),
                "clients": d.get("clients", {}).get("active")}
    finally:
        if headers:  # освобождаем сессию — у Pi-hole v6 их число ограничено
            try:
                requests.delete(f"{base}/api/auth", headers=headers, timeout=5)
            except requests.RequestException:
                pass


def _pihole_v5(base):
    r = requests.get(f"{base}/admin/api.php?summaryRaw", timeout=8)
    r.raise_for_status()
    d = r.json()
    return {"total": d["dns_queries_today"], "blocked": d["ads_blocked_today"],
            "pct": d["ads_percentage_today"], "domains": d.get("domains_being_blocked"),
            "clients": d.get("unique_clients")}


def pihole_text():
    base = PIHOLE_URL.rstrip("/")
    data, err = None, None
    for fn in (_pihole_v6, _pihole_v5):
        try:
            data = fn(base)
            if data:
                break
        except Exception as e:
            err = e
    if not data:
        hint = "" if PIHOLE_PASSWORD else "\nДля Pi-hole v6 задай PIHOLE_PASSWORD (пароль веб-интерфейса)."
        return f"❌ Pi-hole API недоступен: {esc(err or 'нет ответа')}{hint}"
    lines = ["<b>🕳 Pi-hole</b>", "",
             f"🔎 Запросов: <b>{data['total']}</b>",
             f"🚫 Заблокировано: <b>{data['blocked']}</b> ({float(data['pct']):.1f}%)"]
    if data.get("domains") is not None:
        lines.append(f"📃 Доменов в блок-листах: {data['domains']}")
    if data.get("clients") is not None:
        lines.append(f"👥 Клиентов: {data['clients']}")
    return "\n".join(lines)
