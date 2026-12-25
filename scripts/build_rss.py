#!/usr/bin/env python3
"""Generate standard Podcast RSS 2.0 feed (Apple Podcasts / Pocket Casts / Spotify compatible)."""
import json
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from xml.sax.saxutils import escape

from config import EPISODES_DIR, FEED_XML, INDEX_JSON, SHOW


def parse_pub_date(date_str: str) -> str:
    """Convert YYYY/MM/DD or YYYY-MM-DD into RFC 2822 pubDate (07:00 UTC+8)."""
    s = date_str.replace("/", "-")
    try:
        dt = datetime.strptime(s, "%Y-%m-%d").replace(hour=23, minute=0, tzinfo=timezone.utc)
    except ValueError:
        dt = datetime.now(timezone.utc)
    return format_datetime(dt)


def fmt_itunes_duration(seconds: float) -> str:
    s = max(0, int(round(seconds)))
    m, r = divmod(s, 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h:02d}:{m:02d}:{r:02d}"
    return f"{m:02d}:{r:02d}"


def build_feed(site_url: str | None = None) -> Path:
    base = (site_url or SHOW["site_url"]).rstrip("/")
    cover_url = f"{base}/icons/cover.png"
    feed_url = f"{base}/feed.xml"

    index_items = json.loads(INDEX_JSON.read_text(encoding="utf-8")) if INDEX_JSON.exists() else []
    xml_items = []

    for summary in index_items:
        ep_id = summary["id"]
        ep_file = EPISODES_DIR / f"{ep_id}.json"
        mp3_file = EPISODES_DIR / f"{ep_id}.mp3"
        if not ep_file.exists() or not mp3_file.exists():
            continue

        ep = json.loads(ep_file.read_text(encoding="utf-8"))
        mp3_url = f"{base}/episodes/{ep_id}.mp3"
        size_bytes = mp3_file.stat().st_size
        dur_str = fmt_itunes_duration(ep.get("totalSec", 0))
        pub_date = parse_pub_date(ep.get("date", ""))

        news_lines = []
        for st in ep.get("stories", []):
            if st.get("key") not in ("intro", "outro") and st.get("category") not in ("開場", "收尾"):
                src = st.get("source", "")
                news_lines.append(f"• [{st.get('category', '')}] {st.get('title', '')}（{src}）")
        notes_text = ep.get("subtitle", "") + ("\n\n本集重點：\n" + "\n".join(news_lines) if news_lines else "")

        title = f"{ep.get('number', '')}｜{ep.get('title', '')}"
        xml_items.append(f"""    <item>
      <title>{escape(title)}</title>
      <description>{escape(notes_text)}</description>
      <link>{escape(base)}/#ep={escape(ep_id)}</link>
      <guid isPermaLink="false">{escape(base)}:{escape(ep_id)}</guid>
      <pubDate>{escape(pub_date)}</pubDate>
      <enclosure url="{escape(mp3_url)}" length="{size_bytes}" type="audio/mpeg" />
      <itunes:title>{escape(ep.get('title', ''))}</itunes:title>
      <itunes:summary>{escape(notes_text)}</itunes:summary>
      <itunes:duration>{dur_str}</itunes:duration>
      <itunes:episodeType>full</itunes:episodeType>
      <itunes:explicit>false</itunes:explicit>
    </item>""")

    rss = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"
     xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"
     xmlns:atom="http://www.w3.org/2005/Atom">
  <channel>
    <title>{escape(SHOW['title'])}</title>
    <link>{escape(base)}</link>
    <atom:link href="{escape(feed_url)}" rel="self" type="application/rss+xml" />
    <description>{escape(SHOW['description'])}</description>
    <language>{escape(SHOW['language'])}</language>
    <itunes:author>{escape(SHOW['author'])}</itunes:author>
    <itunes:summary>{escape(SHOW['description'])}</itunes:summary>
    <itunes:explicit>false</itunes:explicit>
    <itunes:type>episodic</itunes:type>
    <itunes:owner>
      <itunes:name>{escape(SHOW['author'])}</itunes:name>
      <itunes:email>{escape(SHOW['email'])}</itunes:email>
    </itunes:owner>
    <itunes:image href="{escape(cover_url)}" />
    <itunes:category text="{escape(SHOW['category'])}">
      <itunes:category text="{escape(SHOW['subcategory'])}" />
    </itunes:category>
{chr(10).join(xml_items)}
  </channel>
</rss>
"""
    FEED_XML.write_text(rss, encoding="utf-8")
    print(f"Generated RSS feed: {FEED_XML} ({len(xml_items)} episodes)")
    return FEED_XML


if __name__ == "__main__":
    import sys
    build_feed(sys.argv[1] if len(sys.argv) > 1 else None)
