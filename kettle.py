"""Умный чайник (Home Assistant + интеграция Tuya Local): состояние и управление через REST API HA.

Сущности ищутся по общему префиксу: <тип>.<KETTLE_PREFIX>_<имя>, например sensor.kukhnia_kettle_status.
Если в HA устройство названо иначе, задай KETTLE_PREFIX в ~/tgbot/.env.
Двойники из профиля с суффиксом _2 (второй датчик температуры и т. п.) бот не использует.
"""
import time

import requests

from .config import HA_TOKEN, HA_URL, KETTLE_PREFIX
from .util import bar, esc

TIMEOUT = 8
WORK_MODE = "temp_setting"            # режим «нагреть до заданной температуры»
PRESETS = (40, 60, 70, 80, 90, 100)   # кнопки температуры
HEATING = {"heating", "heating_temp", "boiling_temp"}
OFFLINE = {"unavailable", "unknown"}
STATUS = {"standby": "⚪ ожидание", "heating": "🔥 нагревается", "heating_temp": "🔥 нагрев до заданной",
          "boiling_temp": "🔥 кипячение", "cooling": "❄️ остывает", "warm": "♨️ поддерживает тепло"}
MODES = {"setting_quick": "быстрый нагрев", "boiling_quick": "быстрое кипячение",
         "temp_setting": "нагрев до заданной температуры", "temp_boiling": "кипячение и остывание до заданной"}


class KettleError(Exception):
    """Понятная человеку причина, почему не получилось."""


def ent(kind, name):
    return f"{kind}.{KETTLE_PREFIX}_{name}"


# ------------------------------------------------------------ Home Assistant API

def _url(path):
    return f"{HA_URL.rstrip('/')}{path}"


def _headers():
    return {"Authorization": f"Bearer {HA_TOKEN}", "Content-Type": "application/json"}


def _need_token():
    if not HA_TOKEN:
        raise KettleError("Не задан HA_TOKEN: создай токен в профиле Home Assistant "
                          "(Безопасность → Долгосрочные токены) и добавь его в ~/tgbot/.env")


def states():
    """Все состояния HA: {entity_id: {state, attributes, ...}}."""
    _need_token()
    try:
        r = requests.get(_url("/api/states"), headers=_headers(), timeout=TIMEOUT)
    except requests.RequestException as e:
        raise KettleError(f"Home Assistant недоступен: {e}") from e
    if r.status_code == 401:
        raise KettleError("Home Assistant отклонил токен: проверь HA_TOKEN")
    try:
        r.raise_for_status()
        return {s["entity_id"]: s for s in r.json()}
    except (requests.RequestException, ValueError, KeyError, TypeError) as e:
        raise KettleError(f"Home Assistant ответил с ошибкой: {e}") from e


def call(domain, service, **data):
    """Вызов службы HA, например call('switch', 'turn_on', entity_id=...)."""
    _need_token()
    try:
        r = requests.post(_url(f"/api/services/{domain}/{service}"), json=data, headers=_headers(),
                          timeout=TIMEOUT)
        if r.status_code == 401:
            raise KettleError("Home Assistant отклонил токен: проверь HA_TOKEN")
        r.raise_for_status()
    except requests.RequestException as e:
        raise KettleError(f"Команда не прошла: {e}") from e


# ------------------------------------------------------------ состояние

def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _limit(attrs, key, default):
    try:
        return int(float(attrs.get(key)))
    except (TypeError, ValueError):
        return default


def fmt_t(v):
    if v is None:
        return "—"
    return f"{v:.1f}".rstrip("0").rstrip(".") + " °C"


