"""Сеть: устройства в LAN, SSH-вход/ошибки, Wake-on-LAN."""
import re
import socket
import sqlite3
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import wait as futures_wait

from .config import (DB_PATH, LAN_PREFIX, NEW_DEVICE_ALERTS, SSH_IGNORE_IPS, WOL_BROADCAST, WOL_MAC)
from .db import ex, q
from .tg import send
from .util import ago, esc, run

OUI_PATHS = ["/usr/share/ieee-data/oui.txt", "/var/lib/ieee-data/oui.txt"]
OUI = {}


def load_oui():
    """Офлайн-база производителей по MAC (пакет ieee-data)."""
    for path in OUI_PATHS:
        try:
            with open(path, encoding="utf-8", errors="ignore") as f:
                for line in f:
                    if "(base 16)" in line:
                        prefix, _, vendor = line.partition("(base 16)")
                        OUI[prefix.strip().upper()] = vendor.strip()
        except OSError:
            continue
        if OUI:
            return


def vendor_of(mac):
    return OUI.get(mac.replace(":", "").upper()[:6], "")


def is_random_mac(mac):
    try:
        return bool(int(mac.split(":")[0], 16) & 0x02)
    except ValueError:
        return False


def neighbors():
    r = run(["ip", "-4", "neigh", "show"], timeout=10)
    res = {}
    for line in r.stdout.splitlines():
        parts = line.split()
        if "lladdr" not in parts or not parts[0].startswith(LAN_PREFIX):
            continue
        if parts[-1] in ("FAILED", "INCOMPLETE"):
            continue
        res[parts[parts.index("lladdr") + 1].lower()] = (parts[0], parts[-1])
    return res


LAST_SCAN = 0.0
SCAN_LOCK = threading.Lock()
HOST_CACHE = {}  # ip -> (имя, время)


def scan_lan(max_age=0):
    """Пинает все адреса подсети пустым UDP-пакетом, чтобы ядро заполнило ARP-таблицу."""
    global LAST_SCAN
    with SCAN_LOCK:
        if time.time() - LAST_SCAN < max_age:
            return
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            for i in range(1, 255):
                try:
                    s.sendto(b"", (f"{LAN_PREFIX}{i}", 9))
                except OSError:
                    pass
        finally:
            s.close()
        time.sleep(1.2)
        LAST_SCAN = time.time()


def hostname_of(ip):
    try:
        return socket.gethostbyaddr(ip)[0].split(".")[0]
    except OSError:
        return ""


def hostnames(ips, wait=1.5):
    """Обратный DNS с кэшем (1 ч для найденных, 10 мин для ненайденных)."""
    now = time.time()
    pending = []
    for ip in ips:
        name, ts = HOST_CACHE.get(ip, ("", 0))
        if now - ts > (3600 if name else 600):
            HOST_CACHE[ip] = (name, now)
            pending.append(ip)
    if pending:
        pool = ThreadPoolExecutor(max_workers=16)
        futs = []
        for ip in pending:
            fut = pool.submit(hostname_of, ip)
            fut.add_done_callback(lambda f, ip=ip: HOST_CACHE.__setitem__(ip, (f.result(), time.time())))
            futs.append(fut)
        futures_wait(futs, timeout=wait)
        pool.shutdown(wait=False)
    return {ip: HOST_CACHE.get(ip, ("", 0))[0] for ip in ips}


def touch_devices(rows):
    conn = sqlite3.connect(DB_PATH, timeout=10)
    try:
        conn.executemany("UPDATE devices SET ip=?, last_seen=? WHERE mac=?", rows)
        conn.commit()
    finally:
        conn.close()


def devices_text():
    try:
        scan_lan(max_age=90)
        neigh = neighbors()
    except Exception as e:
        return f"❌ Ошибка: {esc(e)}"
    now = int(time.time())
    names = dict(q("SELECT mac,name FROM device_names"))
    hosts = hostnames([ip for ip, _ in neigh.values()])
    online = sorted(neigh.items(), key=lambda kv: tuple(int(x) for x in kv[1][0].split(".")))
    touch_devices([(ip, now, mac) for mac, (ip, _) in online])
    lines = [f"<b>🖥 Устройства в сети</b> ({len(online)})", ""]
    for mac, (ip, _) in online:
        vendor = vendor_of(mac)
        label = names.get(mac) or hosts.get(ip) or vendor or "Неизвестное устройство"
        details = []
        if vendor and vendor != label:
            details.append(vendor)
        if is_random_mac(mac):
            details.append("частный MAC")
        details.append(mac)
        lines.append(f"🟢 <b>{esc(label)}</b>\n   <code>{esc(ip)}</code> · {esc(' · '.join(details))}")
    if not online:
        lines.append("Пока никого не видно")
    rows = q("SELECT n.name, d.last_seen, n.mac FROM device_names n LEFT JOIN devices d ON d.mac = n.mac")
    off = [(name, ls) for name, ls, mac in rows if mac not in neigh]
    if off:
        lines += ["", "<b>Не в сети</b>"] + [f"⚪ {esc(n)} — {ago(ls, now)}" for n, ls in off]
    lines += ["", "Назвать: <code>/name IP имя</code>. Без названия бот берёт имя из DNS роутера "
                  "или производителя по MAC. Телефонам с «частным MAC» лучше включить постоянный "
                  "MAC для домашней сети — тогда имя не потеряется."]
    return "\n".join(lines)


