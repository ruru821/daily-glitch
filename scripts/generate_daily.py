#!/usr/bin/env python3
"""
Daily automated podcast generator for 《加減聽E下》.

Pipeline:
  1. Fetch latest international & tech RSS/Atom headlines (no API key required)
  2. Deduplicate against previously published episode stories
  3. Generate a humorous, sarcastic Taiwanese Mandarin male-female dialogue script
     via Gemini API (GEMINI_API_KEY) or OpenAI-compatible API (OPENAI_API_KEY),
     or a deterministic template when --dry-run-template is passed
  4. Synthesize real dual-host MP3 audio with edge-tts + PyAV (intro/chapter chimes)
  5. Save public/episodes/<ep_id>.mp3 + .json, update index.json, and rebuild feed.xml
"""
import argparse
import asyncio
import html
import json
import math
import os
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import av
import edge_tts
import numpy as np

from build_rss import build_feed
from config import (
    EPISODES_DIR,
    FEMALE_RATE,
    FEMALE_VOICE,
    INDEX_JSON,
    MALE_RATE,
    MALE_VOICE,
    MAX_EPISODES,
    MAX_EPISODES_MB,
    MAX_INSIGHT_CHARS,
    MAX_NEWS_AGE_HOURS,
    MAX_STORIES,
    MIN_INTL_STORIES,
    MIN_KEEP_EPISODES,
    MP3_BITRATE,
    RSS_FEEDS,
    SAMPLE_RATE,
    TAIWAN_STORIES,
    TARGET_MAX_CHARS,
    TARGET_MIN_CHARS,
    TARGET_MIN_LINES,
    TECH_STORIES,
)

TW_TZ = timezone(timedelta(hours=8))


