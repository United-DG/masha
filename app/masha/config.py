import os
from zoneinfo import ZoneInfo

HOME = os.getenv("MASHA_HOME", "/home/masha")
APP_DIR = os.path.join(HOME, "app")
DATA_DIR = os.getenv("MASHA_DATA", os.path.join(HOME, "data"))
WORKSPACE = os.getenv("MASHA_WORKSPACE", os.path.join(HOME, "workspace"))
KNOWLEDGE = os.getenv("MASHA_KNOWLEDGE", os.path.join(HOME, "knowledge"))
STORIES_DIR = os.getenv("STORIES_DIR", os.path.join(HOME, "stories"))
POSTED_DIR = os.path.join(STORIES_DIR, "posted")
DB_FILE = os.getenv("DB_FILE", os.path.join(DATA_DIR, "memory.db"))
ENV_FILE = os.getenv("MASHA_ENV", os.path.join(HOME, ".env"))
PERSONA_DIR = os.getenv("PERSONA_DIR", os.path.join(APP_DIR, "persona"))

TZ = ZoneInfo("Africa/Nairobi")

# filled by load_env()
BOT_TOKEN = ""
GROQ_KEY = ""
OWNER_ID = 0
OWNER_MODEL = "openai/gpt-oss-120b"
BUSINESS_MODEL = "openai/gpt-oss-20b"
VISION_MODEL = "qwen/qwen3.6-27b"
STORY_PERIOD = 86400
DAILY_TOKEN_CAP = 2_000_000
SEARCH_PROVIDER = "bing"
SEARCH_API_KEY = ""
API_TOKEN = ""
API_BIND = "127.0.0.1"  # set MASHA_API_BIND to the Tailscale IP in .env
API_PORT = 8765


def load_env():
    global BOT_TOKEN, GROQ_KEY, OWNER_ID, OWNER_MODEL, BUSINESS_MODEL
    global VISION_MODEL, STORY_PERIOD, DAILY_TOKEN_CAP, SEARCH_PROVIDER, SEARCH_API_KEY
    global API_TOKEN, API_BIND, API_PORT
    try:
        from dotenv import load_dotenv
        load_dotenv(ENV_FILE)
    except Exception:
        pass
    BOT_TOKEN = os.environ["BOT_TOKEN"]
    GROQ_KEY = os.environ["GROQ_API_KEY"]
    OWNER_ID = int(os.environ["OWNER_ID"])
    OWNER_MODEL = os.getenv("OWNER_MODEL", OWNER_MODEL)
    BUSINESS_MODEL = os.getenv("GROQ_MODEL", BUSINESS_MODEL)
    VISION_MODEL = os.getenv("VISION_MODEL", VISION_MODEL)
    STORY_PERIOD = int(os.getenv("STORY_PERIOD", str(STORY_PERIOD)))
    DAILY_TOKEN_CAP = int(os.getenv("DAILY_TOKEN_CAP", str(DAILY_TOKEN_CAP)))
    SEARCH_PROVIDER = os.getenv("SEARCH_PROVIDER", SEARCH_PROVIDER).lower()
    SEARCH_API_KEY = os.getenv("SEARCH_API_KEY", "")
    API_TOKEN = os.getenv("MASHA_API_TOKEN", "")
    API_BIND = os.getenv("MASHA_API_BIND", API_BIND)
    API_PORT = int(os.getenv("MASHA_API_PORT", str(API_PORT)))


def persona(name: str) -> str:
    path = os.path.join(PERSONA_DIR, name)
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""
