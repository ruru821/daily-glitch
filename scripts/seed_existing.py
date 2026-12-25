#!/usr/bin/env python3
"""Seed the deployable PWA site with the 3 already-synthesized episodes (EP.042, EP.041, EP.040)."""
import json
import re
import shutil
import subprocess
from pathlib import Path

from build_rss import build_feed
from config import EPISODES_DIR, INDEX_JSON

OLD_HTML = Path("/home/antigravity/.gemini/jetski/brain/v1/default/jetski_remote_agents_3p_devbox/9a056f30-a456-43bc-80aa-a423106e0622/daily_snark_podcast.html")
OLD_OUT = Path("/home/antigravity/daily-podcast/out")


def extract_episodes():
    html = OLD_HTML.read_text(encoding="utf-8")
    m = re.search(r"const INITIAL_EPISODES = (\[.*?\n    \]);", html, re.S)
    if not m:
        raise RuntimeError("Could not extract INITIAL_EPISODES")
    js = f"const EPS = {m.group(1)}; console.log(JSON.stringify(EPS));"
    res = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True)
    return json.loads(res.stdout)


def main():
    EPISODES_DIR.mkdir(parents=True, exist_ok=True)
    eps = extract_episodes()
    index = []

    for ep in eps:
        ep_id = ep["id"]
        src_mp3 = OLD_OUT / f"{ep_id}.mp3"
        src_meta = OLD_OUT / f"{ep_id}.timings.json"
        if not src_mp3.exists() or not src_meta.exists():
            print(f"Skipping {ep_id} (missing mp3/timings)")
            continue

        meta = json.loads(src_meta.read_text(encoding="utf-8"))
        dst_mp3 = EPISODES_DIR / f"{ep_id}.mp3"
        shutil.copy2(src_mp3, dst_mp3)

        ep_full = {
            **ep,
            "totalSec": meta["totalSec"],
            "audio": f"episodes/{ep_id}.mp3",
            "timings": meta["timings"],
        }
        (EPISODES_DIR / f"{ep_id}.json").write_text(json.dumps(ep_full, ensure_ascii=False, indent=2), encoding="utf-8")

        news_count = len([s for s in ep["stories"] if 1 <= s.get("id", 0) <= 5])
        index.append({
            "id": ep_id,
            "number": ep["number"],
            "date": ep["date"],
            "dayLabel": ep.get("dayLabel", ""),
            "title": ep["title"],
            "subtitle": ep["subtitle"],
            "categories": ep.get("categories", ["intl", "ai"]),
            "totalSec": meta["totalSec"],
            "newsCount": news_count,
            "accentVar": ep.get("accentVar", "--chart-1"),
            "secondaryVar": ep.get("secondaryVar", "--chart-2"),
            "motif": ep.get("motif", "radio"),
            "audio": f"episodes/{ep_id}.mp3",
        })
        print(f"Seeded {ep_id}: {meta['totalSec']:.1f}s | {dst_mp3.stat().st_size/1024:.1f} KB")

    INDEX_JSON.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    build_feed()


if __name__ == "__main__":
    main()