# ---------------------------------------------------------------------------
# 1. RSS / Atom News Fetcher
# ---------------------------------------------------------------------------
def strip_html(raw: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", raw or "")
    txt = html.unescape(txt)
    return re.sub(r"\s+", " ", txt).strip()


def fetch_url(url: str, timeout: int = 15) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; DailyGlitchPodcastBot/1.0; +https://github.com)",
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def parse_feed_items(data: bytes, source_name: str, category: str, limit: int = 8) -> list[dict]:
    items = []
    root = ET.fromstring(data)
    # Strip namespaces for clean matching across RSS 2.0 / RDF / Atom
    for el in root.iter():
        if "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]

    nodes = root.findall(".//item") or root.findall(".//entry")
    for node in nodes[:limit]:
        title = strip_html(node.findtext("title") or "")
        desc = strip_html(
            node.findtext("description")
            or node.findtext("summary")
            or node.findtext("content")
            or ""
        )
        link = (node.findtext("link") or "").strip()
        if not link:
            link_el = node.find("link")
            if link_el is not None:
                link = (link_el.attrib.get("href") or "").strip()
        pub = (
            node.findtext("pubDate")
            or node.findtext("updated")
            or node.findtext("published")
            or node.findtext("date")
            or ""
        ).strip()
        if not title:
            continue
        items.append({
            "title": title[:160],
            "summary": desc[:320],
            "link": link,
            "source": source_name,
            "category": category,
            "pubDate": pub,
        })
    return items


def _bigrams(text: str) -> set[str]:
    norm = re.sub(r"\W+", "", (text or "").lower())
    return {norm[i:i + 2] for i in range(len(norm) - 1)} if len(norm) >= 2 else ({norm} if norm else set())


def load_recent_history(max_eps: int = 7) -> tuple[set[str], set[str], list[set[str]]]:
    seen_titles: set[str] = set()
    seen_urls: set[str] = set()
    seen_bigrams: list[set[str]] = []
    if not INDEX_JSON.exists():
        return seen_titles, seen_urls, seen_bigrams
    idx = json.loads(INDEX_JSON.read_text(encoding="utf-8"))
    for entry in idx[:max_eps]:
        ep_file = EPISODES_DIR / f"{entry['id']}.json"
        if not ep_file.exists():
            continue
        ep = json.loads(ep_file.read_text(encoding="utf-8"))
        for st in ep.get("stories", []):
            if st.get("key") in ("intro", "outro") or st.get("category") in ("開場", "收尾"):
                continue
            title = st.get("title", "")
            norm = re.sub(r"\W+", "", title.lower())
            if norm:
                seen_titles.add(norm)
            url = (st.get("url") or "").strip().split("?")[0]
            if url:
                seen_urls.add(url)
            bg = _bigrams(title)
            if len(bg) >= 4:
                seen_bigrams.append(bg)
    return seen_titles, seen_urls, seen_bigrams


def _interleave_buckets(buckets: list[list[dict]], cap: int) -> list[dict]:
    """Take top items round-robin from every outlet so one feed never crowds out the rest."""
    out: list[dict] = []
    pos = 0
    while len(out) < cap:
        added = False
        for b in buckets:
            if pos < len(b):
                out.append(b[pos])
                added = True
                if len(out) >= cap:
                    break
        if not added:
            break
        pos += 1
    return out


def parse_pub_datetime(raw: str) -> datetime | None:
    """Parse RFC-2822 or ISO-8601 feed timestamps into timezone-aware UTC datetime."""
    s = (raw or "").strip()
    if not s:
        return None
    try:
        dt = parsedate_to_datetime(s)
        if dt is not None:
            return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except Exception:
        pass
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except Exception:
        return None


_MONTH_MAP = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def extract_url_date(url: str):
    """Extract publication date encoded in article URL paths (e.g. /2026/12/23/ or /2026/dec/26/)."""
    u = (url or "").lower()
    m = re.search(r"/(20\d{2})/(0?[1-9]|1[0-2])/(0?[1-9]|[12]\d|3[01])(?:/|$|\?|-)", u)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date()
        except ValueError:
            pass
    m2 = re.search(r"/(20\d{2})/([a-z]{3})/(0?[1-9]|[12]\d|3[01])(?:/|$|\?)", u)
    if m2 and m2.group(2) in _MONTH_MAP:
        try:
            return datetime(int(m2.group(1)), _MONTH_MAP[m2.group(2)], int(m2.group(3))).date()
        except ValueError:
            pass
    return None


def fetch_candidate_news(feeds: list[dict] = RSS_FEEDS) -> list[dict]:
    seen_titles, seen_urls, seen_bigrams = load_recent_history()
    now_utc = datetime.now(timezone.utc)
    now_tw = now_utc.astimezone(TW_TZ)
    allowed_tw_dates = {now_tw.date(), now_tw.date() - timedelta(days=1)}

    intl_buckets: list[list[dict]] = []
    tech_buckets: list[list[dict]] = []
    tw_buckets: list[list[dict]] = []
    for feed in feeds:
        try:
            raw = fetch_url(feed["url"])
            parsed = parse_feed_items(raw, feed["name"], feed["category"], limit=20)
            fresh: list[dict] = []
            skipped_old = 0
            for it in parsed:
                norm = re.sub(r"\W+", "", it["title"].lower())
                base_url = (it.get("link") or "").strip().split("?")[0]
                if norm in seen_titles or (base_url and base_url in seen_urls):
                    continue
                bg = _bigrams(it["title"])
                if len(bg) >= 4 and any(len(bg & prev) / min(len(bg), len(prev)) >= 0.55 for prev in seen_bigrams):
                    continue

                pub_utc = parse_pub_datetime(it.get("pubDate", ""))
                url_date = extract_url_date(it.get("link", ""))
                # Guard against stale pinned stories AND old articles whose RSS pubDate got bumped
                if pub_utc is None:
                    skipped_old += 1
                    continue
                age_hours = (now_utc - pub_utc).total_seconds() / 3600.0
                pub_tw = pub_utc.astimezone(TW_TZ)
                if age_hours > MAX_NEWS_AGE_HOURS or pub_tw.date() not in allowed_tw_dates:
                    skipped_old += 1
                    continue
                if url_date is not None and url_date < (now_tw.date() - timedelta(days=2)):
                    skipped_old += 1
                    continue

                it["pub_ts"] = pub_utc.timestamp()
                it["pubDateTW"] = pub_tw.strftime("%Y/%m/%d %H:%M")
                it["pubDayTW"] = pub_tw.strftime("%Y/%m/%d")
                fresh.append(it)

            fresh.sort(key=lambda x: x.get("pub_ts", 0), reverse=True)
            print(f"  [rss] {feed['name']}: {len(parsed)} raw -> {len(fresh)} fresh (skipped {skipped_old} old)", flush=True)
            if fresh:
                if feed["category"] == "國際":
                    intl_buckets.append(fresh)
                elif feed["category"] == "台灣":
                    tw_buckets.append(fresh)
                else:
                    tech_buckets.append(fresh)
        except Exception as e:
            print(f"  [rss warn] {feed['name']} skipped: {e}", flush=True)

    # Return round-robin balanced pool across all mainstream foreign outlets + Taiwan finale
    intl_picked = _interleave_buckets(intl_buckets, 20)
    tech_picked = _interleave_buckets(tech_buckets, 16)
    tw_picked = _interleave_buckets(tw_buckets, 10)
    candidates = intl_picked + tech_picked + tw_picked
    if not candidates:
        raise RuntimeError("No fresh RSS news items (yesterday/today TW time) fetched from any source.")
    return candidates


# ---------------------------------------------------------------------------
# 2. LLM Script Generator (Gemini / OpenAI-compatible / fallback template)
# ---------------------------------------------------------------------------
def build_script_prompt(candidates: list[dict], today_str: str, ep_num: str) -> str:
    bullet_lines = []
    for i, c in enumerate(candidates, 1):
        pub_str = c.get("pubDateTW", c.get("pubDate", ""))
        bullet_lines.append(
            f"{i}. [{c['category']}] ({c['source']} | 發布：{pub_str} TW) {c['title']}\n   摘要：{c['summary'][:220]}\n   連結：{c['link']}"
        )
    news_text = "\n".join(bullet_lines)

    return f"""請擔任台灣每日新聞 Podcast《加減聽E下》的單人編劇，撰寫 {today_str} 的 {ep_num}。

【主持人人設：萬年（M，男，單人播報）】
- 30～40 歲台灣科技宅／上班族男性，講話調調請參考 **Threads（脆）上 30～40 歲台灣工作男性**的真實口氣：
  - 被職場、專案、房貸、信用卡帳單、主管畫大餅跟腰痠背痛訓練過，冷靜帶點厭世，但講到荒謬的地方會冷不防丟出一句超精準、好笑又不做作的吐槽。
  - 懂一點科技與國際局勢，但不是在背百科全書或裝專家，而是像午休買完便當、或下班喝杯啤酒跟同事聊「欸你今天看到那個了沒」。
- 常用自然台灣口語：「老實說」「講白的」「坦白講」「欸不是」「我看到這則真的笑出來」「你各位上班族應該很有感」「這根本我們公司日常」「講完新聞我來嘴一下」「個人淺見啦」「重點是……」「真的沒在開玩笑」「好啦講認真的」。
- 句子要**自然連貫、像真人在麥克風前順順聊天**，不要把每句都切得太碎、也不要堆滿句號（減少 AI 朗讀頓感）；可以自然用逗號跟口語連接詞（啊結果咧、所以我就想、換個角度看）。
- 嚴禁中國用語（視頻、軟件、網絡、信息、立馬、小夥伴、絕絕子、破防、吃瓜、內捲、寶子、給力、顏值），嚴禁簡體字（例如：则、为、发、这、对、说、让），不要寫「哈哈哈哈」「呵呵」「嗯哼」等書面笑聲，不要翻譯腔，也不要硬塞尷尬的假口誤梗（例如故意唸錯詞再說「啊不是」）。
- 幽默吐槽針對事件荒謬處、大企業話術與人性矛盾，嚴禁仇恨言論、歧視字眼、造謠或惡意人身攻擊。

【每則新聞的固定結構（超重要！）】
每一則新聞都必須分成**清楚的前後兩段**：
1. **先講述新聞本身（`tag: "新聞"`）**：用清楚、好懂、紮實的台灣口語把發生什麼事、關鍵背景、數字與影響講明白（每則約 **260～310 字**）。
2. **再給一句個人淺見（`tag: "淺見"`）**：**嚴格限制在 {MAX_INSIGHT_CHARS} 個字以內（含標點，絕不可超過 {MAX_INSIGHT_CHARS} 字！）**。要像 Threads 30～40 歲台灣科技宅／上班族順口丟出的一句冷吐槽，精準、好笑、一針見血，不要拖泥帶水。
   - 合格範例（都在 20 字內）：
     - `這進度比我們家後端修 bug 還慢。`（17 字）
     - `翻譯一下：先漲價，功能明年再說。`（16 字）
     - `講白了，又是叫基層繼續共體時艱。`（16 字）
     - `主管最愛把這種半成品叫作里程碑。`（16 字）

【硬性選題與順序規格（共 {MAX_STORIES} 則，務必嚴格遵守！）】
從下方候選新聞選出 **總共 {MAX_STORIES} 則**，並嚴格照此順序排列：
1. **第 1～{MIN_INTL_STORIES} 則（最少 {MIN_INTL_STORIES} 則）— 熱度最高的國際新聞**（`category: "國際"`）：**必須全部選自國外主流媒體**（BBC World、Reuters World、New York Times World、The Guardian World、NPR World、DW World、France 24、Al Jazeera），優先挑最具全球影響力、討論度最高的重大國際新聞，並翻成自然流暢的台灣繁體中文，保留正確外媒名稱與原始連結。
2. **第 {MIN_INTL_STORIES + 1}～{MIN_INTL_STORIES + TECH_STORIES} 則（約 {TECH_STORIES} 則）— 科技與 AI 新聞**（`category: "科技"` 或 `"AI"`）：**必須全部選自國外主流科技／財經媒體**（TechCrunch、The Verge、Ars Technica、New York Times Tech、CNBC Tech、Wired、BBC Technology、MIT Technology Review），主題必須真的屬於科技、AI、軟體、硬體、資安或科技業，嚴禁塞入政治抗議或傳染病新聞。
3. **壓軸第 {MAX_STORIES} 則（{TAIWAN_STORIES} 則）— 台灣新聞**（`category: "台灣"`）：選自台灣媒體候選（公視新聞網 PTS、中央社 CNA、Google News 台灣），**不限領域**（政治、社會、民生、天氣、經濟、生活、交通皆可），挑今天台灣最有討論度的一則當壓軸！

【硬性長度規格：務必落在 6～8 分鐘！】
1. **全集總字數必須落在 {TARGET_MIN_CHARS}～{TARGET_MAX_CHARS} 個中文字**（`zh-TW-YunJheNeural @ +0%` 實測約 6.6 字/秒，含自然換氣、章節叮聲與片頭片尾 3 秒剛好 **6:15～7:45**）。
2. `speaker` **全部固定為 `"M"`**（單人男聲萬年），整集共 **{TARGET_MIN_LINES} 段**：
   - `chapter: 0`（開場 1 段，約 90～130 字）：打招呼、簡短帶出今天《加減聽E下》有 4 則國際、3 則科技（皆來自外媒焦點），最後壓軸 1 則台灣新聞。
   - `chapter: 1`～`{MAX_STORIES}`（每則剛好 **2 段**）：1 段 `tag: "新聞"`（約 260～310 字）＋ 1 段 `tag: "淺見"`（**嚴格 ≤ {MAX_INSIGHT_CHARS} 字**）。
   - `chapter: {MAX_STORIES + 1}`（收尾 1 段，約 80～110 字）：收尾、上班/下班加油、預告明天見。
3. 嚴格忠於下方新聞事實，不可捏造數字或沒發生的事；**`source` 欄位請寫正確的原始媒體名稱（例如 `BBC World`、`Reuters`、`New York Times`、`The Verge`、`TechCrunch`、`公視新聞網`），`sourceDate` 請填入該則新聞的真實台灣發布日期（`YYYY/MM/DD`）**。

【候選新聞素材】
{news_text}

【輸出格式：僅輸出純 JSON，不要加任何 markdown 說明文字】
{{
  "title": "像脆上 30-40 歲上班族會轉發的幽默短標題（18字內）",
  "subtitle": "一句話總結今天 4 國際、3 科技與 1 台灣壓軸重點（60字內）",
  "categories": ["intl", "tech", "tw"],
  "stories": [
    {{ "id": 0, "key": "intro", "category": "開場", "short": "開場", "title": "開場：{today_str} 加減聽E下", "summary": "...", "source": "加減聽E下", "sourceDate": "{today_str}", "url": "" }},
    {{ "id": 1, "key": "s1", "category": "國際", "short": "4至6字短標", "title": "繁中新聞標題", "summary": "一句幽默摘要", "source": "原始媒體名稱", "sourceDate": "{today_str}", "url": "原始新聞連結" }},
    {{ "id": {MAX_STORIES}, "key": "s{MAX_STORIES}", "category": "台灣", "short": "台灣壓軸", "title": "繁中台灣新聞標題", "summary": "一句幽默摘要", "source": "原始媒體名稱", "sourceDate": "{today_str}", "url": "原始新聞連結" }},
    {{ "id": {MAX_STORIES + 1}, "key": "outro", "category": "收尾", "short": "收尾", "title": "收尾", "summary": "...", "source": "萬年", "sourceDate": "{today_str}", "url": "" }}
  ],
  "lines": [
    {{ "chapter": 0, "speaker": "M", "tag": "開場", "text": "..." }},
    {{ "chapter": 1, "speaker": "M", "tag": "新聞", "text": "..." }},
    {{ "chapter": 1, "speaker": "M", "tag": "淺見", "text": "20字內精準一句吐槽。" }}
  ]
}}
"""


def extract_json_object(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("LLM response did not contain a JSON object.")
    return json.loads(text[start:end + 1])


def discover_gemini_flash_models(api_key: str) -> list[str]:
    """Query the Gemini API for active Flash models supporting generateContent."""
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}"
        with urllib.request.urlopen(url, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        found = []
        for m in data.get("models", []):
            name = (m.get("name") or "").replace("models/", "")
            methods = m.get("supportedGenerationMethods") or []
            if "generateContent" not in methods:
                continue
            low = name.lower()
            if "flash" in low and not any(skip in low for skip in ("image", "tts", "audio", "live", "embedding", "2.0", "2.5", "1.5")):
                found.append(name)
        return sorted(found, reverse=True)
    except Exception as e:
        print(f"  [gemini warn] model discovery failed: {e}", flush=True)
        return []


def call_gemini(prompt: str, api_key: str) -> dict:
    env_model = os.getenv("GEMINI_MODEL", "").strip()
    candidates = []
    if env_model:
        candidates.append(env_model)
    for m in ("gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash"):
        if m not in candidates:
            candidates.append(m)

    last_err = None
    tried = set()
    attempt_discovery = True

    idx = 0
    while idx < len(candidates):
        model = candidates[idx]
        idx += 1
        if model in tried:
            continue
        tried.add(model)

        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        for gen_cfg in (
            {"responseMimeType": "application/json", "temperature": 0.85},
            {"responseMimeType": "application/json"},
        ):
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": gen_cfg,
            }
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                print(f"  [gemini] trying model: {model}", flush=True)
                with urllib.request.urlopen(req, timeout=90) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                raw_text = body["candidates"][0]["content"]["parts"][0]["text"]
                return extract_json_object(raw_text)
            except urllib.error.HTTPError as e:
                err_body = ""
                try:
                    err_body = e.read().decode("utf-8", errors="ignore")[:300]
                except Exception:
                    pass
                print(f"  [gemini warn] {model} HTTP {e.code}: {err_body}", flush=True)
                last_err = RuntimeError(f"Gemini {model} HTTP {e.code}: {err_body}")
                if e.code == 400 and "temperature" in gen_cfg:
                    # Retry same model without temperature in case newer model disallows it
                    continue
                break
            except Exception as e:
                print(f"  [gemini warn] {model} error: {e}", flush=True)
                last_err = e
                break

        if idx >= len(candidates) and attempt_discovery:
            attempt_discovery = False
            discovered = [m for m in discover_gemini_flash_models(api_key) if m not in tried]
            if discovered:
                print(f"  [gemini] discovered models: {discovered[:6]}", flush=True)
                candidates.extend(discovered[:6])

    raise last_err or RuntimeError("All Gemini models failed.")


def call_openai_compat(prompt: str, api_key: str) -> dict:
    base = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    url = f"{base}/chat/completions"
    payload = {
        "model": model,
        "temperature": 0.85,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": "You are a Taiwanese Mandarin podcast scriptwriter. Output strict JSON only."},
            {"role": "user", "content": prompt},
        ],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    raw_text = body["choices"][0]["message"]["content"]
    return extract_json_object(raw_text)


def fallback_template_script(candidates: list[dict], today_str: str) -> dict:
    """Deterministic template used only when no LLM API key is configured (dry-run)."""
    intl = [c for c in candidates if c["category"] == "國際"][:MIN_INTL_STORIES]
    tech = [c for c in candidates if c["category"] == "科技"][:TECH_STORIES]
    tw = [c for c in candidates if c["category"] == "台灣"][:TAIWAN_STORIES]
    picked = (intl + tech + tw)[:MAX_STORIES]

    stories = [
        {
            "id": 0, "key": "intro", "category": "開場", "short": "開場",
            "title": f"開場：{today_str} 加減聽E下",
            "summary": "尚未設定 LLM API Key，本集使用 RSS 原文摘要模板示範生成流程。",
            "source": "加減聽E下", "sourceDate": today_str, "url": "",
        }
    ]
    lines = [
        {"chapter": 0, "speaker": "M", "tag": "開場", "text": f"各位好，今天是 {today_str}，歡迎收聽《加減聽E下》，我是萬年。今天一樣帶來四則國際、三則科技，最後壓軸一則台灣新聞。"},
    ]
    for i, item in enumerate(picked, 1):
        stories.append({
            "id": i, "key": f"s{i}", "category": item["category"],
            "short": "台灣壓軸" if item["category"] == "台灣" else f"焦點 {i}",
            "title": item["title"],
            "summary": item["summary"][:120], "source": item["source"],
            "sourceDate": today_str, "url": item["link"],
        })
        lines.append({"chapter": i, "speaker": "M", "tag": "新聞", "text": f"第 {i} 則來自 {item['source']}：{item['title']}。{item['summary'][:120]}"})
        lines.append({"chapter": i, "speaker": "M", "tag": "淺見", "text": "模板測試中，接上金鑰就有幹話。"})
    outro_id = len(picked) + 1
    stories.append({
        "id": outro_id, "key": "outro", "category": "收尾", "short": "收尾",
        "title": "收尾", "summary": "明天早上見！", "source": "萬年", "sourceDate": today_str, "url": "",
    })
    lines.append({"chapter": outro_id, "speaker": "M", "tag": "收尾", "text": "好啦，今天的快速盤點先到這邊，我是萬年，各位上班加油，明天見！"})
    return {
        "title": f"{today_str} 國際科技與台灣晨間快報",
        "subtitle": f"自動從 RSS 精選 {len(picked)} 則焦點新聞（模板測試模式）。",
        "categories": ["intl", "tech", "tw"],
        "stories": stories,
        "lines": lines,
    }


def script_char_count(script: dict) -> int:
    return sum(len(str(l.get("text", "")).strip()) for l in script.get("lines", []))


def is_insight_line(line: dict) -> bool:
    return str(line.get("tag", "")).strip() in ("淺見", "吐槽", "見解")


def generate_script(candidates: list[dict], today_str: str, ep_num: str, allow_template: bool) -> dict:
    prompt = build_script_prompt(candidates, today_str, ep_num)
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    openai_key = os.getenv("OPENAI_API_KEY", "").strip()

    def call_llm(p: str) -> dict:
        if gemini_key:
            return call_gemini(p, gemini_key)
        return call_openai_compat(p, openai_key)

    if gemini_key or openai_key:
        print(f"Generating script via {'Gemini' if gemini_key else 'OpenAI-compatible'} API...", flush=True)
        script = call_llm(prompt)
        chars = script_char_count(script)
        n_lines = len(script.get("lines", []))
        print(f"  [script] initial draft: {n_lines} lines, {chars} chars", flush=True)

        # Auto-expand once if draft is too short for the 6–8 min target (expand NEWS only, keep insights <= 20 chars!)
        if chars < 2200 or n_lines < TARGET_MIN_LINES:
            print(f"  [script] draft too short (<2200 chars or <{TARGET_MIN_LINES} lines), running expansion pass...", flush=True)
            expand_prompt = f"""你剛寫的這集《加減聽E下》單人腳本只有 {n_lines} 段、{chars} 字，錄出來會不到 6 分鐘。
請在「完全保留原本 {MAX_STORIES} 則新聞（至少 {MIN_INTL_STORIES} 則國際、約 {TECH_STORIES} 則科技、壓軸 {TAIWAN_STORIES} 則台灣）的事實、來源、連結」與「speaker 全部固定為 M」的前提下：
- **只擴寫每則新聞本身（`tag: "新聞"`）**，補充關鍵背景與影響（每則約 260～310 字，不可太長！）。
- **每則的個人淺見（`tag: "淺見"`）仍必須嚴格控制在 {MAX_INSIGHT_CHARS} 個字以內（含標點），絕對不可以變長！**
- 讓整體嚴格落在 **{TARGET_MIN_CHARS}～{TARGET_MAX_CHARS} 個中文字、{TARGET_MIN_LINES} 段**（目標 6:15～7:45，絕不可超過 3,000 字！）。不要中國用語與簡體字。

只輸出擴寫後的完整純 JSON（相同結構，不要加 markdown 說明）：
{json.dumps(script, ensure_ascii=False)}
"""
            try:
                expanded = call_llm(expand_prompt)
                e_chars = script_char_count(expanded)
                e_lines = len(expanded.get("lines", []))
                print(f"  [script] expanded draft: {e_lines} lines, {e_chars} chars", flush=True)
                if e_chars > chars and expanded.get("lines"):
                    script = expanded
                    chars = e_chars
            except Exception as e:
                print(f"  [script warn] expansion failed ({e}), keeping initial draft", flush=True)

        # Auto-condense once if draft overshot 8-minute budget
        if chars > 3050:
            print(f"  [script] draft too long ({chars} chars > 3050), running condense pass...", flush=True)
            condense_prompt = f"""這集《加減聽E下》單人腳本有 {chars} 字，錄出來會超過 8 分鐘。
請在「完全保留全部 {MAX_STORIES} 則新聞、事實、來源、連結、順序」與「speaker 固定 M」的前提下：
- 把每則新聞本體（`tag: "新聞"`）精簡到約 **250～300 字**，保留最關鍵事實與數字，刪掉贅字。
- 每則個人淺見（`tag: "淺見"`）維持 **嚴格 ≤ {MAX_INSIGHT_CHARS} 字**。
- 讓整體總字數嚴格落在 **2,450～2,850 個中文字**（目標 6:20～7:20）。不要簡體字與中國用語。

只輸出精簡後的完整純 JSON（相同結構，不要加 markdown 說明）：
{json.dumps(script, ensure_ascii=False)}
"""
            try:
                condensed = call_llm(condense_prompt)
                c_chars = script_char_count(condensed)
                print(f"  [script] condensed draft: {len(condensed.get('lines', []))} lines, {c_chars} chars", flush=True)
                if 2000 <= c_chars < chars and condensed.get("lines"):
                    script = condensed
            except Exception as e:
                print(f"  [script warn] condense failed ({e}), keeping current draft", flush=True)

        # Enforce strict <= MAX_INSIGHT_CHARS on every personal insight line
        lines = script.get("lines", [])
        too_long = [
            {"idx": i, "text": str(l.get("text", "")).strip(), "len": len(str(l.get("text", "")).strip())}
            for i, l in enumerate(lines)
            if is_insight_line(l) and len(str(l.get("text", "")).strip()) > MAX_INSIGHT_CHARS
        ]
        if too_long:
            print(f"  [script] tightening {len(too_long)} insight line(s) over {MAX_INSIGHT_CHARS} chars...", flush=True)
            tight_prompt = f"""請把以下每句《加減聽E下》主持人萬年的「個人淺見」精簡改寫到 **嚴格 {MAX_INSIGHT_CHARS} 個字以內（含標點）**，保留 30～40 歲台灣科技宅的幽默冷吐槽語氣、一針見血、不要簡體字。
只輸出純 JSON 格式：{{"items": [{{"idx": 0, "text": "精簡後的句子"}}]}}

待精簡清單：
{json.dumps(too_long, ensure_ascii=False)}
"""
            try:
                res = call_llm(tight_prompt)
                for item in res.get("items", []):
                    idx = item.get("idx")
                    new_txt = str(item.get("text", "")).strip()
                    if isinstance(idx, int) and 0 <= idx < len(lines) and new_txt:
                        if len(new_txt) <= MAX_INSIGHT_CHARS:
                            lines[idx]["text"] = new_txt
                        elif len(new_txt) < len(lines[idx]["text"]):
                            lines[idx]["text"] = new_txt
            except Exception as e:
                print(f"  [script warn] insight tightening failed ({e})", flush=True)

        insight_lens = [len(str(l.get("text", "")).strip()) for l in lines if is_insight_line(l)]
        if insight_lens:
            print(f"  [script] insight lengths (limit {MAX_INSIGHT_CHARS}): {insight_lens}", flush=True)
        return script

    if allow_template:
        print("No LLM API key found; using RSS template dry-run script.", flush=True)
        return fallback_template_script(candidates, today_str)
    raise RuntimeError("Missing GEMINI_API_KEY (or OPENAI_API_KEY). Add it to GitHub Secrets or run with --allow-template.")


# ---------------------------------------------------------------------------
# 3. Audio Synthesis (edge-tts + PyAV chimes & MP3)
# ---------------------------------------------------------------------------
def decode_mp3_to_pcm(path: Path) -> list[int]:
    samples: list[int] = []
    resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
    with av.open(str(path)) as container:
        for frame in container.decode(audio=0):
            for rframe in resampler.resample(frame):
                samples.extend(int(x) for x in rframe.to_ndarray().reshape(-1))
    return samples


def trim_silence(samples: list[int], thresh: int = 180, pad_ms: int = 45) -> list[int]:
    n = len(samples)
    start = 0
    while start < n and abs(samples[start]) < thresh:
        start += 1
    end = n - 1
    while end > start and abs(samples[end]) < thresh:
        end -= 1
    pad = int(SAMPLE_RATE * pad_ms / 1000)
    return samples[max(0, start - pad):min(n, end + pad)]


def compress_internal_pauses(
    samples: list[int],
    thresh: int = 200,
    max_pause_ms: int = 550,
    target_pause_ms: int = 340,
    fade_ms: int = 12,
) -> tuple[list[int], int]:
    """Shorten overly long AI dead-air pauses inside a spoken line with gentle crossfade."""
    if not samples:
        return samples, 0
    arr = np.asarray(samples, dtype=np.int16)
    n = len(arr)
    max_len = int(SAMPLE_RATE * max_pause_ms / 1000)
    target_len = int(SAMPLE_RATE * target_pause_ms / 1000)
    half_target = target_len // 2
    fade_len = min(half_target, int(SAMPLE_RATE * fade_ms / 1000))

    silent = np.abs(arr) < thresh
    # Find contiguous silent runs using diff on padded bool mask
    padded = np.concatenate(([False], silent, [False]))
    starts = np.flatnonzero(padded[1:] & ~padded[:-1])
    ends = np.flatnonzero(~padded[1:] & padded[:-1])

    out_parts = []
    cursor = 0
    trimmed_samples = 0

    for s, e in zip(starts, ends):
        if s == 0 or e == n:
            continue
        run_len = e - s
        if run_len <= max_len:
            continue
        # Keep head up to s + half_target and resume from e - half_target with fade
        head = arr[cursor:s + half_target].astype(np.float32)
        tail_start = e - half_target
        if fade_len > 0 and len(head) >= fade_len:
            head[-fade_len:] *= np.linspace(1.0, 0.0, fade_len, dtype=np.float32)
        out_parts.append(head.astype(np.int16))

        fade_in_slice = arr[tail_start:tail_start + fade_len].astype(np.float32)
        if fade_len > 0 and len(fade_in_slice) == fade_len:
            fade_in_slice *= np.linspace(0.0, 1.0, fade_len, dtype=np.float32)
            out_parts.append(fade_in_slice.astype(np.int16))
            cursor = tail_start + fade_len
        else:
            cursor = tail_start
        trimmed_samples += run_len - (half_target * 2)

    if trimmed_samples == 0:
        return samples, 0
    out_parts.append(arr[cursor:])
    return np.concatenate(out_parts).tolist(), trimmed_samples


def make_silence(seconds: float) -> list[int]:
    return [0] * int(round(seconds * SAMPLE_RATE))


def make_chime(kind: str = "chapter") -> list[int]:
    """Synthesize warm 3.0s intro/outro podcast jingles and crisp 0.55s chapter ding."""
    if kind == "intro":
        # 3.0s upbeat morning tech-radio lo-fi groove (Cmaj9 -> Am9 -> bright sparkle resolve)
        total_sec = 3.0
        n_total = int(round(total_sec * SAMPLE_RATE))
        t_all = np.arange(n_total, dtype=np.float32) / SAMPLE_RATE
        buf = np.zeros(n_total, dtype=np.float32)

        def add_tone(freq: float, start_s: float, dur_s: float, amp: float, attack: float = 0.015, decay: float = 3.8, harmonic: float = 0.25):
            i0 = int(round(start_s * SAMPLE_RATE))
            ln = min(int(round(dur_s * SAMPLE_RATE)), n_total - i0)
            if ln <= 0:
                return
            t = np.arange(ln, dtype=np.float32) / SAMPLE_RATE
            env = np.exp(-t * decay) * np.minimum(1.0, t / max(0.001, attack))
            wave = np.sin(2 * np.pi * freq * t) + harmonic * np.sin(2 * np.pi * freq * 2 * t)
            buf[i0:i0 + ln] += wave * env * amp

        # Warm electric-piano chord pads (C3-G3-B3-D4-E4, then bright G/A uplift)
        for f, s, d, a in [
            (130.81, 0.00, 1.45, 0.14), (261.63, 0.00, 1.40, 0.09), (329.63, 0.03, 1.35, 0.08),
            (392.00, 0.06, 1.30, 0.08), (493.88, 0.09, 1.25, 0.07),
            (146.83, 1.25, 1.65, 0.14), (293.66, 1.25, 1.60, 0.09), (392.00, 1.28, 1.55, 0.08),
            (493.88, 1.31, 1.55, 0.08), (587.33, 1.34, 1.60, 0.08),
        ]:
            add_tone(f, s, d, a, attack=0.04, decay=1.8, harmonic=0.18)

        # Catchy plucked tech-radio arpeggio melody (C5-E5-G5-B5 -> A5-G5-E5-G5)
        for f, s in [
            (523.25, 0.05), (659.25, 0.25), (783.99, 0.45), (987.77, 0.65),
            (880.00, 0.90), (783.99, 1.15),
            (587.33, 1.35), (783.99, 1.55), (987.77, 1.75), (1046.50, 1.98),
        ]:
            add_tone(f, s, 0.65, 0.11, attack=0.01, decay=4.8, harmonic=0.30)

        # Soft punchy rhythm ticks (kick-like low thump on beats)
        for beat in (0.00, 0.65, 1.25, 1.95):
            i0 = int(round(beat * SAMPLE_RATE))
            ln = min(int(0.14 * SAMPLE_RATE), n_total - i0)
            t = np.arange(ln, dtype=np.float32) / SAMPLE_RATE
            freq_sweep = 110.0 * np.exp(-t * 18.0) + 46.0
            phase = 2 * np.pi * np.cumsum(freq_sweep) / SAMPLE_RATE
            buf[i0:i0 + ln] += np.sin(phase) * np.exp(-t * 20.0) * 0.16

        # Smooth fade-out tail (last 0.45s) into 萬年's voice
        fade_n = int(0.45 * SAMPLE_RATE)
        buf[-fade_n:] *= np.linspace(1.0, 0.0, fade_n, dtype=np.float32)
        peak = float(np.max(np.abs(buf))) or 1.0
        if peak > 0.85:
            buf *= 0.85 / peak
        return np.clip(buf * 32767.0, -32767, 32767).astype(np.int16).tolist()

    if kind == "outro":
        # 3.0s cozy resolving sign-off cadence (Fmaj7 -> G6 -> Cmaj9 warm fade-out)
        total_sec = 3.0
        n_total = int(round(total_sec * SAMPLE_RATE))
        buf = np.zeros(n_total, dtype=np.float32)

        def add_tone(freq: float, start_s: float, dur_s: float, amp: float, attack: float = 0.025, decay: float = 2.2, harmonic: float = 0.20):
            i0 = int(round(start_s * SAMPLE_RATE))
            ln = min(int(round(dur_s * SAMPLE_RATE)), n_total - i0)
            if ln <= 0:
                return
            t = np.arange(ln, dtype=np.float32) / SAMPLE_RATE
            env = np.exp(-t * decay) * np.minimum(1.0, t / max(0.001, attack))
            wave = np.sin(2 * np.pi * freq * t) + harmonic * np.sin(2 * np.pi * freq * 2 * t)
            buf[i0:i0 + ln] += wave * env * amp

        # Descending electric-piano chords
        chords = [
            (0.00, 1.05, [174.61, 261.63, 329.63, 440.00], 0.095),  # Fmaj7
            (0.75, 1.05, [196.00, 293.66, 329.63, 493.88], 0.095),  # G6
            (1.45, 1.55, [130.81, 261.63, 329.63, 392.00, 587.33], 0.11),  # Cmaj9 resolve
        ]
        for start_s, dur_s, freqs, amp in chords:
            for k, f in enumerate(freqs):
                add_tone(f, start_s + k * 0.03, dur_s, amp, attack=0.03, decay=1.8 if start_s > 1.0 else 2.6, harmonic=0.22)

        # Gentle descending sign-off bell line (G5 -> E5 -> D5 -> C5)
        for f, s, d in [(783.99, 0.10, 0.55), (659.25, 0.80, 0.55), (587.33, 1.25, 0.55), (523.25, 1.60, 1.35)]:
            add_tone(f, s, d, 0.10, attack=0.015, decay=3.0, harmonic=0.18)

        # Smooth fade-in (50ms) and lush fade-out tail (0.75s)
        fi = int(0.05 * SAMPLE_RATE)
        fo = int(0.75 * SAMPLE_RATE)
        buf[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)
        buf[-fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)
        peak = float(np.max(np.abs(buf))) or 1.0
        if peak > 0.82:
            buf *= 0.82 / peak
        return np.clip(buf * 32767.0, -32767, 32767).astype(np.int16).tolist()

    # Crisp 0.55s chapter transition ding between news items
    notes = [(659.25, 0.00, 0.22, 0.10), (880.00, 0.09, 0.36, 0.10)]
    total_sec = 0.55
    n_total = int(round(total_sec * SAMPLE_RATE))
    buf = [0.0] * n_total
    for freq, start_s, dur_s, amp in notes:
        i0 = int(round(start_s * SAMPLE_RATE))
        length = int(round(dur_s * SAMPLE_RATE))
        for k in range(length):
            pos = i0 + k
            if pos >= n_total:
                break
            t = k / SAMPLE_RATE
            env = math.exp(-t * 5.2) * min(1.0, t / 0.015)
            buf[pos] += (math.sin(2 * math.pi * freq * t) + 0.22 * math.sin(2 * math.pi * freq * 2 * t)) * env * amp
    return [max(-32767, min(32767, int(v * 32767))) for v in buf]


def encode_pcm_to_mp3(all_samples: list[int], out_path: Path):
    out_path.parent.mkdir(parents=True, exist_ok=True)
    frame_size = 1152
    arr = np.asarray(all_samples, dtype=np.int16)
    with av.open(str(out_path), mode="w", format="mp3") as container:
        stream = container.add_stream("libmp3lame", rate=SAMPLE_RATE)
        stream.bit_rate = MP3_BITRATE
        stream.layout = "mono"
        pts = 0
        for i in range(0, len(arr), frame_size):
            chunk = arr[i:i + frame_size]
            if len(chunk) < frame_size:
                chunk = np.pad(chunk, (0, frame_size - len(chunk)))
            frame = av.AudioFrame.from_ndarray(chunk.reshape(1, -1), format="s16", layout="mono")
            frame.sample_rate = SAMPLE_RATE
            frame.pts = pts
            pts += frame_size
            for pkt in stream.encode(frame):
                container.mux(pkt)
        for pkt in stream.encode(None):
            container.mux(pkt)


def clean_for_tts(text: str) -> str:
    t = text.strip()
    t = t.replace("——", "，").replace("……", "，").replace("…", "，").replace("...", "，")
    t = t.replace("～", "").replace("「", "").replace("」", "").replace("『", "").replace("』", "")
    # Merge repeated punctuation that causes stiff robotic pauses
    t = re.sub(r"[，,]{2,}", "，", t)
    t = re.sub(r"[。！？!?]{2,}", lambda m: m.group(0)[0], t)
    return t


def norm_chars(text: str) -> str:
    return re.sub(r"[\s，。！？、；：,.!?;:\"'「」『』（）()—\-]+", "", text).lower()


async def _collect_stream(
    text: str,
    voice: str,
    rate: str,
    first_timeout: float = 30.0,
    idle_timeout: float = 35.0,
    total_timeout: float = 420.0,
) -> tuple[bytearray, list[tuple[float, float, str]]]:
    """Stream audio from edge-tts using per-chunk stall timeouts instead of killing healthy slow streams."""
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    comm = edge_tts.Communicate(text=text, voice=voice, rate=rate)
    audio = bytearray()
    marks: list[tuple[float, float, str]] = []
    aiter = comm.stream().__aiter__()
    while True:
        elapsed = loop.time() - t0
        if elapsed >= total_timeout:
            raise TimeoutError(f"Total stream time exceeded {total_timeout:.0f}s (got {len(audio)}B)")
        wait = first_timeout if not audio else idle_timeout
        wait = min(wait, max(1.0, total_timeout - elapsed))
        try:
            chunk = await asyncio.wait_for(aiter.__anext__(), timeout=wait)
        except StopAsyncIteration:
            break
        if chunk["type"] == "audio":
            audio.extend(chunk["data"])
        elif chunk["type"] == "SentenceBoundary":
            marks.append((chunk["offset"] / 1e7, chunk["duration"] / 1e7, chunk.get("text", "")))
    return audio, marks


async def synth_batch(
    lines_text: list[str],
    speaker: str,
    out_mp3: Path,
    forced_voice: str | None = None,
) -> tuple[list[tuple[float, float, str]], str]:
    """Synthesize a batch in one edge-tts stream, preferring configured zh-TW voice with smart retries."""
    voice = forced_voice or (FEMALE_VOICE if speaker == "F" else MALE_VOICE)
    rate = FEMALE_RATE if speaker == "F" else MALE_RATE
    joined = "\n\n".join(lines_text)
    loop = asyncio.get_running_loop()

    allow_fallback = os.getenv("ALLOW_VOICE_FALLBACK", "false").lower() == "true"
    primary_attempts = 30
    fallback_voice = "zh-CN-YunxiNeural" if speaker != "F" else FEMALE_VOICE
    if allow_fallback and forced_voice is None and voice != fallback_voice:
        voices_plan = [voice] * primary_attempts + [fallback_voice, fallback_voice]
    else:
        voices_plan = [voice] * primary_attempts
    total_attempts = len(voices_plan)

    for attempt, use_voice in enumerate(voices_plan):
        t0 = loop.time()
        if attempt == primary_attempts and use_voice != voice:
            print(f"  [tts WARNING] {voice} failed {primary_attempts} times; trying fallback {use_voice}", flush=True)
        try:
            audio, marks = await _collect_stream(joined, use_voice, rate)
            elapsed = loop.time() - t0
            if len(audio) > 1500 and marks:
                out_mp3.write_bytes(bytes(audio))
                print(
                    f"  [tts batch ok] ({speaker} / {use_voice} @ {rate}): "
                    f"{len(lines_text)} lines ({len(joined)} chars), {len(marks)} marks, "
                    f"{len(audio)//1024}KB in {elapsed:.1f}s",
                    flush=True,
                )
                return marks, use_voice
            print(
                f"  [tts batch empty {attempt+1}/{total_attempts}] ({speaker}/{use_voice}): "
                f"{len(audio)}B, {len(marks)} marks in {elapsed:.1f}s",
                flush=True,
            )
        except Exception as e:
            elapsed = loop.time() - t0
            print(
                f"  [tts batch retry {attempt+1}/{total_attempts}] ({speaker}/{use_voice}): "
                f"{type(e).__name__} after {elapsed:.1f}s",
                flush=True,
            )
        await asyncio.sleep(min(1.0, 0.4 + 0.1 * attempt))
    raise RuntimeError(f"Batched TTS failed for speaker {speaker}")


def slice_batch_pcm(full_pcm: list[int], marks: list[tuple[float, float, str]], lines_text: list[str]) -> list[list[int]] | None:
    """Align SentenceBoundary marks to each input line and slice PCM accurately."""
    if not marks:
        return None
    slices: list[list[int]] = []
    mi = 0
    total_len = len(full_pcm)

    for line in lines_text:
        target_len = max(1, len(norm_chars(line)))
        if mi >= len(marks):
            return None
        start_sec = marks[mi][0]
        acc_len = 0
        end_sec = start_sec + marks[mi][1]
        while mi < len(marks):
            m_off, m_dur, m_txt = marks[mi]
            end_sec = m_off + m_dur
            acc_len += max(1, len(norm_chars(m_txt)))
            mi += 1
            if acc_len >= target_len - 1:
                break
        # Add generous 60ms cushion so final syllable is never clipped
        s0 = max(0, int(round((start_sec - 0.04) * SAMPLE_RATE)))
        s1 = min(total_len, int(round((end_sec + 0.06) * SAMPLE_RATE)))
        if s1 <= s0:
            return None
        slices.append(trim_silence(full_pcm[s0:s1], thresh=180, pad_ms=45))

    return slices if len(slices) == len(lines_text) else None


async def synth_line(text: str, speaker: str, out_path: Path, forced_voice: str | None = None) -> str:
    voice = forced_voice or (FEMALE_VOICE if speaker == "F" else MALE_VOICE)
    rate = FEMALE_RATE if speaker == "F" else MALE_RATE
    clean = clean_for_tts(text)
    allow_fallback = os.getenv("ALLOW_VOICE_FALLBACK", "false").lower() == "true"
    fallback_voice = "zh-CN-YunxiNeural" if speaker != "F" else FEMALE_VOICE

    for attempt in range(12):
        use_voice = voice if (not allow_fallback or attempt < 10) else fallback_voice
        try:
            audio, _ = await _collect_stream(clean, use_voice, rate, first_timeout=25.0, idle_timeout=25.0, total_timeout=150.0)
            if len(audio) > 1000:
                out_path.write_bytes(bytes(audio))
                return use_voice
        except Exception as e:
            print(f"  [tts retry {attempt+1}/12] ({speaker}/{use_voice}): {type(e).__name__}", flush=True)
            await asyncio.sleep(min(0.8, 0.4 + 0.1 * attempt))
    raise RuntimeError(f"TTS failed for line: {clean[:30]}")


def chunk_by_chars(indices: list[int], texts: list[str], max_chars: int = 1250) -> list[tuple[list[int], list[str]]]:
    batches: list[tuple[list[int], list[str]]] = []
    cur_i: list[int] = []
    cur_t: list[str] = []
    cur_len = 0
    for idx, txt in zip(indices, texts):
        if cur_t and cur_len + len(txt) > max_chars:
            batches.append((cur_i, cur_t))
            cur_i, cur_t, cur_len = [], [], 0
        cur_i.append(idx)
        cur_t.append(txt)
        cur_len += len(txt)
    if cur_t:
        batches.append((cur_i, cur_t))
    return batches


async def render_episode_audio(lines: list[dict], out_mp3: Path, tmp_dir: Path) -> tuple[float, list[dict], list[str]]:
    tmp_dir.mkdir(parents=True, exist_ok=True)
    line_pcms: dict[int, list[int]] = {}
    voices_used: list[str] = []

    # Batch by speaker (<=1550 chars -> ~2 batches total for a 6-8 min solo episode)
    # Lock the resolved voice per speaker so the host never switches voices mid-episode.
    for spk in ("M", "F"):
        indices = [i for i, l in enumerate(lines) if l["speaker"] == spk]
        if not indices:
            continue
        texts = [clean_for_tts(lines[i]["text"]) for i in indices]
        locked_voice: str | None = None
        for b_num, (b_idx, b_txt) in enumerate(chunk_by_chars(indices, texts, max_chars=1550)):
            batch_mp3 = tmp_dir / f"batch_{spk}_{b_num}.mp3"
            marks, used_voice = await synth_batch(b_txt, spk, batch_mp3, forced_voice=locked_voice)
            if locked_voice is None:
                locked_voice = used_voice
            full_pcm = decode_mp3_to_pcm(batch_mp3)
            sliced = slice_batch_pcm(full_pcm, marks, b_txt)
            if sliced is not None:
                if used_voice not in voices_used:
                    voices_used.append(used_voice)
                for orig_i, seg_pcm in zip(b_idx, sliced):
                    line_pcms[orig_i] = seg_pcm
                continue

            print(f"  [tts warn] batch slice mismatch for {spk}, falling back per-line", flush=True)
            for orig_i, seg_txt in zip(b_idx, b_txt):
                seg_path = tmp_dir / f"{orig_i:03d}.mp3"
                lv = await synth_line(seg_txt, spk, seg_path, forced_voice=locked_voice)
                if lv not in voices_used:
                    voices_used.append(lv)
                line_pcms[orig_i] = trim_silence(decode_mp3_to_pcm(seg_path))

    # Smooth internal AI pauses across every line for natural human flow
    total_trimmed_samples = 0
    for idx in range(len(lines)):
        smoothed, cut = compress_internal_pauses(line_pcms[idx])
        line_pcms[idx] = smoothed
        total_trimmed_samples += cut
    print(f"  [dsp] compressed {total_trimmed_samples / SAMPLE_RATE:.2f}s of stiff AI internal pauses", flush=True)

    all_pcm: list[int] = []
    timings = []
    all_pcm.extend(make_chime("intro"))
    all_pcm.extend(make_silence(0.28))
    prev_chapter = lines[0]["chapter"]

    for idx, line in enumerate(lines):
        if line["chapter"] != prev_chapter:
            all_pcm.extend(make_silence(0.32))
            all_pcm.extend(make_chime("chapter"))
            all_pcm.extend(make_silence(0.26))
            prev_chapter = line["chapter"]

        pcm = line_pcms[idx]
        start_sec = len(all_pcm) / SAMPLE_RATE
        all_pcm.extend(pcm)
        end_sec = len(all_pcm) / SAMPLE_RATE
        timings.append({
            "start": round(start_sec, 3),
            "end": round(end_sec, 3),
            "dur": round(end_sec - start_sec, 3),
        })
        if idx < len(lines) - 1 and lines[idx + 1]["chapter"] == line["chapter"]:
            # Natural breathing pause between co-hosts (~300ms)
            all_pcm.extend(make_silence(0.30))

    all_pcm.extend(make_silence(0.35))
    all_pcm.extend(make_chime("outro"))
    encode_pcm_to_mp3(all_pcm, out_mp3)
    return round(len(all_pcm) / SAMPLE_RATE, 3), timings, voices_used


# ---------------------------------------------------------------------------
# 4. Episode Numbering & Saving
# ---------------------------------------------------------------------------
def next_episode_meta(today_dt: datetime) -> tuple[str, str]:
    idx = json.loads(INDEX_JSON.read_text(encoding="utf-8")) if INDEX_JSON.exists() else []
    max_num = 42
    for item in idx:
        m = re.search(r"(\d+)", item.get("number", ""))
        if m:
            max_num = max(max_num, int(m.group(1)))
    num = max_num + 1
    ep_num = f"EP.{num:03d}"
    ep_id = f"ep-{num:03d}-{today_dt.strftime('%Y%m%d')}"
    return ep_id, ep_num


def save_episode_and_index(ep: dict):
    EPISODES_DIR.mkdir(parents=True, exist_ok=True)
    ep_path = EPISODES_DIR / f"{ep['id']}.json"
    ep_path.write_text(json.dumps(ep, ensure_ascii=False, indent=2), encoding="utf-8")

    idx = json.loads(INDEX_JSON.read_text(encoding="utf-8")) if INDEX_JSON.exists() else []
    idx = [item for item in idx if item["id"] != ep["id"]]
    news_count = len([s for s in ep["stories"] if s.get("key") not in ("intro", "outro") and s.get("category") not in ("開場", "收尾")])
    idx.insert(0, {
        "id": ep["id"],
        "number": ep["number"],
        "date": ep["date"],
        "dayLabel": ep["dayLabel"],
        "title": ep["title"],
        "subtitle": ep["subtitle"],
        "categories": ep.get("categories", ["intl", "ai"]),
        "totalSec": ep["totalSec"],
        "newsCount": news_count,
        "accentVar": ep.get("accentVar", "--chart-1"),
        "secondaryVar": ep.get("secondaryVar", "--chart-2"),
        "motif": ep.get("motif", "radio"),
        "audio": f"episodes/{ep['id']}.mp3",
    })
    INDEX_JSON.write_text(json.dumps(idx, ensure_ascii=False, indent=2), encoding="utf-8")


def episodes_storage_bytes() -> int:
    if not EPISODES_DIR.exists():
        return 0
    return sum(
        p.stat().st_size
        for p in EPISODES_DIR.iterdir()
        if p.is_file() and p.suffix in {".mp3", ".json"} and p.name != "index.json"
    )


def prune_old_episodes(max_eps: int = MAX_EPISODES, max_mb: float = MAX_EPISODES_MB) -> list[str]:
    """Delete oldest episodes (MP3 + JSON + index entry) when count or size exceeds limits."""
    if not INDEX_JSON.exists():
        return []

    idx = json.loads(INDEX_JSON.read_text(encoding="utf-8"))
    # Remove any orphan .mp3/.json files not listed in index.json
    keep_ids = {item["id"] for item in idx}
    removed_ids: list[str] = []
    for p in list(EPISODES_DIR.iterdir()):
        if p.is_file() and p.suffix in {".mp3", ".json"} and p.name != "index.json":
            if p.stem not in keep_ids:
                p.unlink(missing_ok=True)
                print(f"  [prune] removed orphan file: {p.name}", flush=True)

    max_bytes = int(max_mb * 1024 * 1024)
    total_bytes = episodes_storage_bytes()

    while len(idx) > MIN_KEEP_EPISODES and (len(idx) > max_eps or total_bytes > max_bytes):
        oldest = idx.pop()
        ep_id = oldest["id"]
        freed = 0
        for suffix in (".mp3", ".json"):
            f = EPISODES_DIR / f"{ep_id}{suffix}"
            if f.exists():
                freed += f.stat().st_size
                f.unlink(missing_ok=True)
        total_bytes = episodes_storage_bytes()
        removed_ids.append(ep_id)
        print(
            f"  [prune] removed {oldest.get('number', ep_id)} ({ep_id}), freed {freed / (1024 * 1024):.2f} MB",
            flush=True,
        )

    if removed_ids:
        INDEX_JSON.write_text(json.dumps(idx, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        f"  [storage] {len(idx)} episodes kept, {total_bytes / (1024 * 1024):.2f} MB / {max_mb:.0f} MB limit (max {max_eps} eps)",
        flush=True,
    )
    return removed_ids


async def main_async(args):
    if args.prune_only:
        print("=== Running storage cleanup check ===", flush=True)
        removed = prune_old_episodes()
        if removed:
            build_feed()
        return

    if args.rerender_episode:
        ep_path = Path(args.rerender_episode)
        if not ep_path.exists():
            raise FileNotFoundError(f"Episode JSON not found: {ep_path}")
        episode = json.loads(ep_path.read_text(encoding="utf-8"))
        ep_id = episode["id"]
        ep_num = episode["number"]
        lines = episode["lines"]
        out_mp3 = EPISODES_DIR / f"{ep_id}.mp3"
        tmp_dir = Path("/tmp/daily_glitch_tts") / f"{ep_id}_rerender"
        print(f"=== Re-rendering {ep_num} ({ep_id}) with {MALE_VOICE} @ {MALE_RATE} ===", flush=True)
        total_sec, timings, voices_used = await render_episode_audio(lines, out_mp3, tmp_dir)
        episode["totalSec"] = total_sec
        episode["timings"] = timings
        episode["voices"] = voices_used
        save_episode_and_index(episode)
        build_feed()
        print(f"DONE RERENDER {ep_num} ({ep_id}): {total_sec:.1f}s | voices={voices_used} | {out_mp3.stat().st_size/1024:.1f} KB", flush=True)
        return

    now_tw = datetime.now(TW_TZ)
    today_str = now_tw.strftime("%Y/%m/%d")
    weekday_zh = ["週一", "週二", "週三", "週四", "週五", "週六", "週日"][now_tw.weekday()]

    print(f"=== 加減聽E下 Generator ({today_str} {weekday_zh}) ===", flush=True)
    candidates = fetch_candidate_news()
    if args.fetch_only:
        print(f"Fetched {len(candidates)} candidate stories. Sample:")
        for c in candidates[:6]:
            print(f"  - [{c['category']}] ({c['source']}) {c['title']}")
        return

    ep_id, ep_num = next_episode_meta(now_tw)
    script = generate_script(candidates, today_str, ep_num, allow_template=args.allow_template)

    lines = [
        {
            "chapter": int(l.get("chapter", 0)),
            "speaker": "M",  # Solo male tech-guy host 萬年
            "tag": str(l.get("tag", "")),
            "text": str(l.get("text", "")).strip(),
        }
        for l in script["lines"]
        if str(l.get("text", "")).strip()
    ]
    if not lines:
        raise RuntimeError("Generated script had zero dialogue lines.")

    motifs = ["radio", "orbit", "wave"]
    accents = [("--chart-1", "--chart-2"), ("--chart-3", "--chart-4"), ("--chart-5", "--chart-2")]
    m_idx = int(re.search(r"(\d+)", ep_num).group(1)) % 3

    out_mp3 = EPISODES_DIR / f"{ep_id}.mp3"
    tmp_dir = Path("/tmp/daily_glitch_tts") / ep_id
    total_sec, timings, voices_used = await render_episode_audio(lines, out_mp3, tmp_dir)

    episode = {
        "id": ep_id,
        "number": ep_num,
        "date": today_str,
        "dayLabel": f"{weekday_zh}晨間更新",
        "title": script["title"],
        "subtitle": script["subtitle"],
        "categories": script.get("categories", ["intl", "ai"]),
        "totalSec": total_sec,
        "voices": voices_used,
        "accentVar": accents[m_idx][0],
        "secondaryVar": accents[m_idx][1],
        "motif": motifs[m_idx],
        "audio": f"episodes/{ep_id}.mp3",
        "stories": script.get("stories", [])[:MAX_STORIES + 2],
        "lines": lines,
        "timings": timings,
    }
    save_episode_and_index(episode)
    prune_old_episodes()
    build_feed()
    print(f"DONE {ep_num} ({ep_id}): {total_sec:.1f}s | voices={voices_used} | {out_mp3.stat().st_size/1024:.1f} KB", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch-only", action="store_true", help="Only test RSS fetching without calling LLM or TTS")
    parser.add_argument("--prune-only", action="store_true", help="Only prune old episodes exceeding retention limits")
    parser.add_argument("--allow-template", action="store_true", help="Fallback to RSS template script if no LLM API key")
    parser.add_argument("--rerender-episode", default="", help="Re-synthesize audio for an existing episode JSON path")
    args = parser.parse_args()
    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()
