(() => {
  const audio = document.getElementById("audioEl");
  const $ = (id) => document.getElementById(id);

  let episodesIndex = [];
  let currentEp = null;
  let currentLineIdx = 0;
  let sleepTimerId = null;
  let sleepMode = "0";
  let deferredInstallPrompt = null;
  let clips = loadJSON("dg_clips_v1", []);

  function loadJSON(key, fallback) {
    try {
      const raw = localStorage.getItem(key);
      return raw ? JSON.parse(raw) : fallback;
    } catch { return fallback; }
  }
  function saveJSON(key, val) {
    try { localStorage.setItem(key, JSON.stringify(val)); } catch {}
  }

  function fmtTime(sec) {
    const s = Math.max(0, Math.round(sec || 0));
    return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
  }

  function toast(msg) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => el.classList.add("hidden"), 2400);
  }

  // Theme toggle
  const savedTheme = localStorage.getItem("dg_theme");
  if (savedTheme) document.documentElement.setAttribute("data-theme", savedTheme);
  $("themeToggleBtn").addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme");
    const next = cur === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("dg_theme", next);
  });

  // PWA install prompt
  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    deferredInstallPrompt = e;
    $("installBtn").classList.remove("hidden");
  });
  $("installBtn").addEventListener("click", async () => {
    if (!deferredInstallPrompt) return;
    deferredInstallPrompt.prompt();
    await deferredInstallPrompt.userChoice;
    deferredInstallPrompt = null;
    $("installBtn").classList.add("hidden");
  });
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("sw.js").catch(() => {});
  }

  // Tabs
  function switchTab(tab) {
    ["listen", "episodes", "clips", "subscribe"].forEach((t) => {
      $("tab-" + t).classList.toggle("hidden", t !== tab);
    });
    document.querySelectorAll(".tab-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tab);
    });
    if (tab === "clips") renderClips();
    if (tab === "episodes") renderEpisodesGrid();
    window.scrollTo({ top: 0, behavior: "smooth" });
  }
  document.querySelectorAll(".tab-btn").forEach((b) => {
    b.addEventListener("click", () => switchTab(b.dataset.tab));
  });
  $("miniJump").addEventListener("click", () => switchTab("listen"));

  // Load index & episode
  async function init() {
    const rssUrl = new URL("feed.xml", window.location.href).href;
    $("rssUrlInput").value = rssUrl;
    $("clipCount").textContent = clips.length;

    try {
      const res = await fetch("episodes/index.json", { cache: "no-store" });
      if (!res.ok) throw new Error("無法讀取單集清單");
      episodesIndex = await res.json();
      if (!episodesIndex.length) throw new Error("目前尚未發布單集");

      const hashMatch = window.location.hash.match(/ep=([^&]+)/);
      const targetId = hashMatch ? decodeURIComponent(hashMatch[1]) : episodesIndex[0].id;
      const startEp = episodesIndex.find((e) => e.id === targetId) || episodesIndex[0];
      await loadEpisode(startEp.id, false);
      renderEpisodesGrid();
    } catch (err) {
      $("epTitle").textContent = "無法載入單集資料";
      $("epSubtitle").textContent = err.message;
    }
  }

  async function loadEpisode(epId, autoPlay = false) {
    const res = await fetch(`episodes/${epId}.json`, { cache: "no-store" });
    if (!res.ok) {
      toast("讀取單集失敗");
      return;
    }
    currentEp = await res.json();
    currentLineIdx = 0;
    audio.src = currentEp.audio;
    audio.playbackRate = Number($("speedSelect").value);
    window.history.replaceState(null, "", `#ep=${encodeURIComponent(currentEp.id)}`);

    const isNewsStory = (s) => s && s.key !== "intro" && s.key !== "outro" && s.category !== "開場" && s.category !== "收尾";
    const newsCount = (currentEp.stories || []).filter(isNewsStory).length;
    $("epNumBadge").textContent = currentEp.number;
    $("epDate").textContent = `${currentEp.date} · ${currentEp.dayLabel || ""}`;
    $("epStoryCount").textContent = `${newsCount} 則新聞`;
    $("epTotalBadge").textContent = `${fmtTime(currentEp.totalSec)} / 08:00`;
    $("epTitle").textContent = currentEp.title;
    $("epSubtitle").textContent = currentEp.subtitle;
    $("totTime").textContent = fmtTime(currentEp.totalSec);
    $("curTime").textContent = "00:00";
    $("miniTitle").textContent = `${currentEp.number} · ${currentEp.title}`;
    $("downloadLink").href = currentEp.audio;
    $("downloadLink").download = `${currentEp.id}.mp3`;

    // Media Session API for lock-screen / CarPlay controls
    if ("mediaSession" in navigator) {
      navigator.mediaSession.metadata = new MediaMetadata({
        title: `${currentEp.number}｜${currentEp.title}`,
        artist: "萬年",
        album: "加減聽E下",
        artwork: [
          { src: "icons/icon-192.png", sizes: "192x192", type: "image/png" },
          { src: "icons/icon-512.png", sizes: "512x512", type: "image/png" }
        ]
      });
      navigator.mediaSession.setActionHandler("play", () => audio.play());
      navigator.mediaSession.setActionHandler("pause", () => audio.pause());
      navigator.mediaSession.setActionHandler("seekbackward", () => { audio.currentTime = Math.max(0, audio.currentTime - 15); });
      navigator.mediaSession.setActionHandler("seekforward", () => { audio.currentTime = Math.min(audio.duration || currentEp.totalSec, audio.currentTime + 15); });
    }

    renderChapterBar();
    renderNotes();
    renderTranscript();
    updateActiveUI();
    renderEpisodesGrid();

    if (autoPlay) {
      switchTab("listen");
      audio.play().catch(() => toast("請再按一次播放按鈕"));
    }
  }

  function renderChapterBar() {
    const ticks = [];
    const seen = new Set();
    const total = currentEp.totalSec || 1;
    currentEp.lines.forEach((l, i) => {
      if (!seen.has(l.chapter) && l.chapter > 0 && currentEp.timings[i]) {
        seen.add(l.chapter);
        ticks.push(`<div class="chapter-tick" style="left:${((currentEp.timings[i].start / total) * 100).toFixed(2)}%"></div>`);
      }
    });
    $("chapterTicks").innerHTML = ticks.join("");

    const isNews = (s) => s && s.key !== "intro" && s.key !== "outro" && s.category !== "開場" && s.category !== "收尾";
    $("chapterStrip").innerHTML = currentEp.stories.map((st) => {
      const idx = currentEp.lines.findIndex((l) => l.chapter === st.id);
      if (idx < 0) return "";
      const label = isNews(st) ? `${st.id}. ${st.short}` : st.short;
      return `<button class="chapter-chip" data-ch-id="${st.id}" data-line-idx="${idx}" type="button">${label}</button>`;
    }).join("");

    $("chapterStrip").querySelectorAll(".chapter-chip").forEach((btn) => {
      btn.addEventListener("click", () => seekToLine(Number(btn.dataset.lineIdx), true));
    });
  }

  function renderNotes() {
    const isNews = (s) => s && s.key !== "intro" && s.key !== "outro" && s.category !== "開場" && s.category !== "收尾";
    const list = (currentEp.stories || []).filter(isNews);
    $("notesCount").textContent = `${list.length} 則`;
    $("notesList").innerHTML = list.map((st) => {
      const idx = currentEp.lines.findIndex((l) => l.chapter === st.id);
      const t = idx >= 0 && currentEp.timings[idx] ? fmtTime(currentEp.timings[idx].start) : "00:00";
      const srcHtml = st.url
        ? `<a href="${st.url}" target="_blank" rel="noopener noreferrer" onclick="event.stopPropagation()">${st.source}</a>`
        : st.source;
      return `
        <button class="note-card" data-line-idx="${idx}" type="button">
          <div class="note-top mono-num">
            <span><strong>${String(st.id).padStart(2, "0")}</strong> · ${st.category}</span>
            <span>${t}</span>
          </div>
          <p class="note-title">${st.title}</p>
          <p class="note-summary">${st.summary || ""}</p>
          <div class="note-source">來源：${srcHtml}（${st.sourceDate || currentEp.date}）</div>
        </button>
      `;
    }).join("");

    $("notesList").querySelectorAll(".note-card").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.lineIdx);
        if (idx >= 0) seekToLine(idx, true);
      });
    });
  }

  function renderTranscript() {
    const isNews = (s) => s && s.key !== "intro" && s.key !== "outro" && s.category !== "開場" && s.category !== "收尾";
    let lastCh = -1;
    let html = "";
    currentEp.lines.forEach((line, i) => {
      if (line.chapter !== lastCh) {
        lastCh = line.chapter;
        const st = currentEp.stories.find((s) => s.id === line.chapter);
        if (st) html += `<div class="chapter-divider">${isNews(st) ? `新聞 ${st.id} · ${st.title}` : st.title}</div>`;
      }
      const isF = line.speaker === "F";
      const t = currentEp.timings[i] ? fmtTime(currentEp.timings[i].start) : "00:00";
      const saved = clips.some((c) => c.epNumber === currentEp.number && c.text === line.text);
      html += `
        <div class="line-card" id="line-${i}" data-line-idx="${i}">
          <div class="avatar ${isF ? "avatar-f" : "avatar-m"}">${isF ? "富" : "萬"}</div>
          <div class="line-body">
            <div class="line-top">
              <div class="line-top-left">
                <strong>${isF ? "富貴" : "萬年"}</strong>
                <span class="mono-num" style="color:var(--muted)">${t}</span>
                ${line.tag ? `<span class="pill">${line.tag}</span>` : ""}
              </div>
              <button class="btn" style="padding:3px 8px;" data-clip-idx="${i}" type="button">${saved ? "已收藏" : "收藏"}</button>
            </div>
            <p class="line-text">${line.text}</p>
          </div>
        </div>
      `;
    });
    $("transcriptList").innerHTML = html;

    $("transcriptList").querySelectorAll(".line-card").forEach((card) => {
      card.addEventListener("click", (e) => {
        if (e.target.closest("[data-clip-idx]")) return;
        seekToLine(Number(card.dataset.lineIdx), true);
      });
    });
    $("transcriptList").querySelectorAll("[data-clip-idx]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        toggleClip(Number(btn.dataset.clipIdx));
      });
    });
  }

  function renderEpisodesGrid() {
    $("episodesGrid").innerHTML = episodesIndex.map((ep) => {
      const isCur = currentEp && currentEp.id === ep.id;
      return `
        <article class="ep-card ${isCur ? "current" : ""}">
          <div class="ep-meta mono-num">
            <strong>${ep.number}</strong>
            <span>${ep.date}</span>
            <span class="pill">${fmtTime(ep.totalSec)}</span>
          </div>
          <h3>${ep.title}</h3>
          <p>${ep.subtitle}</p>
          <button class="btn ${isCur ? "btn-primary" : ""}" data-load-ep="${ep.id}" type="button" style="justify-content:center;">
            ${isCur ? "目前單集 · 播放" : "切換並播放"}
          </button>
        </article>
      `;
    }).join("");

    $("episodesGrid").querySelectorAll("[data-load-ep]").forEach((btn) => {
      btn.addEventListener("click", () => loadEpisode(btn.dataset.loadEp, true));
    });
  }

  function toggleClip(idx) {
    const line = currentEp.lines[idx];
    const existing = clips.findIndex((c) => c.epNumber === currentEp.number && c.text === line.text);
    if (existing >= 0) {
      clips.splice(existing, 1);
      toast("已取消收藏");
    } else {
      clips.unshift({
        epNumber: currentEp.number,
        speaker: line.speaker,
        tag: line.tag || "金句",
        text: line.text
      });
      toast("已加入金句收藏");
    }
    saveJSON("dg_clips_v1", clips);
    $("clipCount").textContent = clips.length;
    renderTranscript();
    updateActiveUI();
  }

  function renderClips() {
    if (!clips.length) {
      $("clipsList").innerHTML = `<div class="panel" style="text-align:center;color:var(--muted);font-size:13px;">還沒有收藏的金句，收聽時點擊每句右上角的「收藏」吧！</div>`;
      return;
    }
    $("clipsList").innerHTML = clips.map((c, i) => `
      <div class="clip-card">
        <div>
          <div class="ep-meta">
            <strong style="color:var(--primary)">${c.epNumber}</strong>
            <span>${c.speaker === "F" ? "富貴" : "萬年"}</span>
            <span class="pill">${c.tag}</span>
          </div>
          <blockquote>「${c.text}」</blockquote>
        </div>
        <button class="btn" data-del-clip="${i}" type="button">刪除</button>
      </div>
    `).join("");
    $("clipsList").querySelectorAll("[data-del-clip]").forEach((btn) => {
      btn.addEventListener("click", () => {
        clips.splice(Number(btn.dataset.delClip), 1);
        saveJSON("dg_clips_v1", clips);
        $("clipCount").textContent = clips.length;
        renderClips();
        if (currentEp) renderTranscript();
      });
    });
  }

  function seekToLine(idx, autoPlay) {
    if (!currentEp) return;
    currentLineIdx = Math.max(0, Math.min(currentEp.lines.length - 1, idx));
    const timing = currentEp.timings[currentLineIdx];
    if (timing) audio.currentTime = currentLineIdx === 0 ? 0 : Math.max(0, timing.start - 0.05);
    updateActiveUI();
    if (autoPlay) audio.play().catch(() => {});
  }

  function updateActiveUI() {
    if (!currentEp) return;
    const line = currentEp.lines[currentLineIdx] || currentEp.lines[0];
    const isF = line.speaker === "F";
    const st = currentEp.stories.find((s) => s.id === line.chapter);
    const playing = !audio.paused;

    $("playBtn").textContent = playing ? "⏸ 暫停" : "▶ 播放本集";
    $("miniPlayBtn").textContent = playing ? "⏸" : "▶";
    $("nowAvatar").textContent = isF ? "富" : "萬";
    $("nowAvatar").className = `avatar ${isF ? "avatar-f" : "avatar-m"}`;
    $("miniAvatar").textContent = isF ? "富" : "萬";
    $("miniAvatar").className = `avatar ${isF ? "avatar-f" : "avatar-m"}`;
    $("nowWho").textContent = `${playing ? "正在播放" : "已暫停"} · ${isF ? "富貴" : "萬年"}`;
    const isNews = st && st.key !== "intro" && st.key !== "outro" && st.category !== "開場" && st.category !== "收尾";
    $("nowChapter").textContent = st ? (isNews ? `新聞 ${st.id}` : st.short) : "";
    $("nowPreview").textContent = line.text;
    $("miniSub").textContent = `${isF ? "富貴" : "萬年"}：${line.text}`;

    document.querySelectorAll(".chapter-chip").forEach((b) => {
      b.classList.toggle("active", Number(b.dataset.chId) === line.chapter);
    });
    document.querySelectorAll(".line-card").forEach((el) => {
      const act = Number(el.dataset.lineIdx) === currentLineIdx;
      el.classList.toggle("active", act);
      if (act && playing && $("autoScrollChk").checked && !$("tab-listen").classList.contains("hidden")) {
        el.scrollIntoView({ behavior: "smooth", block: "center" });
      }
    });
  }

  // Audio Events
  audio.addEventListener("play", updateActiveUI);
  audio.addEventListener("pause", updateActiveUI);
  audio.addEventListener("ended", () => {
    updateActiveUI();
    if (sleepMode === "ep") {
      toast("本集結束，已自動停止（睡眠定時）");
      sleepMode = "0";
      $("sleepSelect").value = "0";
    } else {
      toast("本集播放完畢！");
    }
  });
  audio.addEventListener("timeupdate", () => {
    if (!currentEp) return;
    const total = audio.duration || currentEp.totalSec || 1;
    const t = audio.currentTime || 0;
    const pct = Math.min(100, (t / total) * 100);
    $("progressFill").style.width = `${pct.toFixed(2)}%`;
    $("miniProgress").style.width = `${pct.toFixed(2)}%`;
    $("curTime").textContent = fmtTime(t);
    $("miniTime").textContent = `${fmtTime(t)} / ${fmtTime(total)}`;

    let idx = 0;
    for (let i = 0; i < currentEp.timings.length; i++) {
      if (t >= currentEp.timings[i].start - 0.15) idx = i;
      else break;
    }
    if (idx !== currentLineIdx) {
      currentLineIdx = idx;
      updateActiveUI();
    }
  });

  // Controls
  const togglePlay = () => {
    if (!currentEp) return;
    if (audio.paused) audio.play().catch(() => toast("請點擊播放按鈕允許音訊"));
    else audio.pause();
  };
  $("playBtn").addEventListener("click", togglePlay);
  $("miniPlayBtn").addEventListener("click", togglePlay);
  $("prevBtn").addEventListener("click", () => seekToLine(currentLineIdx - 1, !audio.paused));
  $("nextBtn").addEventListener("click", () => seekToLine(currentLineIdx + 1, !audio.paused));
  $("progressTrack").addEventListener("click", (e) => {
    if (!currentEp) return;
    const r = e.currentTarget.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width));
    audio.currentTime = ratio * (audio.duration || currentEp.totalSec);
  });
  $("speedSelect").addEventListener("change", (e) => { audio.playbackRate = Number(e.target.value); });
  $("sleepSelect").addEventListener("change", (e) => {
    sleepMode = e.target.value;
    clearTimeout(sleepTimerId);
    if (sleepMode === "5" || sleepMode === "10") {
      const m = Number(sleepMode);
      sleepTimerId = setTimeout(() => {
        audio.pause();
        toast(`睡眠定時 ${m} 分鐘已到`);
        sleepMode = "0";
        $("sleepSelect").value = "0";
      }, m * 60 * 1000);
      toast(`已設定 ${m} 分鐘後自動暫停`);
    }
  });

  $("copyRssBtn").addEventListener("click", () => {
    navigator.clipboard?.writeText($("rssUrlInput").value);
    toast("已複製 RSS 訂閱網址");
  });
  $("copyAllClipsBtn").addEventListener("click", () => {
    if (!clips.length) return toast("目前沒有金句");
    const md = clips.map((c) => `> 「${c.text}」\n> — ${c.speaker === "F" ? "富貴" : "萬年"}（${c.epNumber}）`).join("\n\n");
    navigator.clipboard?.writeText(md);
    toast("已複製全部金句");
  });

  init();
})();
