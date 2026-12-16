"""Minecraft: экраны, управление, события из лога, сессии игроков, оповещения и безопасность."""
import datetime
import time



def iso(offset=0.0):
    t = time.time() + offset
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f") + "000Z"


def last_text(world):
    return [t for t in world.texts()][-1]


def press(world, data):
    from homebot import panel, ui
    world.sent.clear()
    ui.handle_callback({"id": "cb", "data": data, "message": {"message_id": panel.STATE["id"] or 1}})


# ------------------------------------------------------------ экраны

def test_main_screen_shows_everything(world):
    from homebot import ui
    ui.show("mc", "atm10")
    t = last_text(world)
    for part in ("atm10", "онлайн", "ATM10 Sky", "NeoForge 1.21.1", "2/20", "Steve, Alex", "Пинг: 12 мс",
                 "TPS <b>20.0</b>", "тик 4.1 мс", "Модов: 2", "Краш-отчётов: 1", "Мир 2.0 GB", "RAM 6.1GiB",
                 "Java до 8G", "all-the-mods-10-sky", "Ошибок в логе (500 строк): 1", "Сегодня"):
        assert part in t, f"нет «{part}» на главном экране Minecraft:\n{t}"
    cbs = world.callbacks()
    for need in ("s:mcp:atm10", "s:mcl:atm10,all", "s:mcs:atm10", "x:mcsave:atm10", "x:mcA:stop:atm10",
                 "x:mcA:restart:atm10", "x:mcmon:atm10", "s:mc:minecraft"):
        assert need in cbs, f"нет кнопки {need}"
    assert "x:mcA:start:atm10" not in cbs


def test_secrets_are_never_shown(world):
    from homebot import ui
    for key, arg in (("mc", "atm10"), ("mcs", "atm10")):
        ui.show(key, arg)
    blob = "\n".join(world.texts())
    assert "supersecret" not in blob and "very-secret-key" not in blob and "RCON_PASSWORD" not in blob
    assert "MEMORY=<code>8G</code>" in blob and "CF_SLUG" in blob   # безопасные переменные видны


def test_stopped_server_screen(world):
    from homebot import ui
    ui.show("mc", "minecraft")
    t = last_text(world)
    assert "⚪" in t and "выключен" in t
    assert "x:mcA:start:minecraft" in world.callbacks() and "x:mcsave:minecraft" not in world.callbacks()
    assert not [r for r in world.rcon], "у выключенного сервера RCON не вызывается"


def test_server_not_found(world):
    from homebot import ui
    ui.show("mc", "nope")
    assert "Не нашёл контейнер" in last_text(world)


def test_players_and_player_screens(world):
    from homebot import ui
    ui.show("mcp", "atm10")
    t = last_text(world)
    assert "Онлайн <b>2/20</b>" in t and "<b>Steve</b>" in t and "41.0 ч" in t and "💀 5" in t and "🏆 1" in t
    assert "s:mcpl:atm10,Steve" in world.callbacks()
    ui.show("mcpl", "atm10,Steve")
    t = last_text(world)
    for part in ("Steve", "в игре", "41.0 ч", "смертей 5", "мобов убито 840", "120.4 км", "Whitelist: ✅", "Оператор: да"):
        assert part in t, f"{part}\n{t}"
    assert "x:mck:atm10,Steve" in world.callbacks() and "x:mcwr:atm10,Steve" in world.callbacks()
    ui.show("mcpl", "atm10,Alex")   # не в whitelist
    assert "x:mcwadd:atm10,Alex" in world.callbacks() and "Whitelist: ❌" in last_text(world)


def test_settings_and_lists(world):
    from homebot import ui
    ui.show("mcs", "atm10")
    t = last_text(world)
    assert "Максимум игроков: <code>20</code>" in t and "difficulty" not in t
    assert "Сложность: <code>нормальный</code>" in t and "Режим: <code>выживание</code>" in t
    assert "Время на остановку: 10 с" in t and "stop_grace_period" in t
    ui.show("mcw", "atm10")
    t = last_text(world)
    assert "Whitelist (1): Steve" in t and "Операторы (1): Steve" in t and "Баны (1): Griefer" in t
    assert "x:mcwr:atm10,Steve" in world.callbacks()


# ------------------------------------------------------------ управление

def test_kick_with_confirmation(world):
    press(world, "x:mck:atm10,Steve")
    assert "Выгнать" in last_text(world) and not world.rcon
    press(world, "x:mcky:atm10,Steve")
    assert ["kick", "Steve", "Кик из Telegram"] in world.rcon
    press(world, "x:mcky:atm10,Bad name!")           # недопустимый ник не доходит до RCON
    assert len([r for r in world.rcon if r[0] == "kick"]) == 1


def test_whitelist_buttons(world):
    press(world, "x:mcwr:atm10,Steve")
    assert ["whitelist", "remove", "Steve"] in world.rcon
    press(world, "x:mcwadd:atm10,Alex")
    assert ["whitelist", "add", "Alex"] in world.rcon


