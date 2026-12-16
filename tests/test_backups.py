"""Бэкапы мира: экраны, создание копии, извлечение мира и района, предупреждения.

Часть тестов идёт с НАСТОЯЩИМ restic (если он установлен): так проверяется разбор его JSON и восстановление файлов.
"""
import os
import shutil
import time

import pytest


def press(world, data):
    from homebot import panel, ui
    world.sent.clear()
    ui.handle_callback({"id": "cb", "data": data, "message": {"message_id": panel.STATE["id"] or 1}})


def last_text(world):
    return world.texts()[-1]


def say(world, text):
    from homebot import ui
    world.sent.clear()
    ui.handle_message({"message_id": 9, "chat": {"id": 42}, "text": text})


# ------------------------------------------------------------ экраны

def test_backups_screen(world):
    from homebot import ui
    ui.show("mcb", "atm10")
    t = last_text(world)
    for part in ("Копий: <b>3</b>", "1.2 GB", "🟢 Последняя", "Последние копии", "+32.4 MB"):
        assert part in t, f"{part}\n{t}"
    sid = world.snaps[0]["short_id"]
    assert "x:mcbnow:atm10" in world.callbacks() and f"s:mcbs:atm10,{sid}" in world.callbacks()


def test_stale_marker_and_snapshot_screen(world):
    from homebot import ui
    world.snaps = world.snaps[2:]            # осталась только копия 26-часовой давности
    ui.show("mcb", "atm10")
    assert "🟡 Последняя" in last_text(world) and "ждать игроков" in last_text(world)
    ui.show("mcbs", f"atm10,{world.snaps[0]['short_id']}")
    t = last_text(world)
    assert "Копия" in t and "/data" in t and "atm10" in t
    cbs = world.callbacks()
    assert any(c.startswith("x:mcbx:atm10,") for c in cbs) and any(c.startswith("x:mcbr:atm10,") for c in cbs)
    ui.show("mcbs", "atm10,deadbeef")
    assert "Копия не найдена" in last_text(world)


def test_no_backup_container(world, monkeypatch):
    from homebot import backups, ui
    monkeypatch.setattr(backups, "MC_BACKUP_CONTAINER", "nope")
    ui.show("mcb", "atm10")
    assert "не найден" in last_text(world) and "README" in last_text(world)
    ui.show("mc", "atm10")
    assert "📦 Последняя копия" not in last_text(world)


def test_main_screen_has_backup_line_and_button(world):
    from homebot import ui
    ui.show("mc", "atm10")
    assert "📦 Последняя копия: " in last_text(world) and "всего 3" in last_text(world)
    assert "s:mcb:atm10" in world.callbacks()


def test_restic_error_is_shown_not_crashing(world):
    from homebot import ui
    world.backup_exec = lambda args: ("", 1)
    ui.show("mcb", "atm10")
    assert "restic не отвечает" in last_text(world)
    ui.show("mc", "atm10")
    assert "⚠️ restic не отвечает" in last_text(world)


# ------------------------------------------------------------ действия

def test_backup_now(world):
    press(world, "x:mcbnow:atm10")
    assert ["backup", "now"] in world.backup_calls
    assert "Копия сделана" in "\n".join(world.texts()) and "Копий: <b>4</b>" in last_text(world)


def test_extract_whole_world(world):
    sid = world.snaps[1]["short_id"]
    press(world, f"x:mcbx:atm10,{sid}")
    t = last_text(world)
    restore = [c for c in world.backup_calls if c[:2] == ["restic", "restore"]][0]
    assert restore[restore.index("--target") + 1] == f"/restore/world-{sid}"
    assert restore[restore.index("--include") + 1] == "/data/world"
    chown = [c for c in world.backup_calls if c[0] == "chown"][0]
    assert chown[-1] == f"/restore/world-{sid}" and ":" in chown[2]
    assert "docker stop -t 180 atm10" in t and "_before_restore_" in t and str(world.restore_dir) in t
    assert "docker start atm10" in t and "пропадёт" in t


def test_extract_region(world):
    from homebot import ui
    sid = world.snaps[0]["short_id"]
    press(world, f"x:mcbr:atm10,{sid}")
    assert ui.PENDING == {"kind": "mcbreg", "arg": f"atm10,{sid}"}
    say(world, "-1200 350")
    t = last_text(world)
    includes = [c[i + 1] for c in world.backup_calls if c[:2] == ["restic", "restore"]
                for i, a in enumerate(c) if a == "--include"]
    assert includes == ["/data/world/region/r.-3.0.mca", "/data/world/entities/r.-3.0.mca", "/data/world/poi/r.-3.0.mca"]
    assert t.count("cp -a") == 6 and "restore_saved" in t and "docker stop -t 180 atm10" in t and "512×512" in t
    say(world, "x") if False else None
    press(world, f"x:mcbr:atm10,{sid}")
    say(world, "40 -80 nether")
    assert "/data/world/DIM-1/region/r.0.-1.mca" in "\n".join(" ".join(c) for c in world.backup_calls)
    press(world, f"x:mcbr:atm10,{sid}")
    say(world, "привет")
    assert "Нужны два числа" in last_text(world)


