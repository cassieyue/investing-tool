import os
from pathlib import Path

BASE_DIR = Path(__file__).parent
DB_PATH = BASE_DIR / "db" / "research.db"

# Data sources
FMP_API_KEY = os.getenv("FMP_API_KEY", "")
FRED_API_KEY = os.getenv("FRED_API_KEY", "")
POLYGON_API_KEY = os.getenv("POLYGON_API_KEY", "")

# Universe
DEFAULT_UNIVERSE = "sp500"  # sp500 | russell1000 | russell3000

# Sector ETF map (GICS sectors → ETF ticker)
SECTOR_ETFS = {
    "Technology": "XLK",
    "Financials": "XLF",
    "Health Care": "XLV",
    "Consumer Discretionary": "XLY",
    "Consumer Staples": "XLP",
    "Industrials": "XLI",
    "Energy": "XLE",
    "Materials": "XLB",
    "Real Estate": "XLRE",
    "Utilities": "XLU",
    "Communication Services": "XLC",
}

# Macro reference instruments
MACRO_INSTRUMENTS = {
    "spy": "SPY",    # S&P 500
    "tlt": "TLT",    # 20yr Treasury
    "hyg": "HYG",    # High yield credit
    "vix": "^VIX",   # Volatility index
}

# Signal parameters
MA_SHORT = 50
MA_LONG = 200
RS_WINDOWS = {"4w": 20, "13w": 65, "26w": 130}   # trading days
RS_WEIGHTS = {"4w": 0.5, "13w": 0.3, "26w": 0.2}
RSI_PERIOD = 14
