#!/usr/bin/env python3
"""Подключает чайник к боту.

Кладёт kettle.py в homebot/, test_kettle.py в tests/ и правит homebot/config.py, homebot/ui.py,
tests/conftest.py и README.md. Запускать из корня проекта (где bot.py и папка homebot/):

    python apply_kettle.py

Пока не найдены все нужные места, ничего не записывается. Повторный запуск безопасен.
"""
import ast
import os
import re
import shutil
import sys

try:
    sys.stdout.reconfigure(errors="replace")
except AttributeError:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.getcwd()
NL = {}   # перенос строки в каждом файле (LF или CRLF), чтобы сохранить его как был

CONFIG_BLOCK = '''# --- Умный чайник (Home Assistant + интеграция Tuya Local)
HA_URL = os.environ.get("HA_URL", "http://127.0.0.1:8123")
HA_TOKEN = os.environ.get("HA_TOKEN", "")
KETTLE_PREFIX = os.environ.get("KETTLE_PREFIX", "kukhnia_kettle")  # общая часть имён сущностей чайника в HA
'''

UI_SCREEN = r'''# ---- Чайник (Home Assistant)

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
            temps = [t for t in kettle.PRESETS if k["tmin"] <= t <= k["tmax"]]
            rows += rows_of([B(f"🔥 {t} °C", f"x:kst:{t}") for t in temps], 3)
    return kettle.screen_text(k), rows


'''

UI_ACTIONS = r'''    elif cmd == "kst":  # чайник: подтверждение перед включением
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
    elif cmd == "kstop":
        refresh(mid, "kettle", "", kettle.safe(kettle.stop))
'''

CONF_METHODS = r'''    # ---- Home Assistant (чайник)
    HA_P = "kukhnia_kettle"

    def _ha_default(self):
        p = self.HA_P

        def st(eid, state, **attrs):
            return {"entity_id": eid, "state": state, "attributes": attrs}
        items = [
            st(f"sensor.{p}_current_temperature", "67.0"),
            st(f"sensor.{p}_current_temperature_2", "0.0"),     # двойник из профиля: бот его не читает
            st(f"sensor.{p}_status", "standby"),
            st(f"select.{p}_work_mode", "temp_setting"),
            st(f"number.{p}_temperature", "100.0", min=40, max=100, step=1),
            st(f"number.{p}_temperature_2", "90.6", min=90.5, max=100, step=1),
            st(f"number.{p}_heat_preservation_time", "0.0", min=0, max=1440, step=5),
            st(f"switch.{p}_start", "off"),
            st(f"switch.{p}_heat_preservation", "off"),
            st("sun.sun", "below_horizon"),
        ]
        return {s["entity_id"]: s for s in items}

    def _ha_auth(self, kw):
        return (kw.get("headers") or {}).get("Authorization") == "Bearer t"

    def _ha_apply(self, domain, service, data):
        eid, p = data["entity_id"], self.HA_P
        if domain == "number" and service == "set_value":
            self.ha[eid]["state"] = str(float(data["value"]))
        elif domain == "select" and service == "select_option":
            self.ha[eid]["state"] = data["option"]
        elif domain == "switch":
            on = service == "turn_on"
            self.ha[eid]["state"] = "on" if on else "off"
            if eid == f"switch.{p}_start":
                self.ha[f"sensor.{p}_status"]["state"] = "heating" if on else "standby"

'''

CONF_POST = r'''        if "/api/services/" in url:  # Home Assistant: вызов службы
            if not self._ha_auth(kw):
                return Resp(401, {})
            domain, service = url.rsplit("/api/services/", 1)[1].split("/")
            data = dict(kw.get("json") or {})
            self.ha_calls.append((domain, service, data))
            self._ha_apply(domain, service, data)
            return Resp(200, [])
'''

CONF_GET = r'''        if url.endswith("/api/states"):  # Home Assistant: все состояния
            if not self._ha_auth(kw):
                return Resp(401, {})
            return Resp(200, list(self.ha.values()))
'''

CONF_PATCH = '''    monkeypatch.setattr(kettle, "HA_TOKEN", "t")
    monkeypatch.setattr(kettle, "HA_URL", "http://127.0.0.1:8123")
'''

README_BLOCK = '''
## Чайник (Home Assistant + Tuya Local)

Раздел «☕ Чайник» (`/kettle`, кнопка в «🧰 Ещё») показывает статус, текущую и целевую температуру и режим,
а кнопками «🔥 40…100 °C» греет воду до выбранной температуры. Перед включением бот спрашивает подтверждение
(в чайнике должна быть вода), «⏹ Стоп» выключает сразу. Если вода уже не холоднее цели, бот не включается.

Бот ходит в REST API Home Assistant. Переменные `~/tgbot/.env`:

| Переменная | Значение |
|---|---|
| `HA_TOKEN` | долгосрочный токен (профиль HA → «Безопасность»), обязательно |
| `HA_URL` | адрес HA, по умолчанию `http://127.0.0.1:8123` |
| `KETTLE_PREFIX` | общая часть имён сущностей, по умолчанию `kukhnia_kettle` (`sensor.kukhnia_kettle_status` и т. д.) |

После изменения `.env`: `sudo systemctl restart tgbot`.
'''


