"""Minecraft Java: статус сервера (Server List Ping) и разбор ответов RCON и логов.

Чистый Python без зависимостей: протокол и парсеры вынесены сюда, чтобы их можно было проверять тестами.
"""
import json
import re
import socket
import struct
import time

# ------------------------------------------------------------ Server List Ping


def varint(n):
    n &= 0xFFFFFFFF
    out = b""
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out += bytes([b | 0x80])
        else:
            return out + bytes([b])


def _recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(min(65536, n - len(buf)))
        if not chunk:
            raise ConnectionError("сервер закрыл соединение")
        buf += chunk
    return buf


def _read_varint(sock):
    n = shift = 0
    for _ in range(5):
        b = _recv_exact(sock, 1)[0]
        n |= (b & 0x7F) << shift
        if not b & 0x80:
            return n
        shift += 7
    raise ValueError("слишком длинное число в ответе")


def _packet(pid, payload=b""):
    data = varint(pid) + payload
    return varint(len(data)) + data


def _read_packet(sock, limit=4_000_000):
    length = _read_varint(sock)
    if length > limit:
        raise ValueError("слишком большой ответ")
    data = _recv_exact(sock, length)
    pos, shift, pid = 0, 0, 0
    while True:  # id пакета — тоже varint
        b = data[pos]
        pid |= (b & 0x7F) << shift
        pos += 1
        if not b & 0x80:
            break
        shift += 7
    return pid, data[pos:]


def _text(desc):
    """MOTD бывает строкой, объектом {"text", "extra"} или списком."""
    if isinstance(desc, str):
        out = desc
    elif isinstance(desc, list):
        out = "".join(_text(x) for x in desc)
    elif isinstance(desc, dict):
        out = str(desc.get("text", "")) + "".join(_text(x) for x in desc.get("extra", []))
    else:
        out = ""
    return re.sub(r"§.", "", out).strip()


def parse_status(data):
    """Приводит JSON статуса к простому словарю."""
    players = data.get("players") or {}
    version = data.get("version") or {}
    sample = [p.get("name", "?") for p in players.get("sample", []) if isinstance(p, dict)]
    mods = None
    fd = data.get("forgeData")
    if isinstance(fd, dict) and isinstance(fd.get("mods"), list) and fd["mods"] and not fd.get("truncated"):
        mods = len(fd["mods"])
    mi = data.get("modinfo")
    if isinstance(mi, dict) and isinstance(mi.get("modList"), list) and mi["modList"]:
        mods = len(mi["modList"])
    return {"version": version.get("name", "?"), "protocol": version.get("protocol"),
            "online": int(players.get("online", 0)), "max": int(players.get("max", 0)),
            "sample": sample, "motd": _text(data.get("description", "")), "mods": mods,
            "secure_chat": data.get("enforcesSecureChat")}


def slp(host, port, timeout=4):
    """Опрашивает сервер. Возвращает словарь parse_status() + latency_ms. Бросает исключение, если не ответил."""
    t0 = time.time()
    with socket.create_connection((host, port), timeout=timeout) as s:
        s.settimeout(timeout)
        h = host.encode()
        s.sendall(_packet(0, varint(-1) + varint(len(h)) + h + struct.pack(">H", port) + varint(1)))
        s.sendall(_packet(0))
        pid, body = _read_packet(s)
        if pid != 0:
            raise ValueError("неожиданный ответ сервера")
        size, shift, pos = 0, 0, 0
        while True:
            b = body[pos]
            size |= (b & 0x7F) << shift
            pos += 1
            if not b & 0x80:
                break
            shift += 7
        status = parse_status(json.loads(body[pos:pos + size].decode("utf-8", "replace")))
        status["latency_ms"] = int((time.time() - t0) * 1000)
        try:  # настоящий пинг; не все серверы отвечают
            t1 = time.time()
            s.sendall(_packet(1, struct.pack(">q", int(t1 * 1000))))
            pid, _ = _read_packet(s)
            if pid == 1:
                status["latency_ms"] = max(1, int((time.time() - t1) * 1000))
        except (OSError, ValueError, ConnectionError):
            pass
    return status


# ------------------------------------------------------------ RCON: разбор вывода

LIST_RE = re.compile(r"There are (\d+)(?: of a max of |/)(\d+) players online:?\s*(.*)", re.S)
_NUM = r"([\d]+(?:[.,]\d+)?)"


