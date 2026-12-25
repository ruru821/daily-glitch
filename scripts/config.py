import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PUBLIC_DIR = ROOT / "public"
EPISODES_DIR = PUBLIC_DIR / "episodes"
ICONS_DIR = PUBLIC_DIR / "icons"
INDEX_JSON = EPISODES_DIR / "index.json"
FEED_XML = PUBLIC_DIR / "feed.xml"

SHOW = {
    "title": "早安！世界又壞掉了",
    "english_title": "Daily Glitch",
    "description": "每天早上 10 分鐘內、最多 5 則國際與科技新聞。由阿哲（冷面工程師）與小薇（毒舌國際觀察家）雙人對談，帶點幽默嘲諷陪你醒腦。",
    "author": "阿哲 × 小薇 (Daily Glitch)",
    "language": "zh-tw",
    "category": "News",
    "subcategory": "Daily News",
    "email": os.getenv("SHOW_EMAIL", "dailyglitch@example.com"),
    "site_url": os.getenv("SITE_URL", "https://example.github.io/daily-glitch").rstrip("/"),
}

MAX_STORIES = 5
MAX_DURATION_SEC = 600
TARGET_MIN_CHARS = 1700
TARGET_MAX_CHARS = 2250

# Automatic storage cleanup / retention limits
MAX_EPISODES = int(os.getenv("MAX_EPISODES", "60"))         # Keep latest ~2 months
MAX_EPISODES_MB = float(os.getenv("MAX_EPISODES_MB", "300"))  # Keep public/episodes under 300 MB
MIN_KEEP_EPISODES = 3                                       # Always protect newest 3 episodes

# Audio synthesis settings
SAMPLE_RATE = 24000
MP3_BITRATE = 32000  # 32 kbps mono 24kHz (~1.5 MB per 6 min episode)

# Default to reliable fast voices; switch MALE_VOICE=zh-TW-YunJheNeural anytime if desired
MALE_VOICE = os.getenv("MALE_VOICE", "zh-CN-YunxiNeural")
FEMALE_VOICE = os.getenv("FEMALE_VOICE", "zh-TW-HsiaoChenNeural")
MALE_RATE = os.getenv("MALE_RATE", "+4%")
FEMALE_RATE = os.getenv("FEMALE_RATE", "+6%")

# RSS news sources (no API key needed)
RSS_FEEDS = [
    # International
    {"name": "BBC World", "category": "國際", "url": "https://feeds.bbci.co.uk/news/world/rss.xml"},
    {"name": "The Guardian World", "category": "國際", "url": "https://www.theguardian.com/world/rss"},
    {"name": "DW World", "category": "國際", "url": "https://rss.dw.com/rdf/rss-en-world"},
    # Tech & AI
    {"name": "TechCrunch", "category": "科技", "url": "https://techcrunch.com/feed/"},
    {"name": "The Verge", "category": "科技", "url": "https://www.theverge.com/rss/index.xml"},
    {"name": "Ars Technica", "category": "科技", "url": "https://feeds.arstechnica.com/arstechnica/index"},
    {"name": "iThome 新聞", "category": "科技", "url": "https://www.ithome.com.tw/rss"},
]
