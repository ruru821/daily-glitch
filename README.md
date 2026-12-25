# 早安！世界又壞掉了（Daily Glitch）

每天台灣時間 **07:00** 自動抓取國際與科技新聞（最多 5 則）、撰寫幽默嘲諷男女雙人腳本、合成真實雙聲道 MP3（控制在 10 分鐘內），並自動部署成：

1. **手機／電腦網站 + 可安裝 PWA App**（iOS Safari「加入主畫面」／Android Chrome「安裝應用程式」）
2. **標準 Podcast RSS Feed (`feed.xml`)**（可直接貼進 Apple Podcasts / Pocket Casts / Overcast / AntennaPod 訂閱）

全程託管於 **GitHub Pages + GitHub Actions**，**免租主機、零月租費**。

---

## 檔案結構

```text
daily-podcast-site/
├── .github/workflows/daily_podcast.yml   # 每日 07:00 自動更新並部署
├── scripts/
│   ├── config.py                         # 節目設定、RSS 新聞源、男女聲道
│   ├── generate_daily.py                 # 抓新聞 → LLM 寫稿 → edge-tts MP3 → 更新 RSS
│   ├── build_rss.py                      # 產生 Podcast RSS 2.0 (feed.xml)
│   ├── make_icons.py                     # 產生 PWA 圖示與 1400×1400 封面
│   └── seed_existing.py                  # 匯入 EP.040–042 創刊集數
├── public/                               # 部署到 GitHub Pages 的靜態網站
│   ├── index.html / styles.css / app.js  # PWA 播放器前端
│   ├── manifest.webmanifest / sw.js      # 手機安裝與快取支援
│   ├── feed.xml                          # Podcast RSS 訂閱源
│   ├── icons/                            # PWA 與 RSS 封面圖
│   └── episodes/                         # index.json + 每集 .mp3 / .json
└── requirements.txt
```

---

## 上線部署（只要 3 步）

1. **推送到你的 GitHub 新 repo**（例如 `daily-glitch`）
2. **開啟 GitHub Pages**：到 Repo `Settings → Pages → Build and deployment → Source` 選 **`GitHub Actions`**
3. **加入 AI 金鑰**：到 Repo `Settings → Secrets and variables → Actions → New repository secret`：
   - 新增 **`GEMINI_API_KEY`**（可免費至 Google AI Studio 申請；若想改用 OpenAI 相容 API 也可改填 `OPENAI_API_KEY`）
4. 到 **`Actions → Daily Podcast Auto-Generate & Deploy → Run workflow`** 手動跑一次，即可看到部署網址：
   - 網頁 / PWA：`https://<你的帳號>.github.io/<repo名>/`
   - Podcast RSS：`https://<你的帳號>.github.io/<repo名>/feed.xml`

---

## 本機測試指令

```bash
pip install -r requirements.txt

# 1. 只測試抓取今日 RSS 新聞（免 API key）
python3 scripts/generate_daily.py --fetch-only

# 2. 用模板模式測試整套 MP3 + RSS + index.json 生成
python3 scripts/generate_daily.py --allow-template

# 3. 本機啟動網站預覽
python3 -m http.server 8080 --directory public
```

## 自訂男女聲道

在 GitHub Repo `Settings → Secrets and variables → Actions → Variables` 新增：
- `MALE_VOICE`：預設 `zh-TW-YunJheNeural`（萬年，道地台灣男聲）
- `FEMALE_VOICE`：預設 `zh-TW-HsiaoYuNeural`（富貴，台灣女聲；也可改為 `zh-TW-HsiaoChenNeural`）
- `MALE_RATE` / `FEMALE_RATE`：預設 **`+0%` / `+35%`**（實測 `YunJhe` 原生比 `HsiaoYu` 快約 36%，此設定讓兩人實際語速幾乎一致約 `5.3 字/秒`，並保留自然換氣停頓）

## 自動清理舊集數（防止 GitHub 空間爆滿）

每天產出新集數時會自動執行**雙層空間保護**：

1. **自動刪除最舊集數**：超過集數或容量上限時，自動刪除最舊的 `.mp3` / `.json`（同步更新 `index.json` 與 `feed.xml`），並清理殘留的孤兒檔案；永遠至少保留最新 **3 集**。
2. **Git 歷史自動瘦身**：透過 GitHub API 檢查倉庫實際容量；超過上限時自動將 `main` 壓縮成最新快照 commit（`--force-with-lease`），真正釋放被刪除的舊 MP3 歷史紀錄。

可在 GitHub Repo `Settings → Secrets and variables → Actions → Variables` 自訂（皆為選填）：
- `MAX_EPISODES`：最多保留幾集（預設 **`60`**，約 2 個月）
- `MAX_EPISODES_MB`：`public/episodes/` 最大容量 MB（預設 **`300`**）
- `REPO_MAX_MB`：GitHub 倉庫總容量觸發歷史壓縮的門檻 MB（預設 **`500`**）
- `AUTO_COMPACT_GIT`：設為 `false` 可關閉自動歷史壓縮

也可在本機單獨執行檢查：
```bash
python3 scripts/generate_daily.py --prune-only
```

