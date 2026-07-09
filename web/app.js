const STATE = {
  meta: null,
  sections: [],
  segments: [],
  media: null,
  activeSectionId: null,
  search: "",
  showTimestamps: true,
  followTranscript: true,
  autoplaySeek: true,
  currentPartIndex: -1,
  seeking: false,
  lastActiveLine: null,
  clipStart: null,
  clipEnd: null,
};

const $ = (sel) => document.querySelector(sel);

function formatTime(seconds, withHours = null) {
  const s = Math.max(0, Number(seconds) || 0);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = Math.floor(s % 60);
  const forceHours = withHours === true || (withHours == null && h > 0);
  if (forceHours) {
    return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`;
  }
  return `${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`;
}

function formatDuration(seconds) {
  const s = Math.max(0, Number(seconds) || 0);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (h > 0) return `${h}h ${m}m`;
  return `${m}m`;
}

function formatFfmpegTime(seconds) {
  const s = Math.max(0, Number(seconds) || 0);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = Math.floor(s % 60);
  const ms = Math.floor((s - Math.floor(s)) * 1000);
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}.${String(ms).padStart(3, "0")}`;
}

function slugTime(seconds) {
  return formatTime(seconds, true).replaceAll(":", "-");
}

function psQuote(value) {
  return `'${String(value).replaceAll("'", "''")}'`;
}

function sectionForTime(t) {
  return STATE.sections.find((sec) => t >= sec.start && t < sec.end) || null;
}

function partForCombinedTime(t) {
  const parts = STATE.media?.parts || [];
  if (!parts.length) return null;
  for (let i = 0; i < parts.length; i += 1) {
    const p = parts[i];
    const end = p.offset + p.duration;
    if (t < end || i === parts.length - 1) {
      return { part: p, index: i, local: Math.max(0, t - p.offset) };
    }
  }
  const last = parts[parts.length - 1];
  return { part: last, index: parts.length - 1, local: last.duration };
}

function combinedFromLocal(partIndex, localTime) {
  const part = STATE.media?.parts?.[partIndex];
  if (!part) return localTime;
  return part.offset + localTime;
}

function currentCombinedTime() {
  const player = getPlayer();
  if (!player || STATE.currentPartIndex < 0) return 0;
  return combinedFromLocal(STATE.currentPartIndex, player.currentTime || 0);
}

function escapeHtml(str) {
  return String(str)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function highlightMatch(text, query) {
  const safe = escapeHtml(text);
  if (!query) return safe;
  const q = query.trim();
  if (!q) return safe;
  try {
    const re = new RegExp(`(${q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})`, "gi");
    return safe.replace(re, "<mark>$1</mark>");
  } catch {
    return safe;
  }
}

/* —— Video player (two parts, continuous combined timeline) —— */

function getPlayer() {
  return /** @type {HTMLVideoElement|null} */ ($("#player"));
}

async function loadPart(index, localTime = 0, play = false) {
  const player = getPlayer();
  const parts = STATE.media?.parts || [];
  if (!player || !parts[index] || !parts[index].available) return;

  const part = parts[index];
  const needReload = STATE.currentPartIndex !== index || !player.src.endsWith(part.filename);

  STATE.currentPartIndex = index;
  $("#part-label").textContent = part.label || `Part ${index + 1}`;

  if (needReload) {
    STATE.seeking = true;
    player.src = part.url;
    player.load();
    await new Promise((resolve) => {
      const onMeta = () => {
        player.removeEventListener("loadedmetadata", onMeta);
        resolve();
      };
      if (player.readyState >= 1) resolve();
      else player.addEventListener("loadedmetadata", onMeta);
    });
  }

  const target = Math.min(Math.max(0, localTime), Math.max(0, (player.duration || part.duration) - 0.05));
  try {
    player.currentTime = target;
  } catch {
    /* ignore seek race */
  }
  STATE.seeking = false;
  updateClocks(combinedFromLocal(index, target));

  if (play) {
    try {
      await player.play();
    } catch {
      /* autoplay blocked — user can press play */
    }
  }
}

async function seekCombined(combinedTime, { play = STATE.autoplaySeek } = {}) {
  const hit = partForCombinedTime(combinedTime);
  if (!hit || !hit.part.available) return;
  await loadPart(hit.index, hit.local, play);
  highlightAtTime(combinedTime, { scroll: true });
}

function updateClocks(combinedTime) {
  const clock = $("#combined-clock");
  const partClock = $("#part-clock");
  if (clock) clock.textContent = formatTime(combinedTime, true);
  const hit = partForCombinedTime(combinedTime);
  if (partClock && hit) {
    partClock.textContent = `${hit.part.label}: ${formatTime(hit.local, true)}`;
  }
}

function onPlayerTimeUpdate() {
  if (STATE.seeking) return;
  const player = getPlayer();
  if (!player || STATE.currentPartIndex < 0) return;
  const combined = combinedFromLocal(STATE.currentPartIndex, player.currentTime);
  updateClocks(combined);
  highlightAtTime(combined, { scroll: STATE.followTranscript && !player.paused });
}

async function onPlayerEnded() {
  const parts = STATE.media?.parts || [];
  const next = STATE.currentPartIndex + 1;
  if (next < parts.length && parts[next].available) {
    await loadPart(next, 0, true);
  }
}

function highlightAtTime(combinedTime, { scroll = false } = {}) {
  const root = $("#transcript");
  if (!root) return;
  const lines = [...root.querySelectorAll(".line[data-start]")];
  if (!lines.length) return;

  let best = null;
  let bestStart = -Infinity;
  for (const line of lines) {
    const start = Number(line.dataset.start);
    const end = Number(line.dataset.end || start + 4);
    if (start <= combinedTime && combinedTime < end) {
      best = line;
      break;
    }
    if (start <= combinedTime && start >= bestStart) {
      best = line;
      bestStart = start;
    }
  }

  if (STATE.lastActiveLine && STATE.lastActiveLine !== best) {
    STATE.lastActiveLine.classList.remove("playing");
  }
  if (best) {
    best.classList.add("playing");
    STATE.lastActiveLine = best;
    if (scroll) {
      const rootRect = root.getBoundingClientRect();
      const lineRect = best.getBoundingClientRect();
      const outOfView = lineRect.top < rootRect.top + 40 || lineRect.bottom > rootRect.bottom - 40;
      if (outOfView) {
        best.scrollIntoView({ behavior: "smooth", block: "center" });
      }
    }
  }
}

function initPlayer(media) {
  STATE.media = media;
  const panel = $("#player-panel");
  const fallback = $("#player-fallback");
  const player = getPlayer();
  if (!panel || !player) return;

  panel.hidden = false;
  const available = (media.parts || []).filter((p) => p.available);
  if (!available.length) {
    fallback.hidden = false;
    player.hidden = true;
    return;
  }
  fallback.hidden = true;
  player.hidden = false;

  player.addEventListener("timeupdate", onPlayerTimeUpdate);
  player.addEventListener("ended", () => {
    onPlayerEnded();
  });
  player.addEventListener("seeked", onPlayerTimeUpdate);
  player.addEventListener("play", onPlayerTimeUpdate);

  // Load first available part at t=0 (no autoplay)
  const firstIdx = media.parts.findIndex((p) => p.available);
  if (firstIdx >= 0) {
    loadPart(firstIdx, 0, false);
  }
}

/* —— UI rendering —— */

/* —— Clip builder —— */

function normalizedClipRange() {
  if (STATE.clipStart == null || STATE.clipEnd == null) return null;
  const start = Math.min(STATE.clipStart, STATE.clipEnd);
  const end = Math.max(STATE.clipStart, STATE.clipEnd);
  if (end - start < 0.1) return null;
  return { start, end };
}

function sourcePathForPart(part) {
  return part.source_path || part.path || part.filename;
}

function clipPartRanges(start, end) {
  const ranges = [];
  for (const part of STATE.media?.parts || []) {
    if (!part.available) continue;
    const partStart = Number(part.offset) || 0;
    const partEnd = partStart + (Number(part.duration) || 0);
    const rangeStart = Math.max(start, partStart);
    const rangeEnd = Math.min(end, partEnd);
    if (rangeEnd - rangeStart > 0.05) {
      ranges.push({
        part,
        localStart: rangeStart - partStart,
        localEnd: rangeEnd - partStart,
      });
    }
  }
  return ranges;
}

function buildFfmpegCommand() {
  const range = normalizedClipRange();
  if (!range) return "";

  const ranges = clipPartRanges(range.start, range.end);
  if (!ranges.length) return "";

  const base = `clip_${slugTime(range.start)}_${slugTime(range.end)}`;
  const outName = `${base}.mp4`;
  const clipDir = ".\\outputs\\clips";
  const lines = [
    `$ffmpeg = $env:FFMPEG`,
    `if (-not $ffmpeg) { $cmd = Get-Command ffmpeg -ErrorAction SilentlyContinue; if ($cmd) { $ffmpeg = $cmd.Source } }`,
    `if (-not $ffmpeg) { $ffmpeg = Get-ChildItem -Path '.\\.venv' -Recurse -File -Filter 'ffmpeg*' -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName }`,
    `if (-not $ffmpeg) { $uv = if (Test-Path '.\\bin\\uv.exe') { '.\\bin\\uv.exe' } else { 'uv' }; $ffmpeg = (& $uv run --no-sync --managed-python --python 3.12 python -c "import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())").Trim() }`,
    `if (-not (Test-Path $ffmpeg)) { throw "ffmpeg was not found. Run 'uv sync' once, install ffmpeg, or set FFMPEG in your environment." }`,
    `$clipDir = ${psQuote(clipDir)}`,
    "New-Item -ItemType Directory -Force -Path $clipDir | Out-Null",
  ];

  if (ranges.length === 1) {
    const r = ranges[0];
    lines.push(
      `& $ffmpeg -hide_banner -y -ss ${formatFfmpegTime(r.localStart)} -to ${formatFfmpegTime(r.localEnd)} -i ${psQuote(sourcePathForPart(r.part))} -map 0 -c copy "$clipDir\\${outName}"`
    );
    return lines.join("\n");
  }

  const concatList = `${base}_concat.txt`;
  const tempNames = ranges.map((_, index) => `${base}_part${index + 1}.mp4`);
  ranges.forEach((r, index) => {
    lines.push(
      `& $ffmpeg -hide_banner -y -ss ${formatFfmpegTime(r.localStart)} -to ${formatFfmpegTime(r.localEnd)} -i ${psQuote(sourcePathForPart(r.part))} -map 0 -c copy "$clipDir\\${tempNames[index]}"`
    );
  });
  lines.push("@'");
  tempNames.forEach((name) => {
    lines.push(`file '${name}'`);
  });
  lines.push(`'@ | Set-Content -Encoding ascii -Path "$clipDir\\${concatList}"`);
  lines.push(`& $ffmpeg -hide_banner -y -f concat -safe 0 -i "$clipDir\\${concatList}" -c copy "$clipDir\\${outName}"`);
  return lines.join("\n");
}

function updateClipLineHighlights() {
  const range = normalizedClipRange();
  document.querySelectorAll(".line[data-start]").forEach((line) => {
    const start = Number(line.dataset.start);
    const end = Number(line.dataset.end || start + 3);
    const inHit = STATE.clipStart != null && Math.abs(start - STATE.clipStart) < 0.01;
    const outHit = STATE.clipEnd != null && Math.abs(start - STATE.clipEnd) < 0.01;
    const inRange = range && end >= range.start && start <= range.end;
    line.classList.toggle("clip-in-line", inHit);
    line.classList.toggle("clip-out-line", outHit);
    line.classList.toggle("clip-range-line", Boolean(inRange));
  });
}

function updateClipUi() {
  const inEl = $("#clip-in");
  const outEl = $("#clip-out");
  const status = $("#clip-status");
  const command = $("#ffmpeg-command");
  const copy = $("#copy-ffmpeg");
  const range = normalizedClipRange();
  const ffmpeg = buildFfmpegCommand();

  if (inEl) inEl.textContent = STATE.clipStart == null ? "--:--:--" : formatTime(STATE.clipStart, true);
  if (outEl) outEl.textContent = STATE.clipEnd == null ? "--:--:--" : formatTime(STATE.clipEnd, true);
  if (command) command.value = ffmpeg;
  if (copy) copy.disabled = !ffmpeg;

  if (status) {
    if (range) {
      const partCount = clipPartRanges(range.start, range.end).length;
      status.textContent = `${formatTime(range.start, true)} to ${formatTime(range.end, true)} (${formatFfmpegTime(range.end - range.start)}${partCount > 1 ? ", crosses parts" : ""})`;
    } else if (STATE.clipStart != null || STATE.clipEnd != null) {
      status.textContent = "Mark the other end of the clip.";
    } else {
      status.textContent = "Mark an in point and out point from the transcript.";
    }
  }

  updateClipLineHighlights();
}

function setClipPoint(kind, combinedTime) {
  const t = Math.max(0, Number(combinedTime) || 0);
  if (kind === "in") STATE.clipStart = t;
  if (kind === "out") STATE.clipEnd = t;
  updateClipUi();
}

async function copyFfmpegCommand() {
  const command = buildFfmpegCommand();
  if (!command) return;
  const commandBox = $("#ffmpeg-command");
  let copied = true;
  try {
    await navigator.clipboard.writeText(command);
  } catch {
    if (!commandBox) throw new Error("No command box");
    commandBox.focus();
    commandBox.select();
    copied = document.execCommand("copy");
  }
  const status = $("#clip-status");
  if (status) status.textContent = copied ? "Copied ffmpeg command." : "Command selected.";
}

function renderSidebar() {
  const nav = $("#section-nav");
  const cards = STATE.sections
    .map((sec) => {
      const active = STATE.activeSectionId === sec.id ? "active" : "";
      const tags = (sec.tags || [])
        .map((t) => `<span class="tag">${escapeHtml(t)}</span>`)
        .join("");
      return `
        <button type="button" class="section-card ${active}" data-section="${escapeHtml(sec.id)}"
          style="--section-color: ${escapeHtml(sec.color || "#7c9cff")}">
          <span class="bar" aria-hidden="true"></span>
          <span class="body">
            <span class="title-row">
              <span class="title">${escapeHtml(sec.title)}</span>
              <span class="time">${formatTime(sec.start, true)}</span>
            </span>
            <span class="summary">${escapeHtml(sec.summary || "")}</span>
            <span class="tags">${tags}</span>
          </span>
        </button>`;
    })
    .join("");

  nav.innerHTML = `
    <button type="button" class="section-card ${STATE.activeSectionId == null ? "active" : ""}" data-section="">
      <span class="bar" style="background: var(--accent)" aria-hidden="true"></span>
      <span class="body">
        <span class="title-row">
          <span class="title">All sections</span>
          <span class="time">${STATE.sections.length}</span>
        </span>
        <span class="summary">Full combined stream transcript</span>
      </span>
    </button>
    ${cards}
  `;

  nav.querySelectorAll("[data-section]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.getAttribute("data-section") || null;
      setActiveSection(id || null);
    });
  });
}

