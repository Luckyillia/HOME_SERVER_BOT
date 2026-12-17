"""Настройки бота. Секреты берутся из переменных окружения (как и раньше)."""
import os

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE, "bot.db")

TOKEN = os.environ["TG_TOKEN"]
CHAT_ID = int(os.environ["TG_CHAT_ID"])
API = f"https://api.telegram.org/bot{TOKEN}"

WOL_MAC = os.environ.get("WOL_MAC", "")
WOL_BROADCAST = os.environ.get("WOL_BROADCAST", "192.168.100.255")
IMMICH_URL = os.environ.get("IMMICH_URL", "http://127.0.0.1:2283")
IMMICH_KEY = os.environ.get("IMMICH_KEY", "")
# Pi-hole: для v6 нужен пароль веб-интерфейса, для v5 ничего не нужно
PIHOLE_URL = os.environ.get("PIHOLE_URL", "http://127.0.0.1:8081")
PIHOLE_PASSWORD = os.environ.get("PIHOLE_PASSWORD", "")

# --- пороги и расписание
DISKS = ["/", "/mnt/backup"]
ALERT_DISK, ALERT_RAM, ALERT_TEMP = 85, 90, 80
ALERT_COOLDOWN = 3600
REPORT_HOUR = 9
IGNORED_IFACES = ("lo", "docker", "br-", "veth")
LAN_PREFIX = "192.168.100."

# --- безопасность и шум
LOG_BLOCKLIST = {"vaultwarden"}   # логи этих контейнеров бот не показывает
DOCKER_IGNORE = set()             # контейнеры, о которых не нужны алерты
SSH_IGNORE_IPS = set()            # успешные входы с этих IP не объявляются
NEW_DEVICE_ALERTS = False         # True — сообщать о новых устройствах в сети

# --- мониторинг (замена Uptime Kuma)
MONITOR_INTERVAL = 60             # секунд между проверками
MONITOR_RETRIES = 2               # сколько неудач подряд до алерта
STARTUP_GRACE = 120               # после старта бота алерты не шлём (сервисы ещё поднимаются)
SSL_WARN_DAYS = 14

# --- обновления образов (замена Diun)
IMAGE_CHECK_HOURS = 6
IMAGE_IGNORE = set()              # например {"postgres:14"}

# --- Minecraft (контейнер itzg/minecraft-server)
MC_CONTAINER = os.environ.get("MC_CONTAINER", "")  # пусто — искать контейнеры с образом minecraft-server
MC_DATA_DIR = os.environ.get("MC_DATA_DIR", "")    # папка /data на хосте, если сама не определилась
MC_HOST = os.environ.get("MC_HOST", "")            # адрес опроса статуса (по умолчанию — из docker inspect)
MC_PORT = os.environ.get("MC_PORT", "")
MC_POLL = 30                  # секунд между опросами сервера
MC_TPS_WARN = 15              # TPS ниже этого значения три опроса подряд — предупреждение
MC_NOTIFY_JOIN = True         # сообщать, когда игрок зашёл/вышел (без звука)
MC_NOTIFY_DEATH = False       # сообщать о смертях игроков
MC_NOTIFY_ADV = False         # сообщать о достижениях
MC_LOG_CHAT = True            # сохранять чат сервера в историю событий
MC_BACKUP_CONTAINER = os.environ.get("MC_BACKUP_CONTAINER", "mc-backup")  # контейнер itzg/mc-backup (restic)
BACKUP_STALE_HOURS = 6        # предупреждать, если новой копии нет дольше этого, а игроки заходили
# Правила хранения для очистки: берутся из PRUNE_RESTIC_RETENTION контейнера mc-backup, а если их там нет — отсюда
BACKUP_KEEP = "--keep-hourly 24 --keep-daily 7 --keep-weekly 4 --keep-monthly 3"
BACKUP_PRUNE_HOUR = 4         # во сколько проходит автоочистка (если включена кнопкой)

# --- Умный чайник (Home Assistant + интеграция Tuya Local)
HA_URL = os.environ.get("HA_URL", "http://127.0.0.1:8123")
HA_TOKEN = os.environ.get("HA_TOKEN", "")
KETTLE_PREFIX = os.environ.get("KETTLE_PREFIX", "kukhnia_kettle")  # общая часть имён сущностей чайника в HA
