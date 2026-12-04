(() => {
  "use strict";

  const DEFAULT_PALETTE = {
    dominant_hex: "#4A1821",
    accent_hex: "#D46A7E",
    bg_dark_hex: "#141014",
    text_contrast_hex: "#F5F7FA",
  };

  const state = {
    tracks: [],
    albums: [],
    macroGenres: [],
    eqProfiles: [],
    activeEqSlug: "flat",
    currentIndex: -1,
    currentLyrics: null,
    activeLyricIndex: -1,
    lastUserScrollMs: 0,
    drawerTab: "tracks",
    selectedMacroGenre: "",
    selectedAlbumId: null,
    searchQuery: "",
    volume: 0.9,
    muted: false,
    listeningModeOverride: "normal",
    // Telemetría exacta por sesión de escucha
    sessionTrackId: null,
    sessionAudioFileId: null,
    sessionStartedAtUtc: null,
    sessionPlayStartPerf: null,
    sessionAccumulatedMs: 0,
    sessionSubmitted: false,
    sessionDurationMs: null,
    // Web Audio API (normalización + AutoEQ + analizador ligero)
    audioCtx: null,
    sourceNode: null,
    filterNodes: [],
    gainNode: null,
    analyserNode: null,
    freqBins: null,
    vizFrameId: null,
    transitionFrameId: null,
  };

  const el = {
    audio: document.getElementById("audio-player"),
    connDot: document.getElementById("conn-dot"),
    connStatus: document.getElementById("conn-status"),
    btnLibrary: document.getElementById("btn-library"),
    btnCloseLibrary: document.getElementById("btn-close-library"),
    libraryDrawer: document.getElementById("library-drawer"),
    searchInput: document.getElementById("search-input"),
    tabTracks: document.getElementById("tab-tracks"),
    tabAlbums: document.getElementById("tab-albums"),
    genreChips: document.getElementById("genre-chips"),
    drawerList: document.getElementById("drawer-list"),
    selectMode: document.getElementById("select-mode"),
    selectEq: document.getElementById("select-eq"),
    lufsPill: document.getElementById("lufs-pill"),
    btnFullscreen: document.getElementById("btn-fullscreen"),
    currentCover: document.getElementById("current-cover"),
    currentCoverFallback: document.getElementById("current-cover-fallback"),
    currentTitle: document.getElementById("current-title"),
    currentArtist: document.getElementById("current-artist"),
    currentHarmonic: document.getElementById("current-harmonic"),
    currentMacroBadge: document.getElementById("current-macro-badge"),
    visualizer: document.getElementById("visualizer"),
    lyricsStatus: document.getElementById("lyrics-status"),
    lyricsViewport: document.getElementById("lyrics-viewport"),
    lyricsEmpty: document.getElementById("lyrics-empty"),
    lyricsList: document.getElementById("lyrics-list"),
    lyricsPlain: document.getElementById("lyrics-plain"),
    zoneIncoming: document.getElementById("zone-incoming"),
    incomingCover: document.getElementById("incoming-cover"),
    incomingCoverFallback: document.getElementById("incoming-cover-fallback"),
    incomingTitle: document.getElementById("incoming-title"),
    incomingArtist: document.getElementById("incoming-artist"),
    incomingHarmonic: document.getElementById("incoming-harmonic"),
    incomingCountdown: document.getElementById("incoming-countdown"),
    btnSkipIncoming: document.getElementById("btn-skip-incoming"),
    techAlbum: document.getElementById("tech-album"),
    techYear: document.getElementById("tech-year"),
    techCodec: document.getElementById("tech-codec"),
    techBitrate: document.getElementById("tech-bitrate"),
    techGenre: document.getElementById("tech-genre"),
    techGain: document.getElementById("tech-gain"),
    btnPrev: document.getElementById("btn-prev"),
    btnPlay: document.getElementById("btn-play"),
    btnNext: document.getElementById("btn-next"),
    progressSlider: document.getElementById("progress-slider"),
    crossfadeMarker: document.getElementById("crossfade-marker"),
    timeCurrent: document.getElementById("time-current"),
    timeTotal: document.getElementById("time-total"),
    btnMute: document.getElementById("btn-mute"),
    volumeSlider: document.getElementById("volume-slider"),
    volPct: document.getElementById("vol-pct"),
  };

  function clamp(val, min, max) {
    return Math.max(min, Math.min(max, val));
  }

  function smoothstep(t) {
    const x = clamp(t, 0, 1);
    return x * x * (3 - 2 * x);
  }

  function hexToRgb(hex) {
    const clean = (hex || "#141014").replace("#", "");
    if (clean.length !== 6) return [20, 16, 20];
    return [
      parseInt(clean.slice(0, 2), 16),
      parseInt(clean.slice(2, 4), 16),
      parseInt(clean.slice(4, 6), 16),
    ];
  }

  function lerpHex(hexA, hexB, t) {
    const a = hexToRgb(hexA);
    const b = hexToRgb(hexB);
    const r = Math.round(a[0] + (b[0] - a[0]) * t);
    const g = Math.round(a[1] + (b[1] - a[1]) * t);
    const bl = Math.round(a[2] + (b[2] - a[2]) * t);
    return `rgb(${r}, ${g}, ${bl})`;
  }

  function formatTime(sec) {
    if (!Number.isFinite(sec) || sec < 0) return "0:00";
    const total = Math.floor(sec);
    const m = Math.floor(total / 60);
    const s = total % 60;
    return `${m}:${String(s).padStart(2, "0")}`;
  }

  function getCurrentTrack() {
    if (state.currentIndex < 0 || state.currentIndex >= state.tracks.length) return null;
    return state.tracks[state.currentIndex];
  }

  function getNextTrackIndex() {
    if (state.tracks.length <= 1 || state.currentIndex < 0) return -1;
    return (state.currentIndex + 1) % state.tracks.length;
  }

  function getActiveEqProfile() {
    return state.eqProfiles.find((p) => p.profile_slug === state.activeEqSlug) || state.eqProfiles[0] || null;
  }

  function applyBackgroundPalette(currentPal, nextPal, blendT) {
    const cur = currentPal || DEFAULT_PALETTE;
    const nxt = nextPal || cur;
    const t = clamp(blendT, 0, 1);
    const rootStyle = document.documentElement.style;
    rootStyle.setProperty("--bg-left", lerpHex(cur.bg_dark_hex, nxt.bg_dark_hex, t * 0.85));
    rootStyle.setProperty("--bg-mid", lerpHex(cur.dominant_hex, nxt.dominant_hex, t));
    rootStyle.setProperty("--bg-right", lerpHex(cur.bg_dark_hex, nxt.dominant_hex, 0.25 + t * 0.75));
    rootStyle.setProperty("--accent-live", lerpHex(cur.accent_hex, nxt.accent_hex, t));
  }

  function ensureWebAudioGraph() {
    if (state.audioCtx) return;
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    state.audioCtx = new AudioCtx();
    state.sourceNode = state.audioCtx.createMediaElementSource(el.audio);
    state.gainNode = state.audioCtx.createGain();
    state.analyserNode = state.audioCtx.createAnalyser();
    state.analyserNode.fftSize = 128;
    state.analyserNode.smoothingTimeConstant = 0.75;
    state.freqBins = new Uint8Array(state.analyserNode.frequencyBinCount);
    rebuildEqGraph();
  }

  function rebuildEqGraph() {
    if (!state.audioCtx || !state.sourceNode || !state.gainNode || !state.analyserNode) return;
    try {
      state.sourceNode.disconnect();
    } catch (_) {}
    for (const node of state.filterNodes) {
      try {
        node.disconnect();
      } catch (_) {}
    }
    state.filterNodes = [];

    const eq = getActiveEqProfile();
    let tail = state.sourceNode;
    if (eq && Array.isArray(eq.bands)) {
      for (const band of eq.bands) {
        const bq = state.audioCtx.createBiquadFilter();
        bq.type = band.web_audio_type || "peaking";
        bq.frequency.value = Number(band.freq_hz) || 1000;
        bq.Q.value = Number(band.q_factor) || 1.0;
        bq.gain.value = Number(band.gain_db) || 0.0;
        tail.connect(bq);
        tail = bq;
        state.filterNodes.push(bq);
      }
    }
    tail.connect(state.gainNode);
    state.gainNode.connect(state.analyserNode);
    state.analyserNode.connect(state.audioCtx.destination);
    updateEffectiveOutputGain();
  }

  function updateEffectiveOutputGain() {
    const track = getCurrentTrack();
    const userVol = state.muted ? 0 : state.volume;
    const linearTrackGain = track && track.audio && track.audio.gain ? Number(track.audio.gain.linear_gain || 1.0) : 1.0;
    const combined = clamp(linearTrackGain * userVol, 0, 2.5);
    if (state.gainNode && state.audioCtx) {
      state.gainNode.gain.setTargetAtTime(combined, state.audioCtx.currentTime, 0.02);
      el.audio.volume = 1.0;
    } else {
      el.audio.volume = clamp(userVol, 0, 1);
    }
  }

  function renderVisualizerFrame() {
    const canvas = el.visualizer;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    ctx.clearRect(0, 0, canvas.width, canvas.height);
    if (el.audio.paused || document.hidden) {
      state.vizFrameId = null;
      return;
    }

    const barCount = 24;
    const gap = 3;
    const barW = (canvas.width - gap * (barCount - 1)) / barCount;
    const accent = getComputedStyle(document.documentElement).getPropertyValue("--accent-live").trim() || "#D46A7E";
    ctx.fillStyle = accent;

    if (state.analyserNode && state.freqBins) {
      state.analyserNode.getByteFrequencyData(state.freqBins);
      for (let i = 0; i < barCount; i++) {
        const val = state.freqBins[i] / 255;
        const h = Math.max(4, val * (canvas.height - 6));
        ctx.fillRect(i * (barW + gap), canvas.height - h, barW, h);
      }
    }
    state.vizFrameId = window.requestAnimationFrame(renderVisualizerFrame);
  }

  function startVisualizerLoop() {
    if (!state.vizFrameId && !el.audio.paused && !document.hidden) {
      state.vizFrameId = window.requestAnimationFrame(renderVisualizerFrame);
    }
  }

  function stopVisualizerLoop() {
    if (state.vizFrameId) {
      window.cancelAnimationFrame(state.vizFrameId);
      state.vizFrameId = null;
    }
  }

  function flushPlaySession(reasonEnd, isSkipped, useKeepAlive = false) {
    if (!state.sessionTrackId || state.sessionSubmitted) return;
    if (state.sessionPlayStartPerf !== null) {
      state.sessionAccumulatedMs += Math.max(0, performance.now() - state.sessionPlayStartPerf);
      state.sessionPlayStartPerf = null;
    }
    const msPlayed = Math.round(state.sessionAccumulatedMs);
    if (msPlayed < 500) return;

    state.sessionSubmitted = true;
    const payload = {
      track_id: state.sessionTrackId,
      audio_file_id: state.sessionAudioFileId,
      ms_played: msPlayed,
      played_at_utc: state.sessionStartedAtUtc,
      track_duration_ms_snapshot: state.sessionDurationMs,
      listening_mode: state.listeningModeOverride === "normal" ? null : state.listeningModeOverride,
      telemetry_source: window.innerWidth < 768 ? "djuta_pwa" : "djuta_pc",
      reason_start: "clickrow",
      reason_end: reasonEnd,
      is_skipped: Boolean(isSkipped),
      is_offline: true,
    };

    try {
      fetch("/api/play-events", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        keepalive: Boolean(useKeepAlive),
      }).catch(() => {});
    } catch (_) {}
  }

  function beginPlaySession(track) {
    state.sessionTrackId = track.track_id;
    state.sessionAudioFileId = track.audio ? track.audio.audio_file_id : null;
    state.sessionStartedAtUtc = new Date().toISOString();
    state.sessionPlayStartPerf = null;
    state.sessionAccumulatedMs = 0;
    state.sessionSubmitted = false;
    state.sessionDurationMs = track.duration_ms || null;
  }

  function renderCurrentTrackUI(track) {
    const pal = track.palette || DEFAULT_PALETTE;
    applyBackgroundPalette(pal, pal, 0);

    el.currentTitle.textContent = track.title || "Sin título";
    const feats = track.featured_artists && track.featured_artists.length
      ? ` feat. ${track.featured_artists.join(", ")}`
      : "";
    el.currentArtist.textContent = `${track.primary_artist || "Unknown Artist"}${feats}`;

    const bpmTxt = track.audio_features && track.audio_features.bpm ? `${Math.round(track.audio_features.bpm)} BPM` : "-- BPM";
    const camTxt = track.audio_features && track.audio_features.camelot_code ? track.audio_features.camelot_code : "--";
    el.currentHarmonic.textContent = `${bpmTxt} · ${camTxt}`;
    el.currentMacroBadge.textContent = track.macro_genre_name || "Sin macro-género";

    if (pal.url) {
      el.currentCover.src = pal.url;
      el.currentCover.classList.remove("hidden");
      el.currentCoverFallback.classList.add("hidden");
    } else {
      el.currentCover.classList.add("hidden");
      el.currentCoverFallback.classList.remove("hidden");
    }

    const af = track.audio;
    el.techAlbum.textContent = `Álbum: ${track.album_title || "Single / Sin álbum"}`;
    el.techYear.textContent = `Año: ${track.release_year || "—"}`;
    el.techCodec.textContent = af ? `Códec: ${af.codec.toUpperCase()} (${af.storage_tier})` : "Códec: —";
    const rateTxt = af
      ? `${af.bitrate_kbps ? af.bitrate_kbps + " kbps · " : ""}${(af.sample_rate_hz / 1000).toFixed(1)} kHz`
      : "—";
    el.techBitrate.textContent = `Audio: ${rateTxt}`;
    const rawGenres = track.genres && track.genres.length ? track.genres.join(", ") : "—";
    el.techGenre.textContent = `Género: ${track.macro_genre_name || "Otro"} (${rawGenres})`;

    if (af && af.gain) {
      const db = Number(af.gain.applied_gain_db || 0).toFixed(2);
      const sign = Number(af.gain.applied_gain_db || 0) >= 0 ? "+" : "";
      el.techGain.textContent = `Ganancia: ${sign}${db} dB (${af.gain.source})`;
    } else {
      el.techGain.textContent = "Ganancia: 0.00 dB";
    }
  }

  function renderIncomingCard(nextTrack, remainingSec) {
    if (!nextTrack) {
      el.zoneIncoming.classList.remove("is-visible");
      el.zoneIncoming.setAttribute("aria-hidden", "true");
      return;
    }
    el.incomingTitle.textContent = nextTrack.title || "—";
    el.incomingArtist.textContent = nextTrack.primary_artist || "—";
    const bpmTxt = nextTrack.audio_features && nextTrack.audio_features.bpm ? `${Math.round(nextTrack.audio_features.bpm)} BPM` : "-- BPM";
    const camTxt = nextTrack.audio_features && nextTrack.audio_features.camelot_code ? nextTrack.audio_features.camelot_code : "--";
    el.incomingHarmonic.textContent = `${bpmTxt} · ${camTxt}`;
    el.incomingCountdown.textContent = `En ${Math.max(1, Math.ceil(remainingSec))}s`;

    const pal = nextTrack.palette || DEFAULT_PALETTE;
    if (pal.url) {
      el.incomingCover.src = pal.url;
      el.incomingCover.classList.remove("hidden");
      el.incomingCoverFallback.classList.add("hidden");
    } else {
      el.incomingCover.classList.add("hidden");
      el.incomingCoverFallback.classList.remove("hidden");
    }
    el.zoneIncoming.classList.add("is-visible");
    el.zoneIncoming.setAttribute("aria-hidden", "false");
  }

  function hideIncomingCard() {
    el.zoneIncoming.classList.remove("is-visible");
    el.zoneIncoming.setAttribute("aria-hidden", "true");
  }

  function renderLyrics(data) {
    state.currentLyrics = data;
    state.activeLyricIndex = -1;
    el.lyricsList.innerHTML = "";
    el.lyricsPlain.textContent = "";

    if (data && data.has_lrc && Array.isArray(data.lines) && data.lines.length > 0) {
      el.lyricsStatus.textContent = ".lrc sincronizado";
      el.lyricsEmpty.classList.add("hidden");
      el.lyricsPlain.classList.add("hidden");
      el.lyricsList.classList.remove("hidden");

      const frag = document.createDocumentFragment();
      data.lines.forEach((line, idx) => {
        const li = document.createElement("li");
        li.className = "lyric-line";
        li.dataset.index = String(idx);
        li.dataset.timeSec = String(line.time_sec);
        li.textContent = line.text || "♪";
        li.addEventListener("click", () => {
          if (Number.isFinite(line.time_sec)) {
            el.audio.currentTime = line.time_sec;
            syncLyricsAtTime(line.time_sec, true);
          }
        });
        frag.appendChild(li);
      });
      el.lyricsList.appendChild(frag);
      return;
    }

    if (data && data.plain_lyrics) {
      el.lyricsStatus.textContent = "Texto sin sincronizar";
      el.lyricsEmpty.classList.add("hidden");
      el.lyricsList.classList.add("hidden");
      el.lyricsPlain.classList.remove("hidden");
      el.lyricsPlain.textContent = data.plain_lyrics;
      return;
    }

    el.lyricsStatus.textContent = "Sin letra .lrc";
    el.lyricsList.classList.add("hidden");
    el.lyricsPlain.classList.add("hidden");
    el.lyricsEmpty.classList.remove("hidden");
    el.lyricsEmpty.innerHTML = "<p>Esta pista no tiene archivo <code>.lrc</code> asociado.</p>";
  }

  function syncLyricsAtTime(currentSec, forceScroll = false) {
    const lyr = state.currentLyrics;
    if (!lyr || !lyr.has_lrc || !lyr.lines.length) return;

    let activeIdx = -1;
    for (let i = 0; i < lyr.lines.length; i++) {
      if (lyr.lines[i].time_sec <= currentSec + 0.08) {
        activeIdx = i;
      } else {
        break;
      }
    }

    if (activeIdx === state.activeLyricIndex && !forceScroll) return;
    const prevNode = el.lyricsList.querySelector(".lyric-line.active");
    if (prevNode) prevNode.classList.remove("active");

    state.activeLyricIndex = activeIdx;
    if (activeIdx < 0) return;

    const nextNode = el.lyricsList.querySelector(`.lyric-line[data-index="${activeIdx}"]`);
    if (nextNode) {
      nextNode.classList.add("active");
      const recentlyScrolled = performance.now() - state.lastUserScrollMs < 2500;
      if (forceScroll || !recentlyScrolled) {
        nextNode.scrollIntoView({ block: "center", behavior: "smooth" });
      }
    }
  }

  function updateTransitionWindow() {
    const current = getCurrentTrack();
    if (!current) return;
    const duration = el.audio.duration;
    const currentTime = el.audio.currentTime || 0;
    const nextIdx = getNextTrackIndex();
    const nextTrack = nextIdx >= 0 ? state.tracks[nextIdx] : null;

    if (Number.isFinite(duration) && duration > 0) {
      const markerPct = clamp((10 / duration) * 100, 1, 50);
      el.crossfadeMarker.style.right = `${markerPct}%`;
    }

    if (nextTrack && Number.isFinite(duration) && duration > 12) {
      const remaining = duration - currentTime;
      if (remaining <= 10.0 && remaining >= 0) {
        const blendT = smoothstep((10.0 - remaining) / 10.0);
        renderIncomingCard(nextTrack, remaining);
        applyBackgroundPalette(current.palette, nextTrack.palette, blendT);
        return;
      }
    }

    hideIncomingCard();
    applyBackgroundPalette(current.palette, current.palette, 0);
  }

  async function loadTrackByIndex(index, autoplay = true, reasonEnd = "endplay") {
    if (index < 0 || index >= state.tracks.length) return;
    if (state.currentIndex >= 0 && state.sessionTrackId) {
      const isSkip = reasonEnd === "fwdbtn" || reasonEnd === "backbtn";
      flushPlaySession(reasonEnd, isSkip, false);
    }

    state.currentIndex = index;
    const track = state.tracks[index];
    hideIncomingCard();
    renderCurrentTrackUI(track);
    renderDrawerList();

    if (!track.audio || !track.audio.stream_url) {
      el.audio.removeAttribute("src");
      el.btnPlay.textContent = "▶";
      return;
    }

    beginPlaySession(track);
    el.audio.src = track.audio.stream_url;
    el.audio.load();
    updateEffectiveOutputGain();

    fetch(`/api/tracks/${track.track_id}/lyrics`)
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (getCurrentTrack()?.track_id === track.track_id) {
          renderLyrics(data);
        }
      })
      .catch(() => renderLyrics(null));

    if (autoplay) {
      try {
        ensureWebAudioGraph();
        if (state.audioCtx && state.audioCtx.state === "suspended") {
          await state.audioCtx.resume();
        }
        await el.audio.play();
      } catch (_) {
        el.btnPlay.textContent = "▶";
      }
    }
  }

  function renderGenreChips() {
    el.genreChips.innerHTML = "";
    const allBtn = document.createElement("button");
    allBtn.type = "button";
    allBtn.className = `chip-btn ${state.selectedMacroGenre === "" ? "active" : ""}`;
    allBtn.textContent = "Todos";
    allBtn.addEventListener("click", () => {
      state.selectedMacroGenre = "";
      state.selectedAlbumId = null;
      refreshCatalog();
    });
    el.genreChips.appendChild(allBtn);

    for (const mg of state.macroGenres) {
      if (!mg.playable_track_count) continue;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `chip-btn ${state.selectedMacroGenre === mg.macro_genre_slug ? "active" : ""}`;
      btn.textContent = `${mg.display_name} (${mg.playable_track_count})`;
      btn.addEventListener("click", () => {
        state.selectedMacroGenre = mg.macro_genre_slug;
        state.selectedAlbumId = null;
        refreshCatalog();
      });
      el.genreChips.appendChild(btn);
    }
  }

  function renderDrawerList() {
    el.drawerList.innerHTML = "";
    if (state.drawerTab === "albums") {
      for (const alb of state.albums) {
        const row = document.createElement("button");
        row.type = "button";
        row.className = "lib-row";
        const thumbHtml = alb.palette?.url
          ? `<img class="lib-thumb" src="${alb.palette.url}" alt="" loading="lazy" />`
          : `<div class="lib-thumb">💿</div>`;
        row.innerHTML = `
          ${thumbHtml}
          <div class="lib-meta">
            <div class="lib-title">${escapeHtml(alb.album_title)}</div>
            <div class="lib-sub">${escapeHtml(alb.primary_artist)} · ${alb.release_year || "—"}</div>
          </div>
          <span class="lib-pill">${alb.playable_track_count} pistas</span>
        `;
        row.addEventListener("click", () => {
          state.selectedAlbumId = alb.album_id;
          state.drawerTab = "tracks";
          el.tabTracks.classList.add("active");
          el.tabAlbums.classList.remove("active");
          refreshCatalog();
        });
        el.drawerList.appendChild(row);
      }
      if (!state.albums.length) {
        el.drawerList.innerHTML = `<div class="lyrics-empty"><p>No hay álbumes con audio disponible.</p></div>`;
      }
      return;
    }

    const currentId = getCurrentTrack()?.track_id;
    state.tracks.forEach((t, idx) => {
      const row = document.createElement("button");
      row.type = "button";
      row.className = `lib-row ${t.track_id === currentId ? "active" : ""}`;
      const thumbHtml = t.palette?.url
        ? `<img class="lib-thumb" src="${t.palette.url}" alt="" loading="lazy" />`
        : `<div class="lib-thumb">♪</div>`;
      const bpmCam = t.audio_features?.bpm
        ? `${Math.round(t.audio_features.bpm)}·${t.audio_features.camelot_code || "--"}`
        : (t.audio?.codec?.toUpperCase() || "");
      row.innerHTML = `
        ${thumbHtml}
        <div class="lib-meta">
          <div class="lib-title">${escapeHtml(t.title)}</div>
          <div class="lib-sub">${escapeHtml(t.primary_artist)}${t.album_title ? " · " + escapeHtml(t.album_title) : ""}</div>
        </div>
        <span class="lib-pill">${escapeHtml(bpmCam)}</span>
      `;
      row.addEventListener("click", () => {
        loadTrackByIndex(idx, true, "clickrow");
        el.libraryDrawer.classList.add("hidden");
      });
      el.drawerList.appendChild(row);
    });

    if (!state.tracks.length) {
      el.drawerList.innerHTML = `<div class="lyrics-empty"><p>No hay pistas indexadas todavía. Ejecuta <code>python -m src.cli scan-library</code>.</p></div>`;
    }
  }

  function escapeHtml(text) {
    return String(text || "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  async function refreshCatalog() {
    const params = new URLSearchParams({ playable_only: "true", limit: "300" });
    if (state.searchQuery) params.set("q", state.searchQuery);
    if (state.selectedMacroGenre) params.set("macro_genre", state.selectedMacroGenre);
    if (state.selectedAlbumId) params.set("album_id", String(state.selectedAlbumId));

    const albParams = new URLSearchParams({ playable_only: "true" });
    if (state.searchQuery) albParams.set("q", state.searchQuery);
    if (state.selectedMacroGenre) albParams.set("macro_genre", state.selectedMacroGenre);

    const [tracksRes, albumsRes] = await Promise.all([
      fetch(`/api/tracks?${params.toString()}`),
      fetch(`/api/albums?${albParams.toString()}`),
    ]);

    if (tracksRes.ok) {
      const data = await tracksRes.json();
      const prevTrackId = getCurrentTrack()?.track_id;
      state.tracks = data.items || [];
      if (prevTrackId) {
        const found = state.tracks.findIndex((t) => t.track_id === prevTrackId);
        state.currentIndex = found;
      }
      if (state.currentIndex < 0 && state.tracks.length > 0 && !el.audio.src) {
        await loadTrackByIndex(0, false, "appload");
      }
    }
    if (albumsRes.ok) {
      const albData = await albumsRes.json();
      state.albums = albData.items || [];
    }
    renderGenreChips();
    renderDrawerList();
  }

  async function loadEqProfiles() {
    const res = await fetch("/api/eq/profiles");
    if (!res.ok) return;
    const data = await res.json();
    state.eqProfiles = data.profiles || [];
    state.activeEqSlug = data.active_profile_slug || "flat";
    el.selectEq.innerHTML = "";
    for (const p of state.eqProfiles) {
      const opt = document.createElement("option");
      opt.value = p.profile_slug;
      opt.textContent = `EQ: ${p.headphone_model}`;
      if (p.profile_slug === state.activeEqSlug) opt.selected = true;
      el.selectEq.appendChild(opt);
    }
  }

  function toggleFullscreen() {
    if (!document.fullscreenElement) {
      document.documentElement.requestFullscreen?.().catch(() => {});
    } else {
      document.exitFullscreen?.().catch(() => {});
    }
  }

  async function bootstrap() {
    try {
      const [healthRes, mgRes] = await Promise.all([
        fetch("/api/health"),
        fetch("/api/macro-genres"),
      ]);
      if (healthRes.ok) {
        const h = await healthRes.json();
        const cnt = h.library ? h.library.playable_tracks_count : 0;
        el.connDot.classList.remove("offline");
        el.connStatus.textContent = `Conectado · ${cnt} pistas`;
      }
      if (mgRes.ok) {
        const mgData = await mgRes.json();
        state.macroGenres = mgData.items || [];
      }
      await loadEqProfiles();
      await refreshCatalog();
    } catch (_) {
      el.connDot.classList.add("offline");
      el.connStatus.textContent = "Sin conexión local";
    }
  }

  // Eventos de transporte y audio
  el.btnPlay.addEventListener("click", async () => {
    if (!state.tracks.length) return;
    if (state.currentIndex < 0) {
      await loadTrackByIndex(0, true, "appload");
      return;
    }
    ensureWebAudioGraph();
    if (state.audioCtx && state.audioCtx.state === "suspended") {
      await state.audioCtx.resume();
    }
    if (el.audio.paused) {
      await el.audio.play().catch(() => {});
    } else {
      el.audio.pause();
    }
  });

  el.btnNext.addEventListener("click", () => {
    const nextIdx = getNextTrackIndex();
    if (nextIdx >= 0) loadTrackByIndex(nextIdx, true, "fwdbtn");
  });

  el.btnSkipIncoming.addEventListener("click", () => {
    const nextIdx = getNextTrackIndex();
    if (nextIdx >= 0) loadTrackByIndex(nextIdx, true, "fwdbtn");
  });

  el.btnPrev.addEventListener("click", () => {
    if (!state.tracks.length) return;
    if (el.audio.currentTime > 4) {
      el.audio.currentTime = 0;
      return;
    }
    const prevIdx = (state.currentIndex - 1 + state.tracks.length) % state.tracks.length;
    loadTrackByIndex(prevIdx, true, "backbtn");
  });

  el.audio.addEventListener("play", () => {
    el.btnPlay.textContent = "⏸";
    if (state.sessionPlayStartPerf === null) {
      state.sessionPlayStartPerf = performance.now();
    }
    startVisualizerLoop();
  });

  el.audio.addEventListener("pause", () => {
    el.btnPlay.textContent = "▶";
    if (state.sessionPlayStartPerf !== null) {
      state.sessionAccumulatedMs += Math.max(0, performance.now() - state.sessionPlayStartPerf);
      state.sessionPlayStartPerf = null;
    }
    stopVisualizerLoop();
  });

  el.audio.addEventListener("ended", () => {
    stopVisualizerLoop();
    const nextIdx = getNextTrackIndex();
    if (nextIdx >= 0) {
      loadTrackByIndex(nextIdx, true, "trackdone");
    } else {
      flushPlaySession("trackdone", false, false);
    }
  });

  el.audio.addEventListener("timeupdate", () => {
    const cur = el.audio.currentTime || 0;
    const dur = el.audio.duration;
    el.timeCurrent.textContent = formatTime(cur);
    if (Number.isFinite(dur) && dur > 0) {
      el.timeTotal.textContent = formatTime(dur);
      el.progressSlider.value = String(Math.round((cur / dur) * 1000));
    }
    syncLyricsAtTime(cur, false);
    updateTransitionWindow();
  });

  el.progressSlider.addEventListener("input", () => {
    const dur = el.audio.duration;
    if (Number.isFinite(dur) && dur > 0) {
      const target = (Number(el.progressSlider.value) / 1000) * dur;
      el.audio.currentTime = target;
      syncLyricsAtTime(target, true);
      updateTransitionWindow();
    }
  });

  el.volumeSlider.addEventListener("input", () => {
    state.volume = Number(el.volumeSlider.value);
    state.muted = state.volume <= 0.001;
    el.volPct.textContent = `${Math.round(state.volume * 100)}%`;
    el.btnMute.textContent = state.muted ? "🔇" : "🔊";
    updateEffectiveOutputGain();
  });

  el.btnMute.addEventListener("click", () => {
    state.muted = !state.muted;
    el.btnMute.textContent = state.muted ? "🔇" : "🔊";
    updateEffectiveOutputGain();
  });

  el.selectMode.addEventListener("change", () => {
    state.listeningModeOverride = el.selectMode.value;
  });

  el.selectEq.addEventListener("change", async () => {
    const slug = el.selectEq.value;
    const res = await fetch("/api/eq/active", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ profile_slug: slug }),
    });
    if (res.ok) {
      state.activeEqSlug = slug;
      rebuildEqGraph();
      const curTrack = getCurrentTrack();
      if (curTrack && curTrack.audio) {
        const gRes = await fetch(`/api/audio/${curTrack.audio.audio_file_id}/gain`);
        if (gRes.ok) {
          const gData = await gRes.json();
          curTrack.audio.gain = gData.gain;
          renderCurrentTrackUI(curTrack);
          updateEffectiveOutputGain();
        }
      }
    }
  });

  el.btnFullscreen.addEventListener("click", toggleFullscreen);

  el.btnLibrary.addEventListener("click", () => {
    el.libraryDrawer.classList.remove("hidden");
  });
  el.btnCloseLibrary.addEventListener("click", () => {
    el.libraryDrawer.classList.add("hidden");
  });
  el.libraryDrawer.addEventListener("click", (evt) => {
    if (evt.target === el.libraryDrawer) el.libraryDrawer.classList.add("hidden");
  });

  el.tabTracks.addEventListener("click", () => {
    state.drawerTab = "tracks";
    el.tabTracks.classList.add("active");
    el.tabAlbums.classList.remove("active");
    renderDrawerList();
  });
  el.tabAlbums.addEventListener("click", () => {
    state.drawerTab = "albums";
    el.tabAlbums.classList.add("active");
    el.tabTracks.classList.remove("active");
    renderDrawerList();
  });

  let searchDebounce = null;
  el.searchInput.addEventListener("input", () => {
    window.clearTimeout(searchDebounce);
    searchDebounce = window.setTimeout(() => {
      state.searchQuery = el.searchInput.value.trim();
      refreshCatalog();
    }, 180);
  });

  el.lyricsViewport.addEventListener("wheel", () => {
    state.lastUserScrollMs = performance.now();
  }, { passive: true });
  el.lyricsViewport.addEventListener("touchmove", () => {
    state.lastUserScrollMs = performance.now();
  }, { passive: true });

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      stopVisualizerLoop();
    } else {
      startVisualizerLoop();
    }
  });

  document.addEventListener("keydown", (evt) => {
    if (evt.target && ["INPUT", "SELECT", "TEXTAREA"].includes(evt.target.tagName)) return;
    if (evt.code === "Space") {
      evt.preventDefault();
      el.btnPlay.click();
    } else if (evt.code === "ArrowRight") {
      el.audio.currentTime = Math.min(el.audio.duration || 0, (el.audio.currentTime || 0) + 5);
    } else if (evt.code === "ArrowLeft") {
      el.audio.currentTime = Math.max(0, (el.audio.currentTime || 0) - 5);
    } else if (evt.shiftKey && evt.code === "KeyN") {
      el.btnNext.click();
    } else if (evt.shiftKey && evt.code === "KeyP") {
      el.btnPrev.click();
    }
  });

  window.addEventListener("pagehide", () => {
    flushPlaySession("endplay", false, true);
  });

  bootstrap();
})();
