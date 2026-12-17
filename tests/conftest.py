"""Подставной мир для тестов: Docker, Telegram, реестры, Immich, Pi-hole и сервер Minecraft.

Ничего из этого не требует настоящих сервисов, сети или прав root.
"""
import datetime
import json
import os
import re
import socket
import subprocess
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.update(TG_TOKEN="123:abc", TG_CHAT_ID="42")

STEVE, ALEX, GRIEFER = ("11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222",
                        "33333333-3333-3333-3333-333333333333")
LOCAL, REMOTE_NEW = "sha256:" + "a" * 64, "sha256:" + "c" * 64

CONTAINERS = [
    dict(name="immich_server", image="ghcr.io/immich-app/immich-server:v2", state="running",
         status="Up 2 days (healthy)", ports="0.0.0.0:2283->2283/tcp"),
    dict(name="immich_postgres", image="ghcr.io/immich-app/postgres:14", state="running",
         status="Up 2 days (healthy)", ports=""),
    dict(name="pihole", image="pihole/pihole:latest", state="running", status="Up 2 days (healthy)",
         ports="0.0.0.0:53->53/tcp"),
    dict(name="vaultwarden", image="vaultwarden/server:latest", state="running", status="Up 2 days",
         ports="127.0.0.1:8080->80/tcp"),
    dict(name="atm10", image="itzg/minecraft-server:java21", state="running", status="Up 3 hours (healthy)",
         ports="0.0.0.0:25565->25565/tcp"),
    dict(name="minecraft", image="itzg/minecraft-server:latest", state="exited",
         status="Exited (0) 32 hours ago", ports=""),
    dict(name="mc-backup", image="itzg/mc-backup:latest", state="running", status="Up 3 hours", ports=""),
]
MC_LOG_BODY = ("[05Nov2026 12:00:00.000] [Server thread/INFO] [net.minecraft.server.MinecraftServer/]: Starting\n"
               "[05Nov2026 12:00:05.000] [Server thread/ERROR] [mod/]: Something went wrong\n")


class Resp:
    def __init__(self, status=200, data=None, headers=None):
        self.status_code, self._data, self.headers = status, ({} if data is None else data), headers or {}
        self.text = json.dumps(self._data)

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(str(self.status_code))

    def close(self):
        pass


def _iso(offset):
    return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=offset)).strftime(
        "%Y-%m-%dT%H:%M:%S.%f") + "000Z"


def make_snaps(ages=(1800, 3 * 3600, 26 * 3600)):
    out = []
    for i, age in enumerate(ages):
        sid = f"{i + 1:02x}" * 32
        out.append({"time": _iso(-age), "paths": ["/data"], "hostname": "mc-backup", "tags": ["atm10"],
                    "id": sid, "short_id": sid[:8],
                    "summary": {"total_bytes_processed": 2_000_000_000 + i, "data_added_packed": 34_000_000 * (i + 1)}})
    return out


