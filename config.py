import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent

# MCP & OAuth Settings
IDEALO_MCP_URL = os.getenv("IDEALO_MCP_URL", "https://mcp.idealo.com/mcp")
OAUTH_CLIENT_NAME = os.getenv("OAUTH_CLIENT_NAME", "idealo-kit-advisor")
OAUTH_CALLBACK_PORT = int(os.getenv("OAUTH_CALLBACK_PORT", "6274"))
OAUTH_REDIRECT_URI = f"http://localhost:{OAUTH_CALLBACK_PORT}/callback"
TOKEN_FILE = BASE_DIR / os.getenv("TOKEN_FILE", "oauth_tokens.json")

# HTTP Timeouts (seconds)
HTTP_TIMEOUT = float(os.getenv("HTTP_TIMEOUT", "30.0"))
HTTP_READ_TIMEOUT = float(os.getenv("HTTP_READ_TIMEOUT", "120.0"))

# Data & Logging
DB_FILE = BASE_DIR / "database" / os.getenv("DB_FILE", "idealo_data.duckdb")
LOG_DIR = BASE_DIR / "logs"
LOG_FILE = LOG_DIR / "app.log"
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

# App Defaults
DEFAULT_COUNTRY = os.getenv("DEFAULT_COUNTRY", "DE")

PRODUCTS_PER_QUERY = int(os.getenv("PRODUCTS_PER_QUERY", "4"))

# Batch Ingestion Settings
RATE_LIMIT_DELAY = float(os.getenv("RATE_LIMIT_DELAY", "0.5"))  # Stay under 3 req/s

SEARCH_QUERIES: dict[str, list[str]] = {
    "camera": [
        "Sony Alpha Kamera",
        "Fujifilm X Kamera",
        "Canon EOS R Kamera",
        "Sony E-Mount Objektiv 35mm",
        "Sony E-Mount Objektiv 50mm",
        "Sigma Objektiv Sony E",
        "SD Karte UHS-II 128GB",
        "Kameratasche Kompakt",
    ],
    "pc_building": [
        "AMD Ryzen 5 9600",
        "AMD Ryzen 7 7800X3D",
        "AMD Ryzen 7 9800X3D",
        "Radeon RX 9060 XT 16GB",
        "Radeon RX 9070 XT",
        "GeForce RTX 5060 Ti 16GB",
        "GeForce RTX 5070",
        "AM5 Mainboard B650",
        "DDR5 RAM 32GB 6000",
        "NVMe SSD 2TB PCIe 4.0",
        "PC Netzteil 750W Gold",
    ],
    "home_espresso": [
        "Siebträgermaschine Sage Bambino",
        "Siebträgermaschine DeLonghi Dedica",
        "Siebträgermaschine Lelit",
        "Siebträgermaschine Profitec",
        "Espressomühle Eureka Mignon Specialita",
        "Espressomühle Sage Smart Grinder Pro",
        "Espressomühle Baratza Encore ESP",
        "Kaffeewaage Timer Espresso",
        "Espresso Tamper 58mm",
        "Milchkännchen Edelstahl Barista",
    ],
}