"""Проверки протокола Minecraft и разбора вывода RCON/логов (без сети, кроме локального поддельного сервера)."""
import json
import os
import socket
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("TG_TOKEN", "x")
os.environ.setdefault("TG_CHAT_ID", "1")

from homebot import mcping  # noqa: E402


# ---------- поддельный сервер Minecraft: отвечает на handshake/status/ping как настоящий

def _read_varint(conn):
    n = shift = 0
    while True:
        b = conn.recv(1)[0]
        n |= (b & 0x7F) << shift
        if not b & 0x80:
            return n
        shift += 7


def fake_server(status, answer_ping=True):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)

    def run():
        conn, _ = srv.accept()
        with conn:
            for _ in range(2):                      # handshake + запрос статуса
                ln = _read_varint(conn)
                got = b""
                while len(got) < ln:
                    got += conn.recv(ln - len(got))
            body = json.dumps(status).encode()
            payload = mcping.varint(0) + mcping.varint(len(body)) + body
            conn.sendall(mcping.varint(len(payload)) + payload)
            if answer_ping:
                ln = _read_varint(conn)
                got = b""
                while len(got) < ln:
                    got += conn.recv(ln - len(got))
                conn.sendall(mcping.varint(len(got)) + got)  # эхо: id=1 + число
        srv.close()
    threading.Thread(target=run, daemon=True).start()
    return srv.getsockname()[1]


STATUS = {"version": {"name": "NeoForge 1.21.1", "protocol": 767},
          "players": {"max": 20, "online": 2, "sample": [{"name": "Steve", "id": "x"}, {"name": "Alex", "id": "y"}]},
          "description": {"text": "All the Mods ", "extra": [{"text": "§aSky"}]},
          "forgeData": {"mods": [{"modId": "a"}, {"modId": "b"}, {"modId": "c"}], "truncated": False}}


def test_slp_full_exchange():
    port = fake_server(STATUS)
    st = mcping.slp("127.0.0.1", port, timeout=3)
    assert (st["online"], st["max"], st["sample"]) == (2, 20, ["Steve", "Alex"])
    assert st["version"] == "NeoForge 1.21.1" and st["protocol"] == 767
    assert st["motd"] == "All the Mods Sky"        # цветовой код § убран
    assert st["mods"] == 3 and st["latency_ms"] >= 1


def test_slp_without_ping_answer_still_works():
    port = fake_server(STATUS, answer_ping=False)
    assert mcping.slp("127.0.0.1", port, timeout=1)["online"] == 2


def test_slp_connection_refused():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    try:
        mcping.slp("127.0.0.1", port, timeout=1)
        assert False, "должно быть исключение"
    except OSError:
        pass


def test_varint_roundtrip_known_values():
    assert mcping.varint(0) == b"\x00" and mcping.varint(300) == b"\xac\x02"
    assert mcping.varint(-1) == b"\xff\xff\xff\xff\x0f"


def test_status_variants():
    st = mcping.parse_status({"description": "§6Hi", "players": {"online": 0, "max": 5}, "version": {"name": "1.21"}})
    assert st["motd"] == "Hi" and st["sample"] == [] and st["mods"] is None
    old = mcping.parse_status({"modinfo": {"type": "FML", "modList": [{"modid": "x"}]}, "players": {}, "version": {}})
    assert old["mods"] == 1
    empty_forge = mcping.parse_status({"forgeData": {"mods": [], "d": "zip"}, "players": {}, "version": {}})
    assert empty_forge["mods"] is None             # список сжат — число модов неизвестно


# ---------- RCON

def test_parse_list():
    assert mcping.parse_list("There are 2 of a max of 20 players online: Steve, Alex") == (2, 20, ["Steve", "Alex"])
    assert mcping.parse_list("There are 0 of a max of 20 players online: ") == (0, 20, [])
    assert mcping.parse_list("There are 1/20 players online:\nSteve") == (1, 20, ["Steve"])
    assert mcping.parse_list("Unknown command") is None


def test_parse_tps_neoforge():
    out = ("Dim minecraft:overworld (minecraft:overworld): Mean tick time: 3.8 ms. Mean TPS: 20.000\n"
           "Overall: Mean tick time: 4.123 ms. Mean TPS: 20.000")
    assert mcping.parse_tps(out) == {"mspt": 4.123, "tps": 20.0}
    slow = "Overall: Mean tick time: 80,5 ms. Mean TPS: 12,4"
    assert mcping.parse_tps(slow) == {"mspt": 80.5, "tps": 12.4}
    dims = ("Dim a (a): Mean tick time: 10 ms. Mean TPS: 20.000\nDim b (b): Mean tick time: 30 ms. Mean TPS: 18.000")
    assert mcping.parse_tps(dims) == {"mspt": 20.0, "tps": 19.0}


def test_parse_tps_vanilla_tick_query():
    out = "The game is running normally\nAverage time per tick: 4.5ms (Target: 50.0ms)"
    assert mcping.parse_tps(out) == {"mspt": 4.5, "tps": 20.0}
    assert mcping.parse_tps("Average time per tick: 100.0ms (Target: 50.0ms)")["tps"] == 10.0
    assert mcping.parse_tps("Unknown or incomplete command") is None


def test_parse_names():
    assert mcping.parse_names("There are 2 whitelisted players: Steve, Alex") == ["Steve", "Alex"]
    assert mcping.parse_names("There are no whitelisted players") == []


# ---------- логи

L = "[05Nov2026 12:34:56.789] [Server thread/INFO] [net.minecraft.server.MinecraftServer/]: "


def test_events():
    known = {"Steve"}
    assert mcping.parse_event(L + "Steve joined the game") == ("join", "Steve", "")
    assert mcping.parse_event(L + "Steve left the game") == ("leave", "Steve", "")
    assert mcping.parse_event(L + "Steve has made the advancement [Stone Age]") == ("adv", "Steve", "Stone Age")
    assert mcping.parse_event(L + "Steve has completed the challenge [Return to Sender]")[0] == "adv"
    assert mcping.parse_event(L + "<Steve> привет всем") == ("chat", "Steve", "привет всем")
    assert mcping.parse_event(L + "[Not Secure] <Steve> hi") == ("chat", "Steve", "hi")
    assert mcping.parse_event(L + 'Done (55.123s)! For help, type "help"') == ("start", "", "55.123")
    assert mcping.parse_event(L + "Stopping the server")[0] == "stop"
    assert mcping.parse_event(L + "Steve was slain by Zombie", known) == ("death", "Steve", "was slain by Zombie")
    assert mcping.parse_event(L + "Steve fell from a high place", known)[0] == "death"
    assert mcping.parse_event(L + "Bob was slain by Zombie", known) is None      # незнакомое имя — не считаем
    assert mcping.parse_event(L + "Preparing spawn area: 5%", known) is None
    assert mcping.parse_event("garbage without prefix") is None
    assert mcping.parse_event("\x1b[32m" + L + "Steve joined the game\x1b[0m")[0] == "join"


def test_docker_timestamp():
    ts, rest = mcping.split_docker_ts("2026-11-05T09:12:39.5Z [x]: hi")
    assert rest == "[x]: hi" and ts % 1_000_000_000 == 500_000_000
    assert mcping.split_docker_ts("no timestamp here") == (None, "no timestamp here")
    a, _ = mcping.split_docker_ts("2026-11-05T09:12:39Z a")
    b, _ = mcping.split_docker_ts("2026-11-05T09:12:39.000000001Z b")
    assert b > a
