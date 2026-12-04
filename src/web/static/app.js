(() => {
  "use strict";

  const DEFAULT_PALETTE = {
    dominant_hex: "#4A1821",
    accent_hex: "#D46A7E",
    bg_dark_hex: "#141014",
    text_contrast_hex: "#F5F7FA",
  };

  const LRC_TAG_STRIP_RE = /\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?\]|<\d{1,3}:\d{2}(?:[.:]\d{1,3})?>/g;
  const SEEK_THROTTLE_MS = 110;
  const HEALTH_POLL_INTERVAL_MS = 15000;

  const state = {
    tracks: [],
    albums: [],
    macroGenres: [],
    eqProfiles: [],
    activeEqSlug: "flat",
    playableCount: 0,
    connectionMode: "connecting",
    cleanScreenActive: false,
    currentIndex: -1,
    currentLyrics: null,
    activeLyricIndex: -1,
    lastUserScrollMs: 0,
    isScrubbing: false,
    lastSeekCommitMs: 0,
    pendingSeekTimer: null,
    drawerTab: "tracks",
    selectedMacroGenre: "",
    selectedAlbumId: null,
    searchQuery: "",
    volume: 0.9,
    muted: false,
    listeningModeOverride: "normal",
    // Paleta interpolada para transiciones suaves entre canciones
    renderedPalette: { ...DEFAULT_PALETTE },
    paletteAnimFrameId: null,
    healthPollTimerId: null,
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
    const clean = String(hex || "#141014").trim().replace("#", "");
    if (clean.length !== 6) return [20, 16, 20];
    const r = parseInt(clean.slice(0, 2), 16);
    const g = parseInt(clean.slice(2, 4), 16);
    const b = parseInt(clean.slice(4, 6), 16);
    if (Number.isNaN(r) || Number.isNaN(g) || Number.isNaN(b)) return [20, 16, 20];
    return [r, g, b];
  }

  function rgbToHex(rgb) {
    return (
      "#" +
      rgb
        .map((c) => clamp(Math.round(c), 0, 255).toString(16).padStart(2, "0"))
        .join("")
    );
  }

  function lerpRgb(rgbA, rgbB, t) {
    const k = clamp(t, 0, 1);
    return [
      Math.round(rgbA[0] + (rgbB[0] - rgbA[0]) * k),
      Math.round(rgbA[1] + (rgbB[1] - rgbA[1]) * k),
      Math.round(rgbA[2] + (rgbB[2] - rgbA[2]) * k),
    ];
  }

  function boostRiverColor(rgb, minPeak = 92, maxChannel = 215) {
    const peak = Math.max(rgb[0], rgb[1], rgb[2], 1);
    const boost = peak < minPeak ? minPeak / peak : 1;
    return [
      clamp(Math.round(rgb[0] * boost), 0, maxChannel),
      clamp(Math.round(rgb[1] * boost), 0, maxChannel),
      clamp(Math.round(rgb[2] * boost), 0, maxChannel),
    ];
  }

  function rgbaStr(rgb, alpha) {
    return `rgba(${rgb[0]}, ${rgb[1]}, ${rgb[2]}, ${alpha})`;
  }

  function lerpHex(hexA, hexB, t) {
    const mixed = lerpRgb(hexToRgb(hexA), hexToRgb(hexB), t);
    return `rgb(${mixed[0]}, ${mixed[1]}, ${mixed[2]})`;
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

  function prefersReducedMotion() {
    return Boolean(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  }

  function applyBackgroundPalette(currentPal, nextPal, blendT) {
    const cur = currentPal || DEFAULT_PALETTE;
    const nxt = nextPal || cur;
    const t = clamp(blendT, 0, 1);

    const darkRgb = lerpRgb(hexToRgb(cur.bg_dark_hex), hexToRgb(nxt.bg_dark_hex), t);
    const domRgb = lerpRgb(hexToRgb(cur.dominant_hex), hexToRgb(nxt.dominant_hex), t);
    const accRgb = lerpRgb(hexToRgb(cur.accent_hex), hexToRgb(nxt.accent_hex), t);

    const riverDom = boostRiverColor(domRgb, 108, 195);
    const riverAcc = boostRiverColor(accRgb, 130, 232);
    const riverBlend = lerpRgb(riverDom, riverAcc, 0.45);
    const midBg = lerpRgb(darkRgb, domRgb, 0.58);
    const rightBg = lerpRgb(darkRgb, domRgb, 0.28);

    state.renderedPalette = {
      bg_dark_hex: rgbToHex(darkRgb),
      dominant_hex: rgbToHex(domRgb),
      accent_hex: rgbToHex(accRgb),
      text_contrast_hex: cur.text_contrast_hex || DEFAULT_PALETTE.text_contrast_hex,
    };

    const rootStyle = document.documentElement.style;
    rootStyle.setProperty("--bg-base", `rgb(${darkRgb[0]}, ${darkRgb[1]}, ${darkRgb[2]})`);
    rootStyle.setProperty("--bg-left", `rgb(${darkRgb[0]}, ${darkRgb[1]}, ${darkRgb[2]})`);
    rootStyle.setProperty("--bg-mid", `rgb(${midBg[0]}, ${midBg[1]}, ${midBg[2]})`);
    rootStyle.setProperty("--bg-right", `rgb(${rightBg[0]}, ${rightBg[1]}, ${rightBg[2]})`);
    rootStyle.setProperty("--river-dom", rgbaStr(riverDom, 0.46));
    rootStyle.setProperty("--river-dom-soft", rgbaStr(riverDom, 0.2));
    rootStyle.setProperty("--river-accent", rgbaStr(riverAcc, 0.3));
    rootStyle.setProperty("--river-accent-soft", rgbaStr(riverAcc, 0.13));
    rootStyle.setProperty("--river-blend", rgbaStr(riverBlend, 0.28));
    rootStyle.setProperty("--accent-live", `rgb(${accRgb[0]}, ${accRgb[1]}, ${accRgb[2]})`);
  }

  function transitionPaletteTo(targetPal, durationMs = 680) {
    const dest = targetPal || DEFAULT_PALETTE;
    if (state.paletteAnimFrameId) {
      window.cancelAnimationFrame(state.paletteAnimFrameId);
      state.paletteAnimFrameId = null;
    }
    if (prefersReducedMotion() || document.hidden || state.cleanScreenActive || durationMs <= 0) {
      applyBackgroundPalette(dest, dest, 0);
      return;
    }

    const startPal = { ...(state.renderedPalette || DEFAULT_PALETTE) };
    const startTs = performance.now();

    function step(now) {
      const elapsed = now - startTs;
      const progress = clamp(elapsed / durationMs, 0, 1);
      applyBackgroundPalette(startPal, dest, smoothstep(progress));
      if (progress < 1) {
        state.paletteAnimFrameId = window.requestAnimationFrame(step);
      } else {
        state.paletteAnimFrameId = null;
      }
    }

    state.paletteAnimFrameId = window.requestAnimationFrame(step);
  }

  function setConnectionState(mode, customText) {
    state.connectionMode = mode;
    el.connDot.classList.remove("offline", "connecting");
    el.connStatus.classList.remove("is-offline");

    if (mode === "online") {
      const label = customText || `En línea · ${state.playableCount} pistas`;
      el.connStatus.textContent = label;
      return;
    }
    if (mode === "offline") {
      el.connDot.classList.add("offline");
      el.connStatus.classList.add("is-offline");
      el.connStatus.textContent = customText || "Sin conexión local";
      return;
    }
    el.connDot.classList.add("connecting");
    el.connStatus.textContent = customText || "Conectando…";
  }

  async function checkServerHealth() {
    const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    const timeoutId = controller ? window.setTimeout(() => controller.abort(), 4500) : null;
    try {
      const res = await fetch("/api/health", {
        cache: "no-store",
        signal: controller ? controller.signal : undefined,
      });
      if (!res.ok) {
        setConnectionState("offline", `Error local (${res.status})`);
        return false;
      }
      const data = await res.json();
      if (data && data.status === "ok") {
        const cnt = data.library ? Number(data.library.playable_tracks_count || 0) : state.playableCount;
        state.playableCount = cnt;
        setConnectionState("online", `En línea · ${cnt} pistas`);
        return true;
      }
      setConnectionState("offline", "Estado local degradado");
      return false;
    } catch (_) {
      setConnectionState("offline", "Sin conexión local");
      return false;
    } finally {
      if (timeoutId !== null) window.clearTimeout(timeoutId);
    }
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

  function renderCurrentTrackUI(track, animatePalette = true) {
    const pal = track.palette || DEFAULT_PALETTE;
    if (animatePalette) {
      transitionPaletteTo(pal, 680);
    } else {
      applyBackgroundPalette(pal, pal, 0);
    }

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

  function cleanLyricLineText(rawText) {
    return String(rawText || "").replace(LRC_TAG_STRIP_RE, "").replace(/\s+/g, " ").trim();
  }

  function centerActiveLyricNode(node, behavior = "smooth") {
    const viewport = el.lyricsViewport;
    if (!viewport || !node) return;
    const viewportRect = viewport.getBoundingClientRect();
    const nodeRect = node.getBoundingClientRect();
    const offsetInside = (nodeRect.top - viewportRect.top) + viewport.scrollTop;
    const targetTop = Math.max(0, offsetInside - (viewport.clientHeight / 2) + (node.offsetHeight / 2));
    const finalBehavior = prefersReducedMotion() ? "auto" : behavior;
    viewport.scrollTo({ top: targetTop, behavior: finalBehavior });
  }

  function renderLyrics(data) {
    state.activeLyricIndex = -1;
    el.lyricsList.innerHTML = "";
    el.lyricsPlain.textContent = "";
    el.lyricsStatus.classList.remove("is-synced");
    el.lyricsViewport.scrollTo({ top: 0, behavior: "auto" });

    if (data && (data.is_synced || data.has_lrc) && Array.isArray(data.lines) && data.lines.length > 0) {
      const cleanLines = [];
      for (const rawLine of data.lines) {
        const cleanText = cleanLyricLineText(rawLine.text);
        const timeSec = Number(rawLine.time_sec);
        if (!cleanText || !Number.isFinite(timeSec)) continue;
        cleanLines.push({
          time_ms: Number(rawLine.time_ms || Math.round(timeSec * 1000)),
          time_sec: timeSec,
          text: cleanText,
        });
      }

      if (cleanLines.length > 0) {
        state.currentLyrics = { ...data, has_lrc: true, is_synced: true, lines: cleanLines };
        const sourceLabel = data.source === "local_lrc_file" ? "Sincronizada · .lrc" : "Letra sincronizada";
        el.lyricsStatus.textContent = sourceLabel;
        el.lyricsStatus.classList.add("is-synced");
        el.lyricsEmpty.classList.add("hidden");
        el.lyricsPlain.classList.add("hidden");
        el.lyricsList.classList.remove("hidden");

        const frag = document.createDocumentFragment();
        cleanLines.forEach((line, idx) => {
          const li = document.createElement("li");
          li.className = "lyric-line";
          li.dataset.index = String(idx);
          li.dataset.timeSec = String(line.time_sec);
          li.textContent = line.text;
          li.addEventListener("click", () => {
            const targetSec = Math.max(0, line.time_sec);
            state.lastUserScrollMs = 0;
            commitAudioSeek(targetSec, true);
          });
          frag.appendChild(li);
        });
        el.lyricsList.appendChild(frag);
        syncLyricsAtTime(el.audio.currentTime || 0, true, "auto");
        return;
      }
    }

    state.currentLyrics = data;
    if (data && data.plain_lyrics) {
      const cleanedPlain = String(data.plain_lyrics)
        .split(/\r?\n/)
        .map((line) => cleanLyricLineText(line))
        .filter(Boolean)
        .join("\n");
      if (cleanedPlain) {
        el.lyricsStatus.textContent = "Texto sin sincronizar";
        el.lyricsEmpty.classList.add("hidden");
        el.lyricsList.classList.add("hidden");
        el.lyricsPlain.classList.remove("hidden");
        el.lyricsPlain.textContent = cleanedPlain;
        return;
      }
    }

    el.lyricsStatus.textContent = "Sin letra";
    el.lyricsList.classList.add("hidden");
    el.lyricsPlain.classList.add("hidden");
    el.lyricsEmpty.classList.remove("hidden");
    el.lyricsEmpty.innerHTML = "<p>Esta pista no tiene letras incrustadas ni archivo <code>.lrc</code> asociado.</p>";
  }

  function syncLyricsAtTime(currentSec, forceScroll = false, scrollBehavior = "smooth") {
    const lyr = state.currentLyrics;
    if (!lyr || !lyr.has_lrc || !Array.isArray(lyr.lines) || !lyr.lines.length) return;

    let activeIdx = -1;
    for (let i = 0; i < lyr.lines.length; i++) {
      if (lyr.lines[i].time_sec <= currentSec + 0.08) {
        activeIdx = i;
      } else {
        break;
      }
    }

    if (activeIdx === state.activeLyricIndex && !forceScroll) return;

    const allNodes = el.lyricsList.children;
    for (let i = 0; i < allNodes.length; i++) {
      const node = allNodes[i];
      node.classList.toggle("active", i === activeIdx);
      node.classList.toggle("past", activeIdx > 0 && i < activeIdx);
    }

    state.activeLyricIndex = activeIdx;
    if (activeIdx < 0 || activeIdx >= allNodes.length) return;

    const activeNode = allNodes[activeIdx];
    const recentlyScrolled = performance.now() - state.lastUserScrollMs < 2400;
    if (forceScroll || !recentlyScrolled) {
      centerActiveLyricNode(activeNode, scrollBehavior);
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
        if (state.paletteAnimFrameId) {
          window.cancelAnimationFrame(state.paletteAnimFrameId);
          state.paletteAnimFrameId = null;
        }
        const blendT = smoothstep((10.0 - remaining) / 10.0);
        renderIncomingCard(nextTrack, remaining);
        applyBackgroundPalette(current.palette, nextTrack.palette, blendT);
        return;
      }
    }

    hideIncomingCard();
    if (!state.paletteAnimFrameId) {
      applyBackgroundPalette(current.palette, current.palette, 0);
    }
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
    renderCurrentTrackUI(track, reasonEnd !== "appload");
    renderDrawerList();
    el.progressSlider.value = "0";
    el.timeCurrent.textContent = "0:00";
    el.timeTotal.textContent = track.duration_ms ? formatTime(track.duration_ms / 1000) : "0:00";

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
      if (!state.selectedMacroGenre && !state.selectedAlbumId && !state.searchQuery) {
        state.playableCount = Number(data.total || state.tracks.length);
      }
      if (state.connectionMode !== "online") {
        setConnectionState("online", `En línea · ${state.playableCount} pistas`);
      }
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

  function syncCleanScreenUI(active) {
    state.cleanScreenActive = Boolean(active);
    document.body.classList.toggle("is-clean-screen", state.cleanScreenActive);
    el.btnFullscreen.classList.toggle("is-active", state.cleanScreenActive);
    el.btnFullscreen.setAttribute("aria-pressed", state.cleanScreenActive ? "true" : "false");
  }

  function toggleFullscreen() {
    const nextActive = !state.cleanScreenActive;
    syncCleanScreenUI(nextActive);
    if (nextActive && !document.fullscreenElement && document.documentElement.requestFullscreen) {
      document.documentElement.requestFullscreen().catch(() => {});
    } else if (!nextActive && document.fullscreenElement && document.exitFullscreen) {
      document.exitFullscreen().catch(() => {});
    }
  }

  function startHealthMonitor() {
    if (state.healthPollTimerId !== null) window.clearInterval(state.healthPollTimerId);
    state.healthPollTimerId = window.setInterval(() => {
      if (!document.hidden) {
        checkServerHealth();
      }
    }, HEALTH_POLL_INTERVAL_MS);
  }

  async function bootstrap() {
    setConnectionState("connecting", "Conectando…");
    document.body.classList.toggle("is-tab-hidden", Boolean(document.hidden));

    const [, mgSettled] = await Promise.allSettled([
      checkServerHealth(),
      fetch("/api/macro-genres"),
    ]);

    if (mgSettled.status === "fulfilled" && mgSettled.value.ok) {
      try {
        const mgData = await mgSettled.value.json();
        state.macroGenres = mgData.items || [];
      } catch (_) {}
    }

    await Promise.allSettled([loadEqProfiles(), refreshCatalog()]);
    startHealthMonitor();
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

  function resumeAudioGraphIfNeeded() {
    if (state.audioCtx && state.audioCtx.state === "suspended") {
      state.audioCtx.resume().catch(() => {});
    }
  }

  function commitAudioSeek(targetSec, syncUi = true) {
    const dur = el.audio.duration;
    const clampedTarget = Number.isFinite(dur) && dur > 0 ? clamp(targetSec, 0, Math.max(0, dur - 0.05)) : Math.max(0, targetSec);
    try {
      el.audio.currentTime = clampedTarget;
    } catch (_) {}
    state.lastSeekCommitMs = performance.now();
    resumeAudioGraphIfNeeded();
    if (syncUi) {
      el.timeCurrent.textContent = formatTime(clampedTarget);
      if (Number.isFinite(dur) && dur > 0 && !state.isScrubbing) {
        el.progressSlider.value = String(Math.round((clampedTarget / dur) * 1000));
      }
      syncLyricsAtTime(clampedTarget, true);
      updateTransitionWindow();
    }
  }

  el.audio.addEventListener("loadedmetadata", () => {
    if (Number.isFinite(el.audio.duration) && el.audio.duration > 0) {
      el.timeTotal.textContent = formatTime(el.audio.duration);
    }
  });

  el.audio.addEventListener("play", () => {
    el.btnPlay.textContent = "⏸";
    resumeAudioGraphIfNeeded();
    if (state.sessionPlayStartPerf === null) {
      state.sessionPlayStartPerf = performance.now();
    }
    startVisualizerLoop();
  });

  el.audio.addEventListener("playing", () => {
    el.btnPlay.textContent = "⏸";
    resumeAudioGraphIfNeeded();
    startVisualizerLoop();
  });

  el.audio.addEventListener("seeked", () => {
    if (!el.audio.paused) {
      resumeAudioGraphIfNeeded();
      startVisualizerLoop();
    }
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
    if (state.isScrubbing) return;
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

  function finishScrubbing() {
    if (!state.isScrubbing) return;
    if (state.pendingSeekTimer !== null) {
      window.clearTimeout(state.pendingSeekTimer);
      state.pendingSeekTimer = null;
    }
    state.isScrubbing = false;
  }

  el.progressSlider.addEventListener("pointerdown", () => {
    state.isScrubbing = true;
  });

  window.addEventListener("pointerup", finishScrubbing);
  window.addEventListener("pointercancel", finishScrubbing);

  el.progressSlider.addEventListener("input", () => {
    const dur = el.audio.duration;
    if (!Number.isFinite(dur) || dur <= 0) return;
    state.isScrubbing = true;
    const target = (Number(el.progressSlider.value) / 1000) * dur;
    el.timeCurrent.textContent = formatTime(target);
    syncLyricsAtTime(target, true);

    const elapsed = performance.now() - state.lastSeekCommitMs;
    if (elapsed >= SEEK_THROTTLE_MS) {
      commitAudioSeek(target, false);
    } else {
      if (state.pendingSeekTimer !== null) window.clearTimeout(state.pendingSeekTimer);
      state.pendingSeekTimer = window.setTimeout(() => {
        state.pendingSeekTimer = null;
        if (Number.isFinite(el.audio.duration) && el.audio.duration > 0) {
          const latestTarget = (Number(el.progressSlider.value) / 1000) * el.audio.duration;
          commitAudioSeek(latestTarget, false);
        }
      }, SEEK_THROTTLE_MS);
    }
  });

  el.progressSlider.addEventListener("change", () => {
    if (state.pendingSeekTimer !== null) {
      window.clearTimeout(state.pendingSeekTimer);
      state.pendingSeekTimer = null;
    }
    state.isScrubbing = false;
    const dur = el.audio.duration;
    if (Number.isFinite(dur) && dur > 0) {
      const target = (Number(el.progressSlider.value) / 1000) * dur;
      commitAudioSeek(target, true);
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
          renderCurrentTrackUI(curTrack, false);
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

  document.addEventListener("fullscreenchange", () => {
    syncCleanScreenUI(Boolean(document.fullscreenElement));
  });

  document.addEventListener("visibilitychange", () => {
    const hidden = Boolean(document.hidden);
    document.body.classList.toggle("is-tab-hidden", hidden);
    if (hidden) {
      stopVisualizerLoop();
    } else {
      startVisualizerLoop();
      checkServerHealth();
    }
  });

  window.addEventListener("online", () => {
    checkServerHealth();
  });

  window.addEventListener("offline", () => {
    checkServerHealth();
  });

  document.addEventListener("keydown", (evt) => {
    if (evt.target && ["INPUT", "SELECT", "TEXTAREA"].includes(evt.target.tagName)) return;
    if (evt.code === "Space") {
      evt.preventDefault();
      el.btnPlay.click();
    } else if (evt.code === "ArrowRight") {
      commitAudioSeek((el.audio.currentTime || 0) + 5, true);
    } else if (evt.code === "ArrowLeft") {
      commitAudioSeek((el.audio.currentTime || 0) - 5, true);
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