function renderTranscript() {
  const root = $("#transcript");
  const q = STATE.search.trim().toLowerCase();
  const active = STATE.activeSectionId
    ? STATE.sections.find((s) => s.id === STATE.activeSectionId)
    : null;

  const parts = [];
  let lastSectionId = null;
  let visibleCount = 0;

  for (const seg of STATE.segments) {
    const sec = sectionForTime(seg.start);
    const text = seg.segment || seg.text || "";
    const matchesSearch = !q || text.toLowerCase().includes(q);
    if (!matchesSearch) continue;

    if (sec && sec.id !== lastSectionId) {
      lastSectionId = sec.id;
      const selected = active && sec.id === active.id ? "selected" : "";
      parts.push(`
        <div class="section-header ${selected}" id="section-${escapeHtml(sec.id)}"
          style="--section-color: ${escapeHtml(sec.color || "#7c9cff")}">
          <span class="swatch" aria-hidden="true"></span>
          <div>
            <h2>${escapeHtml(sec.title)}</h2>
            <div class="range">${formatTime(sec.start, true)} → ${formatTime(sec.end, true)}</div>
            <p class="blurb">${escapeHtml(sec.summary || "")}</p>
          </div>
        </div>`);
    }

    const mid = (seg.start + (seg.end ?? seg.start)) / 2;
    const lineSec = sectionForTime(mid);
    const border = lineSec ? `border-left-color: ${lineSec.color || "transparent"}` : "";
    const end = seg.end ?? seg.start + 3;
    const selectedLine = active && lineSec && lineSec.id === active.id ? "selected-section-line" : "";
    const clipRange = normalizedClipRange();
    const clipClasses = [
      STATE.clipStart != null && Math.abs(seg.start - STATE.clipStart) < 0.01 ? "clip-in-line" : "",
      STATE.clipEnd != null && Math.abs(seg.start - STATE.clipEnd) < 0.01 ? "clip-out-line" : "",
      clipRange && end >= clipRange.start && seg.start <= clipRange.end ? "clip-range-line" : "",
    ].filter(Boolean).join(" ");

    parts.push(`
      <div class="line ${q ? "match" : ""} ${selectedLine} ${clipClasses}" data-start="${seg.start}" data-end="${end}" style="${border}">
        <div class="stamp-cell">
          <button type="button" class="ts" title="Seek video to this time" data-ts="${seg.start}">
            ${formatTime(seg.start, true)}
          </button>
          <div class="clip-line-actions">
            <button type="button" class="mini-mark" title="Use this timestamp as clip in" data-mark="in" data-ts="${seg.start}">In</button>
            <button type="button" class="mini-mark" title="Use this timestamp as clip out" data-mark="out" data-ts="${seg.start}">Out</button>
          </div>
        </div>
        <div class="text">${highlightMatch(text, STATE.search)}</div>
      </div>`);
    visibleCount += 1;
  }

  if (visibleCount === 0) {
    root.innerHTML = `<p class="empty">No lines match${q ? ` “${escapeHtml(STATE.search)}”` : ""}.</p>`;
  } else {
    root.innerHTML = parts.join("");
  }

  root.querySelectorAll(".line").forEach((line) => {
    line.addEventListener("click", (ev) => {
      // Don't double-fire when clicking the timestamp button alone in a weird way
      const t = Number(line.dataset.start);
      if (Number.isFinite(t)) seekCombined(t);
    });
  });

  root.querySelectorAll(".ts").forEach((btn) => {
    btn.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      const t = Number(btn.dataset.ts);
      const stamp = formatTime(t, true);
      try {
        await navigator.clipboard.writeText(stamp);
        btn.title = `Copied ${stamp} — seeking…`;
      } catch {
        /* ignore */
      }
      await seekCombined(t);
    });
  });

  root.querySelectorAll(".mini-mark").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const t = Number(btn.dataset.ts);
      const kind = btn.dataset.mark;
      if (Number.isFinite(t) && (kind === "in" || kind === "out")) {
        setClipPoint(kind, t);
      }
    });
  });

  const label = $("#active-section-label");
  const clear = $("#clear-filter");
  if (active) {
    label.textContent = active.title;
    clear.hidden = false;
  } else {
    label.textContent = q ? `Search: “${STATE.search}”` : "All sections";
    clear.hidden = !q;
  }

  document.body.classList.toggle("hide-timestamps", !STATE.showTimestamps);
  STATE.lastActiveLine = null;
  updateClipUi();
}

