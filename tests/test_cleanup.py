"""Очистка копий: правила хранения, удаление по возрасту, удаление одной копии, автоочистка, защита от потерь."""
import os
import shutil
import time

import pytest
from conftest import make_snaps

DAY = 86400
AGES = (3600, 3 * 3600, 26 * 3600, 3 * DAY, 10 * DAY, 20 * DAY, 40 * DAY, 60 * DAY)
RESTIC = shutil.which("restic")


def press(world, data):
    from homebot import panel, ui
    world.sent.clear()
    ui.handle_callback({"id": "cb", "data": data, "message": {"message_id": panel.STATE["id"] or 1}})


def last_text(world):
    return world.texts()[-1]


@pytest.fixture
def many(world):
    world.snaps = make_snaps(AGES)
    return world


def forgets(world):
    return [c for c in world.backup_calls if c[:2] == ["restic", "forget"]]


def test_cleanup_screen(many):
    from homebot import ui
    ui.show("mcbc", "atm10")
    t = last_text(many)
    for part in ("Копий: <b>8</b>", "Правила хранения (из mc-backup)", "--keep-hourly 24", "Три самые новые",
                 "можно удалить: <b>5</b>", "Автоочистка раз в сутки в 4:00: ⚪ выключена"):
        assert part in t, f"{part}\n{t}"
    cbs = many.callbacks()
    for need in ("x:mcbc:atm10,rules", "x:mcbc:atm10,7", "x:mcbc:atm10,14", "x:mcbc:atm10,30", "x:mcba:atm10",
                 "s:mcb:atm10"):
        assert need in cbs, need
    ui.show("mcb", "atm10")
    assert "s:mcbc:atm10" in many.callbacks()


def test_nothing_to_delete(world):
    from homebot import ui
    ui.show("mcbc", "atm10")
    assert "удалять нечего" in last_text(world) and not any("rules" in c for c in world.callbacks())
    press(world, "x:mcbc:atm10,7")
    assert "Удалять нечего" in "\n".join(world.texts())
    assert not [c for c in forgets(world) if "--prune" in c], "ничего не удаляется"


def test_apply_rules_needs_confirmation(many):
    press(many, "x:mcbc:atm10,rules")
    assert "Удалить <b>5</b>" in last_text(many) and "нельзя отменить" in last_text(many)
    assert not [c for c in forgets(many) if "--prune" in c], "до подтверждения ничего не удаляется"
    press(many, "x:mcbcy:atm10,rules")
    prune = [c for c in forgets(many) if "--prune" in c][0]
    assert prune[prune.index("--keep-last") + 1] == "3" and "--keep-hourly" in prune
    assert len(many.snaps) == 3 and "Удалено копий: 5" in "\n".join(many.texts())


def test_delete_older_than_days(many):
    press(many, "x:mcbc:atm10,14")
    assert "Удалить <b>3</b>" in last_text(many)
    press(many, "x:mcbcy:atm10,14")
    prune = [c for c in forgets(many) if "--prune" in c][0]
    assert prune[prune.index("--keep-within") + 1] == "14d" and prune[prune.index("--keep-last") + 1] == "3"
    assert len(many.snaps) == 5


def test_bad_modes_are_rejected(many):
    for mode in ("abc", "0", "9999", "rules; rm -rf /"):
        press(many, f"x:mcbc:atm10,{mode}")
        assert "Непонятный режим" in last_text(many), mode
    assert not forgets(many)


def test_delete_single_snapshot(many):
    older = many.snaps[5]
    press(many, f"x:mcbd:atm10,{older['short_id']}")
    assert "Удалить копию" in last_text(many) and not [c for c in forgets(many) if "--prune" in c]
    press(many, f"x:mcbdy:atm10,{older['short_id']}")
    prune = [c for c in forgets(many) if "--prune" in c][0]
    assert older["id"] in prune and len(many.snaps) == 7
    assert "Копия удалена" in "\n".join(many.texts())


def test_newest_and_last_two_are_protected(many):
    newest = many.snaps[0]["short_id"]
    press(many, f"x:mcbd:atm10,{newest}")
    assert "нельзя" in last_text(many) and not forgets(many)
    press(many, f"x:mcbdy:atm10,{newest}")
    assert "нельзя" in last_text(many) and not [c for c in forgets(many) if "--prune" in c]
    many.snaps = many.snaps[:2]
    press(many, f"x:mcbdy:atm10,{many.snaps[1]['short_id']}")
    assert "две копии" in last_text(many) and len(many.snaps) == 2


def test_repository_busy(many):
    many.forget_locked = True
    press(many, "x:mcbcy:atm10,rules")
    assert "хранилище занято" in "\n".join(many.texts()) and len(many.snaps) == 8
    from homebot import ui
    ui.show("mcbc", "atm10")
    assert "хранилище занято" in last_text(many)


