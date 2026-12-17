#!/usr/bin/env python3
"""Обновляет чайник до версии 2: режимы, температуры, поддержание тепла, запуск «как настроено», все параметры.

Нужен уже применённый apply_kettle.py. Запускать из корня проекта (где bot.py), рядом должны лежать
новые kettle.py и test_kettle.py:

    python3 apply_kettle_v2.py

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
NL = {}

UI_SCREEN = r'''# ---- Чайник (Home Assistant)

def _kback():
    return [B("☕ Чайник", "s:kettle:")]


def _kettle_state(title):
    """(состояние, None) или (None, (текст ошибки, кнопки)) для экранов чайника."""
    try:
        return kettle.read(), None
    except kettle.KettleError as e:
        return None, (f"{title}\n\n❌ {esc(e)}", [_kback()])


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
            rows.append([B("▶️ Запустить как настроено", "x:kgo")])
            temps = [t for t in kettle.PRESETS if k["tmin"] <= t <= k["tmax"]]
            rows += rows_of([B(f"🔥 {t} °C", f"x:kst:{t}") for t in temps], 3)
        rows.append([B("⚙️ Режим", "s:kmode:"), B("🎯 Температуры", "s:ktemp:"), B("♨️ Тепло", "s:kkeep:")])
    rows.append([B("🔎 Все параметры", "s:kall:")])
    return kettle.screen_text(k), rows


@screen("kmode")
def s_kmode(arg):
    k, err = _kettle_state("⚙️ <b>Режим работы</b>")
    if err:
        return err
    cur = k["mode"]
    lines = ["⚙️ <b>Режим работы</b>", "", f"Сейчас: <b>{kettle.mode_label(cur)}</b>", "",
             "Режим применяется кнопкой «▶️ Запустить как настроено». Кнопки температур на главном экране "
             "сами включают «нагрев до заданной». Как именно работает каждый режим, решает сам чайник."]
    rows = [[B(("• " if m == cur else "") + (kettle.MODES.get(m) or m), f"x:kmode:{m}")]
            for m in k["mode_options"]]
    rows.append(_kback())
    return "\n".join(lines), rows


@screen("ktemp")
def s_ktemp(arg):
    k, err = _kettle_state("🎯 <b>Температуры</b>")
    if err:
        return err
    lines, rows = ["🎯 <b>Температуры</b>", ""], []
    for name, spec in kettle.NUMBERS.items():
        n = k["nums"].get(name)
        if spec["screen"] != "ktemp" or not n:
            continue
        lines.append(f"{spec['icon']} {spec['label']}: <b>{kettle.fmt_n(n['value'])} {spec['unit']}</b>")
        vals = [v for v in spec["presets"]
                if (n["min"] is None or v >= n["min"]) and (n["max"] is None or v <= n["max"])]
        rows += rows_of([B(("• " if n["value"] == v else "") + f"{spec['icon']} {v}", f"x:kset:{name}:{v}")
                         for v in vals], 3)
    q = k["quick"]
    if q:
        spec = kettle.SELECTS["quick_heat_temperature"]
        shown = q["value"] if q["value"] in q["options"] else "не задана"
        lines.append(f"{spec['icon']} {spec['label']}: <b>{esc(shown)}</b>")
        rows += rows_of([B(("• " if q["value"] == o else "") + f"{spec['icon']} {o}",
                           f"x:ksel:quick_heat_temperature:{o}") for o in q["options"]], 3)
    lines += ["", "Кнопки только задают параметры, чайник они не включают."]
    rows.append(_kback())
    return "\n".join(lines), rows


@screen("kkeep")
def s_kkeep(arg):
    k, err = _kettle_state("♨️ <b>Поддержание тепла</b>")
    if err:
        return err
    spec = kettle.NUMBERS["heat_preservation_time"]
    n = k["nums"].get("heat_preservation_time")
    lines = ["♨️ <b>Поддержание тепла</b>", "", f"Сейчас: <b>{'включено' if k['keep'] else 'выключено'}</b>"]
    rows = []
    if k["keep_known"]:
        rows.append([B("⏸ Выключить" if k["keep"] else "▶️ Включить", "x:kkeep")])
    if n:
        lines.append(f"Время: <b>{kettle.fmt_n(n['value'])} {spec['unit']}</b>")
        vals = [v for v in spec["presets"]
                if (n["min"] is None or v >= n["min"]) and (n["max"] is None or v <= n["max"])]

        def label(v):
            return f"{v // 60} ч" if v >= 60 else f"{v} мин"
        rows += rows_of([B(("• " if n["value"] == v else "") + label(v), f"x:kset:heat_preservation_time:{v}")
                         for v in vals], 3)
    lines += ["", "Время задаётся в минутах."]
    rows.append(_kback())
    return "\n".join(lines), rows


@screen("kall")
def s_kall(arg):
    try:
        text = kettle.all_text()
    except kettle.KettleError as e:
        text = f"🔎 <b>Параметры чайника</b>\n\n❌ {esc(e)}"
    return text, [_kback()]


'''

UI_ACTIONS = r'''    elif cmd == "kst":  # чайник: нагрев до температуры, сначала подтверждение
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
    elif cmd == "kgo":  # чайник: запуск с текущими настройками, сначала подтверждение
        try:
            k = kettle.go_check()
        except kettle.KettleError as e:
            refresh(mid, "kettle", "", f"❌ {esc(e)}")
        else:
            panel.put_text("❓ Запустить чайник?\n" + kettle.go_summary(k) + "\n⚠️ Проверь, что в нём есть вода.",
                           {"inline_keyboard": [[B("✅ Запустить", "x:kgy"), B("✖ Отмена", "s:kettle:")]]})
    elif cmd == "kgy":
        refresh(mid, "kettle", "", kettle.safe(kettle.go))
    elif cmd == "kstop":
        refresh(mid, "kettle", "", kettle.safe(kettle.stop))
    elif cmd == "kmode":
        refresh(mid, "kmode", "", kettle.safe(kettle.set_mode, p[1] if len(p) > 1 else ""))
    elif cmd == "kset":
        name = p[1] if len(p) > 1 else ""
        back = kettle.NUMBERS.get(name, {}).get("screen", "ktemp")
        refresh(mid, back, "", kettle.safe(kettle.set_number, name, p[2] if len(p) > 2 else ""))
    elif cmd == "ksel":
        refresh(mid, "ktemp", "", kettle.safe(kettle.set_select, p[1] if len(p) > 1 else "",
                                              p[2] if len(p) > 2 else ""))
    elif cmd == "kkeep":
        refresh(mid, "kkeep", "", kettle.safe(kettle.toggle_keep))
'''

README_BLOCK = '''## Чайник (Home Assistant + Tuya)

Раздел «☕ Чайник» (`/kettle`, кнопка в «🧰 Ещё») работает через REST API Home Assistant и умеет всё,
что чайник отдаёт в HA:

- главный экран: статус, текущая и целевая температура, режим, поддержание тепла;
- «🔥 40…100 °C»: нагреть до выбранной температуры (режим «до заданной»), с подтверждением;
- «▶️ Запустить как настроено»: запуск с тем режимом и целью, что сейчас стоят, с подтверждением;
- «⏹ Стоп»: выключает сразу;
- «⚙️ Режим», «🎯 Температуры» (цель, остывание после кипячения, быстрый нагрев), «♨️ Тепло» (вкл/выкл и время);
- «🔎 Все параметры»: все сущности чайника в HA как есть, в том числе двойники `_2` (те же параметры в °F), которыми бот не управляет.

Перед включением бот просит подтверждение (в чайнике должна быть вода). Если вода уже не холоднее цели,
кнопки температур не включаются. Датчика уровня воды у чайника нет.

Переменные `~/tgbot/.env`:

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


def replace_region(text, regex, new, what):
    found = list(re.finditer(regex, text, re.M | re.S))
    if len(found) != 1:
        sys.exit(f"Не нашёл блок чайника версии 1 ({what}). Сначала должен быть применён apply_kettle.py. "
                 "Ничего не изменено.")
    m = found[0]
    return text[:m.start()] + new + text[m.end():]


def patch_ui(text):
    text = replace_region(text, r"^# ---- Чайник \(Home Assistant\)[ \t]*\n.*?(?=^# -{10,} команды[ \t]*$)",
                          UI_SCREEN, "экран")
    return replace_region(text, r'^    elif cmd == "kst":.*?(?=^    elif cmd == "kb":[ \t]*$)',
                          UI_ACTIONS, "кнопки")


def patch_conftest(text):
    text = sub_once(text, '            st(f"select.{p}_work_mode", "temp_setting"),',
                    '            st(f"select.{p}_work_mode", "temp_setting",\n'
                    '               options=["setting_quick", "boiling_quick", "temp_setting", "temp_boiling"]),',
                    "режим в фейковом HA")
    return sub_once(text, '            st(f"switch.{p}_start", "off"),',
                    '            st(f"number.{p}_temperature_after_boiling", "40.0", min=40, max=90, step=1),\n'
                    '            st(f"number.{p}_temperature_after_boiling_2", "35.0", min=35, max=90.6, step=1),\n'
                    '            st(f"select.{p}_quick_heat_temperature", "unknown", options=["90"]),\n'
                    '            st(f"switch.{p}_start", "off"),', "новые сущности в фейковом HA")


def patch_readme(text):
    m = re.search(r"^## Чайник[^\n]*\n.*?(?=^## |\Z)", text, re.M | re.S)
    if not m:
        return text.rstrip("\n") + "\n\n" + README_BLOCK
    return text[:m.start()] + README_BLOCK + "\n" + text[m.end():]


def main():
    for rel in ("homebot/ui.py", "tests/conftest.py", "homebot/kettle.py"):
        if not os.path.isfile(os.path.join(ROOT, rel)):
            sys.exit(f"Не нашёл {rel}: запусти скрипт из корня проекта, куда уже применён apply_kettle.py.")
    sources = {"kettle.py": "homebot/kettle.py", "test_kettle.py": "tests/test_kettle.py"}
    for src in sources:
        if not os.path.isfile(os.path.join(HERE, src)):
            sys.exit(f"Нет новой версии {src} рядом со скриптом.")

    new = {}
    for rel, fn, marker in (("homebot/ui.py", patch_ui, 's:kmode:'),
                            ("tests/conftest.py", patch_conftest, "_after_boiling")):
        text = load(rel)
        if marker in text:
            print(f"{rel}: уже версии 2, пропускаю")
            continue
        new[rel] = fn(text)
        try:
            ast.parse(new[rel])
        except SyntaxError as e:
            sys.exit(f"После правки {rel} получился невалидный Python ({e}). Ничего не изменено.")
    if os.path.isfile(os.path.join(ROOT, "README.md")):
        text = load("README.md")
        if "Все параметры" not in text:
            new["README.md"] = patch_readme(text)

    for rel, text in new.items():
        with open(os.path.join(ROOT, rel), "w", encoding="utf-8", newline="") as f:
            f.write(text.replace("\n", NL[rel]))
        print(f"{rel}: обновлён")
    for src, dst in sources.items():
        if os.path.abspath(os.path.join(HERE, src)) != os.path.abspath(os.path.join(ROOT, dst)):
            shutil.copyfile(os.path.join(HERE, src), os.path.join(ROOT, dst))
        print(f"{dst}: обновлён")
    print("\nГотово. Дальше: прогнать тесты, затем sudo systemctl restart tgbot.")


if __name__ == "__main__":
    main()