def _f(s):
    return float(s.replace(",", "."))


def clean(out):
    return re.sub(r"§.", "", re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", out or "")).strip()


def parse_list(out):
    """'There are 2 of a max of 20 players online: A, B' -> (2, 20, ['A', 'B'])."""
    m = LIST_RE.search(clean(out))
    if not m:
        return None
    names = [n.strip() for n in m.group(3).replace("\n", " ").split(",") if n.strip()]
    return int(m.group(1)), int(m.group(2)), names


def parse_tps(out):
    """Вывод `neoforge tps` / `forge tps` / `tick query` -> {'tps': float, 'mspt': float} или None."""
    out = clean(out)
    m = re.search(r"Overall:.*?Mean tick time:\s*" + _NUM + r"\s*ms.*?Mean TPS:\s*" + _NUM, out, re.S)
    if m:
        return {"mspt": _f(m.group(1)), "tps": min(20.0, _f(m.group(2)))}
    pairs = re.findall(r"Mean tick time:\s*" + _NUM + r"\s*ms.*?Mean TPS:\s*" + _NUM, out)
    if pairs:
        return {"mspt": sum(_f(a) for a, _ in pairs) / len(pairs),
                "tps": min(20.0, sum(_f(b) for _, b in pairs) / len(pairs))}
    m = re.search(r"Average time per tick:\s*" + _NUM + r"\s*ms", out)
    if m:
        mspt = _f(m.group(1))
        return {"mspt": mspt, "tps": 20.0 if mspt <= 50 else round(1000 / mspt, 1)}
    return None


def parse_names(out):
    """'There are 2 whitelisted players: A, B' -> ['A', 'B']."""
    out = clean(out)
    if ":" not in out or "no " in out.split(":")[0]:
        return []
    return [n.strip() for n in out.split(":", 1)[1].split(",") if n.strip()]


# ------------------------------------------------------------ логи сервера

MSG_RE = re.compile(r"\]: (.*)$")
JOIN_RE = re.compile(r"^(\w{1,16}) joined the game$")
LEAVE_RE = re.compile(r"^(\w{1,16}) left the game$")
ADV_RE = re.compile(r"^(\w{1,16}) has (?:made the advancement|reached the goal|completed the challenge) \[(.+)\]$")
CHAT_RE = re.compile(r"^(?:\[Not Secure\] )?<(\w{1,16})> (.*)$")
DONE_RE = re.compile(r"^Done \(([\d.,]+)s\)!")
STOP_RE = re.compile(r"^Stopping (?:the )?server")
DEATH_RE = re.compile(
    r"^(was |died\b|drowned|burned to death|went up in flames|tried to swim|starved|suffocated|withered|"
    r"blew up|hit the ground|fell |walked into|discovered the floor|experienced kinetic|froze|"
    r"didn't want to live|got finished|fell out of the world|left the confines|was )")
TS_RE = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?Z\s?(.*)$", re.S)


def split_docker_ts(line):
    """'2026-11-05T09:12:39.083Z текст' -> (наносекунды с 1970 года, 'текст'); без метки (None, line).

    Наносекунды целым числом: float не отличает строки лога, записанные в пределах сотен наносекунд.
    """
    m = TS_RE.match(line)
    if not m:
        return None, line
    import calendar
    import time as _t
    base = calendar.timegm(_t.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S"))
    frac = (m.group(2) or ".")[1:].ljust(9, "0")[:9]
    return base * 1_000_000_000 + int(frac), m.group(3)


def parse_event(line, known=()):
    """Строка лога -> (kind, player, detail) или None. kind: join leave death adv chat start stop."""
    m = MSG_RE.search(clean(line))
    if not m:
        return None
    msg = m.group(1).strip()
    for kind, rx in (("join", JOIN_RE), ("leave", LEAVE_RE)):
        mm = rx.match(msg)
        if mm:
            return kind, mm.group(1), ""
    mm = ADV_RE.match(msg)
    if mm:
        return "adv", mm.group(1), mm.group(2)
    mm = CHAT_RE.match(msg)
    if mm:
        return "chat", mm.group(1), mm.group(2)
    mm = DONE_RE.match(msg)
    if mm:
        return "start", "", mm.group(1).replace(",", ".")
    if STOP_RE.match(msg):
        return "stop", "", ""
    name, _, rest = msg.partition(" ")
    if name in known and DEATH_RE.match(rest):
        return "death", name, rest
    return None