def test_auto_prune_toggle_and_run(many):
    from homebot import backups
    assert backups.auto_prune_once() is None                      # выключена: ничего не делает
    press(many, "x:mcba:atm10")
    assert backups.autoprune_enabled() and "включена" in "\n".join(many.texts())
    many.sent.clear()
    assert backups.auto_prune_once() == 5 and len(many.snaps) == 3
    msg = [s for s in many.sent if s["method"] == "sendMessage"][-1]["payload"]
    assert "Автоочистка копий мира: удалено 5" in msg["text"] and msg["disable_notification"]
    assert backups.auto_prune_once() == 0                         # повторно удалять нечего
    press(many, "x:mcba:atm10")
    assert not backups.autoprune_enabled() and backups.auto_prune_once() is None


def test_policy_validation_and_safety(world, monkeypatch):
    from homebot import backups, dockerx
    ok = backups.parse_policy("--keep-hourly 24 --keep-daily 7 --keep-within 1y2m")
    assert ok == ["--keep-hourly", "24", "--keep-daily", "7", "--keep-within", "1y2m"]
    for bad in ("", "--keep-daily", "--keep-daily x", "--prune --keep-daily 7", "--repo /etc --keep-daily 7",
                "--keep-daily 7 && ls", "--keep-tag x"):
        assert backups.parse_policy(bad) is None, bad
    assert backups.with_safety(["--keep-daily", "7"]) == ["--keep-daily", "7", "--keep-last", "3"]
    assert backups.with_safety(["--keep-last", "10"]) == ["--keep-last", "10"]
    assert backups.age_policy(7) == ["--keep-within", "7d", "--keep-last", "3"]
    assert backups.retention()[1] == "из mc-backup"
    real_inspect = dockerx.inspect
    monkeypatch.setattr(dockerx, "inspect", lambda n: {"Config": {"Env": ["PRUNE_RESTIC_RETENTION=--evil 1"]}})
    args, source = backups.retention()
    assert source == "по умолчанию" and args[0] == "--keep-hourly"
    monkeypatch.setattr(dockerx, "inspect", lambda n: (_ for _ in ()).throw(RuntimeError("нет контейнера")))
    assert backups.retention()[1] == "по умолчанию"
    monkeypatch.setattr(dockerx, "inspect", real_inspect)


def test_malformed_cleanup_buttons(many):
    for data in ("x:mcbc:atm10", "x:mcbcy:", "x:mcbd:atm10", "x:mcbdy:", "s:mcbc:", "x:mcba:"):
        press(many, data)
        assert not any("❌ Ошибка" in t for t in many.texts()), data


# ------------------------------------------------------------ настоящий restic

@pytest.mark.skipif(not RESTIC, reason="restic не установлен")
def test_cleanup_with_real_restic(world, tmp_path):
    from homebot import backups
    data = world.mc_dir
    tail = world.attach_real_restic(RESTIC, tmp_path / "repo", data)
    assert tail("init", "-q").returncode == 0
    keep_bytes = None
    for age in (40 * DAY, 20 * DAY, 10 * DAY, 3 * DAY, DAY, 3600, 0):
        payload = os.urandom(200_000)                      # у каждой копии свои данные, чтобы очистка освободила место
        (data / "world" / "region").mkdir(parents=True, exist_ok=True)
        (data / "world" / "region" / "r.0.0.mca").write_bytes(payload)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - age))
        assert tail("backup", "-q", "--time", stamp, "--host", "mc-backup", "--tag", "atm10", str(data)).returncode == 0
        keep_bytes = payload
    assert len(backups.snapshots(ttl=0)) == 7
    # план совпадает с тем, что действительно удалится
    remove, keep = backups.forget_plan(backups.age_policy(7))
    assert len(remove) == 3 and len(keep) == 4 and remove[0]["_ts"] < remove[-1]["_ts"]
    ids = {s["id"] for s in remove}
    before = backups.repo_size(ttl=0)
    n, freed = backups.prune(backups.age_policy(7))
    assert n == 3 and freed and freed > 0 and backups.repo_size(ttl=0) < before
    assert ids.isdisjoint({s["id"] for s in backups.snapshots(ttl=0)})
    # самая новая копия цела и восстанавливается
    sid = backups.snapshots(ttl=0)[0]["short_id"]
    assert "✅" in backups.extract_region_text(f"atm10,{sid}", ["0", "0"])
    restored = world.restore_dir / f"region-{sid}-0_0" / str(data).lstrip("/") / "world" / "region" / "r.0.0.mca"
    assert restored.read_bytes() == keep_bytes
    # одну копию можно удалить, самую новую нет
    oldest = backups.snapshots(ttl=0)[-1]
    assert backups.delete_snapshot(oldest["short_id"])[0] == 1 and len(backups.snapshots(ttl=0)) == 3
    with pytest.raises(backups.BackupError):
        backups.delete_snapshot(backups.snapshots(ttl=0)[0]["short_id"])
    # правила из mc-backup (hourly/daily/...) тоже разбираются настоящим restic
    remove, keep = backups.forget_plan(backups.with_safety(backups.retention()[0]))
    assert len(keep) >= 3
