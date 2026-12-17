"""Умный чайник (Home Assistant + интеграция Tuya): состояние и управление через REST API HA.

Сущности ищутся по общему префиксу: <тип>.<KETTLE_PREFIX>_<имя>, например sensor.kukhnia_kettle_status.
Если в HA устройство названо иначе, задай KETTLE_PREFIX в ~/tgbot/.env.
Двойники с суффиксом _2 это те же параметры в °F, которые HA пересчитывает в °C (диапазон у них
сдвинут, а «текущая температура_2» может не обновляться). Бот их только показывает на экране
«Все параметры» и не использует.
"""
import time

import requests

from .config import HA_TOKEN, HA_URL, KETTLE_PREFIX
from .util import bar, esc

TIMEOUT = 8
WORK_MODE = "temp_setting"            # режим «нагреть до заданной температуры»
PRESETS = (40, 60, 70, 80, 90, 100)   # кнопки быстрого нагрева на главном экране
HEATING = {"heating", "heating_temp", "boiling_temp"}
OFFLINE = {"unavailable", "unknown"}
STATUS = {"standby": "⚪ ожидание", "heating": "🔥 нагревается", "heating_temp": "🔥 нагрев до заданной",
          "boiling_temp": "🔥 кипячение", "cooling": "❄️ остывает", "warm": "♨️ поддерживает тепло"}
MODES = {"setting_quick": "быстрый нагрев", "boiling_quick": "быстрое кипячение",
         "temp_setting": "нагрев до заданной температуры", "temp_boiling": "кипячение и остывание до заданной"}
# числа, которые можно менять из Telegram: имя сущности -> подпись, кнопки-значения, экран возврата
NUMBERS = {
    "temperature": {"label": "Цель нагрева", "icon": "🎯", "unit": "°C",
                    "presets": (40, 60, 70, 80, 90, 100), "screen": "ktemp"},
    "temperature_after_boiling": {"label": "После кипячения остыть до", "icon": "🍼", "unit": "°C",
                                  "presets": (40, 50, 60, 70, 80, 90), "screen": "ktemp"},
    "heat_preservation_time": {"label": "Время поддержания тепла", "icon": "♨️", "unit": "мин",
                               "presets": (0, 30, 60, 120, 240), "screen": "kkeep"},
}
SELECTS = {"quick_heat_temperature": {"label": "Температура быстрого нагрева", "icon": "⚡", "unit": "°C",
                                      "screen": "ktemp"}}
WATER_WORDS = ("water", "level", "fault", "dry", "empty", "lack", "error")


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


def fmt_n(v):
    if v is None:
        return "—"
    return f"{v:.1f}".rstrip("0").rstrip(".")


def fmt_t(v):
    return "—" if v is None else fmt_n(v) + " °C"


def mode_label(mode):
    return MODES.get(mode) or (esc(mode) if mode else "—")


def read():
    """Состояние чайника словарём. Бросает KettleError, если HA или чайник не найдены."""
    s = states()
    ids = {"status": ent("sensor", "status"), "start": ent("switch", "start"),
           "target": ent("number", "temperature")}
    missing = [e for e in ids.values() if e not in s]
    if missing:
        similar = sorted(e for e in s if "kettle" in e)[:20]
        hint = (f"Похожие в HA: {', '.join(similar)}." if similar
                else "Сущностей со словом kettle нет: проверь, что чайник добавлен в HA (интеграция Tuya).")
        raise KettleError(f"Не нашёл {', '.join(missing)}. {hint} "
                          "Если имена другие, задай KETTLE_PREFIX в ~/tgbot/.env.")

    def state_of(kind, name):
        return (s.get(ent(kind, name)) or {}).get("state")
    status = s[ids["status"]]["state"]
    target = s[ids["target"]]
    attrs = target.get("attributes") or {}
    nums = {}
    for name in NUMBERS:
        st = s.get(ent("number", name))
        if st:
            a = st.get("attributes") or {}
            nums[name] = {"value": _num(st.get("state")), "min": _num(a.get("min")), "max": _num(a.get("max"))}
    mode_attrs = (s.get(ent("select", "work_mode")) or {}).get("attributes") or {}
    quick_st = s.get(ent("select", "quick_heat_temperature"))
    quick = None
    if quick_st:
        opts = (quick_st.get("attributes") or {}).get("options") or []
        quick = {"value": quick_st.get("state"), "options": [str(o) for o in opts]}
    k = {"status": status, "online": status not in OFFLINE,
         "now": _num(state_of("sensor", "current_temperature")),
         "target": _num(target["state"]), "mode": state_of("select", "work_mode"),
         "mode_options": list(mode_attrs.get("options") or MODES),
         "on": s[ids["start"]]["state"] == "on",
         "keep": state_of("switch", "heat_preservation") == "on",
         "keep_known": ent("switch", "heat_preservation") in s,
         "keep_min": _num(state_of("number", "heat_preservation_time")),
         "tmin": _limit(attrs, "min", 40), "tmax": _limit(attrs, "max", 100),
         "nums": nums, "quick": quick}
    k["busy"] = k["on"] or status in HEATING
    return k


