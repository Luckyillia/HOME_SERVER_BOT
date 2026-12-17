"""Чайник (Home Assistant + Tuya Local): экраны, запуск, режимы, температуры, поддержание тепла, ошибки связи."""
import requests

P = "kukhnia_kettle"
MODE, TARGET, START = f"select.{P}_work_mode", f"number.{P}_temperature", f"switch.{P}_start"
AFTER, QUICK = f"number.{P}_temperature_after_boiling", f"select.{P}_quick_heat_temperature"
KEEP, KEEP_TIME = f"switch.{P}_heat_preservation", f"number.{P}_heat_preservation_time"


def press(world, data):
    from homebot import panel, ui
    world.sent.clear()
    ui.handle_callback({"id": "cb", "data": data, "message": {"message_id": panel.STATE["id"] or 1}})


def last_text(world):
    return world.texts()[-1]


def all_text(world):
    return "\n".join(world.texts())


# ------------------------------------------------------------ главный экран и быстрый нагрев

def test_screen_idle(world):
    from homebot import ui
    ui.show("kettle")
    t = last_text(world)
    for part in ("Чайник", "ожидание", "Сейчас: <b>67 °C</b>", "Цель: 100 °C",
                 "нагрев до заданной температуры", "Поддержание тепла: выкл"):
        assert part in t, f"нет «{part}»:\n{t}"
    cbs = world.callbacks()
    assert all(f"x:kst:{n}" in cbs for n in (40, 60, 70, 80, 90, 100))
    assert "x:kstop" not in cbs


def test_main_screen_links_to_every_section(world):
    from homebot import ui
    ui.show("kettle")
    cbs = world.callbacks()
    for need in ("x:kgo", "s:kmode:", "s:ktemp:", "s:kkeep:", "s:kall:"):
        assert need in cbs, need


def test_start_asks_confirmation_then_heats(world):
    press(world, "x:kst:80")
    assert "Включить чайник" in last_text(world) and "есть вода" in last_text(world)
    assert "x:ksy:80" in world.callbacks() and not world.ha_calls, "до подтверждения чайник не трогаем"
    press(world, "x:ksy:80")
    assert world.ha_calls == [("number", "set_value", {"entity_id": TARGET, "value": 80}),
                              ("switch", "turn_on", {"entity_id": START})], "включение всегда последним"
    t = all_text(world)
    assert "Чайник включён, нагрев до 80 °C" in t and "нагревается" in t
    assert "x:kstop" in world.callbacks() and "x:kst:80" not in world.callbacks()


def test_work_mode_is_switched_only_when_needed(world):
    press(world, "x:ksy:90")
    assert not [c for c in world.ha_calls if c[0] == "select"]
    world.reset_state()
    world.ha[MODE]["state"] = "boiling_quick"
    press(world, "x:ksy:90")
    kinds = [(d, s) for d, s, _ in world.ha_calls]
    assert kinds == [("select", "select_option"), ("number", "set_value"), ("switch", "turn_on")]
    assert world.ha_calls[0][2] == {"entity_id": MODE, "option": "temp_setting"}


def test_stop(world):
    press(world, "x:ksy:90")
    world.ha_calls.clear()
    press(world, "x:kstop")
    assert world.ha_calls == [("switch", "turn_off", {"entity_id": START})]
    assert "Чайник выключен" in all_text(world) and "ожидание" in last_text(world)


def test_invalid_temperature_never_reaches_kettle(world):
    for data in ("x:kst:5", "x:kst:101", "x:kst:abc", "x:kst:", "x:kst",
                 "x:ksy:5", "x:ksy:101", "x:ksy:abc", "x:ksy:", "x:ksy"):
        press(world, data)
        assert "❌" in last_text(world) and "❌ Ошибка" not in last_text(world), data
    assert world.ha_calls == []


def test_hot_water_is_not_reheated(world):
    world.ha[f"sensor.{P}_current_temperature"]["state"] = "95.0"
    press(world, "x:kst:90")
    assert "Вода уже 95 °C" in last_text(world)
    press(world, "x:ksy:90")
    assert world.ha_calls == []


# ------------------------------------------------------------ запуск как настроено

def test_go_uses_current_settings(world):
    press(world, "x:kgo")
    t = last_text(world)
    assert "Запустить чайник" in t and "Режим: нагрев до заданной температуры" in t and "есть вода" in t
    assert "x:kgy" in world.callbacks() and not world.ha_calls
    press(world, "x:kgy")
    assert world.ha_calls == [("switch", "turn_on", {"entity_id": START})], "режим и цель не трогаем"
    assert "Чайник запущен" in all_text(world) and "x:kstop" in world.callbacks()
    world.ha_calls.clear()
    press(world, "x:kgo")
    assert "уже работает" in last_text(world) and world.ha_calls == []
    press(world, "x:kgy")
    assert "уже работает" in last_text(world) and world.ha_calls == []


# ------------------------------------------------------------ режим

def test_mode_screen_and_change(world):
    from homebot import ui
    ui.show("kmode")
    t = last_text(world)
    assert "Режим работы" in t and "нагрев до заданной температуры" in t
    cbs = world.callbacks()
    for m in ("setting_quick", "boiling_quick", "temp_setting", "temp_boiling"):
        assert f"x:kmode:{m}" in cbs, m
    press(world, "x:kmode:boiling_quick")
    assert world.ha_calls == [("select", "select_option", {"entity_id": MODE, "option": "boiling_quick"})]
    assert "Режим: быстрое кипячение" in all_text(world) and world.ha[MODE]["state"] == "boiling_quick"
    world.ha_calls.clear()
    for data in ("x:kmode:evil", "x:kmode:", "x:kmode"):
        press(world, data)
        assert "❌" in last_text(world) and "❌ Ошибка" not in last_text(world), data
    assert world.ha_calls == []


