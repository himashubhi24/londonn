#(©)CodeXBotz

import os
import logging
from dotenv import load_dotenv
from logging.handlers import RotatingFileHandler

load_dotenv()

#Bot token @Botfather
TG_BOT_TOKEN = os.environ.get("TG_BOT_TOKEN", "")

#Your API ID from my.telegram.org
APP_ID = int(os.environ.get("APP_ID", ""))

#Your API Hash from my.telegram.org
API_HASH = os.environ.get("API_HASH", "")

#Your db channel Id
CHANNEL_ID = int(os.environ.get("CHANNEL_ID", ""))

# Previous Telegram storage channels remain available for decoding older file links.
LEGACY_DB_CHANNEL_IDS = []
for _raw_db_id in os.environ.get("LEGACY_DB_CHANNEL_IDS", "").split(","):
    try:
        _legacy_db_id = int(_raw_db_id.strip())
        if _legacy_db_id and _legacy_db_id != CHANNEL_ID and _legacy_db_id not in LEGACY_DB_CHANNEL_IDS:
            LEGACY_DB_CHANNEL_IDS.append(_legacy_db_id)
    except (TypeError, ValueError):
        pass

#OWNER ID
OWNER_ID = int(os.environ.get("OWNER_ID", ""))

#Port
PORT = os.environ.get("PORT", "8080")

#Database 
DB_URI = os.environ.get("DATABASE_URL", "")
DB_NAME = os.environ.get("DATABASE_NAME", "filesharexbot")

def _safe_env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return int(default)

def _safe_env_bool(name, default=False):
    raw = os.environ.get(name)
    if raw is None:
        return bool(default)
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}

# Auto-post runs in a separate PM2 worker so media processing cannot block
# the Telegram command/file-delivery process.
SESSION_STRING = os.environ.get("SESSION_STRING", "")
DOWNLOAD_DIR = os.environ.get("DOWNLOAD_DIR", "downloads")
AUTO_REPOST_ENABLED = _safe_env_bool("AUTO_REPOST_ENABLED", bool(SESSION_STRING))
DEEPLINK_TIMEOUT = _safe_env_int("DEEPLINK_TIMEOUT", 90)
SOURCE_BOT_RATE_LIMIT = _safe_env_int("SOURCE_BOT_RATE_LIMIT", 5)
SOURCE_BOT_RATE_WINDOW = _safe_env_int("SOURCE_BOT_RATE_WINDOW", 60)
VERIFY_TTL_SECONDS = _safe_env_int("VERIFY_TTL_SECONDS", 14400)

TG_BOT_WORKERS = int(os.environ.get("TG_BOT_WORKERS", "6"))

#start message
START_PIC = os.environ.get("START_PIC","")
START_MSG = os.environ.get("START_MESSAGE", "Hello {first}\n\nI can store private files in Specified Channel and other users can access it from special link.")
try:
    ADMINS=[]
    for x in (os.environ.get("ADMINS", "").split()):
        ADMINS.append(int(x))
except ValueError:
        raise Exception("Your Admins list does not contain valid integers.")

#Force sub message 
FORCE_MSG = os.environ.get("FORCE_SUB_MESSAGE", "Hello {first}\n\n<b>You need to join in my Channel/Group to use me\n\nKindly Please join Channel</b>")

#set your Custom Caption here, Keep None for Disable Custom Caption
CUSTOM_CAPTION = os.environ.get("CUSTOM_CAPTION", None)

#set True if you want to prevent users from forwarding files from bot
PROTECT_CONTENT = True

# Auto delete time in seconds.
AUTO_DELETE_TIME = 2400
AUTO_DELETE_MSG = os.environ.get("AUTO_DELETE_MSG", "This file will be automatically deleted in {time} seconds. Please ensure you have saved any necessary content before this time.")
AUTO_DEL_SUCCESS_MSG = os.environ.get("AUTO_DEL_SUCCESS_MSG", "Your file has been successfully deleted. Thank you for using our service. ✅")

#Set true if you want Disable your Channel Posts Share button
DISABLE_CHANNEL_BUTTON = os.environ.get("DISABLE_CHANNEL_BUTTON", None) == 'True'

BOT_STATS_TEXT = "<b>BOT UPTIME</b>\n{uptime}"
USER_REPLY_TEXT = "❌Don't send me messages directly I'm only File Share bot!"

ADMINS.append(OWNER_ID)

LOG_FILE_NAME = "filesharingbot.txt"

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s - %(levelname)s] - %(name)s - %(message)s",
    datefmt='%d-%b-%y %H:%M:%S',
    handlers=[
        RotatingFileHandler(
            LOG_FILE_NAME,
            maxBytes=50000000,
            backupCount=10
        ),
        logging.StreamHandler()
    ]
)
logging.getLogger("pyrogram").setLevel(logging.WARNING)

def LOGGER(name: str) -> logging.Logger:
    return logging.getLogger(name)
