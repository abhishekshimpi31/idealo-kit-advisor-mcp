import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

# === Base Paths ===
BASE_DIR = Path(__file__).resolve().parent
DB_FILE = BASE_DIR / "database" / "idealo_data.duckdb"
ENRICHED_CSV_FILE = BASE_DIR / "database" / "enriched_products.csv"
LOGS_DIR = BASE_DIR / "logs"
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
LOG_FILE = LOGS_DIR / os.getenv("LOG_FILE", "app.log")

# === LLM Provider (Provider-Agnostic OpenAI SDK) ===
LLM_BASE_URL = os.getenv(
    "LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/"
)
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_FAST_MODEL = os.getenv("LLM_FAST_MODEL", "gemini-3.5-flash-lite")
LLM_ADVISOR_MODEL = os.getenv("LLM_ADVISOR_MODEL", "gemini-3.8-flash")
LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.1"))
LLM_MAX_RETRIES = int(os.getenv("LLM_MAX_RETRIES", "4"))

# === Offline Retrieval (Qdrant + FastEmbed) ===
QDRANT_PATH = BASE_DIR / os.getenv("QDRANT_PATH", "qdrant_data")
QDRANT_COLLECTION = os.getenv("QDRANT_COLLECTION", "idealo_products")
FASTEMBED_MODEL = os.getenv("FASTEMBED_MODEL", "intfloat/multilingual-e5-small")
FASTEMBED_CACHE_DIR = BASE_DIR / os.getenv("FASTEMBED_CACHE_DIR", "models")
FASTEMBED_LOCAL_ONLY = os.getenv("FASTEMBED_LOCAL_ONLY", "false").lower() == "true"

# === DuckDB Hard Sandbox ===
SQL_MAX_ROWS = int(os.getenv("SQL_MAX_ROWS", "20"))
SQL_TIMEOUT_SECONDS = float(os.getenv("SQL_TIMEOUT_SECONDS", "2.0"))

# === Multi-Agent Circuit Breakers ===
MAX_SQL_RETRIES = int(os.getenv("MAX_SQL_RETRIES", "3"))
MAX_AGENT_REVISIONS = int(os.getenv("MAX_AGENT_REVISIONS", "2"))

# === Financial Planner & Staged Buying Thresholds ===
BUFFER_MAX_RATIO = float(os.getenv("BUFFER_MAX_RATIO", "0.25"))
BUY_NOW_TOLERANCE_PCT = float(os.getenv("BUY_NOW_TOLERANCE_PCT", "0.02"))
WAIT_DIP_MIN_SAVINGS_EUR = float(os.getenv("WAIT_DIP_MIN_SAVINGS_EUR", "20.0"))
WAIT_DIP_MIN_SAVINGS_PCT = float(os.getenv("WAIT_DIP_MIN_SAVINGS_PCT", "0.05"))

# === Existing idealo MCP & Local Ollama Settings ===
DEFAULT_COUNTRY = os.getenv("DEFAULT_COUNTRY", "DE")
PRODUCTS_PER_QUERY = int(os.getenv("PRODUCTS_PER_QUERY", "4"))
RATE_LIMIT_DELAY = float(os.getenv("RATE_LIMIT_DELAY", "0.5"))
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.1:latest")
OLLAMA_TEMPERATURE = float(os.getenv("OLLAMA_TEMPERATURE", "0.0"))
ENRICH_MAX_WORDS = int(os.getenv("ENRICH_MAX_WORDS", "350"))

# Keep your existing SEARCH_QUERIES dict below if data_extraction/main.py imports it.