def name_cmd(args):
    if len(args) < 2:
        return ("Пример: <code>/name 192.168.100.23 Телефон мамы</code>\n"
                "Сначала посмотри адреса в /devices. Можно указать и MAC.")
    target, label = args[0].lower(), " ".join(args[1:])[:60]
    if re.fullmatch(r"([0-9a-f]{2}:){5}[0-9a-f]{2}", target):
        mac = target
    else:
        mac = next((m for m, (ip, _) in neighbors().items() if ip == target), None)
    if mac is None:
        return "Не нашёл такое устройство. Открой /devices и проверь адрес."
    ex("INSERT OR REPLACE INTO device_names(mac,name) VALUES (?,?)", (mac, label))
    return f"🏷 <code>{esc(mac)}</code> теперь называется <b>{esc(label)}</b>"


def devices_watch():
    while True:
        try:
            scan_lan()
            now = int(time.time())
            known = {r[0] for r in q("SELECT mac FROM devices")}
            for mac, (ip, _) in neighbors().items():
                if mac in known:
                    ex("UPDATE devices SET ip=?, last_seen=? WHERE mac=?", (ip, now, mac))
                    continue
                ex("INSERT OR IGNORE INTO devices(mac,ip,first_seen,last_seen) VALUES (?,?,?,?)",
                   (mac, ip, now, now))
                if NEW_DEVICE_ALERTS and known:
                    lines = ["🆕 <b>Новое устройство в сети</b>", f"IP: <code>{esc(ip)}</code>",
                             f"MAC: <code>{esc(mac)}</code>" + (" (частный)" if is_random_mac(mac) else "")]
                    if vendor_of(mac):
                        lines.append(f"Производитель: {esc(vendor_of(mac))}")
                    host = hostname_of(ip)
                    if host:
                        lines.append(f"Имя в сети: {esc(host)}")
                    lines.append(f"Назвать: <code>/name {esc(ip)} Имя</code>")
                    send("\n".join(lines))
            hostnames([ip for ip, _ in neighbors().values()], wait=0)
        except Exception as e:
            print("devices error:", e)
        time.sleep(60)


# ------------------------------------------------------------ SSH

SSH_LOCK = threading.Lock()
SSH_FAILS = {"count": 0, "ips": set()}
RE_OK = re.compile(r"Accepted (\S+) for (\S+) from (\S+)")
RE_FAIL = re.compile(r"Failed \S+ for (?:invalid user )?(\S+) from (\S+)")


def ssh_line(line):
    m = RE_OK.search(line)
    if m:
        method, user, ip = m.groups()
        if ip not in SSH_IGNORE_IPS:
            send(f"🔐 <b>Вход по SSH</b>\nПользователь: <code>{esc(user)}</code>\n"
                 f"Адрес: <code>{esc(ip)}</code>\nМетод: {esc(method)}")
        return
    m = RE_FAIL.search(line)
    if m:
        with SSH_LOCK:
            SSH_FAILS["count"] += 1
            SSH_FAILS["ips"].add(m.group(2))


def flush_ssh_fails():
    with SSH_LOCK:
        if not SSH_FAILS["count"]:
            return
        count, ips = SSH_FAILS["count"], sorted(SSH_FAILS["ips"])
        SSH_FAILS["count"], SSH_FAILS["ips"] = 0, set()
    shown = ", ".join(f"<code>{esc(i)}</code>" for i in ips[:5])
    more = f" и ещё {len(ips) - 5}" if len(ips) > 5 else ""
    send(f"⚠️ <b>Неудачные попытки входа по SSH:</b> {count}\nАдреса: {shown}{more}")


def ssh_watch():
    while True:
        try:
            # на Ubuntu юнит называется ssh, на других системах — sshd
            p = subprocess.Popen(["journalctl", "-u", "ssh", "-u", "sshd", "-f", "-n", "0", "-o", "cat"],
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                 errors="replace")
            for line in p.stdout:
                try:
                    ssh_line(line)
                except Exception as e:
                    print("ssh line error:", e)
            p.wait()
        except Exception as e:
            print("ssh watch error:", e)
        time.sleep(10)


def ssh_flush_loop():
    while True:
        time.sleep(300)
        try:
            flush_ssh_fails()
        except Exception as e:
            print("ssh flush error:", e)


# ------------------------------------------------------------ Wake-on-LAN

def wake_text():
    if not WOL_MAC:
        return "❌ Не задан WOL_MAC"
    mac = bytes.fromhex(re.sub(r"[^0-9a-fA-F]", "", WOL_MAC))
    if len(mac) != 6:
        return "❌ Неверный WOL_MAC"
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.sendto(b"\xff" * 6 + mac * 16, (WOL_BROADCAST, 9))
    return f"💡 Magic packet отправлен на <code>{esc(WOL_MAC)}</code>"
