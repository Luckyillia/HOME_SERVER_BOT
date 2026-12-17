"""Чайник (Home Assistant + Tuya Local): экран, запуск с подтверждением, остановка, ошибки связи."""
import requests

P = "kukhnia_kettle"
MODE, TARGET, START = f"select.{P}_work_mode", f"number.{P}_temperature", f"switch.{P}_start"


def press(world, data):
    from homebot import panel, ui
    world.sent.clear()
    ui.handle_callback({"id": "cb", "data": data, "message": {"message_id": panel.STATE["id"] or 1}})


def last_text(world):
    return world.texts()[-1]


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


def test_start_asks_confirmation_then_heats(world):
    press(world, "x:kst:80")
    assert "Включить чайник" in last_text(world) and "есть вода" in last_text(world)
    assert "x:ksy:80" in world.callbacks() and not world.ha_calls, "до подтверждения чайник не трогаем"
    press(world, "x:ksy:80")
    assert world.ha_calls == [("number", "set_value", {"entity_id": TARGET, "value": 80}),
                              ("switch", "turn_on", {"entity_id": START})], "включение всегда последним"
    t = "\n".join(world.texts())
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
    assert "Чайник выключен" in "\n".join(world.texts()) and "ожидание" in last_text(world)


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


def test_offline_kettle(world):
    from homebot import ui
    world.ha[f"sensor.{P}_status"]["state"] = "unavailable"
    ui.show("kettle")
    assert "Нет связи" in last_text(world)
    assert not [c for c in world.callbacks() if c.startswith("x:k")]
    press(world, "x:ksy:80")
    assert "Нет связи" in last_text(world) and world.ha_calls == []


def test_home_assistant_problems_are_explained(world, monkeypatch):
    from homebot import kettle, ui
    monkeypatch.setattr(kettle, "HA_TOKEN", "")
    ui.show("kettle")
    assert "HA_TOKEN" in last_text(world)
    monkeypatch.setattr(kettle, "HA_TOKEN", "wrong")
    ui.show("kettle")
    assert "отклонил токен" in last_text(world)
    monkeypatch.setattr(kettle, "HA_TOKEN", "t")
    monkeypatch.setattr(kettle, "KETTLE_PREFIX", "nope")
    ui.show("kettle")
    t = last_text(world)
    assert "Не нашёл" in t and f"{P}_start" in t and "KETTLE_PREFIX" in t
    monkeypatch.setattr(kettle, "KETTLE_PREFIX", P)

    def boom(*a, **k):
        raise requests.ConnectionError("refused")
    monkeypatch.setattr(requests, "get", boom)
    ui.show("kettle")
    assert "Home Assistant недоступен" in last_text(world)