def test_save_and_say_and_raw_command(world):
    from homebot import ui
    press(world, "x:mcsave:atm10")
    assert ["save-all", "flush"] in world.rcon and "Мир сохранён" in "\n".join(world.texts())
    press(world, "x:mcsay:atm10")
    assert ui.PENDING == {"kind": "mcsay", "arg": "atm10"}
    ui.handle_message({"message_id": 5, "chat": {"id": 42}, "text": "Рестарт через 5   минут"})
    assert ["say", "Рестарт через 5 минут"] in world.rcon and not ui.PENDING
    press(world, "x:mcc:atm10")
    ui.handle_message({"message_id": 6, "chat": {"id": 42}, "text": "list"})
    assert ["list"] in world.rcon and "Steve, Alex" in last_text(world)
    press(world, "x:mcwa:atm10")
    ui.handle_message({"message_id": 7, "chat": {"id": 42}, "text": "Bob"})
    assert ["whitelist", "add", "Bob"] in world.rcon


def test_commands(world):
    from homebot import ui
    for text in ("/mc", "/mc atm10", "/mc minecraft", "/mcsay привет", "/mcc list", "/mcc", "/mcsay"):
        world.sent.clear()
        ui.handle_message({"message_id": 1, "chat": {"id": 42}, "text": text})
        assert world.texts(), text
    assert ["say", "привет"] in world.rcon and ["list"] in world.rcon
    world.rcon.clear()
    ui.handle_message({"message_id": 1, "chat": {"id": 42}, "text": "/mcc --host evil list"})
    assert world.rcon == [] or world.rcon[0][0] != "--host"


def test_rcon_never_passes_options(world):
    from homebot import minecraft
    ok, out = minecraft.rcon("atm10", "--password", "x")
    assert not ok and world.rcon == []


def test_graceful_stop_and_restart(world):
    from homebot import dockerx
    world.reset_state()
    dockerx.container_action("atm10", "restart")
    cmds = world.cmds
    save = cmds.index(["docker", "exec", "atm10", "rcon-cli", "save-all", "flush"])
    restart = cmds.index(["docker", "restart", "-t", "180", "atm10"])
    assert save < restart, "сначала сохранение мира, потом перезапуск с запасом времени"
    world.reset_state()
    dockerx.container_action("atm10", "stop")
    assert ["docker", "stop", "-t", "180", "atm10"] in world.cmds
    world.reset_state()
    dockerx.container_action("pihole", "restart")           # обычный контейнер — как раньше
    assert ["docker", "restart", "pihole"] in world.cmds
    assert not [c for c in world.cmds if c[:2] == ["docker", "exec"]]
    world.reset_state()
    dockerx.container_action("minecraft", "start")          # старт не требует сохранения
    assert ["docker", "start", "minecraft"] in world.cmds


def test_mc_buttons_confirm_before_acting(world):
    press(world, "x:mcA:stop:atm10")
    assert "остановить" in last_text(world) and not [c for c in world.cmds if c[:2] == ["docker", "stop"]]
    press(world, "x:mcY:stop:atm10")
    assert ["docker", "stop", "-t", "180", "atm10"] in world.cmds


# ------------------------------------------------------------ события из лога, сессии, оповещения

L = "[05Nov2026 12:34:56.789] [Server thread/INFO] [net.minecraft.server.MinecraftServer/]: "


def test_log_events_sessions_and_notifications(world):
    from homebot import minecraft as mc
    mc.process_logs("atm10")                       # первый вызов только запоминает позицию
    assert not mc.recent_events("atm10")
    world.mc_log = [(iso(1), L + "Steve joined the game"), (iso(2), L + "Alex joined the game"),
                    (iso(3), L + "Steve has made the advancement [Stone Age]"),
                    (iso(4), L + "<Steve> привет"), (iso(5), L + "Steve was slain by Zombie"),
                    (iso(6), L + "Alex left the game"), (iso(7), L + 'Done (55.123s)! For help, type "help"')]
    world.sent.clear()
    mc.process_logs("atm10")
    kinds = [e[1] for e in reversed(mc.recent_events("atm10"))]
    assert kinds == ["join", "join", "adv", "chat", "death", "leave", "start"], kinds
    assert mc.open_players("atm10") == ["Steve"]
    texts = "\n".join(world.texts())
    assert "<b>Steve</b> зашёл" in texts and "<b>Alex</b> вышел" in texts and "запущен за 55.123 с" in texts
    assert "💀" not in texts and "🏆" not in texts       # смерти и достижения по умолчанию без оповещений
    assert all(s["payload"].get("disable_notification") for s in world.sent
               if s["method"] == "sendMessage" and "зашёл" in s["payload"]["text"])
    world.sent.clear()
    mc.process_logs("atm10")                       # те же строки второй раз события не дублируют
    assert len(mc.recent_events("atm10")) == 7 and not world.texts()


def test_first_join_and_death_in_same_batch(world):
    from homebot import minecraft as mc
    mc.process_logs("atm10")
    world.mc_log = [(iso(1), L + "Newbie joined the game"), (iso(2), L + "Newbie fell from a high place")]
    mc.process_logs("atm10")
    assert [e[1] for e in reversed(mc.recent_events("atm10"))] == ["join", "death"]


