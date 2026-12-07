(() => {
  "use strict";

  const DEFAULT_WAVEFORM_BINS = 240;
  const DEFAULT_VOCAL_CURVE = [[0.0, 1.0], [0.5, 1.0], [1.0, 1.0]];
  const SYNC_RATE_MIN = 0.88;
  const SYNC_RATE_MAX = 1.12;
  const BPM_HALF_DOUBLE_TOLERANCE = 0.08;
  const PREVIEW_LEAD_SEC = 3.0;
  const PREVIEW_POST_SEC = 3.0;

  const FALLBACK_PRESETS = {
    late_vocal_cut: {
      label: "Corte tardío de voz",
      curve_type: "equal_power",
      deck_a: [[0.0, 1.0], [0.7, 1.0], [0.85, 0.55], [1.0, 0.0]],
      deck_b: [[0.0, 0.0], [0.25, 0.55], [0.65, 0.85], [1.0, 1.0]],
    },
    equal_power: {
      label: "Mezcla suave",
      curve_type: "equal_power",
      deck_a: [[0.0, 1.0], [0.33, 0.87], [0.67, 0.5], [1.0, 0.0]],
      deck_b: [[0.0, 0.0], [0.33, 0.5], [0.67, 0.87], [1.0, 1.0]],
    },
    drop_swap: {
      label: "Corte rápido / Drop",
      curve_type: "fast_cut",
      deck_a: [[0.0, 1.0], [0.55, 1.0], [0.68, 0.15], [1.0, 0.0]],
      deck_b: [[0.0, 0.0], [0.5, 0.25], [0.65, 1.0], [1.0, 1.0]],
    },
    smooth_in: {
      label: "Entrada progresiva B",
      curve_type: "linear",
      deck_a: [[0.0, 1.0], [0.55, 0.92], [0.82, 0.45], [1.0, 0.0]],
      deck_b: [[0.0, 0.0], [0.35, 0.45], [0.75, 0.9], [1.0, 1.0]],
    },
  };

  const mixAudioA = document.getElementById("mix-audio-a");
  const mixAudioB = document.getElementById("mix-audio-b");

  const el = {
    btnMixStudio: document.getElementById("btn-mix-studio"),
    btnMixBack: document.getElementById("btn-mix-back"),
    mixView: document.getElementById("mix-studio-view"),
    stageGrid: document.getElementById("stage-grid"),
    zoneControls: document.getElementById("zone-controls"),
    libraryDrawer: document.getElementById("library-drawer"),
    wrappedDrawer: document.getElementById("wrapped-drawer"),
    settingsPopover: document.getElementById("settings-popover"),
    statusMsg: document.getElementById("mix-status-msg"),

    // Deck A
    aCover: document.getElementById("mix-a-cover"),
    aCoverFallback: document.getElementById("mix-a-cover-fallback"),
    aTitle: document.getElementById("mix-a-title"),
    aArtist: document.getElementById("mix-a-artist"),
    aHarmonic: document.getElementById("mix-a-harmonic"),
    aLufs: document.getElementById("mix-a-lufs"),
    aLang: document.getElementById("mix-a-lang"),
    aGenres: document.getElementById("mix-a-genres"),
    aWaveform: document.getElementById("mix-a-waveform"),
    aPlay: document.getElementById("mix-a-play"),
    aTime: document.getElementById("mix-a-time"),
    aMarkOut: document.getElementById("mix-a-mark-out"),
    aOutInput: document.getElementById("mix-a-out-input"),

    // Deck B
    bCover: document.getElementById("mix-b-cover"),
    bCoverFallback: document.getElementById("mix-b-cover-fallback"),
    bTitle: document.getElementById("mix-b-title"),
    bArtist: document.getElementById("mix-b-artist"),
    bHarmonic: document.getElementById("mix-b-harmonic"),
    bLufs: document.getElementById("mix-b-lufs"),
    bLang: document.getElementById("mix-b-lang"),
    bGenres: document.getElementById("mix-b-genres"),
    bWaveform: document.getElementById("mix-b-waveform"),
    bPlay: document.getElementById("mix-b-play"),
    bTime: document.getElementById("mix-b-time"),
    bMarkIn: document.getElementById("mix-b-mark-in"),
    bInInput: document.getElementById("mix-b-in-input"),
    bSyncBtn: document.getElementById("mix-b-sync-btn"),
    bRateBadge: document.getElementById("mix-b-rate-badge"),
    bRateReset: document.getElementById("mix-b-rate-reset"),

    // Mixer Core
    compatBadge: document.getElementById("mix-compat-badge"),
    compatReason: document.getElementById("mix-compat-reason"),
    crossfader: document.getElementById("mix-crossfader"),
    crossfaderVal: document.getElementById("mix-crossfader-val"),
    monitorBadge: document.getElementById("mix-monitor-badge"),
    eqALow: document.getElementById("mix-eq-a-low"),
    eqAMid: document.getElementById("mix-eq-a-mid"),
    eqAHigh: document.getElementById("mix-eq-a-high"),
    eqALowVal: document.getElementById("mix-eq-a-low-val"),
    eqAMidVal: document.getElementById("mix-eq-a-mid-val"),
    eqAHighVal: document.getElementById("mix-eq-a-high-val"),
    eqAReset: document.getElementById("mix-eq-a-reset"),
    eqBLow: document.getElementById("mix-eq-b-low"),
    eqBMid: document.getElementById("mix-eq-b-mid"),
    eqBHigh: document.getElementById("mix-eq-b-high"),
    eqBLowVal: document.getElementById("mix-eq-b-low-val"),
    eqBMidVal: document.getElementById("mix-eq-b-mid-val"),
    eqBHighVal: document.getElementById("mix-eq-b-high-val"),
    eqBReset: document.getElementById("mix-eq-b-reset"),
    bassSwapBtn: document.getElementById("mix-bass-swap"),
    btnPreview: document.getElementById("mix-btn-preview"),
    notesInput: document.getElementById("mix-notes-input"),
    btnSave: document.getElementById("mix-btn-save"),

    // Editor Visual (Fase 5B + Fase 9)
    visualPanel: document.getElementById("mix-visual-panel"),
    visualCanvas: document.getElementById("mix-visual-canvas"),
    layerGroup: document.getElementById("mix-layer-group"),
    layerVolume: document.getElementById("mix-layer-volume"),
    layerVocal: document.getElementById("mix-layer-vocal"),
    btnRemovePoint: document.getElementById("mix-btn-remove-point"),
    pointsBadge: document.getElementById("mix-points-badge"),
    btnDeleteSaved: document.getElementById("mix-btn-delete-saved"),
    barsGroup: document.getElementById("mix-bars-group"),
    barsDuration: document.getElementById("mix-bars-duration"),
    presetsGroup: document.getElementById("mix-presets-group"),
    presetCustomBadge: document.getElementById("mix-preset-custom-badge"),
    visualOutReadout: document.getElementById("mix-visual-out-readout"),
    visualInReadout: document.getElementById("mix-visual-in-readout"),
    nudgeABeatMinus: document.getElementById("mix-nudge-a-beat-minus"),
    nudgeAHalfMinus: document.getElementById("mix-nudge-a-half-minus"),
    nudgeAHalfPlus: document.getElementById("mix-nudge-a-half-plus"),
    nudgeABeatPlus: document.getElementById("mix-nudge-a-beat-plus"),
    nudgeBBeatMinus: document.getElementById("mix-nudge-b-beat-minus"),
    nudgeBHalfMinus: document.getElementById("mix-nudge-b-half-minus"),
    nudgeBHalfPlus: document.getElementById("mix-nudge-b-half-plus"),
    nudgeBBeatPlus: document.getElementById("mix-nudge-b-beat-plus"),

    // Bottom panel
    tabCatalog: document.getElementById("mix-tab-catalog"),
    tabTransitions: document.getElementById("mix-tab-transitions"),
    tabSetlist: document.getElementById("mix-tab-setlist"),
    panelCatalog: document.getElementById("mix-panel-catalog"),
    panelTransitions: document.getElementById("mix-panel-transitions"),
    panelSetlist: document.getElementById("mix-panel-setlist"),
    catalogSearch: document.getElementById("mix-catalog-search"),
    catalogGenre: document.getElementById("mix-catalog-genre"),
    catalogCamelot: document.getElementById("mix-catalog-camelot"),
    catalogLanguage: document.getElementById("mix-catalog-language"),
    sortCompat: document.getElementById("mix-sort-compat"),
    catalogCount: document.getElementById("mix-catalog-count"),
    catalogList: document.getElementById("mix-catalog-list"),
    transitionsList: document.getElementById("mix-transitions-list"),
  };

  if (!el.mixView || !mixAudioA || !mixAudioB) {
    return;
  }

  const mixState = {
    open: false,
    bottomTab: "catalog",
    tracks: [],
    genres: [],
    camelotKeys: [],
    compatibleByTrackId: new Map(),
    waveformCache: new Map(),
    vocalCache: new Map(),
    transitions: [],
    savedTransitionForDeckA: null,
    crossfaderPos: 0.0,
    monitorMode: "idle", // idle | solo_A | solo_B | crossfader | curves
    curveType: "equal_power",
    crossfadeSec: 8,
    overlapBars: 4,
    transitionPreset: "equal_power",
    activeLayer: "volume", // volume | vocal
    presetsLoaded: false,
    presets: FALLBACK_PRESETS,
    deckACurve: FALLBACK_PRESETS.equal_power.deck_a.map((p) => [...p]),
    deckBCurve: FALLBACK_PRESETS.equal_power.deck_b.map((p) => [...p]),
    deckAVocalCurve: DEFAULT_VOCAL_CURVE.map((p) => [...p]),
    deckBVocalCurve: DEFAULT_VOCAL_CURVE.map((p) => [...p]),
    visualEditor: null,
    bassSwap: false,
    bpmSync: false,
    deckBRate: 1.0,
    outPointSec: 0.0,
    inPointSec: 0.0,
    currentCompatibility: null,
    savingTransition: false,
    lastSavedSnapshot: null,
    saveBtnTimer: null,
    audioCtx: null,
    masterGain: null,
    waveformRafId: null,
    preview: {
      active: false,
      phase: "idle",
      rafId: null,
      fadeStartPerf: 0,
      postStartPerf: 0,
      bStarted: false,
      leadStartSec: 0,
      outSec: 0,
      inSec: 0,
      durationSec: 8,
    },
    decks: {
      A: {
        id: "A",
        audio: mixAudioA,
        track: null,
        peaks: null,
        vocalBins: null,
        vocalSource: null,
        eq: { low: 0, mid: 0, high: 0 },
        nodes: null,
      },
      B: {
        id: "B",
        audio: mixAudioB,
        track: null,
        peaks: null,
        vocalBins: null,
        vocalSource: null,
        eq: { low: 0, mid: 0, high: 0 },
        nodes: null,
      },
    },
  };

  function clamp(val, min, max) {
    return Math.max(min, Math.min(max, val));
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatTime(sec) {
    if (!Number.isFinite(sec) || sec < 0) return "0:00";
    const total = Math.floor(sec);
    const m = Math.floor(total / 60);
    const s = total % 60;
    return `${m}:${String(s).padStart(2, "0")}`;
  }

  function setStatus(msg) {
    if (el.statusMsg) {
      el.statusMsg.textContent = msg;
    }
  }

  function getRealGenres(track) {
    if (!track) return [];
    const raw = Array.isArray(track.genre_items) && track.genre_items.length
      ? track.genre_items.map((g) => g.genre_name)
      : (Array.isArray(track.genres) ? track.genres : []);
    const out = [];
    const seen = new Set();
    for (const g of raw) {
      const txt = String(g || "").trim();
      if (!txt || txt.toLowerCase() === "otro") continue;
      const low = txt.toLowerCase();
      if (!seen.has(low)) {
        seen.add(low);
        out.push(txt);
      }
    }
    return out;
  }

  function getTrackDurationSec(deck) {
    if (deck.audio && Number.isFinite(deck.audio.duration) && deck.audio.duration > 0) {
      return deck.audio.duration;
    }
    if (deck.track && deck.track.duration_ms) {
      return Number(deck.track.duration_ms) / 1000.0;
    }
    return 0;
  }

  function getLufsLinearGain(track) {
    const lufsEnabled = window.DJUTA_PLAYER && typeof window.DJUTA_PLAYER.isLufsNormEnabled === "function"
      ? window.DJUTA_PLAYER.isLufsNormEnabled()
      : true;
    const gainObj = track && track.audio && track.audio.gain ? track.audio.gain : null;
    if (!gainObj) return 1.0;
    if (!lufsEnabled) {
      const eqDb = Number(gainObj.eq_preamp_db || 0);
      return Number.isFinite(eqDb) ? Math.pow(10, eqDb / 20) : 1.0;
    }
    const dbVal = Number(gainObj.applied_gain_db);
    if (Number.isFinite(dbVal)) {
      return Math.pow(10, dbVal / 20);
    }
    return Number(gainObj.linear_gain || 1.0);
  }

  function computeCrossfadeGains(x, curveType) {
    const t = clamp(Number(x) || 0, 0, 1);
    if (curveType === "linear") {
      return { gainA: 1.0 - t, gainB: t };
    }
    if (curveType === "fast_cut") {
      const fastT = clamp((t - 0.35) / 0.30, 0, 1);
      const angle = fastT * (Math.PI * 0.5);
      return { gainA: Math.cos(angle), gainB: Math.sin(angle) };
    }
    const angle = t * (Math.PI * 0.5);
    return { gainA: Math.cos(angle), gainB: Math.sin(angle) };
  }

  function createMidSideVocalProcessor(ctx) {
    const input = ctx.createGain();
    input.gain.value = 1.0;
    input.channelCount = 2;
    input.channelCountMode = "explicit";
    input.channelInterpretation = "speakers";

    const splitter = ctx.createChannelSplitter(2);
    const lToMid = ctx.createGain();
    lToMid.gain.value = 0.5;
    const rToMid = ctx.createGain();
    rToMid.gain.value = 0.5;
    const midSum = ctx.createGain();
    midSum.gain.value = 1.0;

    const lToSide = ctx.createGain();
    lToSide.gain.value = 0.5;
    const rToSide = ctx.createGain();
    rToSide.gain.value = -0.5;
    const sideSum = ctx.createGain();
    sideSum.gain.value = 1.0;

    const vocalMidLow = ctx.createBiquadFilter();
    vocalMidLow.type = "peaking";
    vocalMidLow.frequency.value = 750;
    vocalMidLow.Q.value = 1.0;
    vocalMidLow.gain.value = 0.0;

    const vocalMidHigh = ctx.createBiquadFilter();
    vocalMidHigh.type = "peaking";
    vocalMidHigh.frequency.value = 2100;
    vocalMidHigh.Q.value = 1.1;
    vocalMidHigh.gain.value = 0.0;

    const sideInvert = ctx.createGain();
    sideInvert.gain.value = -1.0;

    const merger = ctx.createChannelMerger(2);

    input.connect(splitter);
    splitter.connect(lToMid, 0);
    splitter.connect(rToMid, 1);
    lToMid.connect(midSum);
    rToMid.connect(midSum);

    splitter.connect(lToSide, 0);
    splitter.connect(rToSide, 1);
    lToSide.connect(sideSum);
    rToSide.connect(sideSum);

    midSum.connect(vocalMidLow);
    vocalMidLow.connect(vocalMidHigh);

    vocalMidHigh.connect(merger, 0, 0);
    sideSum.connect(merger, 0, 0);
    vocalMidHigh.connect(merger, 0, 1);
    sideSum.connect(sideInvert);
    sideInvert.connect(merger, 0, 1);

    return { input, output: merger, vocalMidLow, vocalMidHigh };
  }

  function vocalFactorToDb(vocalFactor) {
    const val = Number(vocalFactor);
    const f = clamp(Number.isFinite(val) ? val : 1.0, 0.0, 1.0);
    return (f - 1.0) * 26.0;
  }

  function ensureMixAudioGraph() {
    if (mixState.audioCtx) return;
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;

    const ctx = new AudioCtx();
    const masterGain = ctx.createGain();
    const baseVol = window.DJUTA_PLAYER && typeof window.DJUTA_PLAYER.getVolume === "function"
      ? window.DJUTA_PLAYER.getVolume()
      : 0.9;
    masterGain.gain.setValueAtTime(clamp(Number(baseVol), 0, 1.5), ctx.currentTime);
    masterGain.connect(ctx.destination);

    mixState.audioCtx = ctx;
    mixState.masterGain = masterGain;

    for (const id of ["A", "B"]) {
      const deck = mixState.decks[id];
      const source = ctx.createMediaElementSource(deck.audio);

      const low = ctx.createBiquadFilter();
      low.type = "lowshelf";
      low.frequency.value = 220;

      const mid = ctx.createBiquadFilter();
      mid.type = "peaking";
      mid.frequency.value = 1000;
      mid.Q.value = 0.9;

      const high = ctx.createBiquadFilter();
      high.type = "highshelf";
      high.frequency.value = 3600;

      const vocalProc = createMidSideVocalProcessor(ctx);
      const lufsGain = ctx.createGain();
      const fadeGain = ctx.createGain();

      source.connect(low);
      low.connect(mid);
      mid.connect(high);
      high.connect(vocalProc.input);
      vocalProc.output.connect(lufsGain);
      lufsGain.connect(fadeGain);
      fadeGain.connect(masterGain);

      deck.nodes = { source, low, mid, high, vocalProc, lufsGain, fadeGain };
    }

    applyMixerParams(true);
  }

  function resumeMixAudioCtx() {
    if (mixState.audioCtx && mixState.audioCtx.state === "suspended") {
      mixState.audioCtx.resume().catch(() => {});
    }
  }

  function getVisualApi() {
    return window.DjutaVisualTransitionEditor || null;
  }

  function cloneCurvePoints(curve) {
    const api = getVisualApi();
    if (api && typeof api.cloneCurve === "function") {
      return api.cloneCurve(curve);
    }
    if (!Array.isArray(curve) || curve.length < 2) {
      return [[0.0, 1.0], [0.33, 0.87], [0.67, 0.5], [1.0, 0.0]];
    }
    return curve.map((pt) => [clamp(Number(pt[0]) || 0, 0, 1), clamp(Number(pt[1]) || 0, 0, 1)]);
  }

  function evaluateCurveGain(curve, t) {
    const api = getVisualApi();
    if (api && typeof api.evaluateCurveGain === "function") {
      return api.evaluateCurveGain(curve, t);
    }
    return 1.0;
  }

  function computeBarsDurationSec(bpm, bars) {
    const api = getVisualApi();
    if (api && typeof api.barsToSeconds === "function") {
      return api.barsToSeconds(bpm, bars);
    }
    const b = Number(bars);
    const tempo = Number(bpm);
    if (!Number.isFinite(b) || b <= 0 || !Number.isFinite(tempo) || tempo <= 0) return 8.0;
    return Number(clamp((60.0 / tempo) * 4.0 * b, 0.5, 60.0).toFixed(2));
  }

  function updateMonitorIndicator(overrideText = null) {
    if (!el.monitorBadge) return;
    el.monitorBadge.classList.remove("is-solo-a", "is-solo-b", "is-curves");
    if (overrideText) {
      el.monitorBadge.textContent = overrideText;
      return;
    }
    if (mixState.monitorMode === "solo_A") {
      el.monitorBadge.classList.add("is-solo-a");
      el.monitorBadge.textContent = "Escuchando Deck A";
    } else if (mixState.monitorMode === "solo_B") {
      el.monitorBadge.classList.add("is-solo-b");
      el.monitorBadge.textContent = "Escuchando Deck B";
    } else if (mixState.monitorMode === "curves") {
      el.monitorBadge.classList.add("is-curves");
      el.monitorBadge.textContent = "Curvas visuales (A → B)";
    } else if (mixState.monitorMode === "crossfader") {
      el.monitorBadge.textContent = "Mezcla manual";
    } else {
      el.monitorBadge.textContent = "En espera";
    }
  }

  function cloneVocalCurvePoints(curve) {
    if (!Array.isArray(curve) || curve.length < 3) {
      return DEFAULT_VOCAL_CURVE.map((pt) => [pt[0], pt[1]]);
    }
    return cloneCurvePoints(curve);
  }

  function applyAudioGraphGains(
    gainA,
    gainB,
    bassOffsetA,
    bassOffsetB,
    immediate = false,
    vocalFactorA = 1.0,
    vocalFactorB = 1.0
  ) {
    const baseVol = window.DJUTA_PLAYER && typeof window.DJUTA_PLAYER.getVolume === "function"
      ? window.DJUTA_PLAYER.getVolume()
      : 0.9;

    if (mixState.audioCtx && mixState.masterGain) {
      const now = mixState.audioCtx.currentTime;
      if (immediate) {
        mixState.masterGain.gain.setValueAtTime(clamp(Number(baseVol), 0, 1.5), now);
      } else {
        mixState.masterGain.gain.setTargetAtTime(clamp(Number(baseVol), 0, 1.5), now, 0.02);
      }

      const applyDeck = (deck, fadeVal, bassOffset, vocalFactor) => {
        if (!deck.nodes) return;
        const lufsLin = clamp(getLufsLinearGain(deck.track), 0, 2.5);
        const lowDb = clamp(deck.eq.low + bassOffset, -30, 12);
        const midDb = clamp(deck.eq.mid, -24, 12);
        const highDb = clamp(deck.eq.high, -24, 12);
        const vocalDb = vocalFactorToDb(vocalFactor);

        if (immediate) {
          deck.nodes.lufsGain.gain.setValueAtTime(lufsLin, now);
          deck.nodes.fadeGain.gain.setValueAtTime(fadeVal, now);
          deck.nodes.low.gain.setValueAtTime(lowDb, now);
          deck.nodes.mid.gain.setValueAtTime(midDb, now);
          deck.nodes.high.gain.setValueAtTime(highDb, now);
          if (deck.nodes.vocalProc) {
            deck.nodes.vocalProc.vocalMidLow.gain.setValueAtTime(vocalDb, now);
            deck.nodes.vocalProc.vocalMidHigh.gain.setValueAtTime(vocalDb, now);
          }
        } else {
          deck.nodes.lufsGain.gain.setTargetAtTime(lufsLin, now, 0.015);
          deck.nodes.fadeGain.gain.setTargetAtTime(fadeVal, now, 0.015);
          deck.nodes.low.gain.setTargetAtTime(lowDb, now, 0.015);
          deck.nodes.mid.gain.setTargetAtTime(midDb, now, 0.015);
          deck.nodes.high.gain.setTargetAtTime(highDb, now, 0.015);
          if (deck.nodes.vocalProc) {
            deck.nodes.vocalProc.vocalMidLow.gain.setTargetAtTime(vocalDb, now, 0.02);
            deck.nodes.vocalProc.vocalMidHigh.gain.setTargetAtTime(vocalDb, now, 0.02);
          }
        }
        deck.audio.volume = 1.0;
      };

      applyDeck(mixState.decks.A, gainA, bassOffsetA, vocalFactorA);
      applyDeck(mixState.decks.B, gainB, bassOffsetB, vocalFactorB);
      return;
    }

    mixState.decks.A.audio.volume = clamp(baseVol * gainA, 0, 1);
    mixState.decks.B.audio.volume = clamp(baseVol * gainB, 0, 1);
  }

  function applyMixerParams(immediate = false) {
    let x = clamp(mixState.crossfaderPos, 0, 1);
    let gainA;
    let gainB;
    let bassOffsetA = 0;
    let bassOffsetB = 0;

    if (mixState.monitorMode === "solo_A") {
      x = 0.0;
      gainA = 1.0;
      gainB = 0.0;
    } else if (mixState.monitorMode === "solo_B") {
      x = 1.0;
      gainA = 0.0;
      gainB = 1.0;
    } else {
      ({ gainA, gainB } = computeCrossfadeGains(x, mixState.curveType));
      if (mixState.bassSwap) {
        const cutA = clamp((x - 0.15) / 0.55, 0, 1);
        const liftB = clamp((x - 0.30) / 0.55, 0, 1);
        bassOffsetA = -18.0 * cutA;
        bassOffsetB = -18.0 * (1.0 - liftB);
      }
    }

    if (el.crossfaderVal) {
      el.crossfaderVal.textContent = `${Math.round((1 - x) * 100)}% A · ${Math.round(x * 100)}% B`;
    }
    updateMonitorIndicator();
    applyAudioGraphGains(gainA, gainB, bassOffsetA, bassOffsetB, immediate);
  }

  function applyDirectedCurveGains(
    fromDeckId,
    toDeckId,
    outGain,
    inGain,
    progressT,
    bassSwapEnabled = mixState.bassSwap,
    immediate = false,
    outVocal = 1.0,
    inVocal = 1.0
  ) {
    const safeOut = clamp(Number(outGain) || 0, 0, 1);
    const safeIn = clamp(Number(inGain) || 0, 0, 1);
    const t = clamp(Number(progressT) || 0, 0, 1);

    let bassOut = 0;
    let bassIn = 0;
    if (bassSwapEnabled) {
      const cutOut = clamp((t - 0.15) / 0.55, 0, 1);
      const liftIn = clamp((t - 0.30) / 0.55, 0, 1);
      bassOut = -18.0 * cutOut;
      bassIn = -18.0 * (1.0 - liftIn);
    }

    const gainA = fromDeckId === "A" ? safeOut : safeIn;
    const gainB = fromDeckId === "A" ? safeIn : safeOut;
    const bassA = fromDeckId === "A" ? bassOut : bassIn;
    const bassB = fromDeckId === "A" ? bassIn : bassOut;
    const vocalA = fromDeckId === "A" ? outVocal : inVocal;
    const vocalB = fromDeckId === "A" ? inVocal : outVocal;

    if (el.crossfaderVal) {
      el.crossfaderVal.textContent = `A ${Math.round(gainA * 100)}% · B ${Math.round(gainB * 100)}%`;
    }
    if (el.crossfader) {
      const cfVal = fromDeckId === "A" ? t : (1.0 - t);
      el.crossfader.value = String(Math.round(clamp(cfVal, 0, 1) * 100));
    }
    mixState.monitorMode = "curves";
    updateMonitorIndicator(`Auto-Mix (${fromDeckId} → ${toDeckId})`);
    applyAudioGraphGains(gainA, gainB, bassA, bassB, immediate, vocalA, vocalB);
  }

  function setSingleDeckSolo(deckId) {
    const isA = deckId === "A";
    mixState.monitorMode = isA ? "solo_A" : "solo_B";
    setCrossfader(isA ? 0.0 : 1.0, { keepMonitorMode: true });
  }

  function applyCurveMixerGains(
    gainA,
    gainB,
    progressT,
    immediate = false,
    vocalA = 1.0,
    vocalB = 1.0
  ) {
    const safeA = clamp(Number(gainA) || 0, 0, 1);
    const safeB = clamp(Number(gainB) || 0, 0, 1);
    const t = clamp(Number(progressT) || 0, 0, 1);

    let bassOffsetA = 0;
    let bassOffsetB = 0;
    if (mixState.bassSwap) {
      const cutA = clamp((t - 0.15) / 0.55, 0, 1);
      const liftB = clamp((t - 0.30) / 0.55, 0, 1);
      bassOffsetA = -18.0 * cutA;
      bassOffsetB = -18.0 * (1.0 - liftB);
    }

    if (el.crossfaderVal) {
      el.crossfaderVal.textContent = `A ${Math.round(safeA * 100)}% · B ${Math.round(safeB * 100)}%`;
    }
    mixState.monitorMode = "curves";
    updateMonitorIndicator();
    applyAudioGraphGains(safeA, safeB, bassOffsetA, bassOffsetB, immediate, vocalA, vocalB);
  }

  function applyPlaybackRate(audioEl, rate) {
    const safeRate = clamp(Number(rate) || 1.0, SYNC_RATE_MIN, SYNC_RATE_MAX);
    try {
      audioEl.preservesPitch = true;
      audioEl.mozPreservesPitch = true;
      audioEl.webkitPreservesPitch = true;
      audioEl.playbackRate = safeRate;
    } catch (_) {}
    return safeRate;
  }

  function computeSyncRateBetweenTracks(refTrack, targetTrack) {
    const bpmA = refTrack && refTrack.audio_features ? Number(refTrack.audio_features.bpm) : 0;
    const bpmB = targetTrack && targetTrack.audio_features ? Number(targetTrack.audio_features.bpm) : 0;
    if (!Number.isFinite(bpmA) || !Number.isFinite(bpmB) || bpmA <= 0 || bpmB <= 0) {
      return { rate: 1.0, effectiveBpmB: bpmB || null, relation: "unknown" };
    }

    const candidates = [{ rel: "direct", eff: bpmB, diff: Math.abs(bpmB - bpmA) / bpmA }];
    for (const [rel, eff] of [["double_time", bpmB * 2.0], ["half_time", bpmB * 0.5]]) {
      const diff = Math.abs(eff - bpmA) / bpmA;
      if (diff <= BPM_HALF_DOUBLE_TOLERANCE) {
        candidates.push({ rel, eff, diff });
      }
    }
    candidates.sort((c1, c2) => c1.diff - c2.diff);
    const best = candidates[0];
    const rate = clamp(bpmA / best.eff, SYNC_RATE_MIN, SYNC_RATE_MAX);
    return { rate: Number(rate.toFixed(4)), effectiveBpmB: best.eff, relation: best.rel };
  }

  function computeSyncRateForDecks() {
    return computeSyncRateBetweenTracks(mixState.decks.A.track, mixState.decks.B.track);
  }

  function applySyncRateToDeck(targetDeckId, referenceTrack, targetTrack, enabled) {
    const deck = mixState.decks[targetDeckId];
    if (!deck) return 1.0;
    if (!enabled || !referenceTrack || !targetTrack) {
      const rate = applyPlaybackRate(deck.audio, 1.0);
      if (targetDeckId === "B") {
        mixState.deckBRate = rate;
        updateDeckBRateUI();
      }
      return rate;
    }
    const res = computeSyncRateBetweenTracks(referenceTrack, targetTrack);
    const applied = applyPlaybackRate(deck.audio, res.rate);
    if (targetDeckId === "B") {
      mixState.deckBRate = applied;
      updateDeckBRateUI();
    }
    return applied;
  }

  function updateDeckBRateUI() {
    if (el.bSyncBtn) {
      el.bSyncBtn.classList.toggle("is-active", mixState.bpmSync);
      el.bSyncBtn.setAttribute("aria-pressed", mixState.bpmSync ? "true" : "false");
      el.bSyncBtn.textContent = mixState.bpmSync ? "✓ Sync BPM" : "Sync BPM";
    }
    if (el.bRateBadge) {
      const pct = (mixState.deckBRate - 1.0) * 100.0;
      const sign = pct > 0.05 ? "+" : "";
      el.bRateBadge.textContent = `${mixState.deckBRate.toFixed(2)}x (${sign}${pct.toFixed(1)}%)`;
    }
    syncSaveButtonState();
  }

  function refreshDeckBSyncRate() {
    if (mixState.bpmSync) {
      const res = computeSyncRateForDecks();
      mixState.deckBRate = applyPlaybackRate(mixState.decks.B.audio, res.rate);
    } else {
      mixState.deckBRate = applyPlaybackRate(mixState.decks.B.audio, 1.0);
    }
    updateDeckBRateUI();
    syncVisualEditor();
  }

  function renderDeckMetadata(deckId) {
    const deck = mixState.decks[deckId];
    const track = deck.track;
    const isA = deckId === "A";

    const coverEl = isA ? el.aCover : el.bCover;
    const fallbackEl = isA ? el.aCoverFallback : el.bCoverFallback;
    const titleEl = isA ? el.aTitle : el.bTitle;
    const artistEl = isA ? el.aArtist : el.bArtist;
    const harmEl = isA ? el.aHarmonic : el.bHarmonic;
    const lufsEl = isA ? el.aLufs : el.bLufs;
    const langEl = isA ? el.aLang : el.bLang;
    const genresEl = isA ? el.aGenres : el.bGenres;

    const langCodeMap = { es: "ES", en: "EN", pt: "PT", it: "IT", fr: "FR", ja: "JA", multi: "MULTI", instrumental: "INST" };

    if (!track) {
      if (titleEl) titleEl.textContent = isA ? "Sin pista en Deck A" : "Sin pista en Deck B";
      if (artistEl) artistEl.textContent = isA ? "Elige una pista del catálogo inferior" : "Elige una pista compatible abajo";
      if (harmEl) harmEl.textContent = "-- BPM · --";
      if (lufsEl) lufsEl.textContent = "-18 LUFS: --";
      if (langEl) {
        langEl.textContent = "";
        langEl.classList.add("hidden");
      }
      if (genresEl) genresEl.innerHTML = "";
      if (coverEl) coverEl.classList.add("hidden");
      if (fallbackEl) fallbackEl.classList.remove("hidden");
      updateDeckTimeReadout(deckId);
      drawDeckWaveform(deckId);
      return;
    }

    if (titleEl) titleEl.textContent = track.title || "Sin título";
    if (artistEl) artistEl.textContent = track.primary_artist || "Unknown Artist";

    const bpmTxt = track.audio_features && track.audio_features.bpm
      ? `${Math.round(Number(track.audio_features.bpm))} BPM`
      : "-- BPM";
    const camTxt = track.audio_features && track.audio_features.camelot_code
      ? track.audio_features.camelot_code
      : "--";
    if (harmEl) harmEl.textContent = `${bpmTxt} · ${camTxt}`;

    if (lufsEl) {
      const gainObj = track.audio && track.audio.gain ? track.audio.gain : null;
      if (gainObj && Number.isFinite(Number(gainObj.applied_gain_db))) {
        const db = Number(gainObj.applied_gain_db);
        const sign = db >= 0 ? "+" : "";
        lufsEl.textContent = `-18 LUFS: ${sign}${db.toFixed(1)} dB`;
      } else {
        lufsEl.textContent = "-18 LUFS: 0.0 dB";
      }
    }

    if (langEl) {
      const lCode = langCodeMap[String(track.language || "unknown").toLowerCase()] || "";
      if (lCode) {
        langEl.textContent = lCode;
        langEl.classList.remove("hidden");
      } else {
        langEl.textContent = "";
        langEl.classList.add("hidden");
      }
    }

    if (genresEl) {
      const realGenres = getRealGenres(track);
      if (realGenres.length) {
        genresEl.innerHTML = realGenres
          .map((g) => `<span class="lib-genre-tag">${escapeHtml(g)}</span>`)
          .join("");
      } else {
        genresEl.innerHTML = `<span class="lib-genre-tag lib-genre-tag-empty">Sin género</span>`;
      }
    }

    const pal = track.palette || {};
    if (coverEl && fallbackEl) {
      if (pal.url) {
        coverEl.src = pal.url;
        coverEl.classList.remove("hidden");
        fallbackEl.classList.add("hidden");
      } else {
        coverEl.classList.add("hidden");
        fallbackEl.classList.remove("hidden");
      }
    }
    updateDeckTimeReadout(deckId);
  }

  function updateDeckTimeReadout(deckId) {
    const deck = mixState.decks[deckId];
    const timeEl = deckId === "A" ? el.aTime : el.bTime;
    const playBtn = deckId === "A" ? el.aPlay : el.bPlay;
    if (timeEl) {
      const cur = deck.audio.currentTime || 0;
      const dur = getTrackDurationSec(deck);
      timeEl.textContent = `${formatTime(cur)} / ${formatTime(dur)}`;
    }
    if (playBtn) {
      playBtn.textContent = deck.audio.paused ? "▶" : "⏸";
    }
  }

  function syncDeckCanvasResolution(canvas, ctx) {
    const rect = canvas.getBoundingClientRect();
    const cssW = rect.width > 0 ? rect.width : (canvas.clientWidth || 480);
    const cssH = rect.height > 0 ? rect.height : (canvas.clientHeight || 52);
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const targetW = Math.max(1, Math.round(cssW * dpr));
    const targetH = Math.max(1, Math.round(cssH * dpr));
    if (canvas.width !== targetW || canvas.height !== targetH) {
      canvas.width = targetW;
      canvas.height = targetH;
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { w: cssW, h: cssH, dpr };
  }

  function drawDeckWaveform(deckId) {
    const deck = mixState.decks[deckId];
    const canvas = deckId === "A" ? el.aWaveform : el.bWaveform;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const { w, h } = syncDeckCanvasResolution(canvas, ctx);
    ctx.clearRect(0, 0, w, h);

    ctx.fillStyle = "rgba(18, 13, 21, 0.85)";
    ctx.fillRect(0, 0, w, h);

    const peaks = Array.isArray(deck.peaks) && deck.peaks.length
      ? deck.peaks
      : new Array(DEFAULT_WAVEFORM_BINS).fill(0.14);

    const dur = getTrackDurationSec(deck);
    const cur = deck.audio.currentTime || 0;
    const progress = dur > 0 ? clamp(cur / dur, 0, 1) : 0;

    // Zona sombreada de transición sobre la onda
    if (dur > 0 && mixState.crossfadeSec > 0) {
      if (deckId === "A") {
        const outFrac = clamp(mixState.outPointSec / dur, 0, 1);
        const endFrac = clamp((mixState.outPointSec + mixState.crossfadeSec) / dur, 0, 1);
        const x0 = outFrac * w;
        const x1 = endFrac * w;
        if (x1 > x0) {
          ctx.fillStyle = "rgba(212, 106, 126, 0.16)";
          ctx.fillRect(x0, 0, x1 - x0, h);
        }
      } else {
        const inFrac = clamp(mixState.inPointSec / dur, 0, 1);
        const endFrac = clamp((mixState.inPointSec + mixState.crossfadeSec) / dur, 0, 1);
        const x0 = inFrac * w;
        const x1 = endFrac * w;
        if (x1 > x0) {
          ctx.fillStyle = "rgba(74, 222, 128, 0.14)";
          ctx.fillRect(x0, 0, x1 - x0, h);
        }
      }
    }

    const n = peaks.length;
    const step = w / n;
    const barW = Math.max(1, step - 0.8);
    const midY = h * 0.5;
    const activeColor = deckId === "A" ? "#F472B6" : "#4ADE80";
    const idleColor = deck.track ? "rgba(245, 247, 250, 0.34)" : "rgba(245, 247, 250, 0.12)";

    // Bandas vocales detectadas (.lrc o DSP 300 Hz - 3.5 kHz, 0 VRAM)
    if (Array.isArray(deck.vocalBins) && deck.vocalBins.length > 0) {
      const vn = deck.vocalBins.length;
      const vStep = w / vn;
      for (let j = 0; j < vn; j++) {
        const val = Number(deck.vocalBins[j]) || 0;
        if (val > 0.30) {
          const alpha = 0.08 + clamp(val, 0, 1) * 0.16;
          ctx.fillStyle = `rgba(251, 191, 36, ${alpha.toFixed(3)})`;
          ctx.fillRect(j * vStep, 0, Math.max(1, vStep + 0.5), h);
          ctx.fillStyle = "rgba(251, 191, 36, 0.72)";
          ctx.fillRect(j * vStep, h - 3, Math.max(1, vStep + 0.5), 3);
        }
      }
    }

    for (let i = 0; i < n; i++) {
      const frac = i / n;
      const amp = clamp(Number(peaks[i]) || 0.08, 0.05, 1.0);
      const barH = Math.max(4, amp * (h - 14));
      ctx.fillStyle = frac <= progress ? activeColor : idleColor;
      ctx.fillRect(i * step, midY - barH * 0.5, barW, barH);
    }

    // Cabezal de reproducción
    if (deck.track && dur > 0) {
      const headX = progress * w;
      ctx.strokeStyle = "#FFFFFF";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(headX, 0);
      ctx.lineTo(headX, h);
      ctx.stroke();
    }

    // Marcador Out / In con pastilla sólida legible y márgenes seguros
    if (dur > 0) {
      const isA = deckId === "A";
      const cueSec = isA ? mixState.outPointSec : mixState.inPointSec;
      const cueX = clamp(cueSec / dur, 0, 1) * w;
      const markerStroke = isA ? "#FBBF24" : "#4ADE80";
      const markerText = isA ? "#FDE047" : "#86EFAC";
      const label = isA ? "OUT" : "IN";

      ctx.save();
      ctx.strokeStyle = markerStroke;
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(cueX, 0);
      ctx.lineTo(cueX, h);
      ctx.stroke();

      ctx.font = "700 10px system-ui, -apple-system, sans-serif";
      ctx.textBaseline = "middle";
      ctx.textAlign = "left";
      const textW = Math.ceil(ctx.measureText(label).width);
      const padX = 6;
      const pillH = 16;
      const pillW = textW + padX * 2;
      const marginTop = 5;
      const marginSide = 6;
      const preferRightX = cueX + 5;
      const rawPillX = (preferRightX + pillW <= w - marginSide)
        ? preferRightX
        : (cueX - pillW - 5);
      const pillX = clamp(rawPillX, marginSide, Math.max(marginSide, w - pillW - marginSide));
      const pillY = marginTop;
      const radius = 5;

      ctx.beginPath();
      if (typeof ctx.roundRect === "function") {
        ctx.roundRect(pillX, pillY, pillW, pillH, radius);
      } else {
        ctx.moveTo(pillX + radius, pillY);
        ctx.lineTo(pillX + pillW - radius, pillY);
        ctx.quadraticCurveTo(pillX + pillW, pillY, pillX + pillW, pillY + radius);
        ctx.lineTo(pillX + pillW, pillY + pillH - radius);
        ctx.quadraticCurveTo(pillX + pillW, pillY + pillH, pillX + pillW - radius, pillY + pillH);
        ctx.lineTo(pillX + radius, pillY + pillH);
        ctx.quadraticCurveTo(pillX, pillY + pillH, pillX, pillY + pillH - radius);
        ctx.lineTo(pillX, pillY + radius);
        ctx.quadraticCurveTo(pillX, pillY, pillX + radius, pillY);
        ctx.closePath();
      }
      ctx.fillStyle = "#140E16";
      ctx.fill();
      ctx.lineWidth = 1.4;
      ctx.strokeStyle = markerStroke;
      ctx.stroke();

      ctx.fillStyle = markerText;
      ctx.fillText(label, pillX + padX, pillY + pillH * 0.5 + 0.5);
      ctx.restore();
    }
  }

  function startWaveformLoopIfNeeded() {
    if (mixState.waveformRafId !== null) return;
    const anyPlaying = !mixState.decks.A.audio.paused || !mixState.decks.B.audio.paused;
    if (!anyPlaying || !mixState.open) return;

    const tick = () => {
      updateDeckTimeReadout("A");
      updateDeckTimeReadout("B");
      drawDeckWaveform("A");
      drawDeckWaveform("B");
      const stillPlaying = (!mixState.decks.A.audio.paused || !mixState.decks.B.audio.paused) && mixState.open;
      if (stillPlaying) {
        mixState.waveformRafId = window.requestAnimationFrame(tick);
      } else {
        mixState.waveformRafId = null;
      }
    };
    mixState.waveformRafId = window.requestAnimationFrame(tick);
  }

  async function fetchWaveformForDeck(deckId, trackId) {
    if (!trackId) return;
    if (mixState.waveformCache.has(trackId)) {
      const cached = mixState.waveformCache.get(trackId);
      if (mixState.decks[deckId].track && mixState.decks[deckId].track.track_id === trackId) {
        mixState.decks[deckId].peaks = cached;
        drawDeckWaveform(deckId);
        syncVisualEditor();
      }
      return;
    }

    try {
      const res = await fetch(`/api/mix/waveform/${trackId}`, { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      if (Array.isArray(data.peaks)) {
        mixState.waveformCache.set(trackId, data.peaks);
        if (mixState.decks[deckId].track && mixState.decks[deckId].track.track_id === trackId) {
          mixState.decks[deckId].peaks = data.peaks;
          drawDeckWaveform(deckId);
          syncVisualEditor();
        }
      }
    } catch (_) {}
  }

  function buildVocalBinsFromLrcLines(lines, durationSec, binCount = 240) {
    const bins = new Array(binCount).fill(0);
    if (!Array.isArray(lines) || !lines.length || !Number.isFinite(durationSec) || durationSec <= 0) {
      return bins;
    }
    const clean = [];
    for (const line of lines) {
      const t = Number(line.time_sec);
      const txt = String(line.text || "").trim();
      if (!Number.isFinite(t) || t < 0 || !txt || /^\[.*\]$/.test(txt) || /^[♪♫•·.\s-]+$/.test(txt)) continue;
      clean.push(t);
    }
    clean.sort((a, b) => a - b);
    for (let i = 0; i < clean.length; i++) {
      const startSec = clean[i];
      const nextSec = i + 1 < clean.length ? clean[i + 1] : Math.min(durationSec, startSec + 4.0);
      const endSec = Math.min(durationSec, startSec + Math.min(5.2, Math.max(1.2, (nextSec - startSec) * 0.92)));
      const b0 = clamp(Math.floor((startSec / durationSec) * binCount), 0, binCount - 1);
      const b1 = clamp(Math.ceil((endSec / durationSec) * binCount), b0 + 1, binCount);
      for (let b = b0; b < b1; b++) {
        bins[b] = 0.88;
      }
    }
    return bins;
  }

  function computeMidBandVocalBinsFromBuffer(audioBuffer, binCount = 240) {
    const bins = new Array(binCount).fill(0);
    if (!audioBuffer || !audioBuffer.length || !audioBuffer.sampleRate) return bins;
    const sr = audioBuffer.sampleRate;
    const len = audioBuffer.length;
    const ch0 = audioBuffer.getChannelData(0);
    const ch1 = audioBuffer.numberOfChannels > 1 ? audioBuffer.getChannelData(1) : ch0;

    // Bandpass RBJ biquad centrada en ~1050 Hz (banda vocal ~300 Hz - 3.5 kHz, 0 VRAM)
    const f0 = Math.min(1150, sr * 0.22);
    const w0 = (2 * Math.PI * f0) / sr;
    const Q = 0.68;
    const alpha = Math.sin(w0) / (2 * Q);
    const cosw0 = Math.cos(w0);
    const b0 = alpha;
    const b1 = 0;
    const b2 = -alpha;
    const a0 = 1 + alpha;
    const a1 = -2 * cosw0;
    const a2 = 1 - alpha;
    const nb0 = b0 / a0;
    const nb1 = b1 / a0;
    const nb2 = b2 / a0;
    const na1 = a1 / a0;
    const na2 = a2 / a0;

    const samplesPerBin = Math.max(1, Math.floor(len / binCount));
    const stride = Math.max(1, Math.floor(samplesPerBin / 160));
    let x1 = 0;
    let x2 = 0;
    let y1 = 0;
    let y2 = 0;
    const rawRms = new Array(binCount).fill(0);

    for (let b = 0; b < binCount; b++) {
      const start = b * samplesPerBin;
      const end = b === binCount - 1 ? len : Math.min(len, start + samplesPerBin);
      let sumSq = 0;
      let count = 0;
      for (let i = start; i < end; i += stride) {
        const midSample = 0.5 * (ch0[i] + ch1[i]);
        const y0 = nb0 * midSample + nb1 * x1 + nb2 * x2 - na1 * y1 - na2 * y2;
        x2 = x1;
        x1 = midSample;
        y2 = y1;
        y1 = y0;
        sumSq += y0 * y0;
        count++;
      }
      rawRms[b] = count > 0 ? Math.sqrt(sumSq / count) : 0;
    }

    const sorted = [...rawRms].sort((a, b) => a - b);
    const refLevel = Math.max(1e-5, sorted[Math.floor(sorted.length * 0.88)] || sorted[sorted.length - 1] || 1e-4);
    for (let b = 0; b < binCount; b++) {
      const norm = clamp(rawRms[b] / refLevel, 0, 1);
      bins[b] = norm >= 0.36 ? Number(norm.toFixed(3)) : Number((norm * 0.45).toFixed(3));
    }
    return bins;
  }

  async function fetchVocalActivityForDeck(deckId, track) {
    if (!track || !track.track_id) return;
    const trackId = Number(track.track_id);
    if (mixState.vocalCache.has(trackId)) {
      const cached = mixState.vocalCache.get(trackId);
      if (mixState.decks[deckId].track && Number(mixState.decks[deckId].track.track_id) === trackId) {
        mixState.decks[deckId].vocalBins = cached.bins;
        mixState.decks[deckId].vocalSource = cached.source;
        drawDeckWaveform(deckId);
        syncVisualEditor();
      }
      return;
    }

    const estDur = track.duration_ms ? Number(track.duration_ms) / 1000.0 : getTrackDurationSec(mixState.decks[deckId]);

    try {
      const lyrRes = await fetch(`/api/tracks/${trackId}/lyrics`, { cache: "no-store" });
      if (lyrRes.ok) {
        const lyrData = await lyrRes.json();
        if (lyrData && (lyrData.is_synced || lyrData.has_lrc) && Array.isArray(lyrData.lines) && lyrData.lines.length > 0 && estDur > 1) {
          const bins = buildVocalBinsFromLrcLines(lyrData.lines, estDur, 240);
          if (bins.some((v) => v > 0.3)) {
            const entry = { bins, source: "lrc" };
            mixState.vocalCache.set(trackId, entry);
            if (mixState.decks[deckId].track && Number(mixState.decks[deckId].track.track_id) === trackId) {
              mixState.decks[deckId].vocalBins = bins;
              mixState.decks[deckId].vocalSource = "lrc";
              drawDeckWaveform(deckId);
              syncVisualEditor();
            }
            return;
          }
        }
      }
    } catch (_) {}

    if (!track.audio || !track.audio.stream_url) return;
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;

    let tempCtx = null;
    try {
      const audioRes = await fetch(track.audio.stream_url, { cache: "force-cache" });
      if (!audioRes.ok) return;
      const arrBuf = await audioRes.arrayBuffer();
      if (!arrBuf || arrBuf.byteLength === 0 || arrBuf.byteLength > 85 * 1024 * 1024) return;
      const decodeCtx = mixState.audioCtx || (tempCtx = new AudioCtx());
      const audioBuffer = await decodeCtx.decodeAudioData(arrBuf);
      const bins = computeMidBandVocalBinsFromBuffer(audioBuffer, 240);
      const entry = { bins, source: "dsp" };
      mixState.vocalCache.set(trackId, entry);
      if (mixState.decks[deckId].track && Number(mixState.decks[deckId].track.track_id) === trackId) {
        mixState.decks[deckId].vocalBins = bins;
        mixState.decks[deckId].vocalSource = "dsp";
        drawDeckWaveform(deckId);
        syncVisualEditor();
      }
    } catch (_) {
    } finally {
      if (tempCtx && typeof tempCtx.close === "function") {
        tempCtx.close().catch(() => {});
      }
    }
  }

  function evaluateLocalFallbackCompat(trackA, trackB) {
    if (!trackA || !trackB) return null;
    const fa = trackA.audio_features || {};
    const fb = trackB.audio_features || {};
    const bpmA = Number(fa.bpm);
    const bpmB = Number(fb.bpm);
    const camA = fa.camelot_code || null;
    const camB = fb.camelot_code || null;
    let bpmPart = "BPM sin analizar";
    if (Number.isFinite(bpmA) && Number.isFinite(bpmB) && bpmA > 0 && bpmB > 0) {
      bpmPart = `Δ ${Math.abs(Math.round(bpmB - bpmA))} BPM`;
    }
    const camPart = camA && camB ? `${camA} → ${camB}` : "Clave pendiente";
    return {
      score: 50,
      harmonic_tier: "neutral",
      harmonic_label: camPart,
      reason: `${camPart} · ${bpmPart}`,
    };
  }

  function updateLiveCompatibilityUI() {
    const trackA = mixState.decks.A.track;
    const trackB = mixState.decks.B.track;
    if (!el.compatBadge || !el.compatReason) return;

    el.compatBadge.classList.remove("is-harmonic", "is-energy", "is-free", "mix-compat-badge-low");

    if (!trackA || !trackB) {
      mixState.currentCompatibility = null;
      el.compatBadge.classList.add("is-free");
      el.compatBadge.textContent = "-- / 100";
      el.compatReason.textContent = "Carga Deck A y Deck B para analizar armonía y BPM.";
      return;
    }

    if (trackA.track_id === trackB.track_id) {
      mixState.currentCompatibility = { score: 100, reason: "Misma pista cargada en ambos decks." };
      el.compatBadge.classList.add("is-harmonic");
      el.compatBadge.textContent = "100 / 100";
      el.compatReason.textContent = "Misma pista cargada en ambos decks.";
      return;
    }

    const compatMap = mixState.compatibleByTrackId.get(trackA.track_id);
    const item = compatMap ? compatMap.get(trackB.track_id) : null;
    const info = item || evaluateLocalFallbackCompat(trackA, trackB);
    mixState.currentCompatibility = info;

    const scoreNum = Number(info.score || 0);
    el.compatBadge.textContent = `${Math.round(scoreNum)} / 100`;
    if (scoreNum >= 82) {
      el.compatBadge.classList.add("is-harmonic");
    } else if (scoreNum >= 62) {
      el.compatBadge.classList.add("is-energy");
    } else if (scoreNum < 45) {
      el.compatBadge.classList.add("mix-compat-badge-low");
    } else {
      el.compatBadge.classList.add("is-free");
    }
    el.compatReason.textContent = info.reason || info.harmonic_label || "";
  }

  async function refreshCompatibilityForDeckA() {
    const trackA = mixState.decks.A.track;
    if (!trackA) {
      updateLiveCompatibilityUI();
      renderCatalogList();
      return;
    }
    try {
      const res = await fetch(`/api/mix/compatible/${trackA.track_id}?limit=300`, { cache: "no-store" });
      if (res.ok) {
        const data = await res.json();
        const byId = new Map();
        for (const item of data.items || []) {
          byId.set(item.track_id, item);
        }
        mixState.compatibleByTrackId.set(trackA.track_id, byId);
      }
    } catch (_) {}
    updateLiveCompatibilityUI();
    renderCatalogList();
  }

  function formatMinSecTenth(sec) {
    const safe = Math.max(0, Number(sec) || 0);
    const m = Math.floor(safe / 60);
    const rem = safe - m * 60;
    return `${m}:${rem.toFixed(1).padStart(4, "0")}`;
  }

  function updateVisualSummaryAndButtons() {
    const bars = Number(mixState.overlapBars) || 0;
    const secStr = `${Number(mixState.crossfadeSec || 8).toFixed(1)}s`;

    if (el.barsGroup) {
      el.barsGroup.querySelectorAll("[data-bars]").forEach((btn) => {
        const b = Number(btn.getAttribute("data-bars"));
        const active = bars > 0 && b === bars;
        btn.classList.toggle("is-active", active);
        btn.setAttribute("aria-pressed", active ? "true" : "false");
      });
    }
    if (el.barsDuration) {
      el.barsDuration.textContent = bars > 0 ? `${bars} barras · ${secStr}` : `Manual · ${secStr}`;
    }

    if (el.presetsGroup) {
      el.presetsGroup.querySelectorAll("[data-preset]").forEach((btn) => {
        const p = btn.getAttribute("data-preset");
        const active = p === mixState.transitionPreset;
        btn.classList.toggle("is-active", active);
        btn.setAttribute("aria-pressed", active ? "true" : "false");
      });
    }
    if (el.presetCustomBadge) {
      el.presetCustomBadge.classList.toggle("hidden", mixState.transitionPreset !== "custom");
    }

    if (el.visualOutReadout) {
      el.visualOutReadout.textContent = `Out A: ${formatMinSecTenth(mixState.outPointSec)}`;
    }
    if (el.visualInReadout) {
      el.visualInReadout.textContent = `In B: ${formatMinSecTenth(mixState.inPointSec)}`;
    }
    syncSaveButtonState();
  }

  function updateNodeControlsUI(selInfo = null) {
    const info = selInfo || (mixState.visualEditor && typeof mixState.visualEditor.getSelectionInfo === "function"
      ? mixState.visualEditor.getSelectionInfo()
      : null);
    const activeCountA = Array.isArray(mixState.activeLayer === "vocal" ? mixState.deckAVocalCurve : mixState.deckACurve)
      ? (mixState.activeLayer === "vocal" ? mixState.deckAVocalCurve : mixState.deckACurve).length
      : 4;
    const activeCountB = Array.isArray(mixState.activeLayer === "vocal" ? mixState.deckBVocalCurve : mixState.deckBCurve)
      ? (mixState.activeLayer === "vocal" ? mixState.deckBVocalCurve : mixState.deckBCurve).length
      : 4;
    const countA = info ? Number(info.countA || activeCountA) : activeCountA;
    const countB = info ? Number(info.countB || activeCountB) : activeCountB;
    if (el.btnRemovePoint) {
      el.btnRemovePoint.disabled = !(info && info.canRemove);
    }
    if (el.pointsBadge) {
      el.pointsBadge.textContent = `Nodos A: ${countA} · B: ${countB} (3–10)`;
    }
  }

  function setActiveVisualLayer(layer) {
    mixState.activeLayer = layer === "vocal" ? "vocal" : "volume";
    if (el.layerVolume) {
      const isVol = mixState.activeLayer === "volume";
      el.layerVolume.classList.toggle("is-active", isVol);
      el.layerVolume.setAttribute("aria-pressed", isVol ? "true" : "false");
    }
    if (el.layerVocal) {
      const isVoc = mixState.activeLayer === "vocal";
      el.layerVocal.classList.toggle("is-active", isVoc);
      el.layerVocal.classList.toggle("is-vocal-active", isVoc);
      el.layerVocal.setAttribute("aria-pressed", isVoc ? "true" : "false");
    }
    syncVisualEditor();
  }

  function ensureVisualEditorInstance() {
    if (mixState.visualEditor || !el.visualCanvas) return mixState.visualEditor;
    const api = getVisualApi();
    if (!api || typeof api.create !== "function") return null;
    mixState.visualEditor = api.create({
      canvas: el.visualCanvas,
      onCurvesChange: (curveA, curveB, vocalCurveA, vocalCurveB, presetName) => {
        mixState.deckACurve = cloneCurvePoints(curveA);
        mixState.deckBCurve = cloneCurvePoints(curveB);
        mixState.deckAVocalCurve = cloneVocalCurvePoints(vocalCurveA);
        mixState.deckBVocalCurve = cloneVocalCurvePoints(vocalCurveB);
        mixState.transitionPreset = presetName || "custom";
        updateVisualSummaryAndButtons();
        updateNodeControlsUI();
      },
      onOutPointChange: (nextOutSec) => {
        setOutPointSec(nextOutSec, { skipVisualSync: true });
        updateVisualSummaryAndButtons();
      },
      onInPointChange: (nextInSec) => {
        setInPointSec(nextInSec, { skipVisualSync: true });
        updateVisualSummaryAndButtons();
      },
      onSelectionChange: (selInfo) => {
        updateNodeControlsUI(selInfo);
      },
    });
    return mixState.visualEditor;
  }

  function syncVisualEditor() {
    updateVisualSummaryAndButtons();
    const editor = ensureVisualEditorInstance();
    if (!editor) {
      updateNodeControlsUI();
      return;
    }
    const deckA = mixState.decks.A;
    const deckB = mixState.decks.B;
    editor.setState({
      activeLayer: mixState.activeLayer,
      deckA: {
        peaks: deckA.peaks,
        vocalBins: deckA.vocalBins,
        vocalSource: deckA.vocalSource,
        durationSec: getTrackDurationSec(deckA),
        bpm: deckA.track && deckA.track.audio_features ? Number(deckA.track.audio_features.bpm) : null,
        title: deckA.track ? deckA.track.title : "Sin pista",
      },
      deckB: {
        peaks: deckB.peaks,
        vocalBins: deckB.vocalBins,
        vocalSource: deckB.vocalSource,
        durationSec: getTrackDurationSec(deckB),
        bpm: deckB.track && deckB.track.audio_features ? Number(deckB.track.audio_features.bpm) : null,
        title: deckB.track ? deckB.track.title : "Sin pista",
        rate: mixState.deckBRate,
      },
      outPointSec: mixState.outPointSec,
      inPointSec: mixState.inPointSec,
      crossfadeSec: mixState.crossfadeSec,
      overlapBars: mixState.overlapBars,
      deckACurve: mixState.deckACurve,
      deckBCurve: mixState.deckBCurve,
      deckAVocalCurve: mixState.deckAVocalCurve,
      deckBVocalCurve: mixState.deckBVocalCurve,
    });
    updateNodeControlsUI();
  }

  function applyBarLength(bars, options = {}) {
    const cleanBars = Number(bars);
    mixState.overlapBars = [0, 2, 4, 8].includes(cleanBars) ? cleanBars : 4;
    if (!options.preserveDuration && mixState.overlapBars > 0) {
      const trackA = mixState.decks.A.track;
      const bpmA = trackA && trackA.audio_features ? Number(trackA.audio_features.bpm) : null;
      mixState.crossfadeSec = computeBarsDurationSec(bpmA, mixState.overlapBars);
    }
    drawDeckWaveform("A");
    drawDeckWaveform("B");
    syncVisualEditor();
  }

  function applyTransitionPreset(presetKey, customCurves = null) {
    if (presetKey === "custom" && customCurves) {
      mixState.transitionPreset = "custom";
      mixState.deckACurve = cloneCurvePoints(customCurves.deckA);
      mixState.deckBCurve = cloneCurvePoints(customCurves.deckB);
      syncVisualEditor();
      return;
    }
    const chosen = mixState.presets[presetKey] || mixState.presets.equal_power || FALLBACK_PRESETS.equal_power;
    mixState.transitionPreset = mixState.presets[presetKey] ? presetKey : "equal_power";
    mixState.deckACurve = cloneCurvePoints(chosen.deck_a);
    mixState.deckBCurve = cloneCurvePoints(chosen.deck_b);
    if (chosen.curve_type) {
      mixState.curveType = chosen.curve_type;
    }
    syncVisualEditor();
  }

  function nudgeCuePoint(deckId, kind, sign) {
    const deck = mixState.decks[deckId];
    const bpm = deck.track && deck.track.audio_features ? Number(deck.track.audio_features.bpm) : 0;
    const stepSec = kind === "beat" && Number.isFinite(bpm) && bpm > 0 ? (60.0 / bpm) : 0.5;
    const delta = stepSec * sign;
    if (deckId === "A") {
      setOutPointSec(mixState.outPointSec + delta);
    } else {
      setInPointSec(mixState.inPointSec + delta);
    }
  }

  function setOutPointSec(sec, options = {}) {
    const deckA = mixState.decks.A;
    const dur = getTrackDurationSec(deckA);
    let val = Math.max(0, Number(sec) || 0);
    if (dur > 0) val = Math.min(dur, val);
    mixState.outPointSec = Number(val.toFixed(1));
    if (el.aOutInput) el.aOutInput.value = mixState.outPointSec.toFixed(1);
    drawDeckWaveform("A");
    if (!options.skipVisualSync) {
      syncVisualEditor();
    } else if (el.visualOutReadout) {
      el.visualOutReadout.textContent = `Out A: ${formatMinSecTenth(mixState.outPointSec)}`;
    }
  }

  function setInPointSec(sec, options = {}) {
    const deckB = mixState.decks.B;
    const dur = getTrackDurationSec(deckB);
    let val = Math.max(0, Number(sec) || 0);
    if (dur > 0) val = Math.min(dur, val);
    mixState.inPointSec = Number(val.toFixed(1));
    if (el.bInInput) el.bInInput.value = mixState.inPointSec.toFixed(1);
    drawDeckWaveform("B");
    if (!options.skipVisualSync) {
      syncVisualEditor();
    } else if (el.visualInReadout) {
      el.visualInReadout.textContent = `In B: ${formatMinSecTenth(mixState.inPointSec)}`;
    }
  }

  async function loadTrackIntoDeck(deckId, track, options = {}) {
    if (!track || !track.audio || !track.audio.stream_url) return;
    stopPreviewTransition(false);
    if (!options.keepAutoMix && window.DJUTA_MIX_SETLIST && typeof window.DJUTA_MIX_SETLIST.stopAutoMix === "function") {
      window.DJUTA_MIX_SETLIST.stopAutoMix(false);
    }

    const deck = mixState.decks[deckId];
    try {
      deck.audio.pause();
    } catch (_) {}

    deck.track = track;
    deck.peaks = mixState.waveformCache.get(track.track_id) || null;
    const cachedVocal = mixState.vocalCache.get(Number(track.track_id));
    deck.vocalBins = cachedVocal ? cachedVocal.bins : null;
    deck.vocalSource = cachedVocal ? cachedVocal.source : null;
    deck.audio.src = track.audio.stream_url;
    deck.audio.load();

    if (deckId === "A") {
      if (mixState.overlapBars > 0 && !options.preserveDuration) {
        const bpmA = track.audio_features ? Number(track.audio_features.bpm) : null;
        mixState.crossfadeSec = computeBarsDurationSec(bpmA, mixState.overlapBars);
      }
      if (typeof options.outPointSec === "number") {
        setOutPointSec(options.outPointSec);
      } else {
        const durSec = track.duration_ms ? Number(track.duration_ms) / 1000.0 : 0;
        const defaultOut = durSec > 16 ? Math.max(0, durSec - Math.max(10, mixState.crossfadeSec + 2)) : 0;
        setOutPointSec(defaultOut);
      }
    } else {
      if (typeof options.inPointSec === "number") {
        setInPointSec(options.inPointSec);
      } else {
        setInPointSec(0.0);
      }
      if (!options.skipSyncRefresh) {
        refreshDeckBSyncRate();
      }
    }

    renderDeckMetadata(deckId);
    if (!options.skipMixerReset) {
      applyMixerParams(true);
    }
    if (!options.skipVisualSync) {
      syncVisualEditor();
    }
    fetchWaveformForDeck(deckId, track.track_id);
    fetchVocalActivityForDeck(deckId, track);

    if (deckId === "A" && !options.skipSavedLookup) {
      refreshSavedTransitionForDeckA(track.track_id);
    }

    if (!options.skipCompatRefresh) {
      if (deckId === "A") {
        await refreshCompatibilityForDeckA();
      } else {
        updateLiveCompatibilityUI();
      }
    }
  }

  async function toggleDeckPlay(deckId) {
    const deck = mixState.decks[deckId];
    if (!deck.track || !deck.audio.src) {
      setStatus(`Carga primero una pista en Deck ${deckId}.`);
      return;
    }

    if (deck.audio.paused) {
      if (window.DJUTA_PLAYER && typeof window.DJUTA_PLAYER.pauseMainPlayer === "function") {
        window.DJUTA_PLAYER.pauseMainPlayer();
      }
      ensureMixAudioGraph();
      resumeMixAudioCtx();

      if (!mixState.preview.active) {
        const otherId = deckId === "A" ? "B" : "A";
        const otherDeck = mixState.decks[otherId];
        if (otherDeck.audio.paused) {
          mixState.monitorMode = deckId === "A" ? "solo_A" : "solo_B";
          setCrossfader(deckId === "A" ? 0.0 : 1.0, { keepMonitorMode: true });
        } else {
          mixState.monitorMode = "crossfader";
          applyMixerParams(false);
        }
      }

      try {
        await deck.audio.play();
        const modeText = mixState.monitorMode === "solo_B"
          ? " · Escuchando Deck B (100%)"
          : (mixState.monitorMode === "solo_A" ? " · Escuchando Deck A (100%)" : "");
        setStatus(`Reproduciendo Deck ${deckId}: ${deck.track.title}${modeText}`);
        startWaveformLoopIfNeeded();
      } catch (_) {
        setStatus(`No se pudo reproducir Deck ${deckId}.`);
      }
    } else {
      if (mixState.preview.active) {
        stopPreviewTransition(false);
      }
      deck.audio.pause();
      updateDeckTimeReadout(deckId);
      const otherId = deckId === "A" ? "B" : "A";
      const otherDeck = mixState.decks[otherId];
      if (otherDeck.audio.paused) {
        mixState.monitorMode = "idle";
        updateMonitorIndicator();
      } else {
        mixState.monitorMode = otherId === "A" ? "solo_A" : "solo_B";
        setCrossfader(otherId === "A" ? 0.0 : 1.0, { keepMonitorMode: true });
      }
    }
  }

  function syncPreviewButtonsUI(running) {
    const label = running ? "■ Detener Prueba (A → B)" : "▶ Probar Transición (A → B)";
    if (el.btnPreview) {
      el.btnPreview.classList.toggle("is-running", running);
      el.btnPreview.textContent = label;
    }
  }

  function stopPreviewTransition(resetCrossfader = false) {
    if (mixState.preview.rafId !== null) {
      window.cancelAnimationFrame(mixState.preview.rafId);
      mixState.preview.rafId = null;
    }
    mixState.preview.active = false;
    mixState.preview.phase = "idle";
    syncPreviewButtonsUI(false);
    if (mixState.visualEditor) {
      mixState.visualEditor.setPlayhead(null, "idle");
    }
    if (resetCrossfader) {
      setCrossfader(0);
    }
  }

  function setCrossfader(posZeroToOne, options = {}) {
    mixState.crossfaderPos = clamp(Number(posZeroToOne) || 0, 0, 1);
    if (!options.keepMonitorMode) {
      mixState.monitorMode = "crossfader";
    }
    if (el.crossfader) {
      el.crossfader.value = String(Math.round(mixState.crossfaderPos * 100));
    }
    applyMixerParams(false);
  }

  async function startPreviewTransition() {
    if (mixState.preview.active) {
      stopPreviewTransition(false);
      mixState.decks.A.audio.pause();
      mixState.decks.B.audio.pause();
      mixState.monitorMode = "idle";
      updateMonitorIndicator();
      updateDeckTimeReadout("A");
      updateDeckTimeReadout("B");
      setStatus("Audición de transición detenida.");
      return;
    }

    const deckA = mixState.decks.A;
    const deckB = mixState.decks.B;
    if (!deckA.track || !deckB.track) {
      setStatus("Carga una pista en Deck A y otra en Deck B antes de probar la transición.");
      return;
    }

    if (window.DJUTA_PLAYER && typeof window.DJUTA_PLAYER.pauseMainPlayer === "function") {
      window.DJUTA_PLAYER.pauseMainPlayer();
    }
    ensureMixAudioGraph();
    resumeMixAudioCtx();

    const durA = getTrackDurationSec(deckA);
    const durB = getTrackDurationSec(deckB);
    const outSec = durA > 0 ? clamp(mixState.outPointSec, 0, Math.max(0, durA - 0.5)) : mixState.outPointSec;
    const inSec = durB > 0 ? clamp(mixState.inPointSec, 0, Math.max(0, durB - 0.5)) : mixState.inPointSec;
    const leadStart = Math.max(0, outSec - PREVIEW_LEAD_SEC);

    try {
      deckA.audio.pause();
      deckB.audio.pause();
      deckA.audio.currentTime = leadStart;
      deckB.audio.currentTime = inSec;
    } catch (_) {}

    refreshDeckBSyncRate();
    const startGainA = evaluateCurveGain(mixState.deckACurve, 0.0);
    applyCurveMixerGains(startGainA, 0.0, 0.0, true);
    if (el.crossfader) el.crossfader.value = "0";

    mixState.preview = {
      active: true,
      phase: "lead_in",
      rafId: null,
      fadeStartPerf: 0,
      postStartPerf: 0,
      bStarted: false,
      leadStartSec: leadStart,
      outSec,
      inSec,
      durationSec: Math.max(0.5, Number(mixState.crossfadeSec) || 8),
    };

    syncPreviewButtonsUI(true);

    try {
      await deckA.audio.play();
      startWaveformLoopIfNeeded();
      setStatus(`Audicionando contexto previo Deck A (${formatTime(leadStart)} → Out ${formatTime(outSec)})…`);
    } catch (_) {
      stopPreviewTransition(false);
      setStatus("No se pudo iniciar la reproducción para probar la transición.");
      return;
    }

    const stepPreview = async (now) => {
      if (!mixState.preview.active || !mixState.open) return;

      if (mixState.preview.phase === "lead_in") {
        const curA = deckA.audio.currentTime || 0;
        const relSec = curA - mixState.preview.outSec;
        if (mixState.visualEditor) {
          mixState.visualEditor.setPlayhead(relSec, "lead_in");
        }
        if (curA >= mixState.preview.outSec || deckA.audio.ended) {
          mixState.preview.phase = "crossfading";
          mixState.preview.fadeStartPerf = now;
          if (!mixState.preview.bStarted) {
            mixState.preview.bStarted = true;
            try {
              deckB.audio.currentTime = mixState.preview.inSec;
              await deckB.audio.play();
              startWaveformLoopIfNeeded();
            } catch (_) {
              stopPreviewTransition(false);
              setStatus("Error al arrancar Deck B en el punto In.");
              return;
            }
          }
          const presetInfo = mixState.presets[mixState.transitionPreset];
          const pLabel = presetInfo ? presetInfo.label : mixState.transitionPreset;
          setStatus(`Ejecutando curvas (${pLabel}, ${mixState.preview.durationSec.toFixed(1)}s${mixState.bassSwap ? ", Bass Swap" : ""})…`);
        }
      } else if (mixState.preview.phase === "crossfading") {
        const elapsedSec = (now - mixState.preview.fadeStartPerf) / 1000.0;
        const progress = clamp(elapsedSec / mixState.preview.durationSec, 0, 1);
        const gainA = evaluateCurveGain(mixState.deckACurve, progress);
        const gainB = evaluateCurveGain(mixState.deckBCurve, progress);
        const vocalA = evaluateCurveGain(mixState.deckAVocalCurve, progress);
        const vocalB = evaluateCurveGain(mixState.deckBVocalCurve, progress);
        applyCurveMixerGains(gainA, gainB, progress, false, vocalA, vocalB);
        if (el.crossfader) {
          el.crossfader.value = String(Math.round(progress * 100));
        }
        if (mixState.visualEditor) {
          mixState.visualEditor.setPlayhead(elapsedSec, "crossfading");
        }
        if (progress >= 1.0) {
          try {
            deckA.audio.pause();
          } catch (_) {}
          updateDeckTimeReadout("A");
          mixState.preview.phase = "post_roll";
          mixState.preview.postStartPerf = now;
          const endGainB = evaluateCurveGain(mixState.deckBCurve, 1.0);
          const endVocalB = evaluateCurveGain(mixState.deckBVocalCurve, 1.0);
          applyCurveMixerGains(0.0, endGainB, 1.0, false, 1.0, endVocalB);
          setStatus(`Post-mezcla sobre "${deckB.track.title}"…`);
        }
      } else if (mixState.preview.phase === "post_roll") {
        const postElapsed = (now - mixState.preview.postStartPerf) / 1000.0;
        if (mixState.visualEditor) {
          mixState.visualEditor.setPlayhead(mixState.preview.durationSec + postElapsed, "post_roll");
        }
        if (postElapsed >= PREVIEW_POST_SEC || deckB.audio.ended) {
          mixState.monitorMode = "solo_B";
          stopPreviewTransition(false);
          setCrossfader(1.0, { keepMonitorMode: true });
          setStatus(`Transición completada sobre "${deckB.track.title}".`);
          return;
        }
      }

      mixState.preview.rafId = window.requestAnimationFrame(stepPreview);
    };

    mixState.preview.rafId = window.requestAnimationFrame(stepPreview);
  }

  function populateFilterDropdowns() {
    if (el.catalogGenre) {
      const current = el.catalogGenre.value;
      el.catalogGenre.innerHTML = `<option value="">Todos los géneros</option>`;
      for (const g of mixState.genres) {
        if (!g || String(g.genre_name || "").toLowerCase() === "otro") continue;
        const opt = document.createElement("option");
        opt.value = g.genre_slug;
        opt.textContent = `${g.genre_name} (${g.playable_track_count ?? 0})`;
        if (opt.value === current) opt.selected = true;
        el.catalogGenre.appendChild(opt);
      }
    }
    if (el.catalogCamelot) {
      const current = el.catalogCamelot.value;
      el.catalogCamelot.innerHTML = `<option value="">Camelot: Todas</option>`;
      for (const c of mixState.camelotKeys) {
        const opt = document.createElement("option");
        opt.value = c;
        opt.textContent = c;
        if (opt.value === current) opt.selected = true;
        el.catalogCamelot.appendChild(opt);
      }
    }
  }

  function renderCatalogList() {
    if (!el.catalogList) return;
    const q = (el.catalogSearch ? el.catalogSearch.value : "").trim().toLowerCase();
    const genreSlug = el.catalogGenre ? el.catalogGenre.value : "";
    const camelotFilter = el.catalogCamelot ? el.catalogCamelot.value.toUpperCase() : "";
    const langFilter = el.catalogLanguage ? el.catalogLanguage.value.toLowerCase() : "";
    const sortByCompat = Boolean(el.sortCompat && el.sortCompat.checked);

    const deckATrack = mixState.decks.A.track;
    const compatMap = deckATrack ? mixState.compatibleByTrackId.get(deckATrack.track_id) : null;

    let items = mixState.tracks.filter((t) => {
      if (q) {
        const hay = `${t.title || ""} ${t.primary_artist || ""} ${t.album_title || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      if (genreSlug) {
        const slugs = (t.genre_items || []).map((g) => String(g.genre_slug || "").toLowerCase());
        if (!slugs.includes(genreSlug.toLowerCase())) return false;
      }
      if (camelotFilter) {
        const cam = String((t.audio_features && t.audio_features.camelot_code) || "").toUpperCase();
        if (cam !== camelotFilter) return false;
      }
      if (langFilter) {
        const tLang = String(t.language || "unknown").toLowerCase();
        if (tLang !== langFilter) return false;
      }
      return true;
    });

    if (sortByCompat && deckATrack && compatMap) {
      items = [...items].sort((a, b) => {
        if (a.track_id === deckATrack.track_id) return -1;
        if (b.track_id === deckATrack.track_id) return 1;
        const ca = compatMap.get(a.track_id);
        const cb = compatMap.get(b.track_id);
        const sa = ca ? Number(ca.score) : -1;
        const sb = cb ? Number(cb.score) : -1;
        if (sb !== sa) return sb - sa;
        return String(a.title || "").localeCompare(String(b.title || ""));
      });
    }

    if (el.catalogCount) {
      el.catalogCount.textContent = `${items.length} pistas`;
    }

    el.catalogList.innerHTML = "";
    if (!items.length) {
      el.catalogList.innerHTML = `<div class="lyrics-empty"><p>No hay pistas que coincidan con los filtros actuales.</p></div>`;
      return;
    }

    for (const track of items) {
      const compat = compatMap ? compatMap.get(track.track_id) : null;
      const isTopMatch = Boolean(sortByCompat && compat && Number(compat.score) >= 80);

      const row = document.createElement("div");
      row.className = `mix-catalog-row ${isTopMatch ? "is-top-match" : ""}`;

      const thumbHtml = track.palette && track.palette.url
        ? `<img class="lib-thumb" src="${track.palette.url}" alt="" loading="lazy" />`
        : `<div class="lib-thumb">♪</div>`;

      const realGenres = getRealGenres(track);
      const genreTagsHtml = realGenres.length
        ? realGenres.map((g) => `<span class="lib-genre-tag">${escapeHtml(g)}</span>`).join("")
        : `<span class="lib-genre-tag lib-genre-tag-empty">Sin género</span>`;
      const langVal = String(track.language || "unknown").toLowerCase();
      const langCodeMap = { es: "ES", en: "EN", pt: "PT", it: "IT", fr: "FR", ja: "JA", multi: "MULTI", instrumental: "INST" };
      const langBadgeHtml = langCodeMap[langVal]
        ? `<span class="lang-badge" title="Idioma: ${langCodeMap[langVal]}">${langCodeMap[langVal]}</span>`
        : "";

      const bpmTxt = track.audio_features && track.audio_features.bpm
        ? `${Math.round(Number(track.audio_features.bpm))} BPM`
        : "-- BPM";
      const camTxt = track.audio_features && track.audio_features.camelot_code
        ? track.audio_features.camelot_code
        : "--";

      let compatHtml = "";
      if (deckATrack && track.track_id === deckATrack.track_id) {
        compatHtml = `<span class="compat-badge is-harmonic">En Deck A</span>`;
      } else if (compat) {
        const s = Math.round(Number(compat.score));
        const cls = s >= 82 ? "is-harmonic" : (s >= 62 ? "is-energy" : (s < 45 ? "mix-compat-badge-low" : "is-free"));
        compatHtml = `<span class="compat-badge ${cls}" title="${escapeHtml(compat.reason)}">${s}% · ${escapeHtml(compat.harmonic_label)}</span>`;
      }

      row.innerHTML = `
        <div class="mix-row-left">
          ${thumbHtml}
          <div class="lib-meta">
            <div class="lib-title">${escapeHtml(track.title)}</div>
            <div class="lib-sub">${escapeHtml(track.primary_artist)} · ${escapeHtml(track.album_title || "Single")}</div>
            <div class="lib-genre-row">${langBadgeHtml}${genreTagsHtml}</div>
          </div>
        </div>
        <div class="mix-row-right">
          <span class="lib-pill">${bpmTxt} · ${escapeHtml(camTxt)}</span>
          ${compatHtml}
          <button type="button" class="mix-row-btn" data-deck="A">→ Deck A</button>
          <button type="button" class="mix-row-btn mix-row-btn-b" data-deck="B">→ Deck B</button>
          <button type="button" class="mix-row-btn mix-row-btn-set" data-action="add-set">+ Al Set</button>
        </div>
      `;

      row.querySelector('[data-deck="A"]').addEventListener("click", () => {
        loadTrackIntoDeck("A", track);
        setStatus(`Deck A cargado: ${track.title}`);
      });
      row.querySelector('[data-deck="B"]').addEventListener("click", () => {
        loadTrackIntoDeck("B", track);
        setStatus(`Deck B cargado: ${track.title}`);
      });
      row.querySelector('[data-action="add-set"]').addEventListener("click", () => {
        if (window.DJUTA_MIX_SETLIST && typeof window.DJUTA_MIX_SETLIST.addTrack === "function") {
          window.DJUTA_MIX_SETLIST.addTrack(track);
        }
      });

      el.catalogList.appendChild(row);
    }
  }

  function renderTransitionsList() {
    if (el.tabTransitions) {
      el.tabTransitions.textContent = `Transiciones guardadas (${mixState.transitions.length})`;
    }
    if (!el.transitionsList) return;
    el.transitionsList.innerHTML = "";

    if (!mixState.transitions.length) {
      el.transitionsList.innerHTML = `<div class="lyrics-empty"><p>Aún no hay transiciones guardadas. Configura una mezcla A → B y pulsa «Guardar Transición».</p></div>`;
      return;
    }

    const curveNames = {
      equal_power: "Equal-Power",
      linear: "Lineal",
      fast_cut: "Corte rápido",
    };
    const presetNames = {
      late_vocal_cut: "Corte tardío de voz",
      equal_power: "Mezcla suave",
      drop_swap: "Corte rápido / Drop",
      smooth_in: "Entrada progresiva B",
      custom: "Personalizada",
    };

    for (const tr of mixState.transitions) {
      const fromTitle = tr.from_track ? tr.from_track.title : `Track #${tr.from_track_id}`;
      const fromArtist = tr.from_track ? tr.from_track.primary_artist : "";
      const toTitle = tr.to_track ? tr.to_track.title : `Track #${tr.to_track_id}`;
      const toArtist = tr.to_track ? tr.to_track.primary_artist : "";

      const row = document.createElement("div");
      row.className = "mix-transition-row";
      const scoreBadge = tr.compatibility_score !== null && tr.compatibility_score !== undefined
        ? `<span class="compat-badge is-harmonic">${Math.round(Number(tr.compatibility_score))}/100</span>`
        : "";
      const barsTxt = Number(tr.overlap_bars) > 0 ? `${tr.overlap_bars} barras · ` : "";
      const presetTxt = presetNames[tr.transition_preset] || curveNames[tr.curve_type] || tr.curve_type;

      row.innerHTML = `
        <div class="mix-row-left">
          <div class="lib-meta">
            <div class="lib-title">${escapeHtml(fromTitle)} → ${escapeHtml(toTitle)}</div>
            <div class="lib-sub">${escapeHtml(fromArtist)} → ${escapeHtml(toArtist)} · Out ${Number(tr.out_point_sec).toFixed(1)}s · In ${Number(tr.in_point_sec).toFixed(1)}s · ${barsTxt}${Number(tr.crossfade_sec).toFixed(1)}s (${escapeHtml(presetTxt)})${tr.bass_swap ? " · Bass Swap" : ""}${tr.bpm_sync ? " · Sync BPM" : ""}</div>
            ${tr.notes ? `<div class="lib-sub">Nota: ${escapeHtml(tr.notes)}</div>` : ""}
          </div>
        </div>
        <div class="mix-row-right">
          ${scoreBadge}
          <button type="button" class="mix-row-btn" data-action="load">Cargar en Decks</button>
          <button type="button" class="mix-row-btn mix-row-btn-set" data-action="add-pair">+ Par al Set</button>
          <button type="button" class="mix-row-btn mix-row-btn-danger" data-action="delete">Eliminar</button>
        </div>
      `;

      row.querySelector('[data-action="load"]').addEventListener("click", async () => {
        await loadSavedTransitionIntoDecks(tr);
      });
      row.querySelector('[data-action="add-pair"]').addEventListener("click", async () => {
        if (window.DJUTA_MIX_SETLIST && typeof window.DJUTA_MIX_SETLIST.addTransitionPair === "function") {
          await window.DJUTA_MIX_SETLIST.addTransitionPair(tr);
        }
      });
      row.querySelector('[data-action="delete"]').addEventListener("click", async () => {
        await deleteSavedTransition(tr.id);
      });

      el.transitionsList.appendChild(row);
    }
  }

  async function loadSavedTransitionIntoDecks(tr) {
    let fromTrack = tr.from_track;
    let toTrack = tr.to_track;
    if (!fromTrack) {
      fromTrack = mixState.tracks.find((t) => t.track_id === tr.from_track_id) || null;
    }
    if (!toTrack) {
      toTrack = mixState.tracks.find((t) => t.track_id === tr.to_track_id) || null;
    }
    if (!fromTrack || !toTrack) {
      setStatus("No se encontraron ambas pistas disponibles para cargar esta transición.");
      return;
    }

    mixState.curveType = tr.curve_type || "equal_power";

    const savedBars = tr.bars !== undefined && tr.bars !== null
      ? Number(tr.bars)
      : (tr.overlap_bars !== undefined && tr.overlap_bars !== null ? Number(tr.overlap_bars) : 4);
    mixState.overlapBars = [0, 2, 4, 8].includes(savedBars) ? savedBars : 4;
    mixState.crossfadeSec = Number(tr.crossfade_sec || 8);

    const parseMaybeCurve = (arrField, jsonField) => {
      if (Array.isArray(arrField) && arrField.length >= 2) return arrField;
      if (jsonField) {
        try {
          const parsed = JSON.parse(jsonField);
          if (Array.isArray(parsed) && parsed.length >= 2) return parsed;
        } catch (_) {}
      }
      return null;
    };

    const parsedVolA = parseMaybeCurve(tr.volume_curve_a, tr.volume_curve_a_json)
      || parseMaybeCurve(tr.deck_a_curve, tr.deck_a_curve_json);
    const parsedVolB = parseMaybeCurve(tr.volume_curve_b, tr.volume_curve_b_json)
      || parseMaybeCurve(tr.deck_b_curve, tr.deck_b_curve_json);
    const parsedVocA = parseMaybeCurve(tr.vocal_curve_a, tr.vocal_curve_a_json);
    const parsedVocB = parseMaybeCurve(tr.vocal_curve_b, tr.vocal_curve_b_json);

    const savedPreset = tr.transition_preset || "equal_power";
    if (parsedVolA && parsedVolB) {
      mixState.transitionPreset = savedPreset;
      mixState.deckACurve = cloneCurvePoints(parsedVolA);
      mixState.deckBCurve = cloneCurvePoints(parsedVolB);
    } else {
      applyTransitionPreset(savedPreset);
    }
    mixState.deckAVocalCurve = cloneVocalCurvePoints(parsedVocA);
    mixState.deckBVocalCurve = cloneVocalCurvePoints(parsedVocB);

    mixState.bassSwap = Boolean(tr.bass_swap);
    updateBassSwapUI();

    mixState.bpmSync = Boolean(tr.bpm_sync);
    if (el.notesInput) el.notesInput.value = tr.notes || "";

    const outSecVal = tr.out_sec !== undefined && tr.out_sec !== null
      ? Number(tr.out_sec)
      : Number(tr.out_point_sec || 0);
    const inSecVal = tr.in_sec !== undefined && tr.in_sec !== null
      ? Number(tr.in_sec)
      : Number(tr.in_point_sec || 0);

    await loadTrackIntoDeck("A", fromTrack, {
      outPointSec: outSecVal,
      preserveDuration: true,
      skipSavedLookup: true,
    });
    await loadTrackIntoDeck("B", toTrack, {
      inPointSec: inSecVal,
    });
    mixState.savedTransitionForDeckA = tr;
    syncDeleteSavedBtnState();
    mixState.monitorMode = "idle";
    setCrossfader(0.0, { keepMonitorMode: true });
    applyBarLength(mixState.overlapBars, { preserveDuration: true });
    mixState.lastSavedSnapshot = buildCurrentTransitionSnapshot();
    syncSaveButtonState();
    setStatus(`Transición cargada: ${fromTrack.title} → ${toTrack.title}`);
  }

  function normalizeCurveForSignature(points) {
    const cloned = cloneCurvePoints(points);
    return JSON.stringify(
      cloned.map((pt) => [
        Math.round(Number(pt[0] || 0) * 10000) / 10000,
        Math.round(Number(pt[1] || 0) * 10000) / 10000,
      ])
    );
  }

  function buildCurrentTransitionSnapshot() {
    const deckA = mixState.decks.A;
    const deckB = mixState.decks.B;
    if (!deckA.track || !deckB.track) return null;
    return {
      from_track_id: Number(deckA.track.track_id),
      to_track_id: Number(deckB.track.track_id),
      out_point_sec: Math.max(0, Number(mixState.outPointSec || 0)),
      in_point_sec: Math.max(0, Number(mixState.inPointSec || 0)),
      crossfade_sec: Math.max(0, Math.min(60, Number(mixState.crossfadeSec || 8))),
      curve_type: String(mixState.curveType || "equal_power"),
      overlap_bars: Number(mixState.overlapBars || 0),
      transition_preset: String(mixState.transitionPreset || "equal_power"),
      deck_a_curve_json: normalizeCurveForSignature(mixState.deckACurve),
      deck_b_curve_json: normalizeCurveForSignature(mixState.deckBCurve),
      vocal_curve_a_json: normalizeCurveForSignature(mixState.deckAVocalCurve),
      vocal_curve_b_json: normalizeCurveForSignature(mixState.deckBVocalCurve),
      bass_swap: Boolean(mixState.bassSwap),
      bpm_sync: Boolean(mixState.bpmSync),
      notes: el.notesInput ? el.notesInput.value.trim() : "",
    };
  }

  function isSameTransitionSnapshot(a, b) {
    if (!a || !b) return false;
    return (
      a.from_track_id === b.from_track_id
      && a.to_track_id === b.to_track_id
      && Math.abs(a.out_point_sec - b.out_point_sec) <= 0.05
      && Math.abs(a.in_point_sec - b.in_point_sec) <= 0.05
      && Math.abs(a.crossfade_sec - b.crossfade_sec) <= 0.05
      && a.overlap_bars === b.overlap_bars
      && a.curve_type === b.curve_type
      && a.transition_preset === b.transition_preset
      && a.deck_a_curve_json === b.deck_a_curve_json
      && a.deck_b_curve_json === b.deck_b_curve_json
      && a.vocal_curve_a_json === b.vocal_curve_a_json
      && a.vocal_curve_b_json === b.vocal_curve_b_json
      && a.bass_swap === b.bass_swap
      && a.bpm_sync === b.bpm_sync
      && a.notes === b.notes
    );
  }

  function syncDeleteSavedBtnState() {
    if (!el.btnDeleteSaved) return;
    const saved = mixState.savedTransitionForDeckA;
    const deckA = mixState.decks.A;
    const hasMatch = Boolean(
      saved
      && saved.transition_id
      && deckA.track
      && Number(saved.from_track_id) === Number(deckA.track.track_id)
    );
    el.btnDeleteSaved.classList.toggle("hidden", !hasMatch);
  }

  async function refreshSavedTransitionForDeckA(trackId) {
    if (!trackId) {
      mixState.savedTransitionForDeckA = null;
      syncDeleteSavedBtnState();
      return;
    }
    try {
      const res = await fetch(`/api/mix/transitions/by-track/${trackId}`, { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      const deckA = mixState.decks.A;
      if (!deckA.track || Number(deckA.track.track_id) !== Number(trackId)) return;
      mixState.savedTransitionForDeckA = data && data.found && data.transition ? data.transition : null;
      syncDeleteSavedBtnState();
    } catch (_) {
      mixState.savedTransitionForDeckA = null;
      syncDeleteSavedBtnState();
    }
  }

  function syncSaveButtonState() {
    syncDeleteSavedBtnState();
    if (!el.btnSave) return;
    if (mixState.savingTransition) {
      el.btnSave.disabled = true;
      el.btnSave.textContent = "Guardando...";
      return;
    }
    el.btnSave.disabled = false;
    const currentSnap = buildCurrentTransitionSnapshot();
    if (!mixState.lastSavedSnapshot || !isSameTransitionSnapshot(currentSnap, mixState.lastSavedSnapshot)) {
      if (mixState.saveBtnTimer) {
        window.clearTimeout(mixState.saveBtnTimer);
        mixState.saveBtnTimer = null;
      }
      el.btnSave.textContent = "Guardar transición";
    }
  }

  function showDuplicateSavedNotice() {
    setStatus("Ya guardada (sin cambios)");
    if (!el.btnSave) return;
    if (mixState.saveBtnTimer) {
      window.clearTimeout(mixState.saveBtnTimer);
      mixState.saveBtnTimer = null;
    }
    el.btnSave.textContent = "Ya guardada (sin cambios)";
    mixState.saveBtnTimer = window.setTimeout(() => {
      mixState.saveBtnTimer = null;
      if (el.btnSave && !mixState.savingTransition) {
        el.btnSave.textContent = "Guardar transición";
      }
    }, 2200);
  }

  async function saveCurrentTransition() {
    if (mixState.savingTransition) return;
    const deckA = mixState.decks.A;
    const deckB = mixState.decks.B;
    if (!deckA.track || !deckB.track) {
      setStatus("Carga pistas en Deck A y Deck B para guardar la transición.");
      return;
    }

    const currentSnap = buildCurrentTransitionSnapshot();
    if (mixState.lastSavedSnapshot && isSameTransitionSnapshot(currentSnap, mixState.lastSavedSnapshot)) {
      showDuplicateSavedNotice();
      return;
    }

    const volAJson = JSON.stringify(cloneCurvePoints(mixState.deckACurve));
    const volBJson = JSON.stringify(cloneCurvePoints(mixState.deckBCurve));
    const vocAJson = JSON.stringify(cloneVocalCurvePoints(mixState.deckAVocalCurve));
    const vocBJson = JSON.stringify(cloneVocalCurvePoints(mixState.deckBVocalCurve));

    const payload = {
      from_track_id: deckA.track.track_id,
      to_track_id: deckB.track.track_id,
      out_point_sec: mixState.outPointSec,
      in_point_sec: mixState.inPointSec,
      out_sec: mixState.outPointSec,
      in_sec: mixState.inPointSec,
      crossfade_sec: mixState.crossfadeSec,
      curve_type: mixState.curveType,
      overlap_bars: mixState.overlapBars,
      bars: mixState.overlapBars,
      transition_preset: mixState.transitionPreset,
      deck_a_curve_json: volAJson,
      deck_b_curve_json: volBJson,
      volume_curve_a_json: volAJson,
      volume_curve_b_json: volBJson,
      vocal_curve_a_json: vocAJson,
      vocal_curve_b_json: vocBJson,
      bass_swap: mixState.bassSwap,
      bpm_sync: mixState.bpmSync,
      compatibility_score: mixState.currentCompatibility ? Number(mixState.currentCompatibility.score) : null,
      notes: el.notesInput ? el.notesInput.value.trim() || null : null,
    };

    mixState.savingTransition = true;
    if (mixState.saveBtnTimer) {
      window.clearTimeout(mixState.saveBtnTimer);
      mixState.saveBtnTimer = null;
    }
    if (el.btnSave) {
      el.btnSave.disabled = true;
      el.btnSave.textContent = "Guardando...";
    }

    try {
      const res = await fetch("/api/mix/transitions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        setStatus("Error al guardar la transición en SQLite.");
        return;
      }
      const created = await res.json();
      mixState.lastSavedSnapshot = currentSnap;
      mixState.savedTransitionForDeckA = created;
      syncDeleteSavedBtnState();
      if (created && created.duplicate === true) {
        const alreadyListed = mixState.transitions.some((t) => Number(t.id) === Number(created.id));
        if (!alreadyListed) {
          await loadTransitions();
        }
        showDuplicateSavedNotice();
        return;
      }
      await loadTransitions();
      if (window.DJUTA_MIX_SETLIST && typeof window.DJUTA_MIX_SETLIST.onTransitionSaved === "function") {
        await window.DJUTA_MIX_SETLIST.onTransitionSaved(created);
      } else {
        setBottomTab("transitions");
      }
      setStatus(`Transición guardada para Auto-DJ: ${deckA.track.title} → ${deckB.track.title}`);
    } catch (_) {
      setStatus("Error de red al guardar la transición.");
    } finally {
      mixState.savingTransition = false;
      if (el.btnSave) {
        el.btnSave.disabled = false;
        if (el.btnSave.textContent === "Guardando...") {
          el.btnSave.textContent = "Guardar transición";
        }
      }
    }
  }

  async function deleteSavedTransition(transitionId, scope = "auto") {
    try {
      const qs = scope && scope !== "auto" ? `?scope=${encodeURIComponent(scope)}` : "";
      const res = await fetch(`/api/mix/transitions/${transitionId}${qs}`, { method: "DELETE" });
      if (res.ok) {
        if (scope !== "saved") {
          mixState.transitions = mixState.transitions.filter(
            (t) => Number(t.id) !== Number(transitionId) && Number(t.transition_id) !== Number(transitionId)
          );
        }
        if (
          mixState.savedTransitionForDeckA
          && (
            Number(mixState.savedTransitionForDeckA.transition_id) === Number(transitionId)
            || Number(mixState.savedTransitionForDeckA.id) === Number(transitionId)
          )
        ) {
          mixState.savedTransitionForDeckA = null;
        }
        mixState.lastSavedSnapshot = null;
        syncSaveButtonState();
        renderTransitionsList();
        setStatus("Transición eliminada.");
      }
    } catch (_) {}
  }

  async function loadTransitions() {
    try {
      const res = await fetch("/api/mix/transitions", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      mixState.transitions = Array.isArray(data.items) ? data.items : [];
      renderTransitionsList();
    } catch (_) {}
  }

  async function loadStudioCatalogData() {
    try {
      const [tracksRes, genresRes, facetsRes] = await Promise.all([
        fetch("/api/tracks?limit=300&sort=title&playable_only=true", { cache: "no-store" }),
        fetch("/api/genres", { cache: "no-store" }),
        fetch("/api/library/facets?playable_only=true", { cache: "no-store" }),
      ]);

      if (tracksRes.ok) {
        const tData = await tracksRes.json();
        mixState.tracks = Array.isArray(tData.items) ? tData.items : [];
      }
      if (genresRes.ok) {
        const gData = await genresRes.json();
        mixState.genres = Array.isArray(gData.items) ? gData.items : [];
      }
      if (facetsRes.ok) {
        const fData = await facetsRes.json();
        mixState.camelotKeys = Array.isArray(fData.camelot_keys) ? fData.camelot_keys : [];
      }

      populateFilterDropdowns();
      renderCatalogList();

      if (!mixState.decks.A.track && mixState.tracks.length > 0) {
        const activePlayerTrack = window.DJUTA_PLAYER && typeof window.DJUTA_PLAYER.getActiveTrack === "function"
          ? window.DJUTA_PLAYER.getActiveTrack()
          : null;
        await loadTrackIntoDeck("A", activePlayerTrack || mixState.tracks[0]);
      }
      if (!mixState.decks.B.track && mixState.tracks.length > 1) {
        const deckAId = mixState.decks.A.track ? mixState.decks.A.track.track_id : null;
        const compatMap = deckAId ? mixState.compatibleByTrackId.get(deckAId) : null;
        let pick = mixState.tracks.find((t) => t.track_id !== deckAId) || null;
        if (compatMap && compatMap.size > 0) {
          const bestEntry = Array.from(compatMap.values())[0];
          if (bestEntry && bestEntry.track) pick = bestEntry.track;
        }
        if (pick) {
          await loadTrackIntoDeck("B", pick);
        }
      }
    } catch (_) {}
  }

  function updateBassSwapUI() {
    if (!el.bassSwapBtn) return;
    el.bassSwapBtn.classList.toggle("is-active", mixState.bassSwap);
    el.bassSwapBtn.setAttribute("aria-pressed", mixState.bassSwap ? "true" : "false");
    el.bassSwapBtn.textContent = mixState.bassSwap ? "✓ Bass Swap: Activo" : "Bass Swap: Desactivado";
    syncSaveButtonState();
  }

  function setBottomTab(tabName) {
    let target = "catalog";
    if (tabName === "transitions") target = "transitions";
    else if (tabName === "setlist") target = "setlist";
    mixState.bottomTab = target;

    const isCat = target === "catalog";
    const isTrans = target === "transitions";
    const isSet = target === "setlist";

    if (el.tabCatalog) el.tabCatalog.classList.toggle("active", isCat);
    if (el.tabTransitions) el.tabTransitions.classList.toggle("active", isTrans);
    if (el.tabSetlist) el.tabSetlist.classList.toggle("active", isSet);

    if (el.panelCatalog) el.panelCatalog.classList.toggle("hidden", !isCat);
    if (el.panelTransitions) el.panelTransitions.classList.toggle("hidden", !isTrans);
    if (el.panelSetlist) el.panelSetlist.classList.toggle("hidden", !isSet);
  }

  async function loadMixPresets() {
    if (mixState.presetsLoaded) return;
    try {
      const res = await fetch("/api/mix/presets", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      if (data && data.presets && typeof data.presets === "object") {
        mixState.presets = { ...FALLBACK_PRESETS, ...data.presets };
        mixState.presetsLoaded = true;
        if (mixState.transitionPreset !== "custom") {
          applyTransitionPreset(mixState.transitionPreset);
        }
      }
    } catch (_) {}
  }

  function pauseAll() {
    if (window.DJUTA_MIX_SETLIST && typeof window.DJUTA_MIX_SETLIST.stopAutoMix === "function") {
      window.DJUTA_MIX_SETLIST.stopAutoMix(false);
    }
    stopPreviewTransition(false);
    for (const id of ["A", "B"]) {
      const deck = mixState.decks[id];
      try {
        if (!deck.audio.paused) deck.audio.pause();
      } catch (_) {}
      updateDeckTimeReadout(id);
    }
    mixState.monitorMode = "idle";
    updateMonitorIndicator();
  }

  function openMixStudio(options = {}) {
    mixState.open = true;
    if (el.libraryDrawer) el.libraryDrawer.classList.add("hidden");
    if (el.wrappedDrawer) el.wrappedDrawer.classList.add("hidden");
    if (el.settingsPopover) el.settingsPopover.classList.add("hidden");
    if (window.DJUTA_PLAYER && typeof window.DJUTA_PLAYER.closeQuickQueue === "function") {
      window.DJUTA_PLAYER.closeQuickQueue();
    }
    if (el.stageGrid) el.stageGrid.classList.add("hidden");
    if (el.zoneControls) el.zoneControls.classList.add("hidden");
    el.mixView.classList.remove("hidden");

    if (options && options.initialBottomTab) {
      setBottomTab(options.initialBottomTab);
    }

    if (el.btnMixStudio) {
      el.btnMixStudio.classList.add("is-active");
      el.btnMixStudio.setAttribute("aria-pressed", "true");
    }
    if (window.DJUTA_PLAYER && typeof window.DJUTA_PLAYER.syncTopNavTabs === "function") {
      window.DJUTA_PLAYER.syncTopNavTabs();
    }

    drawDeckWaveform("A");
    drawDeckWaveform("B");
    syncVisualEditor();
    window.requestAnimationFrame(() => {
      if (!mixState.open) return;
      drawDeckWaveform("A");
      drawDeckWaveform("B");
      if (mixState.visualEditor) {
        mixState.visualEditor.render();
      }
    });
    loadMixPresets();
    loadStudioCatalogData();
    loadTransitions();
    if (window.DJUTA_MIX_SETLIST && typeof window.DJUTA_MIX_SETLIST.onStudioOpen === "function") {
      const targetSetId = options && options.targetSetId ? options.targetSetId : null;
      window.DJUTA_MIX_SETLIST.onStudioOpen(targetSetId);
    }
    startWaveformLoopIfNeeded();
  }

  function closeMixStudio(options = {}) {
    mixState.open = false;
    pauseAll();
    el.mixView.classList.add("hidden");
    if (el.btnMixStudio) {
      el.btnMixStudio.classList.remove("is-active");
      el.btnMixStudio.setAttribute("aria-pressed", "false");
    }
    if (!options || !options.skipViewRestore) {
      if (window.DJUTA_PLAYER && typeof window.DJUTA_PLAYER.setActiveMainView === "function") {
        window.DJUTA_PLAYER.setActiveMainView("player");
      } else {
        if (el.stageGrid) el.stageGrid.classList.remove("hidden");
        if (el.zoneControls) el.zoneControls.classList.remove("hidden");
        if (window.DJUTA_PLAYER && typeof window.DJUTA_PLAYER.syncTopNavTabs === "function") {
          window.DJUTA_PLAYER.syncTopNavTabs();
        }
      }
    } else if (window.DJUTA_PLAYER && typeof window.DJUTA_PLAYER.syncTopNavTabs === "function") {
      window.DJUTA_PLAYER.syncTopNavTabs();
    }
  }

  function bindEqSlider(inputEl, valEl, deckId, bandKey) {
    if (!inputEl) return;
    inputEl.addEventListener("input", () => {
      const val = Number(inputEl.value || 0);
      mixState.decks[deckId].eq[bandKey] = val;
      if (valEl) valEl.textContent = `${val > 0 ? "+" : ""}${val} dB`;
      applyMixerParams(false);
    });
  }

  function resetDeckEq(deckId) {
    const deck = mixState.decks[deckId];
    deck.eq = { low: 0, mid: 0, high: 0 };
    const pairs = deckId === "A"
      ? [[el.eqALow, el.eqALowVal], [el.eqAMid, el.eqAMidVal], [el.eqAHigh, el.eqAHighVal]]
      : [[el.eqBLow, el.eqBLowVal], [el.eqBMid, el.eqBMidVal], [el.eqBHigh, el.eqBHighVal]];
    for (const [inp, lbl] of pairs) {
      if (inp) inp.value = "0";
      if (lbl) lbl.textContent = "0 dB";
    }
    applyMixerParams(false);
  }

  function bindDeckAudioAndCanvas(deckId) {
    const deck = mixState.decks[deckId];
    const canvas = deckId === "A" ? el.aWaveform : el.bWaveform;

    deck.audio.addEventListener("loadedmetadata", () => {
      updateDeckTimeReadout(deckId);
      drawDeckWaveform(deckId);
      syncVisualEditor();
    });
    deck.audio.addEventListener("timeupdate", () => {
      updateDeckTimeReadout(deckId);
      drawDeckWaveform(deckId);
    });
    deck.audio.addEventListener("play", () => {
      updateDeckTimeReadout(deckId);
      startWaveformLoopIfNeeded();
    });
    deck.audio.addEventListener("pause", () => {
      updateDeckTimeReadout(deckId);
      drawDeckWaveform(deckId);
      if (!mixState.preview.active && mixState.decks.A.audio.paused && mixState.decks.B.audio.paused) {
        mixState.monitorMode = "idle";
        updateMonitorIndicator();
      }
    });
    deck.audio.addEventListener("ended", () => {
      updateDeckTimeReadout(deckId);
      drawDeckWaveform(deckId);
      if (!mixState.preview.active && mixState.decks.A.audio.paused && mixState.decks.B.audio.paused) {
        mixState.monitorMode = "idle";
        updateMonitorIndicator();
      }
    });

    if (canvas) {
      canvas.addEventListener("click", (evt) => {
        const dur = getTrackDurationSec(deck);
        if (!deck.track || dur <= 0) return;
        const rect = canvas.getBoundingClientRect();
        const frac = clamp((evt.clientX - rect.left) / Math.max(1, rect.width), 0, 1);
        try {
          deck.audio.currentTime = frac * dur;
        } catch (_) {}
        updateDeckTimeReadout(deckId);
        drawDeckWaveform(deckId);
      });
    }
  }

  // Enlaces UI
  if (el.btnMixStudio) {
    el.btnMixStudio.addEventListener("click", () => {
      if (mixState.open) {
        closeMixStudio();
      } else {
        openMixStudio();
      }
    });
  }
  if (el.btnMixBack) {
    el.btnMixBack.addEventListener("click", closeMixStudio);
  }

  if (el.aPlay) el.aPlay.addEventListener("click", () => toggleDeckPlay("A"));
  if (el.bPlay) el.bPlay.addEventListener("click", () => toggleDeckPlay("B"));

  if (el.aMarkOut) {
    el.aMarkOut.addEventListener("click", () => {
      setOutPointSec(mixState.decks.A.audio.currentTime || 0);
    });
  }
  if (el.aOutInput) {
    el.aOutInput.addEventListener("change", () => {
      setOutPointSec(el.aOutInput.value);
    });
  }
  if (el.bMarkIn) {
    el.bMarkIn.addEventListener("click", () => {
      setInPointSec(mixState.decks.B.audio.currentTime || 0);
    });
  }
  if (el.bInInput) {
    el.bInInput.addEventListener("change", () => {
      setInPointSec(el.bInInput.value);
    });
  }

  if (el.bSyncBtn) {
    el.bSyncBtn.addEventListener("click", () => {
      mixState.bpmSync = !mixState.bpmSync;
      refreshDeckBSyncRate();
    });
  }
  if (el.bRateReset) {
    el.bRateReset.addEventListener("click", () => {
      mixState.bpmSync = false;
      mixState.deckBRate = applyPlaybackRate(mixState.decks.B.audio, 1.0);
      updateDeckBRateUI();
    });
  }

  if (el.crossfader) {
    el.crossfader.addEventListener("input", () => {
      mixState.monitorMode = "crossfader";
      setCrossfader(Number(el.crossfader.value || 0) / 100.0);
    });
  }

  if (el.barsGroup) {
    el.barsGroup.querySelectorAll("[data-bars]").forEach((btn) => {
      btn.addEventListener("click", () => {
        applyBarLength(Number(btn.getAttribute("data-bars") || 4));
      });
    });
  }

  if (el.presetsGroup) {
    el.presetsGroup.querySelectorAll("[data-preset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.getAttribute("data-preset");
        if (key) applyTransitionPreset(key);
      });
    });
  }

  if (el.layerVolume) el.layerVolume.addEventListener("click", () => setActiveVisualLayer("volume"));
  if (el.layerVocal) el.layerVocal.addEventListener("click", () => setActiveVisualLayer("vocal"));
  if (el.btnRemovePoint) {
    el.btnRemovePoint.addEventListener("click", () => {
      if (mixState.visualEditor && typeof mixState.visualEditor.removeSelectedNode === "function") {
        mixState.visualEditor.removeSelectedNode();
      }
    });
  }
  if (el.btnDeleteSaved) {
    el.btnDeleteSaved.addEventListener("click", async () => {
      const saved = mixState.savedTransitionForDeckA;
      const savedId = saved ? saved.transition_id : null;
      const targetId = savedId || (saved ? saved.id : null);
      if (!targetId) return;
      await deleteSavedTransition(targetId, savedId ? "saved" : "auto");
    });
  }

  if (el.nudgeABeatMinus) el.nudgeABeatMinus.addEventListener("click", () => nudgeCuePoint("A", "beat", -1));
  if (el.nudgeAHalfMinus) el.nudgeAHalfMinus.addEventListener("click", () => nudgeCuePoint("A", "half", -1));
  if (el.nudgeAHalfPlus) el.nudgeAHalfPlus.addEventListener("click", () => nudgeCuePoint("A", "half", 1));
  if (el.nudgeABeatPlus) el.nudgeABeatPlus.addEventListener("click", () => nudgeCuePoint("A", "beat", 1));

  if (el.nudgeBBeatMinus) el.nudgeBBeatMinus.addEventListener("click", () => nudgeCuePoint("B", "beat", -1));
  if (el.nudgeBHalfMinus) el.nudgeBHalfMinus.addEventListener("click", () => nudgeCuePoint("B", "half", -1));
  if (el.nudgeBHalfPlus) el.nudgeBHalfPlus.addEventListener("click", () => nudgeCuePoint("B", "half", 1));
  if (el.nudgeBBeatPlus) el.nudgeBBeatPlus.addEventListener("click", () => nudgeCuePoint("B", "beat", 1));

  let deckRedrawTimer = null;
  function scheduleDeckRedraw() {
    if (!mixState.open) return;
    if (deckRedrawTimer !== null) {
      window.clearTimeout(deckRedrawTimer);
    }
    deckRedrawTimer = window.setTimeout(() => {
      deckRedrawTimer = null;
      if (!mixState.open) return;
      drawDeckWaveform("A");
      drawDeckWaveform("B");
      if (mixState.visualEditor) {
        mixState.visualEditor.render();
      }
    }, 60);
  }

  if (typeof window.ResizeObserver === "function") {
    const waveResizeObserver = new window.ResizeObserver(() => {
      scheduleDeckRedraw();
    });
    if (el.aWaveform) waveResizeObserver.observe(el.aWaveform);
    if (el.bWaveform) waveResizeObserver.observe(el.bWaveform);
    if (el.visualCanvas) waveResizeObserver.observe(el.visualCanvas);
  }

  window.addEventListener("resize", () => {
    scheduleDeckRedraw();
  });

  bindEqSlider(el.eqALow, el.eqALowVal, "A", "low");
  bindEqSlider(el.eqAMid, el.eqAMidVal, "A", "mid");
  bindEqSlider(el.eqAHigh, el.eqAHighVal, "A", "high");
  bindEqSlider(el.eqBLow, el.eqBLowVal, "B", "low");
  bindEqSlider(el.eqBMid, el.eqBMidVal, "B", "mid");
  bindEqSlider(el.eqBHigh, el.eqBHighVal, "B", "high");

  if (el.eqAReset) el.eqAReset.addEventListener("click", () => resetDeckEq("A"));
  if (el.eqBReset) el.eqBReset.addEventListener("click", () => resetDeckEq("B"));

  if (el.bassSwapBtn) {
    el.bassSwapBtn.addEventListener("click", () => {
      mixState.bassSwap = !mixState.bassSwap;
      updateBassSwapUI();
      applyMixerParams(false);
    });
  }

  if (el.btnPreview) el.btnPreview.addEventListener("click", startPreviewTransition);
  if (el.btnSave) el.btnSave.addEventListener("click", saveCurrentTransition);
  if (el.notesInput) el.notesInput.addEventListener("input", syncSaveButtonState);

  if (el.tabCatalog) el.tabCatalog.addEventListener("click", () => setBottomTab("catalog"));
  if (el.tabTransitions) el.tabTransitions.addEventListener("click", () => setBottomTab("transitions"));
  if (el.tabSetlist) el.tabSetlist.addEventListener("click", () => setBottomTab("setlist"));

  if (el.catalogSearch) el.catalogSearch.addEventListener("input", renderCatalogList);
  if (el.catalogGenre) el.catalogGenre.addEventListener("change", renderCatalogList);
  if (el.catalogCamelot) el.catalogCamelot.addEventListener("change", renderCatalogList);
  if (el.catalogLanguage) el.catalogLanguage.addEventListener("change", renderCatalogList);
  if (el.sortCompat) el.sortCompat.addEventListener("change", renderCatalogList);

  bindDeckAudioAndCanvas("A");
  bindDeckAudioAndCanvas("B");
  updateBassSwapUI();
  updateDeckBRateUI();
  updateMonitorIndicator();
  updateVisualSummaryAndButtons();

  window.DJUTA_MIX_STUDIO = {
    open: openMixStudio,
    close: closeMixStudio,
    pauseAll,
    loadTrackIntoDeck,
    loadSavedTransitionIntoDecks,
    isOpen: () => Boolean(mixState.open),
    refreshCatalog: loadStudioCatalogData,
    getTracks: () => mixState.tracks,
    getDecks: () => mixState.decks,
    getPresets: () => mixState.presets,
    ensureAudioGraph: () => {
      ensureMixAudioGraph();
      resumeMixAudioCtx();
    },
    pauseMainPlayer: () => {
      if (window.DJUTA_PLAYER && typeof window.DJUTA_PLAYER.pauseMainPlayer === "function") {
        window.DJUTA_PLAYER.pauseMainPlayer();
      }
    },
    setStatus,
    setBottomTab,
    stopPreview: () => stopPreviewTransition(false),
    applyDirectedCurveGains,
    applySyncRateToDeck,
    setSingleDeckSolo,
    evaluateCurveGain,
    computeBarsDurationSec,
    startWaveformLoop: startWaveformLoopIfNeeded,
    updateDeckUI: (deckId) => {
      updateDeckTimeReadout(deckId);
      drawDeckWaveform(deckId);
    },
    syncVisualEditor,
  };
})();