function scrollTranscriptToElement(el, block = "start") {
  const root = $("#transcript");
  if (!root || !el) return;

  const rootRect = root.getBoundingClientRect();
  const elRect = el.getBoundingClientRect();
  const top = root.scrollTop + (elRect.top - rootRect.top);
  const target = block === "center"
    ? top - root.clientHeight / 2 + elRect.height / 2
    : top - 12;
  root.scrollTo({ top: Math.max(0, target), behavior: "smooth" });
}

async function setActiveSection(id) {
  STATE.activeSectionId = id;
  renderSidebar();
  renderTranscript();
  if (id) {
    const sec = STATE.sections.find((s) => s.id === id);
    if (sec) {
      await seekCombined(sec.start, { play: STATE.autoplaySeek });
    }
    const el = document.getElementById(`section-${id}`);
    scrollTranscriptToElement(el, "start");
  } else {
    $("#transcript").scrollTop = 0;
  }
  if (window.matchMedia("(max-width: 860px)").matches) {
    $(".app")?.classList.add("sidebar-collapsed");
  }
}

async function loadData() {
  const [sectionsRes, segmentsRes, mediaRes] = await Promise.all([
    fetch("/api/sections"),
    fetch("/api/segments"),
    fetch("/api/media"),
  ]);
  if (!sectionsRes.ok) throw new Error(`sections: ${sectionsRes.status}`);
  if (!segmentsRes.ok) throw new Error(`segments: ${segmentsRes.status}`);

  const sectionsDoc = await sectionsRes.json();
  const segments = await segmentsRes.json();
  const media = mediaRes.ok ? await mediaRes.json() : { parts: [], available: false };

  STATE.meta = sectionsDoc;
  STATE.sections = sectionsDoc.sections || [];
  STATE.segments = Array.isArray(segments) ? segments : segments.segments || [];

  $("#stream-title").textContent = sectionsDoc.title || "Stream transcript";
  const duration = sectionsDoc.duration_seconds
    ? formatDuration(sectionsDoc.duration_seconds)
    : "";
  const date = sectionsDoc.date || "";
  const mediaNote = media.available
    ? `${media.parts.filter((p) => p.available).length} video part(s)`
    : "no video";
  $("#stream-meta").textContent = [date, duration, `${STATE.segments.length} lines`, mediaNote]
    .filter(Boolean)
    .join(" · ");
  $("#stream-desc").textContent = sectionsDoc.description || "";

  initPlayer(media);
  renderSidebar();
  renderTranscript();
}