def test_stop_closes_sessions_and_old_events_are_quiet(world):
    from homebot import minecraft as mc
    from homebot.db import set_setting
    set_setting("mc_last:atm10", int((time.time() - 900) * 1e9))
    world.mc_log = [(iso(-600), L + "Steve joined the game"), (iso(-300), L + "Stopping the server")]
    world.sent.clear()
    mc.process_logs("atm10")
    assert mc.open_players("atm10") == [] and not world.texts()      # событие из прошлого: записали, не сообщали
    assert [e[1] for e in reversed(mc.recent_events("atm10"))] == ["join", "stop"]


def test_poll_reconcile_cache_and_home_line(world):
    from homebot import minecraft as mc, ui
    mc.CACHE["_servers"] = ["atm10", "minecraft"]
    mc.process_logs("atm10")
    mc.poll("atm10", "running", 0)
    assert sorted(mc.open_players("atm10")) == ["Alex", "Steve"]     # найдены по списку игроков
    mc.poll("minecraft", "exited", 0)
    line = mc.summary_line()
    assert "atm10: 2/20 онлайн · TPS 20" in line and "minecraft: ⚪ выключен" in line
    ui.show("home")
    assert "🎮" in last_text(world) and "s:mc:" in world.callbacks()
    n, peak, total = mc.today_stats("atm10")
    assert n == 2 and peak == 2 and total >= 0
    mc.poll("atm10", "exited", 1)                                    # сервер остановился → сессии закрыты
    assert mc.open_players("atm10") == []


def test_unresponsive_server_alert_and_recovery(world):
    from homebot import minecraft as mc
    mc.process_logs("atm10")
    world.mc_listening = False
    world.sent.clear()
    for i in range(3):
        mc.poll("atm10", "running", i)
    assert any("не отвечает" in t for t in world.texts())
    world.sent.clear()
    mc.poll("atm10", "running", 4)
    assert not any("не отвечает" in t for t in world.texts())
    world.mc_listening = True
    mc.poll("atm10", "running", 5)
    assert any("снова отвечает" in t for t in world.texts())


def test_low_tps_alert_has_cooldown(world):
    from homebot import minecraft as mc, tg
    tg.LAST_ALERT.clear()
    world.tps_out = "Overall: Mean tick time: 80.0 ms. Mean TPS: 12.5"
    mc.process_logs("atm10")
    world.sent.clear()
    for i in range(6):
        mc.poll("atm10", "running", i)
    alerts = [t for t in world.texts() if "TPS 12.5" in t]
    assert len(alerts) == 1, "предупреждение о лагах не чаще раза в 30 минут"


def test_server_discovery(world, monkeypatch):
    from homebot import minecraft as mc
    assert [c["name"] for c in mc.servers()] == ["atm10", "minecraft"]
    assert mc.pick()["name"] == "atm10"                 # запущенный предпочтительнее остановленного
    assert mc.pick("minecraft")["name"] == "minecraft" and mc.pick("nope") is None
    monkeypatch.setattr(mc, "MC_CONTAINER", "minecraft")
    assert [c["name"] for c in mc.servers()] == ["minecraft"]


def test_monitor_kind_mc(world):
    from homebot import minecraft as mc, monitors
    assert "добавлен" in mc.ensure_monitor("atm10") and "уже есть" in mc.ensure_monitor("atm10")
    m = next(x for x in monitors.load() if x["kind"] == "mc")
    ok, ms, msg = monitors.check(m, {})
    assert ok and "2/20 игроков" in msg
    world.mc_listening = False
    ok, ms, msg = monitors.check(m, {})
    assert not ok
    assert "host:port" in monitors.monitor_cmd(["add", "mc", "no-port", "Bad"])
    reply = monitors.monitor_cmd(["add", "mc", "127.0.0.1:25566", "Second"])
    assert "❌" not in reply and any(x["name"] == "Second" and x["kind"] == "mc" for x in monitors.load())


def test_works_without_data_dir(world, monkeypatch):
    """Если /data не смонтирована на хост, экраны всё равно работают и подсказывают, что делать."""
    from homebot import minecraft as mc, ui
    monkeypatch.setattr(mc, "data_dir", lambda info: None)
    shown = []
    for key, arg in (("mc", "atm10"), ("mcp", "atm10"), ("mcpl", "atm10,Steve"), ("mcs", "atm10"), ("mcw", "atm10")):
        world.sent.clear()
        ui.show(key, arg)
        assert world.texts() and "❌ Ошибка" not in "\n".join(world.texts()), key
        shown += world.texts()
    assert "Папка /data не видна" in shown[0] and "Папка /data не видна" in shown[3]


def test_malformed_buttons_do_not_crash(world):
    for data in ("x:mck:atm10", "x:mcky:", "x:mcwr:atm10", "x:mcwadd:x", "x:mcA:start"):
        press(world, data)
        assert not any("❌ Ошибка" in t for t in world.texts()), data
        assert world.texts() and not [c for c in world.cmds if c[:2] in (["docker", "stop"], ["docker", "start"])]