def read():
    """Состояние чайника словарём. Бросает KettleError, если HA или чайник не найдены."""
    s = states()
    ids = {"status": ent("sensor", "status"), "start": ent("switch", "start"),
           "target": ent("number", "temperature")}
    missing = [e for e in ids.values() if e not in s]
    if missing:
        similar = sorted(e for e in s if "kettle" in e)[:20]
        hint = (f"Похожие в HA: {', '.join(similar)}." if similar
                else "Сущностей со словом kettle нет: проверь, что Tuya Local подключён.")
        raise KettleError(f"Не нашёл {', '.join(missing)}. {hint} "
                          "Если имена другие, задай KETTLE_PREFIX в ~/tgbot/.env.")

    def state_of(kind, name):
        return (s.get(ent(kind, name)) or {}).get("state")
    status = s[ids["status"]]["state"]
    target = s[ids["target"]]
    attrs = target.get("attributes") or {}
    k = {"status": status, "online": status not in OFFLINE,
         "now": _num(state_of("sensor", "current_temperature")),
         "target": _num(target["state"]), "mode": state_of("select", "work_mode"),
         "on": s[ids["start"]]["state"] == "on",
         "keep": state_of("switch", "heat_preservation") == "on",
         "keep_min": _num(state_of("number", "heat_preservation_time")),
         "tmin": _limit(attrs, "min", 40), "tmax": _limit(attrs, "max", 100)}
    k["busy"] = k["on"] or status in HEATING
    return k


def screen_text(k):
    if not k["online"]:
        return ("☕ <b>Чайник</b>\n\n🔴 Нет связи с чайником "
                f"(статус: {esc(k['status'])}). Проверь питание и Wi-Fi чайника "
                "и интеграцию Tuya Local в Home Assistant.")
    lines = ["☕ <b>Чайник</b>", "", STATUS.get(k["status"]) or f"⚪ {esc(k['status'])}",
             f"🌡 Сейчас: <b>{fmt_t(k['now'])}</b>"]
    if k["busy"] and k["now"] is not None and k["target"]:
        lines.append(f"<code>{bar(k['now'] / k['target'] * 100)}</code>")
    lines.append(f"🎯 Цель: {fmt_t(k['target'])}")
    if k["mode"]:
        lines.append(f"⚙️ Режим: {MODES.get(k['mode']) or esc(k['mode'])}")
    keep = "вкл" if k["keep"] else "выкл"
    if k["keep"] and k["keep_min"]:
        keep += f" · {k['keep_min']:.0f} мин"
    lines.append(f"♨️ Поддержание тепла: {keep}")
    return "\n".join(lines)


# ------------------------------------------------------------ управление

def _prepare(arg):
    """Проверяет, можно ли греть до температуры arg. -> (состояние, температура)."""
    k = read()
    if not k["online"]:
        raise KettleError("Нет связи с чайником")
    try:
        t = int(arg)
    except (TypeError, ValueError):
        raise KettleError("Недопустимая температура") from None
    if not k["tmin"] <= t <= k["tmax"]:
        raise KettleError(f"Температура должна быть от {k['tmin']} до {k['tmax']} °C")
    if k["now"] is not None and k["now"] >= t:
        raise KettleError(f"Вода уже {fmt_t(k['now'])}, это не ниже цели {t} °C: греть нечего")
    return k, t


def check_temp(arg):
    """Для экрана подтверждения: возвращает температуру или бросает KettleError."""
    return _prepare(arg)[1]


def start(arg):
    """Нагреть до arg °C: режим «до заданной», цель, потом включение (включение всегда последним)."""
    k, t = _prepare(arg)
    if k["mode"] not in (None, WORK_MODE):
        call("select", "select_option", entity_id=ent("select", "work_mode"), option=WORK_MODE)
    call("number", "set_value", entity_id=ent("number", "temperature"), value=t)
    time.sleep(1)   # дать чайнику принять настройки
    call("switch", "turn_on", entity_id=ent("switch", "start"))
    time.sleep(2)   # статус в HA обновляется не мгновенно
    return f"🔥 Чайник включён, нагрев до {t} °C"


def stop():
    call("switch", "turn_off", entity_id=ent("switch", "start"))
    time.sleep(2)
    return "⏹ Чайник выключен"


def safe(fn, *args):
    """Вызывает действие и возвращает текст результата или причину ошибки."""
    try:
        return fn(*args)
    except KettleError as e:
        return f"❌ {esc(e)}"