function wireUi() {
  $("#toggle-sidebar")?.addEventListener("click", () => {
    $(".app")?.classList.toggle("sidebar-collapsed");
  });

  $("#show-timestamps")?.addEventListener("change", (e) => {
    STATE.showTimestamps = e.target.checked;
    document.body.classList.toggle("hide-timestamps", !STATE.showTimestamps);
  });

  $("#follow-transcript")?.addEventListener("change", (e) => {
    STATE.followTranscript = e.target.checked;
  });

  $("#autoplay-seek")?.addEventListener("change", (e) => {
    STATE.autoplaySeek = e.target.checked;
  });

  $("#mark-in")?.addEventListener("click", () => {
    setClipPoint("in", currentCombinedTime());
  });

  $("#mark-out")?.addEventListener("click", () => {
    setClipPoint("out", currentCombinedTime());
  });

  $("#clear-clip")?.addEventListener("click", () => {
    STATE.clipStart = null;
    STATE.clipEnd = null;
    updateClipUi();
  });

  $("#copy-ffmpeg")?.addEventListener("click", () => {
    copyFfmpegCommand().catch(() => {
      const status = $("#clip-status");
      if (status) status.textContent = "Copy failed. Select the command text manually.";
    });
  });

  $("#clear-filter")?.addEventListener("click", () => {
    STATE.activeSectionId = null;
    STATE.search = "";
    const search = $("#search");
    if (search) search.value = "";
    renderSidebar();
    renderTranscript();
  });

  let searchTimer = null;
  $("#search")?.addEventListener("input", (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      STATE.search = e.target.value;
      renderTranscript();
    }, 120);
  });

  if (window.matchMedia("(max-width: 860px)").matches) {
    $(".app")?.classList.add("sidebar-collapsed");
  }

  // Keyboard: space play/pause when not typing
  document.addEventListener("keydown", (ev) => {
    const tag = (ev.target && ev.target.tagName) || "";
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    const player = getPlayer();
    if (!player) return;
    if (ev.code === "Space") {
      ev.preventDefault();
      if (player.paused) player.play();
      else player.pause();
    } else if (ev.code === "ArrowRight") {
      ev.preventDefault();
      seekCombined(combinedFromLocal(STATE.currentPartIndex, player.currentTime) + 5, {
        play: !player.paused,
      });
    } else if (ev.code === "ArrowLeft") {
      ev.preventDefault();
      seekCombined(combinedFromLocal(STATE.currentPartIndex, player.currentTime) - 5, {
        play: !player.paused,
      });
    }
  });
}

wireUi();
loadData().catch((err) => {
  $("#transcript").innerHTML = `<p class="empty">Failed to load data: ${escapeHtml(err.message)}</p>`;
  console.error(err);
});