# ------------------------------------------------------------ температуры

def test_temperature_settings(world):
    from homebot import ui
    ui.show("ktemp")
    t = last_text(world)
    for part in ("Цель нагрева: <b>100 °C</b>", "После кипячения остыть до: <b>40 °C</b>", "Температура быстрого нагрева"):
        assert part in t, f"нет «{part}»:\n{t}"
    cbs = world.callbacks()
    for need in ("x:kset:temperature:80", "x:kset:temperature_after_boiling:50", "x:ksel:quick_heat_temperature:90"):
        assert need in cbs, need
    press(world, "x:kset:temperature:80")
    assert world.ha_calls == [("number", "set_value", {"entity_id": TARGET, "value": 80})], "чайник не включается"
    assert "Цель нагрева: 80 °C" in all_text(world) and world.ha[TARGET]["state"] == "80.0"
    press(world, "x:kset:temperature_after_boiling:50")
    assert world.ha_calls[-1] == ("number", "set_value", {"entity_id": AFTER, "value": 50})
    press(world, "x:ksel:quick_heat_temperature:90")
    assert world.ha_calls[-1] == ("select", "select_option", {"entity_id": QUICK, "option": "90"})
    assert not [c for c in world.ha_calls if c[0] == "switch"]


def test_temperature_limits_and_junk_are_rejected(world):
    for data in ("x:kset:temperature:5", "x:kset:temperature:101", "x:kset:temperature_after_boiling:95",
                 "x:kset:temperature:abc", "x:kset:evil:1", "x:kset", "x:kset:temperature",
                 "x:ksel:quick_heat_temperature:77", "x:ksel:evil:1", "x:ksel"):
        press(world, data)
        assert "❌" in last_text(world) and "❌ Ошибка" not in last_text(world), data
    assert world.ha_calls == []


# ------------------------------------------------------------ поддержание тепла

def test_keep_warm(world):
    from homebot import ui
    ui.show("kkeep")
    t = last_text(world)
    assert "Поддержание тепла" in t and "выключено" in t
    cbs = world.callbacks()
    assert "x:kkeep" in cbs and "x:kset:heat_preservation_time:60" in cbs
    press(world, "x:kkeep")
    assert world.ha_calls == [("switch", "turn_on", {"entity_id": KEEP})]
    assert "Поддержание тепла включено" in all_text(world)
    press(world, "x:kkeep")
    assert world.ha_calls[-1] == ("switch", "turn_off", {"entity_id": KEEP})
    press(world, "x:kset:heat_preservation_time:60")
    assert world.ha_calls[-1] == ("number", "set_value", {"entity_id": KEEP_TIME, "value": 60})
    assert "60 мин" in all_text(world)
    n = len(world.ha_calls)
    press(world, "x:kset:heat_preservation_time:2000")
    assert "❌" in last_text(world) and len(world.ha_calls) == n


# ------------------------------------------------------------ все параметры

def test_all_parameters_screen(world):
    from homebot import ui
    ui.show("kall")
    t = last_text(world)
    for part in (f"{P}_status", f"{P}_temperature_2", f"{P}_quick_heat_temperature", "= 67.0",
                 "Датчика уровня воды среди параметров нет", "в °F"):
        assert part in t, f"нет «{part}»:\n{t}"


def test_water_sensor_is_shown_if_it_ever_appears(world):
    from homebot import ui
    eid = f"sensor.{P}_water_level"
    world.ha[eid] = {"entity_id": eid, "state": "low", "attributes": {}}
    ui.show("kall")
    t = last_text(world)
    assert "Возможно, про воду" in t and eid in t and "Датчика уровня воды среди параметров нет" not in t


# ------------------------------------------------------------ связь

def test_offline_kettle(world):
    from homebot import ui
    world.ha[f"sensor.{P}_status"]["state"] = "unavailable"
    ui.show("kettle")
    assert "Нет связи" in last_text(world)
    assert not [c for c in world.callbacks() if c.startswith("x:k")]
    for data in ("x:ksy:80", "x:kgo", "x:kgy", "x:kmode:boiling_quick", "x:kset:temperature:80", "x:kkeep"):
        press(world, data)
        assert "Нет связи" in last_text(world), data
    assert world.ha_calls == []


def test_home_assistant_problems_are_explained(world, monkeypatch):
    from homebot import kettle, ui
    for screen in ("kettle", "kmode", "ktemp", "kkeep", "kall"):
        monkeypatch.setattr(kettle, "HA_TOKEN", "")
        ui.show(screen)
        assert "HA_TOKEN" in last_text(world), screen
        monkeypatch.setattr(kettle, "HA_TOKEN", "wrong")
        ui.show(screen)
        assert "отклонил токен" in last_text(world), screen
    monkeypatch.setattr(kettle, "HA_TOKEN", "t")
    monkeypatch.setattr(kettle, "KETTLE_PREFIX", "nope")
    ui.show("kettle")
    t = last_text(world)
    assert "Не нашёл" in t and f"{P}_start" in t and "KETTLE_PREFIX" in t
    ui.show("kall")
    assert "Нет сущностей" in last_text(world)
    monkeypatch.setattr(kettle, "KETTLE_PREFIX", P)

    def boom(*a, **k):
        raise requests.ConnectionError("refused")
    monkeypatch.setattr(requests, "get", boom)
    for screen in ("kettle", "kmode", "ktemp", "kkeep", "kall"):
        ui.show(screen)
        assert "Home Assistant недоступен" in last_text(world), screen
