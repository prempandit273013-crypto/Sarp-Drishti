"""Central configuration for the RetailPulse platform."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
RAW_DIR = DATA_DIR / "raw"
CLEAN_DIR = DATA_DIR / "clean"
SERVING_DIR = DATA_DIR / "serving"
REPORTS_DIR = BASE_DIR / "reports"
MODELS_DIR = BASE_DIR / "models"

for _p in (RAW_DIR, CLEAN_DIR, SERVING_DIR, REPORTS_DIR, MODELS_DIR):
    _p.mkdir(parents=True, exist_ok=True)

# ---- simulation window (3 full years, so year-over-year analysis is possible) ----
START_DATE = "2022-01-01"
END_DATE = "2024-12-31"
FORECAST_HORIZON_DAYS = 90          # last 90 days are held out for model testing

# default transaction count; override with --rows or RETAILPULSE_ROWS
DEFAULT_ROWS = int(os.getenv("RETAILPULSE_ROWS", "1500000"))

N_PRODUCTS = 400
N_STORES = 60

REGIONS = ["North", "South", "East", "West", "Central"]
STORE_TYPES = ["Flagship", "Mall", "HighStreet", "Outlet"]
CHANNELS = ["Store", "Online", "Partner"]
PAYMENTS = ["UPI", "Card", "Cash", "Wallet"]

CATEGORIES = {
    "Electronics": ["Mobile Phones", "Laptops", "Audio", "Accessories"],
    "Apparel": ["Menswear", "Womenswear", "Footwear", "Kidswear"],
    "Home": ["Kitchen", "Furniture", "Decor", "Bedding"],
    "Grocery": ["Staples", "Beverages", "Snacks", "Personal Care"],
    "Sports": ["Fitness", "Outdoor", "Team Sports"],
}

# category values that appear in the raw product feed and must be normalised.
# key = lower-cased, whitespace-collapsed raw value -> canonical category
CATEGORY_SYNONYMS = {
    "electronic": "Electronics",
    "electronics": "Electronics",
    "elctronics": "Electronics",
    "apparels": "Apparel",
    "apparel": "Apparel",
    "clothing": "Apparel",
    "home & living": "Home",
    "home": "Home",
    "grocery": "Grocery",
    "groceries": "Grocery",
    "sport": "Sports",
    "sports": "Sports",
    "sporting goods": "Sports",
}

# fixed-date public holidays used as a calendar feature (month-day)
HOLIDAYS_MMDD = {"01-01", "01-26", "03-08", "05-01", "08-15", "10-02", "11-01", "12-25"}

# gross margin fallback if a product's cost is missing
DEFAULT_COST_RATIO = 0.62

SPARK_DRIVER_MEMORY = os.getenv("SPARK_DRIVER_MEMORY", "2g")