class World:
    def __init__(self, tmp):
        self.sent, self.cmds, self.rcon, self.next_id = [], [], [], 100
        self.restore_dir = tmp / "mc-restore"
        self.restore_dir.mkdir()
        self.base_snaps = make_snaps()
        self.snaps = [dict(s) for s in self.base_snaps]
        self.backup_calls = []
        self.forget_locked = False
        self.backup_exec = self.default_backup_exec
        self.state = {}
        self.mc_dir = tmp / "mcdata"
        self.mc_log = []          # [(iso-время с наносекундами, текст сообщения)]
        self.tps_out = ("Dim minecraft:overworld (minecraft:overworld): Mean tick time: 3.8 ms. Mean TPS: 20.000\n"
                        "Overall: Mean tick time: 4.123 ms. Mean TPS: 20.000")
        self.mc_listening = True
        self.reset_state()
        self._make_mc_files()

    # ---- состояние
    def reset_state(self):
        self.state = {c["name"]: c["state"] for c in CONTAINERS}
        self.snaps = [dict(s) for s in getattr(self, "base_snaps", [])]
        self.state["atm10"] = "running"
        self.mc_listening = True
        self.rcon.clear()
        self.cmds.clear()
        self.ha, self.ha_calls = self._ha_default(), []

    def _make_mc_files(self):
        d = self.mc_dir
        for sub in ("world/playerdata", "world/stats", "world/advancements", "mods", "crash-reports"):
            (d / sub).mkdir(parents=True, exist_ok=True)
        (d / "server.properties").write_text(
            "#Minecraft server properties\nmotd=ATM10 Sky\nmax-players=20\ndifficulty=normal\n"
            "gamemode=survival\npvp=true\nview-distance=10\nlevel-name=world\nserver-port=25565\nwhite-list=true\n")
        users = [{"name": "Steve", "uuid": STEVE}, {"name": "Alex", "uuid": ALEX}]
        (d / "usercache.json").write_text(json.dumps(users))
        (d / "whitelist.json").write_text(json.dumps([users[0]]))
        (d / "ops.json").write_text(json.dumps([{**users[0], "level": 4}]))
        (d / "banned-players.json").write_text(json.dumps(
            [{"uuid": GRIEFER, "name": "Griefer", "reason": "Banned by an operator."}]))
        for uuid, hours, deaths in ((STEVE, 41, 5), (ALEX, 3, 0)):
            (d / "world" / "playerdata" / f"{uuid}.dat").write_bytes(b"x")
            (d / "world" / "stats" / f"{uuid}.json").write_text(json.dumps({"stats": {"minecraft:custom": {
                "minecraft:play_time": hours * 72000, "minecraft:deaths": deaths, "minecraft:mob_kills": 840,
                "minecraft:walk_one_cm": 12_040_000}}}))
            (d / "world" / "advancements" / f"{uuid}.json").write_text(json.dumps(
                {"DataVersion": 1, "minecraft:story/root": {"done": True},
                 "minecraft:recipes/x": {"done": True}, "minecraft:story/a": {"done": False}}))
        old = time.time() - 2 * 86400
        os.utime(d / "world" / "playerdata" / f"{ALEX}.dat", (old, old))
        (d / "mods" / "a.jar").write_bytes(b"x")
        (d / "mods" / "b.jar").write_bytes(b"x")
        (d / "mods" / "readme.txt").write_text("x")
        (d / "crash-reports" / "crash-2026-11-05_12.00.00-server.txt").write_text("boom")

    # ---- Docker
    def listing(self):
        return [dict(c, state=self.state[c["name"]],
                     status=(c["status"] if self.state[c["name"]] == c["state"]
                             else ("Up 2 seconds" if self.state[c["name"]] == "running" else "Exited (0) 1 second ago")))
                for c in CONTAINERS]

    def inspect(self, c):
        running = c["state"] == "running"
        if c["name"] == "mc-backup":
            env = ["BACKUP_METHOD=restic", "PRUNE_RESTIC_RETENTION=--keep-hourly 24 --keep-daily 7 --keep-weekly 4 --keep-monthly 3"]
        else:
            env = ["PATH=/usr/bin", "VERSION=1.21.1", "TYPE=NEOFORGE", "MEMORY=8G", "RCON_PASSWORD=supersecret",
               "CF_API_KEY=very-secret-key", "CF_SLUG=all-the-mods-10-sky", "CF_FILE_ID=123456"]
        mc = "minecraft-server" in c["image"]
        return {
            "Name": "/" + c["name"], "Id": c["name"] * 4, "Image": LOCAL, "RestartCount": 0,
            "Config": {"Image": c["image"], "Env": env if (mc or c["name"] == "mc-backup") else [], "StopTimeout": None,
                       "Labels": {"com.docker.compose.service": c["name"], "com.docker.compose.project": "stack",
                                  "com.docker.compose.project.working_dir": f"/home/u/{c['name']}",
                                  "com.docker.compose.project.config_files": f"/home/u/{c['name']}/docker-compose.yml"}},
            "HostConfig": {"RestartPolicy": {"Name": "unless-stopped"}},
            "State": {"Status": c["state"], "Running": running, "ExitCode": 0,
                      "StartedAt": "2026-01-01T09:12:39.083289091Z",
                      **({"Health": {"Status": "healthy"}} if "healthy" in c["status"] else {})},
            "Mounts": ([{"Destination": "/data", "Source": str(self.mc_dir)}] if mc else [])
                      + ([{"Destination": "/restore", "Source": str(self.restore_dir)}]
                         if c["name"] == "mc-backup" and not getattr(self, "no_restore_mount", False) else []),
            "NetworkSettings": {"Ports": {"25565/tcp": [{"HostIp": "0.0.0.0", "HostPort": "25565"}]} if mc else {},
                                "Networks": {"bridge": {"IPAddress": "172.18.0.5"}}}}

    def run(self, cmd, **kw):
        out, err, rc = "", "", 0
        c = [str(x) for x in cmd]
        self.cmds.append(c)
        listing = self.listing()
        byname = {x["name"]: x for x in listing}
        if c[:2] == ["docker", "ps"]:
            if "{{.Names}}" in c:
                out = "\n".join(x["name"] for x in listing)
            else:
                out = "\n".join(json.dumps({"Names": x["name"], "State": x["state"], "Status": x["status"],
                                            "Image": x["image"], "Ports": x["ports"]}) for x in listing)
        elif c[:2] == ["docker", "inspect"]:
            objs = [self.inspect(byname[n]) for n in c[2:] if n in byname]
            out, rc = (json.dumps(objs), 0) if objs else ("[]", 1)
        elif c[:2] == ["docker", "stats"]:
            names = [n for n in c[5:] if n in byname] or [x["name"] for x in listing if x["state"] == "running"]
            out = "\n".join(json.dumps({"Name": n, "CPUPerc": "3.50%", "MemUsage": "6.1GiB / 15.5GiB",
                                        "MemPerc": "39.4%", "NetIO": "1MB / 2MB", "BlockIO": "0B / 0B"})
                            for n in names if byname[n]["state"] == "running")
        elif c[:2] == ["docker", "logs"]:
            name = c[-1]
            if "--timestamps" in c:
                out = "\n".join(f"{ts} {msg}" for ts, msg in self.mc_log) if name == "atm10" else ""
            else:
                out = MC_LOG_BODY if name == "atm10" else "line one\nERROR: sample failure\nline three\n"
        elif c[:2] == ["docker", "exec"] and c[2] == "mc-backup":
            self.backup_calls.append(c[3:])
            out, rc = self.backup_exec(c[3:])
        elif c[:2] == ["docker", "exec"]:
            out, rc = self._rcon(c)
        elif c[:2] in (["docker", "restart"], ["docker", "stop"], ["docker", "start"]):
            self.state[c[-1]] = "exited" if c[1] == "stop" else "running"
            out = c[-1]
        elif c[:3] == ["docker", "image", "inspect"]:
            out = json.dumps([f"{c[-1]}@{LOCAL}"])
        elif c[:3] == ["docker", "image", "prune"]:
            out = "Total reclaimed space: 0B"
        elif c[:2] == ["docker", "compose"]:
            out = "done"
        elif c[0] == "du":
            out = f"2147483648\t{c[-1]}"
        elif c[:3] == ["ip", "-4", "neigh"]:
            out = ("192.168.100.1 dev eno1 lladdr aa:bb:cc:dd:ee:01 REACHABLE\n"
                   "192.168.100.23 dev eno1 lladdr 28:6f:b9:11:22:33 STALE\n")
        elif c[:3] == ["ip", "route", "show"]:
            out = "default via 192.168.100.1 dev eno1 proto dhcp\n"
        elif c[0] == "ping":
            out = "64 bytes from 192.168.100.1: icmp_seq=1 ttl=64 time=1.2 ms"
        elif c[:2] == ["apt", "list"]:
            out = "Listing...\nlibfoo/noble-security 1.2 amd64 [upgradable from: 1.1]\n"
        elif c[0] == "last":
            out = "illia  pts/0  192.168.100.5  Wed Nov  5 12:00   still logged in\n"
        elif c[:3] == ["sudo", "-n", "smartctl"]:
            out = json.dumps({"devices": [{"name": "/dev/nvme0"}]} if "--scan" in c else
                             {"model_name": "TestSSD", "smart_status": {"passed": True},
                              "temperature": {"current": 40}, "power_on_time": {"hours": 100}})
        return subprocess.CompletedProcess(cmd, rc, out, err)

    def default_backup_exec(self, args):
        """Подставной restic внутри контейнера mc-backup."""
        if args[0] == "restic" and args[1] == "snapshots":
            return json.dumps(self.snaps), 0
        if args[0] == "restic" and args[1] == "stats":
            return json.dumps({"total_size": 429496729 * max(1, len(self.snaps)), "snapshots_count": len(self.snaps)}), 0
        if args[0] == "restic" and args[1] == "forget":
            return self._forget(args[2:])
        if args[0] == "restic" and args[1] == "restore":
            target = args[args.index("--target") + 1]
            host = self.restore_dir / target.split("/restore/", 1)[1]
            for i, a in enumerate(args):
                if a == "--include":
                    path = host / args[i + 1].lstrip("/")
                    if path.name.endswith(".mca"):
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(b"x")
                    else:
                        path.mkdir(parents=True, exist_ok=True)
            return "Summary: Restored 3 files", 0
        if args[:2] == ["backup", "now"]:
            self.snaps.insert(0, dict(self.snaps[0], time=_iso(0), id="ff" * 32, short_id="ffffffff"))
            return "Backup complete", 0
        if args[0] == "chown":
            return "", 0
        return "", 1

    def attach_real_restic(self, restic_bin, repo, data):
        """Подключает настоящий restic вместо подставного. Возвращает функцию для прямых вызовов restic."""
        env = dict(os.environ, RESTIC_REPOSITORY=str(repo), RESTIC_PASSWORD="pw")

        def direct(*a):
            return self.real_run([restic_bin, *a], env=env, capture_output=True, text=True)

        def exec_(args):
            args = [a.replace("/restore", str(self.restore_dir)) if a.startswith("/restore") else a for a in args]
            if args[:2] == ["backup", "now"]:
                args = ["restic", "backup", "-q", "--host", "mc-backup", "--tag", "atm10", str(data)]
            if args[0] == "chown":
                return "", 0
            r = self.real_run([restic_bin if args[0] == "restic" else args[0], *args[1:]], env=env,
                              capture_output=True, text=True)
            return r.stdout, r.returncode
        self.backup_exec = exec_
        return direct

    def _forget(self, args):
        """Упрощённый restic forget: хранит три новые копии и всё, что моложе окна (keep-within, иначе двое суток)."""
        if self.forget_locked:
            return "", 11
        from homebot.backups import parse_time
        explicit = [a for a in args if not a.startswith("--") and a not in args[:0]]
        values = {args[i]: args[i + 1] for i in range(len(args) - 1) if args[i].startswith("--keep")}
        ids = [a for a in explicit if re.fullmatch(r"[0-9a-f]{8,64}", a) and a not in values.values()]
        snaps = sorted(self.snaps, key=lambda s: parse_time(s["time"]), reverse=True)
        if ids:
            remove = [s for s in snaps if any(s["id"].startswith(i) for i in ids)]
        else:
            window = 2 * 86400
            if "--keep-within" in values:
                window = int(values["--keep-within"].rstrip("d")) * 86400
            keep_last = int(values.get("--keep-last", 0))
            now = time.time()
            remove = [s for i, s in enumerate(snaps) if i >= keep_last and now - parse_time(s["time"]) > window]
        keep = [s for s in snaps if s not in remove]
        if "--dry-run" in args:
            return json.dumps([{"keep": keep, "remove": remove or None, "tags": ["atm10"], "host": "mc-backup",
                                "paths": ["/data"]}]), 0
        self.snaps = keep
        return f"removed {len(remove)} snapshots", 0

    def _rcon(self, c):
        name, args = c[2], c[4:]
        self.rcon.append(args)
        if self.state.get(name) != "running" or c[3] != "rcon-cli":
            return "Error response from daemon: container is not running", 1
        text = " ".join(args)
        if text == "list":
            return "There are 2 of a max of 20 players online: Steve, Alex", 0
        if text == "neoforge tps":
            return self.tps_out, 0
        if text == "save-all flush":
            return "Saved the game", 0
        if text == "whitelist list":
            return "There are 1 whitelisted players: Steve", 0
        if args[0] == "whitelist" and args[1] in ("add", "remove"):
            return f"{'Added' if args[1] == 'add' else 'Removed'} {args[2]} {'to' if args[1] == 'add' else 'from'} the whitelist", 0
        if args[0] == "kick":
            return f"Kicked {args[1]}: {' '.join(args[2:])}", 0
        if args[0] == "say":
            return "", 0
        return "Unknown or incomplete command, see below for error", 0

    # ---- Home Assistant (чайник)
    HA_P = "kukhnia_kettle"

    def _ha_default(self):
        p = self.HA_P

        def st(eid, state, **attrs):
            return {"entity_id": eid, "state": state, "attributes": attrs}
        items = [
            st(f"sensor.{p}_current_temperature", "67.0"),
            st(f"sensor.{p}_current_temperature_2", "0.0"),     # двойник из профиля: бот его не читает
            st(f"sensor.{p}_status", "standby"),
            st(f"select.{p}_work_mode", "temp_setting",
               options=["setting_quick", "boiling_quick", "temp_setting", "temp_boiling"]),
            st(f"number.{p}_temperature", "100.0", min=40, max=100, step=1),
            st(f"number.{p}_temperature_2", "90.6", min=90.5, max=100, step=1),
            st(f"number.{p}_heat_preservation_time", "0.0", min=0, max=1440, step=5),
            st(f"number.{p}_temperature_after_boiling", "40.0", min=40, max=90, step=1),
            st(f"number.{p}_temperature_after_boiling_2", "35.0", min=35, max=90.6, step=1),
            st(f"select.{p}_quick_heat_temperature", "unknown", options=["90"]),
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

    # ---- Telegram и HTTP
    def post(self, url, **kw):
        method = url.rsplit("/", 1)[1]
        if "/api/services/" in url:  # Home Assistant: вызов службы
            if not self._ha_auth(kw):
                return Resp(401, {})
            domain, service = url.rsplit("/api/services/", 1)[1].split("/")
            data = dict(kw.get("json") or {})
            self.ha_calls.append((domain, service, data))
            self._ha_apply(domain, service, data)
            return Resp(200, [])
        if "/api/auth" in url:
            return Resp(200, {"session": {"sid": "s"}})
        payload = kw.get("json") or kw.get("data") or {}
        self.sent.append({"method": method, "payload": payload})
        if method in ("sendMessage", "sendPhoto", "sendDocument"):
            self.next_id += 1
            return Resp(200, {"ok": True, "result": {"message_id": self.next_id}})
        return Resp(200, {"ok": True, "result": True})

    def get(self, url, **kw):
        if url.endswith("/api/states"):  # Home Assistant: все состояния
            if not self._ha_auth(kw):
                return Resp(401, {})
            return Resp(200, list(self.ha.values()))
        if "/api/server/version" in url:
            return Resp(200, {"major": 2, "minor": 1, "patch": 0})
        if "/api/server/statistics" in url:
            return Resp(200, {"photos": 22163, "videos": 2796, "usage": 400_000_000_000, "usagePhotos": 70_000_000_000,
                              "usageVideos": 330_000_000_000,
                              "usageByUser": [{"userName": "illia", "photos": 1, "videos": 2, "usage": 3}]})
        if "/api/server/storage" in url:
            return Resp(200, {"diskUsagePercentage": 47.0, "diskUse": "439 GiB", "diskSize": "937 GiB",
                              "diskAvailable": "450 GiB"})
        if url.endswith("/api/jobs"):
            return Resp(200, {"thumbnailGeneration": {"jobCounts": {"active": 0, "waiting": 0, "failed": 0}}})
        if "/api/stats/summary" in url:
            return Resp(200, {"queries": {"total": 1000, "blocked": 300, "percent_blocked": 30.0},
                              "gravity": {"domains_being_blocked": 100000}, "clients": {"active": 5}})
        if "token" in url:
            return Resp(200, {"token": "t"})
        return Resp(200, {})

    def head(self, url, **kw):
        digest = REMOTE_NEW if "immich-server" in url else LOCAL
        return Resp(200, headers={"Docker-Content-Digest": digest})

    def delete(self, url, **kw):
        return Resp(200, {})

    # ---- удобные выборки для тестов
    def texts(self):
        out = []
        for s in self.sent:
            p = s["payload"]
            if isinstance(p, dict) and (p.get("text") or p.get("caption")):
                out.append(p.get("text") or p.get("caption"))
        return out

    def markups(self):
        res = []
        for s in self.sent:
            p = s["payload"]
            m = p.get("reply_markup") if isinstance(p, dict) else None
            if isinstance(m, str):
                m = json.loads(m)
            if m:
                res.append(m)
        return res

    def callbacks(self):
        return [b["callback_data"] for m in self.markups() for row in m.get("inline_keyboard", [])
                for b in row if "callback_data" in b]


@pytest.fixture
def world(tmp_path, monkeypatch):
    import requests
    from homebot import db, dockerx, integrations, kettle, mcping, minecraft, panel
    w = World(tmp_path)
    path = str(tmp_path / "bot.db")
    for name, mod in list(sys.modules.items()):
        if name.startswith("homebot") and hasattr(mod, "DB_PATH"):
            monkeypatch.setattr(mod, "DB_PATH", path)
    db.init_db()
    w.real_run = subprocess.run  # настоящий запуск процессов (для тестов с настоящим restic)
    monkeypatch.setattr(subprocess, "run", lambda cmd, *a, **k: w.run(cmd, **k))
    monkeypatch.setattr(requests, "post", w.post)
    monkeypatch.setattr(requests, "get", w.get)
    monkeypatch.setattr(requests, "head", w.head)
    monkeypatch.setattr(requests, "delete", w.delete)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    monkeypatch.setattr(socket, "gethostbyaddr", lambda ip: (_ for _ in ()).throw(socket.herror()))
    monkeypatch.setattr(dockerx, "follow_logs", lambda name, seconds=180: w.sent.append(
        {"method": "follow_logs", "payload": {"name": name}}))
    monkeypatch.setattr(integrations, "IMMICH_KEY", "k")
    monkeypatch.setattr(integrations, "PIHOLE_URL", "http://127.0.0.1:8081")
    monkeypatch.setattr(integrations, "PIHOLE_PASSWORD", "")
    monkeypatch.setattr(kettle, "HA_TOKEN", "t")
    monkeypatch.setattr(kettle, "HA_URL", "http://127.0.0.1:8123")

    def fake_slp(host, port, timeout=4):
        if not w.mc_listening:
            raise ConnectionRefusedError("refused")
        return {"version": "NeoForge 1.21.1", "protocol": 767, "online": 2, "max": 20, "sample": ["Steve", "Alex"],
                "motd": "ATM10 Sky", "mods": None, "secure_chat": False, "latency_ms": 12}
    monkeypatch.setattr(mcping, "slp", fake_slp)
    panel.STATE.update(id=None, kind="text")
    from homebot import backups
    backups.forget_cache()
    minecraft.CACHE.clear()
    minecraft.STATE.clear()
    return w
