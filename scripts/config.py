import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PUBLIC_DIR = ROOT / "public"
EPISODES_DIR = PUBLIC_DIR / "episodes"
ICONS_DIR = PUBLIC_DIR / "icons"
INDEX_JSON = EPISODES_DIR / "index.json"
FEED_XML = PUBLIC_DIR / "feed.xml"

SHOW = {
    "title": "加減聽E下",
    "english_title": "加減聽E下",
    "description": "每天 6–8 分鐘，精選熱門國際新聞 4 則、科技新聞 3 則，壓軸 1 則台灣新聞。由 30–40 歲台灣科技宅「萬年」先報新聞，再丟一句 20 字內的幽默淺見。",
    "author": "萬年",
    "language": "zh-tw",
    "category": "News",
    "subcategory": "Daily News",
    "email": os.getenv("SHOW_EMAIL", "dailyglitch@example.com"),
    "site_url": os.getenv("SITE_URL", "https://example.github.io/daily-glitch").rstrip("/"),
}

MIN_INTL_STORIES = 4
TECH_STORIES = 3
TAIWAN_STORIES = 1
MAX_STORIES = 8          # 4+ hottest intl + ~3 tech + 1 Taiwan finale
MAX_INSIGHT_CHARS = 20   # Keep 萬年's personal take punchy within 20 chars
MAX_NEWS_AGE_HOURS = 40  # Restrict candidates strictly to yesterday/today (TW time)
MAX_DURATION_SEC = 600
TARGET_MIN_CHARS = 2400
TARGET_MAX_CHARS = 3000  # Measured YunJhe @ +0% (6.68 chars/s) + DSP + 3s intro/outro + 9 chimes ≈ 6:15–7:45
TARGET_MIN_LINES = 18    # 8 stories × (news + <=20-char insight) + intro + outro

# Automatic storage cleanup / retention limits
MAX_EPISODES = int(os.getenv("MAX_EPISODES", "60"))         # Keep latest ~2 months
MAX_EPISODES_MB = float(os.getenv("MAX_EPISODES_MB", "300"))  # Keep public/episodes under 300 MB
MIN_KEEP_EPISODES = 3                                       # Always protect newest 3 episodes

# Audio synthesis settings
SAMPLE_RATE = 24000
MP3_BITRATE = 32000  # 32 kbps mono 24kHz (~1.5 MB per 6 min episode)

# Solo Taiwanese male tech-guy voice (unchanged +0% natural speed)
MALE_VOICE = os.getenv("MALE_VOICE", "zh-TW-YunJheNeural")
FEMALE_VOICE = os.getenv("FEMALE_VOICE", "zh-TW-HsiaoYuNeural")
MALE_RATE = os.getenv("MALE_RATE", "+0%")
FEMALE_RATE = os.getenv("FEMALE_RATE", "+35%")

# RSS news sources (no API key needed)
RSS_FEEDS = [
    # International — 100% mainstream foreign media
    {"name": "BBC World", "category": "國際", "url": "https://feeds.bbci.co.uk/news/world/rss.xml"},
    {"name": "Reuters World", "category": "國際", "url": "https://news.google.com/rss/search?q=site:reuters.com/world+when:2d&hl=en-US&gl=US&ceid=US:en"},
    {"name": "New York Times World", "category": "國際", "url": "https://rss.nytimes.com/services/xml/rss/nyt/World.xml"},
    {"name": "The Guardian World", "category": "國際", "url": "https://www.theguardian.com/world/rss"},
    {"name": "NPR World", "category": "國際", "url": "https://feeds.npr.org/1004/rss.xml"},
    {"name": "DW World", "category": "國際", "url": "https://rss.dw.com/rdf/rss-en-world"},
    {"name": "France 24", "category": "國際", "url": "https://www.france24.com/en/rss"},
    {"name": "Al Jazeera", "category": "國際", "url": "https://www.aljazeera.com/xml/rss/all.xml"},
    # Tech & AI — 100% mainstream foreign tech/business media
    {"name": "TechCrunch", "category": "科技", "url": "https://techcrunch.com/feed/"},
    {"name": "The Verge", "category": "科技", "url": "https://www.theverge.com/rss/index.xml"},
    {"name": "Ars Technica", "category": "科技", "url": "https://feeds.arstechnica.com/arstechnica/index"},
    {"name": "New York Times Tech", "category": "科技", "url": "https://rss.nytimes.com/services/xml/rss/nyt/Technology.xml"},
    {"name": "CNBC Tech", "category": "科技", "url": "https://www.cnbc.com/id/19854910/device/rss/rss.html"},
    {"name": "Wired", "category": "科技", "url": "https://www.wired.com/feed/rss"},
    {"name": "BBC Technology", "category": "科技", "url": "https://feeds.bbci.co.uk/news/technology/rss.xml"},
    {"name": "MIT Technology Review", "category": "科技", "url": "https://www.technologyreview.com/feed/"},
    # Taiwan finale (unrestricted topic: politics / society / life / economy / etc.)
    {"name": "公視新聞網 PTS", "category": "台灣", "url": "https://news.pts.org.tw/xml/newsfeed.xml"},
    {"name": "中央社 CNA 政治", "category": "台灣", "url": "https://feeds.feedburner.com/rsscna/politics"},
    {"name": "中央社 CNA 生活", "category": "台灣", "url": "https://feeds.feedburner.com/rsscna/lifehealth"},
    {"name": "中央社 CNA 社會", "category": "台灣", "url": "https://feeds.feedburner.com/rsscna/local"},
    {"name": "Google News 台灣", "category": "台灣", "url": "https://news.google.com/rss?hl=zh-TW&gl=TW&ceid=TW:zh-Hant"},
]