def test_region_math():
    from homebot import backups
    for x, z, name in ((0, 0, "r.0.0"), (511, 511, "r.0.0"), (512, -1, "r.1.-1"), (-1, -512, "r.-1.-1"),
                       (-513, 1024, "r.-2.2")):
        assert backups.region_includes("/data", "world", x, z)[0].endswith(f"/region/{name}.mca"), (x, z)


def test_restore_mount_missing(world):
    world.no_restore_mount = True
    press(world, f"x:mcbx:atm10,{world.snaps[0]['short_id']}")
    assert "/restore" in last_text(world) and "compose" in last_text(world)


def test_malformed_backup_buttons(world):
    for data in ("x:mcbx:atm10", "x:mcbr:", "s:mcbs:atm10", "s:mcb:"):
        press(world, data)
        assert not any("❌ Ошибка" in t for t in world.texts()), data


# ------------------------------------------------------------ предупреждения

def test_stale_alert_only_when_players_played(world):
    from homebot import backups, minecraft as mc, tg
    tg.LAST_ALERT.clear()
    world.snaps = world.snaps[2:]            # последняя копия 26 ч назад
    world.sent.clear()
    backups.check_stale()
    assert not world.texts(), "игроков не было: копии законно стоят"
    mc.open_session("atm10", "Steve", time.time() - 600)
    backups.check_stale()
    assert any("Последняя копия мира была" in t for t in world.texts())
    world.sent.clear()
    backups.check_stale()
    assert not world.texts(), "не чаще раза в 6 часов"


def test_alert_when_no_snapshots_but_players_play(world):
    from homebot import backups, minecraft as mc, tg
    tg.LAST_ALERT.clear()
    world.snaps = []
    mc.open_session("atm10", "Steve", time.time() - 60)
    backups.check_stale()
    assert any("Копий мира ещё нет" in t for t in world.texts())


def test_restic_down_alert(world):
    from homebot import backups, tg
    tg.LAST_ALERT.clear()
    world.backup_exec = lambda args: ("", 1)
    backups.check_stale()
    assert any("restic не отвечает" in t for t in world.texts())


# ------------------------------------------------------------ настоящий restic

RESTIC = shutil.which("restic")


@pytest.mark.skipif(not RESTIC, reason="restic не установлен")
def test_with_real_restic(world, tmp_path):
    from homebot import backups
    data = world.mc_dir
    big = os.urandom(300_000)
    (data / "world" / "region").mkdir(parents=True, exist_ok=True)
    (data / "world" / "region" / "r.-3.0.mca").write_bytes(big)
    (data / "world" / "entities").mkdir(exist_ok=True)
    (data / "world" / "entities" / "r.-3.0.mca").write_bytes(b"entities")
    (data / "world" / "level.dat").write_bytes(b"level")
    tail = world.attach_real_restic(RESTIC, tmp_path / "repo", data)
    assert tail("init", "-q").returncode == 0
    assert tail("backup", "-q", "--host", "mc-backup", "--tag", "atm10", "--exclude", "*.jar", str(data)).returncode == 0
    snaps = backups.snapshots(ttl=0)
    assert len(snaps) == 1 and snaps[0]["paths"] == [str(data)] and snaps[0]["_ts"] > time.time() - 120
    assert backups.repo_size(ttl=0) > 300_000 * 0.9
    ok, msg = backups.backup_now()
    assert ok and len(backups.snapshots(ttl=0)) == 2
    # район: восстанавливается ровно нужный файл, побайтно
    sid = backups.snapshots(ttl=0)[0]["short_id"]
    text = backups.extract_region_text(f"atm10,{sid}", ["-1200", "350"])
    assert "✅" in text and "r.-3.0.mca" in text, text
    restored = world.restore_dir / f"region-{sid}--1200_350" / str(data).lstrip("/") / "world" / "region" / "r.-3.0.mca"
    assert restored.read_bytes() == big
    assert not (world.restore_dir / f"region-{sid}--1200_350" / str(data).lstrip("/") / "world" / "level.dat").exists()
    # весь мир
    text = backups.extract_world_text("atm10", sid)
    assert "✅" in text
    whole = world.restore_dir / f"world-{sid}" / str(data).lstrip("/") / "world"
    assert (whole / "level.dat").read_bytes() == b"level" and (whole / "region" / "r.-3.0.mca").read_bytes() == big