# ------------------------------------------------------------ помощники

def load(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8", newline="") as f:
        raw = f.read()
    NL[rel] = "\r\n" if "\r\n" in raw else "\n"
    return raw.replace("\r\n", "\n")


def sub_once(text, old, new, what):
    if text.count(old) != 1:
        sys.exit(f"Не нашёл место для правки ({what}): {old!r}. Файл отличается от ожидаемого, "
                 "ничего не изменено.")
    return text.replace(old, new)


def insert_line(text, regex, block, after, what):
    found = list(re.finditer(regex, text, re.M))
    if len(found) != 1:
        sys.exit(f"Не нашёл место для вставки ({what}). Файл отличается от ожидаемого, ничего не изменено.")
    m = found[0]
    pos = m.end() + 1 if after else m.start()
    return text[:pos] + block + text[pos:]


def patch_config(text):
    return text.rstrip("\n") + "\n\n" + CONFIG_BLOCK


def patch_ui(text):
    text = sub_once(text, "from . import dockerx, integrations, mcui, minecraft, monitors, network, panel, system, tools",
                    "from . import dockerx, integrations, kettle, mcui, minecraft, monitors, network, panel, system, tools",
                    "импорт модулей")
    text = sub_once(text, '[B("❓ Помощь", "s:help:")]]',
                    '[B("☕ Чайник", "s:kettle:"), B("❓ Помощь", "s:help:")]]', "кнопка в «Ещё»")
    text = sub_once(text, '("dice", "🎲 Кубик")', '("kettle", "☕ Чайник"), ("dice", "🎲 Кубик")',
                    "команда /kettle")
    text = sub_once(text, '"reminders", "more")}', '"reminders", "more", "kettle")}', "CMD_SCREENS")
    text = insert_line(text, r"^# -{10,} команды[ \t]*$", UI_SCREEN, False, "экран чайника")
    return insert_line(text, r'^    elif cmd == "kb":[ \t]*$', UI_ACTIONS, False, "кнопки чайника")


def patch_conftest(text):
    text = sub_once(text, "from homebot import db, dockerx, integrations, mcping, minecraft, panel",
                    "from homebot import db, dockerx, integrations, kettle, mcping, minecraft, panel",
                    "импорт в фикстуре")
    text = insert_line(text, r'^    monkeypatch\.setattr\(integrations, "PIHOLE_PASSWORD", ""\)[ \t]*$',
                       CONF_PATCH, True, "настройки фикстуры")
    text = insert_line(text, r"^        self\.cmds\.clear\(\)[ \t]*$",
                       "        self.ha, self.ha_calls = self._ha_default(), []\n", True, "reset_state")
    text = insert_line(text, r"^    # ---- Telegram и HTTP[ \t]*$", CONF_METHODS, False, "методы Home Assistant")
    text = insert_line(text, r'^        if "/api/auth" in url:[ \t]*$', CONF_POST, False, "post")
    return insert_line(text, r'^        if "/api/server/version" in url:[ \t]*$', CONF_GET, False, "get")


def main():
    for rel in ("homebot/config.py", "homebot/ui.py", "tests/conftest.py"):
        if not os.path.isfile(os.path.join(ROOT, rel)):
            sys.exit(f"Не нашёл {rel}: запусти скрипт из корня проекта (там, где bot.py).")
    sources = {"kettle.py": "homebot/kettle.py", "test_kettle.py": "tests/test_kettle.py"}
    for src, dst in sources.items():
        if not os.path.isfile(os.path.join(HERE, src)) and not os.path.isfile(os.path.join(ROOT, dst)):
            sys.exit(f"Нет файла {src} рядом со скриптом.")

    new = {}
    for rel, fn, marker in (("homebot/config.py", patch_config, "HA_TOKEN"),
                            ("homebot/ui.py", patch_ui, "kettle"),
                            ("tests/conftest.py", patch_conftest, "_ha_default")):
        text = load(rel)
        if marker in text:
            print(f"{rel}: уже подключено, пропускаю")
            continue
        new[rel] = fn(text)
        try:
            ast.parse(new[rel])
        except SyntaxError as e:
            sys.exit(f"После правки {rel} получился невалидный Python ({e}). Ничего не изменено.")
    readme = os.path.join(ROOT, "README.md")
    if os.path.isfile(readme):
        text = load("README.md")
        if "## Чайник" not in text:
            new["README.md"] = text.rstrip("\n") + "\n" + README_BLOCK

    for rel, text in new.items():   # все проверки пройдены, теперь пишем
        with open(os.path.join(ROOT, rel), "w", encoding="utf-8", newline="") as f:
            f.write(text.replace("\n", NL[rel]))
        print(f"{rel}: обновлён")
    for src, dst in sources.items():
        if os.path.isfile(os.path.join(HERE, src)):
            shutil.copyfile(os.path.join(HERE, src), os.path.join(ROOT, dst))
            print(f"{dst}: положен")
    print("\nГотово. Дальше: python -m pytest tests -q, потом на сервере добавить HA_TOKEN в ~/tgbot/.env "
          "и sudo systemctl restart tgbot.")


if __name__ == "__main__":
    main()