def screen_text(k):
    if not k["online"]:
        return ("☕ <b>Чайник</b>\n\n🔴 Нет связи с чайником "
                f"(статус: {esc(k['status'])}). Проверь питание и Wi-Fi чайника "
                "и интеграцию Tuya в Home Assistant.")
    lines = ["☕ <b>Чайник</b>", "", STATUS.get(k["status"]) or f"⚪ {esc(k['status'])}",
             f"🌡 Сейчас: <b>{fmt_t(k['now'])}</b>"]
    if k["busy"] and k["now"] is not None and k["target"]:
        lines.append(f"<code>{bar(k['now'] / k['target'] * 100)}</code>")
    lines.append(f"🎯 Цель: {fmt_t(k['target'])}")
    if k["mode"]:
        lines.append(f"⚙️ Режим: {mode_label(k['mode'])}")
    keep = "вкл" if k["keep"] else "выкл"
    if k["keep"] and k["keep_min"]:
        keep += f" · {k['keep_min']:.0f} мин"
    lines.append(f"♨️ Поддержание тепла: {keep}")
    return "\n".join(lines)


def all_text():
    """Все сущности чайника в HA «как есть»: чтобы видеть и то, чем бот не управляет."""
    s = states()
    mine = sorted(e for e in s if KETTLE_PREFIX in e)
    if not mine:
        raise KettleError(f"Нет сущностей с «{KETTLE_PREFIX}» в имени. "
                          "Проверь KETTLE_PREFIX и что чайник добавлен в HA (интеграция Tuya).")
    lines = ["🔎 <b>Все параметры чайника в HA</b>", ""]
    for e in mine:
        st = s[e]
        unit = (st.get("attributes") or {}).get("unit_of_measurement")
        lines.append(f"• <code>{esc(e)}</code> = {esc(st.get('state'))}" + (f" {esc(unit)}" if unit else ""))
    hits = [e for e in mine if any(w in e.lower() for w in WATER_WORDS)]
    lines.append("")
    if hits:
        lines.append("💧 Возможно, про воду или ошибки: " + ", ".join(f"<code>{esc(e)}</code>" for e in hits))
    else:
        lines.append("💧 Датчика уровня воды среди параметров нет: чайник его не передаёт.")
    lines.append("Двойники с _2 это те же параметры в °F (HA пересчитывает их в °C): бот их не использует.")
    return "\n".join(lines)


# ------------------------------------------------------------ управление

def _online(k):
    if not k["online"]:
        raise KettleError("Нет связи с чайником")


def _prepare(arg):
    """Проверяет, можно ли греть до температуры arg. -> (состояние, температура)."""
    k = read()
    _online(k)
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


def go_check():
    """Можно ли запускать с текущими настройками. -> состояние."""
    k = read()
    _online(k)
    if k["busy"]:
        raise KettleError("Чайник уже работает")
    return k


def go_summary(k):
    return f"Режим: {mode_label(k['mode'])}\nЦель: {fmt_t(k['target'])}"


def go():
    """Запуск с теми настройками (режим, цель), что сейчас стоят в чайнике."""
    k = go_check()
    call("switch", "turn_on", entity_id=ent("switch", "start"))
    time.sleep(2)
    return f"🔥 Чайник запущен ({mode_label(k['mode'])}, цель {fmt_t(k['target'])})"


def stop():
    call("switch", "turn_off", entity_id=ent("switch", "start"))
    time.sleep(2)
    return "⏹ Чайник выключен"


def set_mode(mode):
    k = read()
    _online(k)
    if k["mode"] is None:
        raise KettleError(f"В HA нет {ent('select', 'work_mode')}")
    if mode not in k["mode_options"]:
        raise KettleError("Недопустимый режим")
    call("select", "select_option", entity_id=ent("select", "work_mode"), option=mode)
    time.sleep(1)
    return f"⚙️ Режим: {mode_label(mode)}"


def set_number(name, arg):
    spec = NUMBERS.get(name)
    if not spec:
        raise KettleError("Неизвестный параметр")
    k = read()
    _online(k)
    n = k["nums"].get(name)
    if n is None:
        raise KettleError(f"В HA нет {ent('number', name)}")
    try:
        v = int(arg)
    except (TypeError, ValueError):
        raise KettleError("Недопустимое значение") from None
    lo, hi = n["min"], n["max"]
    if (lo is not None and v < lo) or (hi is not None and v > hi):
        raise KettleError(f"{spec['label']}: допустимо от {fmt_n(lo)} до {fmt_n(hi)} {spec['unit']}")
    call("number", "set_value", entity_id=ent("number", name), value=v)
    time.sleep(1)
    return f"{spec['icon']} {spec['label']}: {v} {spec['unit']}"


def set_select(name, option):
    spec = SELECTS.get(name)
    if not spec:
        raise KettleError("Неизвестный параметр")
    k = read()
    _online(k)
    q = k["quick"]
    if q is None:
        raise KettleError(f"В HA нет {ent('select', name)}")
    if option not in q["options"]:
        raise KettleError("Недопустимое значение")
    call("select", "select_option", entity_id=ent("select", name), option=option)
    time.sleep(1)
    return f"{spec['icon']} {spec['label']}: {option} {spec['unit']}"


def toggle_keep():
    k = read()
    _online(k)
    if not k["keep_known"]:
        raise KettleError(f"В HA нет {ent('switch', 'heat_preservation')}")
    on = not k["keep"]
    call("switch", "turn_on" if on else "turn_off", entity_id=ent("switch", "heat_preservation"))
    time.sleep(1)
    return "♨️ Поддержание тепла включено" if on else "♨️ Поддержание тепла выключено"


def safe(fn, *args):
    """Вызывает действие и возвращает текст результата или причину ошибки."""
    try:
        return fn(*args)
    except KettleError as e:
        return f"❌ {esc(e)}"
