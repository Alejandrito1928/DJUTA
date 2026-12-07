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
  const PRELOAD_TRIGGER_SEC = 22.0;
  const MAX_RECENT_HISTORY = 12;
  const MAX_PLAYBACK_HISTORY = 50;
  const MAX_UNDO_STACK = 10;
  const LIBRARY_PAGE_SIZE = 50;
  const UI_PREFS_STORAGE_KEY = "djuta_ui_prefs_v1";
  const LANG_BADGE_MAP = {
    es: "ES",
    en: "EN",
    pt: "PT",
    it: "IT",
    fr: "FR",
    ja: "JA",
    multi: "MULTI",
    instrumental: "INST",
  };

  const deckAAudio = document.getElementById("audio-deck-a");
  const deckBAudio = document.getElementById("audio-deck-b");

  const state = {
    tracks: [],
    tracksTotal: 0,
    tracksHasMore: false,
    tracksLoadingMore: false,
    albums: [],
    macroGenres: [],
    genres: [],
    untaggedPlayableCount: 0,
    unknownLanguagePlayableCount: 0,
    favoritesPlayableCount: 0,
    facets: {
      artists: [],
      albums: [],
      camelot_keys: [],
      genres: [],
      bpm_range: { min: null, max: null },
    },
    eqProfiles: [],
    activeEqSlug: "flat",
    lufsNormEnabled: true,
    playableCount: 0,
    connectionMode: "connecting",
    desktopMode: false,
    cleanScreenActive: false,
    settingsOpen: false,
    riverMode: "auto",
    currentIndex: -1,
    currentLyrics: null,
    activeLyricIndex: -1,
    lastUserScrollMs: 0,
    isScrubbing: false,
    lastSeekCommitMs: 0,
    pendingSeekTimer: null,
    drawerTab: "tracks",
    activeMainView: "home",
    lastExploreView: "home",
    homeCenterMode: "overview",
    homeTopArtists: [],
    queueOverriddenByEntity: false,
    libSidebarSection: "albums",
    libCenterMode: "all",
    libSelectedEntity: null,
    libEntityTracks: [],
    libAllTracksCache: [],
    libArtistsIndex: [],
    libSets: [],
    libNowPlayingCollapsed: false,
    quickQueueOpen: false,
    quickQueueQuery: "",
    selectedMacroGenre: "",
    selectedGenreFilter: "",
    selectedAlbumId: null,
    selectedArtist: "",
    selectedAlbum: "",
    selectedCamelot: "",
    selectedLanguage: "",
    selectedSort: "title",
    searchQuery: "",
    selectedTrackIds: new Set(),
    batchSelectedGenreIds: new Set(),
    undoStack: [],
    undoInFlight: false,
    retainedEditedTrackIds: new Set(),
    retainedEditedTracks: new Map(),
    quickSelectionFilter: "",
    quickSelectionMessage: "",
    autoTagNextOffset: 0,
    autoTagInFlight: false,
    preferSameLanguage: true,
    volume: 0.9,
    muted: false,
    listeningModeOverride: "autodj",
    crossfadeSec: 10,
    recentTrackIds: [],
    playQueue: [],
    queueIndex: -1,
    playbackHistory: [],
    // Dual-Deck permanente
    activeDeckId: "A",
    decks: {
      A: {
        id: "A",
        audio: deckAAudio,
        track: null,
        sourceNode: null,
        bassFilterNode: null,
        vocalProc: null,
        gainNode: null,
        fadeFactor: 1.0,
        bassOffsetDb: 0.0,
        vocalFactor: 1.0,
      },
      B: {
        id: "B",
        audio: deckBAudio,
        track: null,
        sourceNode: null,
        bassFilterNode: null,
        vocalProc: null,
        gainNode: null,
        fadeFactor: 0.0,
        bassOffsetDb: 0.0,
        vocalFactor: 1.0,
      },
    },
    incomingRecommendation: null,
    preloadRequestSeq: 0,
    playRequestSeq: 0,
    preloadInFlightForTrackId: null,
    preloadInFlightPromise: null,
    catalogRequestSeq: 0,
    crossfade: {
      active: false,
      fromDeckId: null,
      toDeckId: null,
      durationSec: 0,
      startPerfMs: 0,
      reasonEnd: "trackdone",
      manualSkip: false,
      rafId: null,
    },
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
    // Web Audio API (Dual-Deck Gain -> MixBus -> AutoEQ -> MasterGain -> Analyser -> Destination)
    audioCtx: null,
    mixBusNode: null,
    filterNodes: [],
    masterGainNode: null,
    analyserNode: null,
    freqBins: null,
    vizFrameId: null,
  };

  const el = {
    connDot: document.getElementById("conn-dot"),
    connStatus: document.getElementById("conn-status"),
    stageGrid: document.getElementById("stage-grid"),
    zoneControls: document.getElementById("zone-controls"),
    btnHome: document.getElementById("btn-home"),
    btnPlayer: document.getElementById("btn-player"),
    btnMixStudio: document.getElementById("btn-mix-studio"),
    btnLibrary: document.getElementById("btn-library"),
    btnWrapped: document.getElementById("btn-wrapped"),
    btnExpandPlayer: document.getElementById("btn-expand-player"),
    btnQuickQueue: document.getElementById("btn-quick-queue"),
    quickQueuePanel: document.getElementById("quick-queue-panel"),
    btnCloseQuickQueue: document.getElementById("btn-close-quick-queue"),
    quickQueueCount: document.getElementById("quick-queue-count"),
    quickQueueSearch: document.getElementById("quick-queue-search"),
    quickQueueList: document.getElementById("quick-queue-list"),
    btnCloseLibrary: document.getElementById("btn-close-library"),
    libraryDrawer: document.getElementById("library-drawer"),
    homeView: document.getElementById("home-view"),
    libraryManageView: document.getElementById("library-manage-view"),
    btnHomeOverview: document.getElementById("btn-home-overview"),
    homeDashboard: document.getElementById("home-dashboard"),
    homeEntityView: document.getElementById("home-entity-view"),
    homeEntityList: document.getElementById("home-entity-list"),
    homeTopArtistsSub: document.getElementById("home-top-artists-sub"),
    homeTopArtistsGrid: document.getElementById("home-top-artists-grid"),
    homeAlbumsGrid: document.getElementById("home-albums-grid"),
    homeSetlistsSection: document.getElementById("home-setlists-section"),
    homeSetlistsGrid: document.getElementById("home-setlists-grid"),
    btnLibAllTracks: document.getElementById("btn-lib-all-tracks"),
    libQuickFilters: document.getElementById("lib-quick-filters"),
    libFilterAlbums: document.getElementById("lib-filter-albums"),
    libFilterArtists: document.getElementById("lib-filter-artists"),
    libFilterSetlists: document.getElementById("lib-filter-setlists"),
    libFilterFavorites: document.getElementById("lib-filter-favorites"),
    libSidebarList: document.getElementById("lib-sidebar-list"),
    libEntityHero: document.getElementById("lib-entity-hero"),
    libEntityCover: document.getElementById("lib-entity-cover"),
    libEntityCoverFallback: document.getElementById("lib-entity-cover-fallback"),
    libEntityType: document.getElementById("lib-entity-type"),
    libEntityTitle: document.getElementById("lib-entity-title"),
    libEntitySub: document.getElementById("lib-entity-sub"),
    btnLibPlayEntity: document.getElementById("btn-lib-play-entity"),
    btnLibOpenMixStudio: document.getElementById("btn-lib-open-mix-studio"),
    btnLibBackAll: document.getElementById("btn-lib-back-all"),
    libAllToolbar: document.getElementById("lib-all-toolbar"),
    libCenterFooter: document.getElementById("lib-center-footer"),
    libColRight: document.getElementById("lib-col-right"),
    btnHideNowPlaying: document.getElementById("btn-hide-now-playing"),
    btnShowNowPlaying: document.getElementById("btn-show-now-playing"),
    btnShowNowPlayingHero: document.getElementById("btn-show-now-playing-hero"),
    libNpCover: document.getElementById("lib-np-cover"),
    libNpCoverFallback: document.getElementById("lib-np-cover-fallback"),
    libNpTitle: document.getElementById("lib-np-title"),
    libNpArtist: document.getElementById("lib-np-artist"),
    btnLibNpFavorite: document.getElementById("btn-lib-np-favorite"),
    libNpHarmonic: document.getElementById("lib-np-harmonic"),
    libNpLang: document.getElementById("lib-np-lang"),
    libNpLyricsBadge: document.getElementById("lib-np-lyrics-badge"),
    libNpLyricsPreview: document.getElementById("lib-np-lyrics-preview"),
    libNpNextCompat: document.getElementById("lib-np-next-compat"),
    libNpNextCover: document.getElementById("lib-np-next-cover"),
    libNpNextFallback: document.getElementById("lib-np-next-fallback"),
    libNpNextTitle: document.getElementById("lib-np-next-title"),
    libNpNextArtist: document.getElementById("lib-np-next-artist"),
    libNpNextHarmonic: document.getElementById("lib-np-next-harmonic"),
    libNpNextBody: document.getElementById("lib-np-next-body"),
    wrappedDrawer: document.getElementById("wrapped-drawer"),
    btnCloseWrapped: document.getElementById("btn-close-wrapped"),
    btnRefreshWrapped: document.getElementById("btn-refresh-wrapped"),
    wrappedBody: document.getElementById("wrapped-body"),
    searchInput: document.getElementById("search-input"),
    btnClearSearch: document.getElementById("btn-clear-search"),
    tabTracks: document.getElementById("tab-tracks"),
    tabAlbums: document.getElementById("tab-albums"),
    genreChips: document.getElementById("genre-chips"),
    chkSelectVisible: document.getElementById("chk-select-visible"),
    batchGenreBar: document.getElementById("batch-genre-bar"),
    batchEmptyHint: document.getElementById("batch-empty-hint"),
    batchEditorControls: document.getElementById("batch-editor-controls"),
    batchSelectedCount: document.getElementById("batch-selected-count"),
    batchGenreChips: document.getElementById("batch-genre-chips"),
    inputNewGenre: document.getElementById("input-new-genre"),
    btnCreateGenre: document.getElementById("btn-create-genre"),
    genreCreateConfirm: document.getElementById("genre-create-confirm"),
    genreCreateConfirmMsg: document.getElementById("genre-create-confirm-msg"),
    btnConfirmGenreLiteral: document.getElementById("btn-confirm-genre-literal"),
    btnConfirmGenreSuggested: document.getElementById("btn-confirm-genre-suggested"),
    btnCancelGenreConfirm: document.getElementById("btn-cancel-genre-confirm"),
    btnBatchAddGenres: document.getElementById("btn-batch-add-genres"),
    btnBatchRemoveGenres: document.getElementById("btn-batch-remove-genres"),
    btnBatchClearSel: document.getElementById("btn-batch-clear-sel"),
    btnInspectorUndo: document.getElementById("btn-inspector-undo"),
    btnRefreshLibrary: document.getElementById("btn-refresh-library"),
    selectBatchLanguage: document.getElementById("select-batch-language"),
    btnBatchApplyLanguage: document.getElementById("btn-batch-apply-language"),
    btnBatchApplyChanges: document.getElementById("btn-batch-apply-changes"),
    btnSelectMissingGenre: document.getElementById("btn-select-missing-genre"),
    btnSelectMissingLanguage: document.getElementById("btn-select-missing-language"),
    inspectorFilterSummary: document.getElementById("inspector-filter-summary"),
    filterArtist: document.getElementById("filter-artist"),
    filterAlbum: document.getElementById("filter-album"),
    filterCamelot: document.getElementById("filter-camelot"),
    filterLanguage: document.getElementById("filter-language"),
    filterSort: document.getElementById("filter-sort"),
    libraryCounter: document.getElementById("library-counter"),
    btnClearFilters: document.getElementById("btn-clear-filters"),
    drawerList: document.getElementById("drawer-list"),
    btnLoadMore: document.getElementById("btn-load-more"),
    selectMode: document.getElementById("select-mode"),
    btnSettings: document.getElementById("btn-settings"),
    settingsPopover: document.getElementById("settings-popover"),
    btnCloseSettings: document.getElementById("btn-close-settings"),
    selectCrossfade: document.getElementById("select-crossfade"),
    selectEq: document.getElementById("select-eq"),
    selectRiverMode: document.getElementById("select-river-mode"),
    lufsPill: document.getElementById("lufs-pill"),
    toggleLufsNorm: document.getElementById("toggle-lufs-norm"),
    toggleAutoDjSameLang: document.getElementById("toggle-autodj-same-lang"),
    btnToggleTrackStats: document.getElementById("btn-toggle-track-stats"),
    trackStatsHint: document.getElementById("track-stats-hint"),
    btnRecalcLufs: document.getElementById("btn-recalc-lufs"),
    btnCleanupOrphans: document.getElementById("btn-cleanup-orphans"),
    btnAutoTagSettings: document.getElementById("btn-auto-tag-settings"),
    btnDetectLanguages: document.getElementById("btn-detect-languages"),
    btnBackfillHistoryLanguages: document.getElementById("btn-backfill-history-languages"),
    btnAutoTagLibrary: document.getElementById("btn-auto-tag-library"),
    autoTagStatus: document.getElementById("auto-tag-status"),
    maintenanceLocalCounters: document.getElementById("maintenance-local-counters"),
    maintenanceStatus: document.getElementById("maintenance-status"),
    desktopSettingsDivider: document.getElementById("desktop-settings-divider"),
    desktopSettingsSection: document.getElementById("desktop-settings-section"),
    desktopModeBadge: document.getElementById("desktop-mode-badge"),
    btnOpenMusicFolder: document.getElementById("btn-open-music-folder"),
    btnFullscreen: document.getElementById("btn-fullscreen"),
    currentCover: document.getElementById("current-cover"),
    currentCoverFallback: document.getElementById("current-cover-fallback"),
    currentTitle: document.getElementById("current-title"),
    currentArtist: document.getElementById("current-artist"),
    currentHarmonic: document.getElementById("current-harmonic"),
    currentMacroBadge: document.getElementById("current-macro-badge"),
    currentStatsBadge: document.getElementById("current-stats-badge"),
    btnFavoriteCurrent: document.getElementById("btn-favorite-current"),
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
    incomingCompatBadge: document.getElementById("incoming-compat-badge"),
    incomingReason: document.getElementById("incoming-reason"),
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

  function boostRiverColor(rgb, minPeak = 115, maxChannel = 230) {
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

  function formatTime(sec) {
    if (!Number.isFinite(sec) || sec < 0) return "0:00";
    const total = Math.floor(sec);
    const m = Math.floor(total / 60);
    const s = total % 60;
    return `${m}:${String(s).padStart(2, "0")}`;
  }

  function getActiveDeck() {
    return state.decks[state.activeDeckId];
  }

  function getInactiveDeck() {
    return state.activeDeckId === "A" ? state.decks.B : state.decks.A;
  }

  function getCurrentTrack() {
    const activeDeck = getActiveDeck();
    if (activeDeck && activeDeck.track) return activeDeck.track;
    if (state.currentIndex < 0 || state.currentIndex >= state.tracks.length) return null;
    return state.tracks[state.currentIndex];
  }

  function getSequentialNextTrack() {
    return resolveSequentialNextTrack(getCurrentTrack());
  }

  function pushPlaybackHistory(track) {
    if (!track || !track.track_id) return;
    const last = state.playbackHistory[state.playbackHistory.length - 1];
    if (last && Number(last.track_id) === Number(track.track_id)) return;
    state.playbackHistory.push(track);
    if (state.playbackHistory.length > MAX_PLAYBACK_HISTORY) {
      state.playbackHistory.splice(0, state.playbackHistory.length - MAX_PLAYBACK_HISTORY);
    }
  }

  function getAvailableTrackPool(poolOverride = null) {
    const out = [];
    const seen = new Set();
    const sources = Array.isArray(poolOverride) && poolOverride.length
      ? [poolOverride]
      : [state.playQueue, state.tracks, state.libAllTracksCache, state.libEntityTracks];
    for (const src of sources) {
      if (!Array.isArray(src)) continue;
      for (const item of src) {
        if (!item || !item.track_id) continue;
        const tid = Number(item.track_id);
        if (seen.has(tid) || !resolveTrackStreamUrl(item)) continue;
        seen.add(tid);
        out.push(item);
      }
    }
    return out;
  }

  async function ensureFallbackCatalogPool() {
    const existing = getAvailableTrackPool();
    if (existing.length > 1) return existing;
    try {
      const res = await fetch("/api/library?playable_only=true&limit=300&sort=title", { cache: "no-store" });
      if (res.ok) {
        const data = await res.json();
        const items = Array.isArray(data.items) ? data.items : [];
        if (items.length) {
          state.libAllTracksCache = items;
          if (!state.tracks.length) {
            state.tracks = items;
            state.tracksTotal = Number(data.total || items.length);
            state.tracksHasMore = Boolean(data.has_more);
          }
          if (!state.playQueue.length) {
            state.playQueue = [...items];
          }
        }
      }
    } catch (_) {}
    return getAvailableTrackPool();
  }

  function resolveSequentialNextTrack(currentTrack = getCurrentTrack(), poolOverride = null) {
    const currentId = currentTrack && currentTrack.track_id ? Number(currentTrack.track_id) : null;
    const queue = Array.isArray(poolOverride) && poolOverride.length
      ? poolOverride
      : (state.playQueue.length > 1 ? state.playQueue : getAvailableTrackPool());
    if (!queue.length) return null;
    if (currentId === null) return queue[0] || null;

    if (!poolOverride && state.queueIndex >= 0 && state.queueIndex < queue.length && Number(queue[state.queueIndex]?.track_id) === currentId) {
      if (queue.length <= 1) return null;
      return queue[(state.queueIndex + 1) % queue.length] || null;
    }

    const idx = queue.findIndex((t) => Number(t.track_id) === currentId);
    if (idx >= 0) {
      if (queue.length <= 1) return null;
      return queue[(idx + 1) % queue.length] || null;
    }
    const distinct = queue.find((t) => Number(t.track_id) !== currentId);
    return distinct || null;
  }

  function resolveSequentialPrevTrack(currentTrack = getCurrentTrack(), poolOverride = null) {
    const currentId = currentTrack && currentTrack.track_id ? Number(currentTrack.track_id) : null;
    const queue = Array.isArray(poolOverride) && poolOverride.length
      ? poolOverride
      : (state.playQueue.length > 1 ? state.playQueue : getAvailableTrackPool());
    if (!queue.length) return null;
    if (currentId === null) return queue[queue.length - 1] || null;

    if (!poolOverride && state.queueIndex >= 0 && state.queueIndex < queue.length && Number(queue[state.queueIndex]?.track_id) === currentId) {
      if (queue.length <= 1) return null;
      return queue[(state.queueIndex - 1 + queue.length) % queue.length] || null;
    }

    const idx = queue.findIndex((t) => Number(t.track_id) === currentId);
    if (idx >= 0) {
      if (queue.length <= 1) return null;
      return queue[(idx - 1 + queue.length) % queue.length] || null;
    }
    const distinct = [...queue].reverse().find((t) => Number(t.track_id) !== currentId);
    return distinct || null;
  }

  function pushRecentTrackId(trackId) {
    if (!trackId) return;
    const cleaned = state.recentTrackIds.filter((id) => id !== trackId);
    cleaned.push(trackId);
    if (cleaned.length > MAX_RECENT_HISTORY) {
      cleaned.splice(0, cleaned.length - MAX_RECENT_HISTORY);
    }
    state.recentTrackIds = cleaned;
  }

  function getActiveEqProfile() {
    return state.eqProfiles.find((p) => p.profile_slug === state.activeEqSlug) || state.eqProfiles[0] || null;
  }

  function prefersReducedMotion() {
    return Boolean(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  }

  function applyRiverMode(mode) {
    const valid = ["auto", "always", "paused"].includes(mode) ? mode : "auto";
    state.riverMode = valid;
    document.body.classList.toggle("river-force-on", valid === "always");
    document.body.classList.toggle("river-paused", valid === "paused");
    if (el.selectRiverMode) {
      el.selectRiverMode.value = valid;
    }
  }

  function saveUiPrefs() {
    try {
      const payload = {
        volume: clamp(Number(state.volume), 0, 1),
        muted: Boolean(state.muted),
        mode: state.listeningModeOverride,
        crossfadeSec: Math.max(0, Number(state.crossfadeSec || 0)),
        riverMode: state.riverMode,
        lufsNormEnabled: Boolean(state.lufsNormEnabled),
        preferSameLanguage: Boolean(state.preferSameLanguage),
      };
      window.localStorage.setItem(UI_PREFS_STORAGE_KEY, JSON.stringify(payload));
    } catch (_) {}
  }

  function updateAutoDjLangToggleUI() {
    if (!el.toggleAutoDjSameLang) return;
    el.toggleAutoDjSameLang.classList.toggle("is-active-norm", state.preferSameLanguage);
    el.toggleAutoDjSameLang.setAttribute("aria-pressed", state.preferSameLanguage ? "true" : "false");
    el.toggleAutoDjSameLang.textContent = state.preferSameLanguage
      ? "✓ Auto-DJ: Priorizar mismo idioma"
      : "Auto-DJ: Idioma libre";
  }

  function syncTopNavTabs() {
    const wrappedOpen = Boolean(el.wrappedDrawer && !el.wrappedDrawer.classList.contains("hidden"));
    const mixView = document.getElementById("mix-studio-view");
    const mixOpen = Boolean(mixView && !mixView.classList.contains("hidden"));
    const mainView = ["home", "player", "library"].includes(state.activeMainView) ? state.activeMainView : "home";
    const activeTab = wrappedOpen ? "wrapped" : (mixOpen ? "mix" : mainView);

    const showPlayer = !mixOpen && !wrappedOpen && mainView === "player";
    const showExploreShell = !mixOpen && !wrappedOpen && (mainView === "home" || mainView === "library");

    if (el.stageGrid) {
      el.stageGrid.classList.toggle("hidden", !showPlayer);
    }
    if (el.libraryDrawer) {
      el.libraryDrawer.classList.toggle("hidden", !showExploreShell);
    }
    if (el.homeView) {
      el.homeView.classList.toggle("hidden", !showExploreShell || mainView !== "home");
    }
    if (el.libraryManageView) {
      el.libraryManageView.classList.toggle("hidden", !showExploreShell || mainView !== "library");
    }
    if (el.zoneControls) {
      el.zoneControls.classList.toggle("hidden", mixOpen);
    }
    if (el.btnExpandPlayer) {
      const isPlayerView = !mixOpen && !wrappedOpen && mainView === "player";
      const backLabel = state.lastExploreView === "library" ? "⊞ Volver a Biblioteca" : "⊞ Volver a Inicio";
      el.btnExpandPlayer.classList.toggle("is-active", isPlayerView);
      el.btnExpandPlayer.setAttribute("aria-pressed", isPlayerView ? "true" : "false");
      el.btnExpandPlayer.textContent = isPlayerView ? backLabel : "⛶ Vista grande";
      el.btnExpandPlayer.title = isPlayerView
        ? `Volver a ${state.lastExploreView === "library" ? "Biblioteca" : "Inicio"}`
        : "Ir a la vista grande de Reproductor";
    }

    const map = [
      [el.btnHome, "home"],
      [el.btnPlayer, "player"],
      [el.btnMixStudio, "mix"],
      [el.btnLibrary, "library"],
      [el.btnWrapped, "wrapped"],
    ];
    for (const [btn, key] of map) {
      if (!btn) continue;
      const isAct = activeTab === key;
      btn.classList.toggle("is-active", isAct);
      btn.setAttribute("aria-selected", isAct ? "true" : "false");
    }
  }

  function setQuickQueueOpen(open) {
    state.quickQueueOpen = Boolean(open);
    if (el.quickQueuePanel) {
      el.quickQueuePanel.classList.toggle("is-open", state.quickQueueOpen);
      el.quickQueuePanel.setAttribute("aria-hidden", state.quickQueueOpen ? "false" : "true");
    }
    if (el.btnQuickQueue) {
      el.btnQuickQueue.classList.toggle("is-active", state.quickQueueOpen);
      el.btnQuickQueue.setAttribute("aria-expanded", state.quickQueueOpen ? "true" : "false");
    }
    if (state.quickQueueOpen) {
      renderQuickQueueList(true);
    }
  }

  function renderQuickQueueList(scrollToActive = false) {
    if (!el.quickQueueList) return;
    const q = (state.quickQueueQuery || "").trim().toLowerCase();
    const currentId = getCurrentTrack()?.track_id;
    const queueSource = state.playQueue.length ? state.playQueue : state.tracks;

    const entries = [];
    queueSource.forEach((t, idx) => {
      if (q) {
        const hay = `${t.title || ""} ${t.primary_artist || ""} ${t.album_title || ""}`.toLowerCase();
        if (!hay.includes(q)) return;
      }
      entries.push({ track: t, index: idx });
    });

    if (el.quickQueueCount) {
      el.quickQueueCount.textContent = `${entries.length} pista${entries.length === 1 ? "" : "s"}`;
    }

    el.quickQueueList.innerHTML = "";
    if (!entries.length) {
      el.quickQueueList.innerHTML = `<div class="lyrics-empty"><p>No hay canciones en la lista actual.</p></div>`;
      return;
    }

    let activeRowEl = null;
    for (const { track: t, index: idx } of entries) {
      const isAct = t.track_id === currentId;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `quick-queue-row ${isAct ? "active" : ""}`;
      const thumbHtml = t.palette?.url
        ? `<img class="lib-thumb" src="${t.palette.url}" alt="" loading="lazy" />`
        : `<div class="lib-thumb">♪</div>`;
      const bpmCam = t.audio_features?.bpm
        ? `${Math.round(t.audio_features.bpm)} BPM · ${t.audio_features.camelot_code || "--"}`
        : "-- BPM · --";

      btn.innerHTML = `
        <span class="quick-queue-idx">${isAct ? "▶" : idx + 1}</span>
        ${thumbHtml}
        <div class="lib-meta">
          <div class="lib-title">${escapeHtml(t.title)}</div>
          <div class="lib-sub">${escapeHtml(t.primary_artist)}</div>
        </div>
        <span class="lib-pill">${escapeHtml(bpmCam)}</span>
      `;
      btn.addEventListener("click", () => {
        if (state.playQueue.length && queueSource === state.playQueue) {
          state.queueIndex = idx;
          loadTrackObject(t, true, "clickrow");
        } else {
          loadTrackByIndex(idx, true, "clickrow");
        }
      });
      el.quickQueueList.appendChild(btn);
      if (isAct) activeRowEl = btn;
    }

    if (scrollToActive && activeRowEl) {
      activeRowEl.scrollIntoView({ block: "nearest", behavior: "auto" });
    }
  }

  function setActiveMainView(targetView) {
    const target = ["home", "player", "library"].includes(targetView) ? targetView : "home";
    setSettingsPopoverOpen(false);
    if (window.DJUTA_WRAPPED && typeof window.DJUTA_WRAPPED.close === "function") {
      window.DJUTA_WRAPPED.close({ skipSync: true });
    } else if (el.wrappedDrawer) {
      el.wrappedDrawer.classList.add("hidden");
      el.wrappedDrawer.setAttribute("aria-hidden", "true");
    }
    if (window.DJUTA_MIX_STUDIO && typeof window.DJUTA_MIX_STUDIO.isOpen === "function" && window.DJUTA_MIX_STUDIO.isOpen()) {
      window.DJUTA_MIX_STUDIO.close({ skipViewRestore: true });
    }

    state.activeMainView = target;
    if (target === "home" || target === "library") {
      state.lastExploreView = target;
      setQuickQueueOpen(false);
    }

    syncTopNavTabs();

    if (target === "home") {
      Promise.allSettled([loadLibrarySidebarData(), loadHomeWrappedArtists()]).then(() => {
        if (state.homeCenterMode === "setlist" && state.libSelectedEntity && state.libSelectedEntity.setId) {
          const exists = state.libSets.some((s) => Number(s.set_id) === Number(state.libSelectedEntity.setId));
          if (exists) {
            openLibrarySetlist(state.libSelectedEntity.setId);
          } else {
            switchToHomeOverview();
          }
        } else {
          renderHomeCenter();
        }
      });
      renderHomeCenter();
      renderLibraryNowPlaying(getCurrentTrack());
      renderLibraryLyricsPreview();
      renderLibraryNextPreview();
      return;
    }

    if (target === "library") {
      state.drawerTab = "tracks";
      if (state.queueOverriddenByEntity) {
        state.queueOverriddenByEntity = false;
        refreshCatalog({ append: false });
      } else {
        renderDrawerList();
      }
      renderBatchGenreBar();
    }
  }

  function updateLufsToggleUI() {
    if (!el.toggleLufsNorm) return;
    el.toggleLufsNorm.classList.toggle("is-active-norm", state.lufsNormEnabled);
    el.toggleLufsNorm.setAttribute("aria-pressed", state.lufsNormEnabled ? "true" : "false");
    el.toggleLufsNorm.textContent = state.lufsNormEnabled
      ? "✓ Normalización -18 LUFS: Activa"
      : "Normalización -18 LUFS: Desactivada";
  }

  function loadUiPrefs() {
    try {
      const raw = window.localStorage.getItem(UI_PREFS_STORAGE_KEY);
      if (!raw) {
        applyRiverMode("auto");
        updateLufsToggleUI();
        updateAutoDjLangToggleUI();
        return;
      }
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === "object") {
        if (Number.isFinite(Number(parsed.volume))) {
          state.volume = clamp(Number(parsed.volume), 0, 1);
        }
        if (typeof parsed.muted === "boolean") {
          state.muted = parsed.muted;
        }
        if (["normal", "autodj", "study_bg", "sleep"].includes(parsed.mode)) {
          state.listeningModeOverride = parsed.mode;
        }
        if ([0, 4, 8, 10, 12].includes(Number(parsed.crossfadeSec))) {
          state.crossfadeSec = Number(parsed.crossfadeSec);
        }
        if (["auto", "always", "paused"].includes(parsed.riverMode)) {
          state.riverMode = parsed.riverMode;
        }
        if (typeof parsed.lufsNormEnabled === "boolean") {
          state.lufsNormEnabled = parsed.lufsNormEnabled;
        }
        if (typeof parsed.preferSameLanguage === "boolean") {
          state.preferSameLanguage = parsed.preferSameLanguage;
        }
      }
    } catch (_) {}

    if (el.volumeSlider) el.volumeSlider.value = String(state.volume);
    if (el.volPct) el.volPct.textContent = `${Math.round(state.volume * 100)}%`;
    if (el.btnMute) el.btnMute.textContent = state.muted || state.volume <= 0.001 ? "🔇" : "🔊";
    if (el.selectMode) el.selectMode.value = state.listeningModeOverride;
    if (el.selectCrossfade) el.selectCrossfade.value = String(state.crossfadeSec);
    applyRiverMode(state.riverMode);
    updateLufsToggleUI();
    updateAutoDjLangToggleUI();
    applyDeckGains(true);
  }

  function applyBackgroundPalette(currentPal, nextPal, blendT) {
    const cur = currentPal || DEFAULT_PALETTE;
    const nxt = nextPal || cur;
    const t = clamp(blendT, 0, 1);

    const darkRgb = lerpRgb(hexToRgb(cur.bg_dark_hex), hexToRgb(nxt.bg_dark_hex), t);
    const domRgb = lerpRgb(hexToRgb(cur.dominant_hex), hexToRgb(nxt.dominant_hex), t);
    const accRgb = lerpRgb(hexToRgb(cur.accent_hex), hexToRgb(nxt.accent_hex), t);

    const riverDom = boostRiverColor(domRgb, 148, 244);
    const riverAcc = boostRiverColor(accRgb, 176, 255);
    const riverBlend = lerpRgb(riverDom, riverAcc, 0.5);
    const midBg = lerpRgb(darkRgb, domRgb, 0.68);
    const rightBg = lerpRgb(darkRgb, domRgb, 0.36);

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
    rootStyle.setProperty("--river-dom", rgbaStr(riverDom, 0.78));
    rootStyle.setProperty("--river-dom-soft", rgbaStr(riverDom, 0.38));
    rootStyle.setProperty("--river-accent", rgbaStr(riverAcc, 0.62));
    rootStyle.setProperty("--river-accent-soft", rgbaStr(riverAcc, 0.28));
    rootStyle.setProperty("--river-blend", rgbaStr(riverBlend, 0.56));
    rootStyle.setProperty("--accent-live", `rgb(${accRgb[0]}, ${accRgb[1]}, ${accRgb[2]})`);
    rootStyle.setProperty("--lyric-active-bg", rgbaStr(riverAcc, 0.22));
    rootStyle.setProperty("--lyric-active-glow", rgbaStr(riverAcc, 0.38));
  }

  function transitionPaletteTo(targetPal, durationMs = 680) {
    const dest = targetPal || DEFAULT_PALETTE;
    if (state.paletteAnimFrameId) {
      window.cancelAnimationFrame(state.paletteAnimFrameId);
      state.paletteAnimFrameId = null;
    }
    const motionBlocked =
      state.riverMode === "paused" ||
      (prefersReducedMotion() && state.riverMode !== "always");
    if (motionBlocked || document.hidden || state.cleanScreenActive || durationMs <= 0) {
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
        const lib = data.library || {};
        const cnt = Number(lib.playable_tracks_count ?? state.playableCount ?? 0);
        state.playableCount = cnt;
        if (lib.local_untagged_genres_count !== undefined) {
          state.untaggedPlayableCount = Number(lib.local_untagged_genres_count || 0);
        }
        if (lib.local_unknown_language_count !== undefined) {
          state.unknownLanguagePlayableCount = Number(lib.local_unknown_language_count || 0);
        }
        renderMaintenanceCounters();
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

  function createMainDeckVocalProcessor(ctx) {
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

  function ensureWebAudioGraph() {
    if (state.audioCtx) return;
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    state.audioCtx = new AudioCtx();
    state.mixBusNode = state.audioCtx.createGain();
    state.masterGainNode = state.audioCtx.createGain();
    state.analyserNode = state.audioCtx.createAnalyser();
    state.analyserNode.fftSize = 128;
    state.analyserNode.smoothingTimeConstant = 0.75;
    state.freqBins = new Uint8Array(state.analyserNode.frequencyBinCount);

    for (const id of ["A", "B"]) {
      const deck = state.decks[id];
      if (!deck.sourceNode) {
        deck.sourceNode = state.audioCtx.createMediaElementSource(deck.audio);
      }
      if (!deck.bassFilterNode) {
        deck.bassFilterNode = state.audioCtx.createBiquadFilter();
        deck.bassFilterNode.type = "lowshelf";
        deck.bassFilterNode.frequency.value = 220;
        deck.bassFilterNode.gain.value = 0.0;
      }
      if (!deck.vocalProc) {
        deck.vocalProc = createMainDeckVocalProcessor(state.audioCtx);
      }
      if (!deck.gainNode) {
        deck.gainNode = state.audioCtx.createGain();
      }
      deck.sourceNode.connect(deck.bassFilterNode);
      deck.bassFilterNode.connect(deck.vocalProc.input);
      deck.vocalProc.output.connect(deck.gainNode);
      deck.gainNode.connect(state.mixBusNode);
    }

    rebuildEqGraph();
  }

  function rebuildEqGraph() {
    if (!state.audioCtx || !state.mixBusNode || !state.masterGainNode || !state.analyserNode) return;
    try {
      state.mixBusNode.disconnect();
    } catch (_) {}
    for (const node of state.filterNodes) {
      try {
        node.disconnect();
      } catch (_) {}
    }
    state.filterNodes = [];

    const eq = getActiveEqProfile();
    let tail = state.mixBusNode;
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
    tail.connect(state.masterGainNode);
    state.masterGainNode.connect(state.analyserNode);
    state.analyserNode.connect(state.audioCtx.destination);
    applyDeckGains(true);
  }

  function applyDeckGains(immediate = false) {
    const userVol = state.muted ? 0 : state.volume;
    if (state.audioCtx && state.masterGainNode) {
      const now = state.audioCtx.currentTime;
      if (immediate) {
        state.masterGainNode.gain.setValueAtTime(clamp(userVol, 0, 1.5), now);
      } else {
        state.masterGainNode.gain.setTargetAtTime(clamp(userVol, 0, 1.5), now, 0.02);
      }

      for (const id of ["A", "B"]) {
        const deck = state.decks[id];
        if (!deck.gainNode) continue;
        const gainObj = deck.track && deck.track.audio && deck.track.audio.gain
          ? deck.track.audio.gain
          : null;
        let linearTrackGain = 1.0;
        if (gainObj) {
          if (state.lufsNormEnabled) {
            const dbVal = Number(gainObj.applied_gain_db);
            linearTrackGain = Number.isFinite(dbVal)
              ? Math.pow(10, dbVal / 20)
              : Number(gainObj.linear_gain || 1.0);
          } else {
            const eqDb = Number(gainObj.eq_preamp_db || 0);
            linearTrackGain = Number.isFinite(eqDb) ? Math.pow(10, eqDb / 20) : 1.0;
          }
        }
        const combinedDeckGain = clamp(linearTrackGain * clamp(deck.fadeFactor, 0, 1), 0, 2.5);
        const bassDb = clamp(Number(deck.bassOffsetDb || 0), -30, 12);
        const vocalVal = Number(deck.vocalFactor);
        const vocalDb = (clamp(Number.isFinite(vocalVal) ? vocalVal : 1.0, 0.0, 1.0) - 1.0) * 26.0;
        if (immediate) {
          deck.gainNode.gain.setValueAtTime(combinedDeckGain, now);
          if (deck.bassFilterNode) deck.bassFilterNode.gain.setValueAtTime(bassDb, now);
          if (deck.vocalProc) {
            deck.vocalProc.vocalMidLow.gain.setValueAtTime(vocalDb, now);
            deck.vocalProc.vocalMidHigh.gain.setValueAtTime(vocalDb, now);
          }
        } else {
          deck.gainNode.gain.setTargetAtTime(combinedDeckGain, now, 0.015);
          if (deck.bassFilterNode) deck.bassFilterNode.gain.setTargetAtTime(bassDb, now, 0.02);
          if (deck.vocalProc) {
            deck.vocalProc.vocalMidLow.gain.setTargetAtTime(vocalDb, now, 0.02);
            deck.vocalProc.vocalMidHigh.gain.setTargetAtTime(vocalDb, now, 0.02);
          }
        }
        deck.audio.volume = 1.0;
      }
      return;
    }

    for (const id of ["A", "B"]) {
      const deck = state.decks[id];
      deck.audio.volume = clamp(userVol * clamp(deck.fadeFactor, 0, 1), 0, 1);
    }
  }

  function resumeAudioGraphIfNeeded() {
    if (state.audioCtx && state.audioCtx.state === "suspended") {
      state.audioCtx.resume().catch(() => {});
    }
  }

  function ensureAudioContext() {
    ensureWebAudioGraph();
    if (state.audioCtx && state.audioCtx.state === "suspended") {
      state.audioCtx.resume().catch((err) => {
        console.warn("[DJUTA Audio] No se pudo reanudar AudioContext:", err);
      });
    }
    return state.audioCtx;
  }

  function resolveTrackStreamUrl(track) {
    if (!track || !track.audio) return null;
    if (track.audio.stream_url) return track.audio.stream_url;
    if (track.audio.audio_file_id) return `/api/audio/${track.audio.audio_file_id}`;
    return null;
  }

  function waitForAudioCanPlay(audio, timeoutMs = 4000) {
    if (!audio) return Promise.resolve();
    if (audio.readyState >= 2) return Promise.resolve();
    return new Promise((resolve) => {
      let settled = false;
      let timerId = null;
      const cleanup = () => {
        if (settled) return;
        settled = true;
        if (timerId !== null) window.clearTimeout(timerId);
        audio.removeEventListener("canplay", onReady);
        audio.removeEventListener("loadeddata", onReady);
        audio.removeEventListener("error", onReady);
        resolve();
      };
      const onReady = () => cleanup();
      audio.addEventListener("canplay", onReady);
      audio.addEventListener("loadeddata", onReady);
      audio.addEventListener("error", onReady);
      timerId = window.setTimeout(cleanup, timeoutMs);
    });
  }

  async function playAudioWithRetry(audio, reqSeq = null) {
    if (!audio) return false;
    audio.preload = "auto";
    ensureAudioContext();
    try {
      await audio.play();
      return true;
    } catch (err) {
      if (reqSeq !== null && reqSeq !== state.playRequestSeq) {
        return false;
      }
      if (err && err.name === "AbortError") {
        await waitForAudioCanPlay(audio, 4000);
        if (reqSeq !== null && reqSeq !== state.playRequestSeq) {
          return false;
        }
        ensureAudioContext();
        try {
          await audio.play();
          return true;
        } catch (retryErr) {
          if (reqSeq !== null && reqSeq !== state.playRequestSeq) {
            return false;
          }
          if (retryErr && (retryErr.name === "AbortError" || retryErr.name === "NotAllowedError")) {
            console.warn(`[DJUTA Audio] Reproducción interrumpida/bloqueada (${retryErr.name}):`, retryErr);
          } else {
            console.error("[DJUTA Audio] Error al reproducir audio tras reintento:", retryErr);
          }
          if (el.btnPlay) el.btnPlay.textContent = "▶";
          return false;
        }
      }
      if (err && err.name === "NotAllowedError") {
        console.warn("[DJUTA Audio] Reproducción bloqueada (NotAllowedError):", err);
      } else {
        console.error("[DJUTA Audio] Error al reproducir audio:", err);
      }
      if (el.btnPlay) el.btnPlay.textContent = "▶";
      return false;
    }
  }

  function renderVisualizerFrame() {
    const canvas = el.visualizer;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const activeAudio = getActiveDeck().audio;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    if (activeAudio.paused || document.hidden) {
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
    const activeAudio = getActiveDeck().audio;
    if (!state.vizFrameId && !activeAudio.paused && !document.hidden) {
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
    const rawMode = state.listeningModeOverride;
    const isPassiveMode = rawMode === "study_bg" || rawMode === "sleep";
    const listeningMode = rawMode === "normal" || rawMode === "autodj" ? null : rawMode;
    const payload = {
      track_id: state.sessionTrackId,
      audio_file_id: state.sessionAudioFileId,
      ms_played: msPlayed,
      played_at_utc: state.sessionStartedAtUtc,
      track_duration_ms_snapshot: state.sessionDurationMs,
      listening_mode: listeningMode,
      exclude_from_stats: isPassiveMode,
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

  function updateTrackStatsPolicyUI(track = getCurrentTrack()) {
    const modePassive = state.listeningModeOverride === "study_bg" || state.listeningModeOverride === "sleep";
    const trackExcluded = Boolean(track && (track.exclude_from_wrapped || track.exclude_from_stats));
    const macroStudy = Boolean(track && track.is_study_background);
    const anyExcluded = modePassive || trackExcluded || macroStudy;

    if (el.currentStatsBadge) {
      el.currentStatsBadge.classList.toggle("hidden", !anyExcluded);
      if (modePassive && !trackExcluded && !macroStudy) {
        el.currentStatsBadge.textContent = "Modo sin stats";
      } else {
        el.currentStatsBadge.textContent = "Estudio · Sin stats";
      }
    }

    if (!el.btnToggleTrackStats || !el.trackStatsHint) return;
    if (!track) {
      el.btnToggleTrackStats.disabled = true;
      el.btnToggleTrackStats.classList.remove("is-excluded");
      el.btnToggleTrackStats.textContent = "Excluir pista actual de estadísticas (Estudio/Piano)";
      el.trackStatsHint.textContent = "Ninguna pista seleccionada.";
      return;
    }

    el.btnToggleTrackStats.disabled = false;
    el.btnToggleTrackStats.classList.toggle("is-excluded", trackExcluded);
    if (trackExcluded) {
      el.btnToggleTrackStats.textContent = "✓ Excluida de estadísticas (Estudio/Piano) — Reactivar";
      el.trackStatsHint.textContent = `"${track.title}" nunca contará en tu Top aunque escuches en modo Normal.`;
    } else if (macroStudy) {
      el.btnToggleTrackStats.textContent = "Excluir pista actual de estadísticas (Estudio/Piano)";
      el.trackStatsHint.textContent = `"${track.title}" ya está en macro-género de estudio/fondo.`;
    } else {
      el.btnToggleTrackStats.textContent = "Excluir pista actual de estadísticas (Estudio/Piano)";
      el.trackStatsHint.textContent = modePassive
        ? `Sesión actual en modo sin estadísticas; "${track.title}" sigue contable en modo Normal.`
        : `"${track.title}" cuenta normalmente en estadísticas.`;
    }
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
    const resolvedGenres = Array.isArray(track.genre_items) && track.genre_items.length
      ? track.genre_items.map((g) => g.genre_name).filter(Boolean)
      : (Array.isArray(track.genres) ? track.genres.filter(Boolean) : []);
    const hasGenres = resolvedGenres.length > 0;
    el.currentMacroBadge.textContent = hasGenres ? resolvedGenres.join(" · ") : "Sin género";
    el.currentMacroBadge.classList.toggle("is-untagged", !hasGenres);
    updateTrackStatsPolicyUI(track);

    if (el.btnFavoriteCurrent) {
      const isFav = Boolean(track.is_favorite);
      el.btnFavoriteCurrent.disabled = false;
      el.btnFavoriteCurrent.classList.toggle("is-favorite", isFav);
      el.btnFavoriteCurrent.setAttribute("aria-pressed", isFav ? "true" : "false");
      el.btnFavoriteCurrent.textContent = isFav ? "♥" : "♡";
      el.btnFavoriteCurrent.title = isFav ? "Quitar de Favoritas" : "Añadir a Favoritas";
    }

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
    const rawGenres = resolvedGenres.length ? resolvedGenres.join(", ") : "Sin género";
    el.techGenre.textContent = `Género: ${rawGenres}`;

    if (af && af.gain) {
      const dbNum = Number(af.gain.applied_gain_db || 0);
      const db = dbNum.toFixed(1);
      const sign = dbNum >= 0 ? "+" : "";
      if (!state.lufsNormEnabled) {
        el.techGain.textContent = "Ganancia: 0.0 dB · LUFS desactivado";
        if (el.lufsPill) el.lufsPill.textContent = "LUFS desactivado";
      } else if (af.gain.source === "none") {
        el.techGain.textContent = "Ganancia: +0.0 dB · Sin medir (-18 LUFS)";
        if (el.lufsPill) el.lufsPill.textContent = "Objetivo: -18 LUFS";
      } else {
        const methodLbl = af.gain.source === "lufs-18" ? "-18 LUFS" : af.gain.source;
        el.techGain.textContent = `Ganancia: ${sign}${db} dB · ${methodLbl}`;
        if (el.lufsPill) el.lufsPill.textContent = `${sign}${db} dB · -18 LUFS`;
      }
    } else {
      el.techGain.textContent = "Ganancia: 0.0 dB";
      if (el.lufsPill) el.lufsPill.textContent = "Objetivo: -18 LUFS";
    }

    renderLibraryNowPlaying(track);
    renderLibraryNextPreview();
    if (state.quickQueueOpen) {
      renderQuickQueueList(false);
    }
  }

  function renderLibraryNowPlaying(track = getCurrentTrack()) {
    if (!el.libNpTitle) return;
    const langCodeMap = LANG_BADGE_MAP;

    if (!track) {
      el.libNpTitle.textContent = "Sin pista seleccionada";
      el.libNpArtist.textContent = "Elige una canción para comenzar";
      if (el.libNpHarmonic) el.libNpHarmonic.textContent = "-- BPM · --";
      if (el.libNpLang) {
        el.libNpLang.textContent = "";
        el.libNpLang.classList.add("hidden");
      }
      if (el.libNpCover) el.libNpCover.classList.add("hidden");
      if (el.libNpCoverFallback) el.libNpCoverFallback.classList.remove("hidden");
      if (el.btnLibNpFavorite) {
        el.btnLibNpFavorite.disabled = true;
        el.btnLibNpFavorite.classList.remove("is-favorite");
        el.btnLibNpFavorite.textContent = "♡";
      }
      return;
    }

    const feats = track.featured_artists && track.featured_artists.length
      ? ` feat. ${track.featured_artists.join(", ")}`
      : "";
    el.libNpTitle.textContent = track.title || "Sin título";
    el.libNpArtist.textContent = `${track.primary_artist || "Unknown Artist"}${feats}`;

    const bpmTxt = track.audio_features && track.audio_features.bpm
      ? `${Math.round(track.audio_features.bpm)} BPM`
      : "-- BPM";
    const camTxt = track.audio_features && track.audio_features.camelot_code
      ? track.audio_features.camelot_code
      : "--";
    if (el.libNpHarmonic) el.libNpHarmonic.textContent = `${bpmTxt} · ${camTxt}`;

    if (el.libNpLang) {
      const code = langCodeMap[String(track.language || "unknown").toLowerCase()] || "";
      if (code) {
        el.libNpLang.textContent = code;
        el.libNpLang.classList.remove("hidden");
      } else {
        el.libNpLang.textContent = "";
        el.libNpLang.classList.add("hidden");
      }
    }

    const pal = track.palette || DEFAULT_PALETTE;
    if (el.libNpCover && el.libNpCoverFallback) {
      if (pal.url) {
        el.libNpCover.src = pal.url;
        el.libNpCover.classList.remove("hidden");
        el.libNpCoverFallback.classList.add("hidden");
      } else {
        el.libNpCover.classList.add("hidden");
        el.libNpCoverFallback.classList.remove("hidden");
      }
    }

    if (el.btnLibNpFavorite) {
      const isFav = Boolean(track.is_favorite);
      el.btnLibNpFavorite.disabled = false;
      el.btnLibNpFavorite.classList.toggle("is-favorite", isFav);
      el.btnLibNpFavorite.textContent = isFav ? "♥" : "♡";
      el.btnLibNpFavorite.title = isFav ? "Quitar de Favoritas" : "Añadir a Favoritas";
    }
  }

  function renderLibraryLyricsPreview() {
    if (!el.libNpLyricsPreview || !el.libNpLyricsBadge) return;
    const lyr = state.currentLyrics;
    el.libNpLyricsBadge.classList.remove("is-synced");

    if (lyr && lyr.has_lrc && Array.isArray(lyr.lines) && lyr.lines.length > 0) {
      el.libNpLyricsBadge.textContent = "Sincronizada";
      el.libNpLyricsBadge.classList.add("is-synced");
      const centerIdx = state.activeLyricIndex >= 0 ? state.activeLyricIndex : 0;
      const start = Math.max(0, centerIdx - 1);
      const end = Math.min(lyr.lines.length, start + 4);
      el.libNpLyricsPreview.innerHTML = "";
      for (let i = start; i < end; i++) {
        const line = lyr.lines[i];
        const p = document.createElement("div");
        const isAct = i === state.activeLyricIndex || (state.activeLyricIndex < 0 && i === 0);
        p.className = `lib-np-lyric-line ${isAct ? "is-active" : ""}`;
        p.textContent = line.text;
        p.style.cursor = "pointer";
        p.addEventListener("click", () => {
          commitAudioSeek(Math.max(0, line.time_sec), true);
        });
        el.libNpLyricsPreview.appendChild(p);
      }
      return;
    }

    if (lyr && lyr.plain_lyrics) {
      el.libNpLyricsBadge.textContent = "Texto";
      const lines = String(lyr.plain_lyrics)
        .split(/\r?\n/)
        .map((s) => cleanLyricLineText(s))
        .filter(Boolean)
        .slice(0, 4);
      if (lines.length) {
        el.libNpLyricsPreview.innerHTML = lines
          .map((txt, idx) => `<div class="lib-np-lyric-line ${idx === 0 ? "is-active" : ""}">${escapeHtml(txt)}</div>`)
          .join("");
        return;
      }
    }

    el.libNpLyricsBadge.textContent = "Sin letra";
    el.libNpLyricsPreview.innerHTML = `<p class="lib-np-empty">Esta pista no dispone de letra sincronizada (.lrc).</p>`;
  }

  function renderLibraryNextPreview() {
    if (!el.libNpNextTitle) return;
    const cur = getCurrentTrack();
    const rec = state.incomingRecommendation && cur && state.incomingRecommendation.forTrackId === cur.track_id
      ? state.incomingRecommendation
      : null;
    const nextTrack = rec && rec.track ? rec.track : getSequentialNextTrack();

    if (!nextTrack) {
      el.libNpNextTitle.textContent = "Sin siguiente pista";
      el.libNpNextArtist.textContent = "—";
      if (el.libNpNextHarmonic) el.libNpNextHarmonic.textContent = "-- BPM · --";
      if (el.libNpNextCompat) {
        el.libNpNextCompat.textContent = "Auto-DJ";
        el.libNpNextCompat.classList.remove("is-harmonic", "is-energy");
        el.libNpNextCompat.classList.add("is-free");
      }
      if (el.libNpNextCover) el.libNpNextCover.classList.add("hidden");
      if (el.libNpNextFallback) el.libNpNextFallback.classList.remove("hidden");
      return;
    }

    el.libNpNextTitle.textContent = nextTrack.title || "—";
    el.libNpNextArtist.textContent = nextTrack.primary_artist || "—";
    const bpmTxt = nextTrack.audio_features && nextTrack.audio_features.bpm
      ? `${Math.round(nextTrack.audio_features.bpm)} BPM`
      : "-- BPM";
    const camTxt = nextTrack.audio_features && nextTrack.audio_features.camelot_code
      ? nextTrack.audio_features.camelot_code
      : "--";
    if (el.libNpNextHarmonic) el.libNpNextHarmonic.textContent = `${bpmTxt} · ${camTxt}`;

    if (el.libNpNextCompat) {
      el.libNpNextCompat.classList.remove("is-harmonic", "is-energy", "is-free");
      if (rec) {
        const label = rec.compatibility_label || "Auto-DJ";
        const scoreTxt = Number.isFinite(Number(rec.score)) ? ` · ${Math.round(Number(rec.score))}%` : "";
        el.libNpNextCompat.textContent = `${label}${scoreTxt}`;
        if (label === "Armónico") el.libNpNextCompat.classList.add("is-harmonic");
        else if (label === "Cambio de energía") el.libNpNextCompat.classList.add("is-energy");
        else el.libNpNextCompat.classList.add("is-free");
      } else {
        el.libNpNextCompat.textContent = "En cola";
        el.libNpNextCompat.classList.add("is-free");
      }
    }

    const pal = nextTrack.palette || DEFAULT_PALETTE;
    if (el.libNpNextCover && el.libNpNextFallback) {
      if (pal.url) {
        el.libNpNextCover.src = pal.url;
        el.libNpNextCover.classList.remove("hidden");
        el.libNpNextFallback.classList.add("hidden");
      } else {
        el.libNpNextCover.classList.add("hidden");
        el.libNpNextFallback.classList.remove("hidden");
      }
    }
  }

  function hideIncomingCard() {
    el.zoneIncoming.classList.remove("is-visible");
    el.zoneIncoming.setAttribute("aria-hidden", "true");
  }

  function clearIncomingCardState() {
    state.incomingRecommendation = null;
    state.preloadInFlightForTrackId = null;
    hideIncomingCard();
    el.incomingTitle.textContent = "—";
    el.incomingArtist.textContent = "—";
    el.incomingHarmonic.textContent = "-- BPM · --";
    el.incomingCountdown.textContent = "Listo";
    el.incomingCompatBadge.textContent = "Auto-DJ";
    el.incomingCompatBadge.classList.remove("is-harmonic", "is-energy", "is-free");
    el.incomingReason.textContent = "";
    el.incomingCover.classList.add("hidden");
    el.incomingCover.removeAttribute("src");
    el.incomingCoverFallback.classList.remove("hidden");
    renderLibraryNextPreview();
  }

  function renderIncomingCard(rec, remainingSec) {
    const nextTrack = rec && rec.track ? rec.track : null;
    if (!nextTrack) {
      hideIncomingCard();
      return;
    }
    el.incomingTitle.textContent = nextTrack.title || "—";
    el.incomingArtist.textContent = nextTrack.primary_artist || "—";
    const bpmTxt = nextTrack.audio_features && nextTrack.audio_features.bpm ? `${Math.round(nextTrack.audio_features.bpm)} BPM` : "-- BPM";
    const camTxt = nextTrack.audio_features && nextTrack.audio_features.camelot_code ? nextTrack.audio_features.camelot_code : "--";
    el.incomingHarmonic.textContent = `${bpmTxt} · ${camTxt}`;

    const label = rec.compatibility_label || "Auto-DJ";
    const scoreTxt = Number.isFinite(Number(rec.score)) ? ` · ${Math.round(Number(rec.score))}%` : "";
    el.incomingCompatBadge.textContent = `${label}${scoreTxt}`;
    el.incomingCompatBadge.classList.remove("is-harmonic", "is-energy", "is-free");
    if (label === "Armónico") {
      el.incomingCompatBadge.classList.add("is-harmonic");
    } else if (label === "Cambio de energía") {
      el.incomingCompatBadge.classList.add("is-energy");
    } else {
      el.incomingCompatBadge.classList.add("is-free");
    }
    el.incomingReason.textContent = rec.reason || "";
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
    renderLibraryNextPreview();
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
        syncLyricsAtTime(getActiveDeck().audio.currentTime || 0, true, "auto");
        renderLibraryLyricsPreview();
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
        renderLibraryLyricsPreview();
        return;
      }
    }

    el.lyricsStatus.textContent = "Sin letra";
    el.lyricsList.classList.add("hidden");
    el.lyricsPlain.classList.add("hidden");
    el.lyricsEmpty.classList.remove("hidden");
    el.lyricsEmpty.innerHTML = "<p>Esta pista no tiene letras incrustadas ni archivo <code>.lrc</code> asociado.</p>";
    renderLibraryLyricsPreview();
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
      const dist = activeIdx >= 0 ? Math.abs(i - activeIdx) : 99;
      node.classList.toggle("active", i === activeIdx);
      node.classList.toggle("past", activeIdx > 0 && i < activeIdx);
      node.classList.toggle("near", activeIdx >= 0 && dist > 0 && dist <= 2);
      node.classList.toggle("mid", activeIdx >= 0 && dist >= 3 && dist <= 5);
      node.classList.toggle("far", activeIdx >= 0 && dist > 5);
    }

    state.activeLyricIndex = activeIdx;
    renderLibraryLyricsPreview();
    if (activeIdx < 0 || activeIdx >= allNodes.length) return;

    const activeNode = allNodes[activeIdx];
    const recentlyScrolled = performance.now() - state.lastUserScrollMs < 2400;
    if (forceScroll || !recentlyScrolled) {
      centerActiveLyricNode(activeNode, scrollBehavior);
    }
  }

  function fetchLyricsForTrack(trackId) {
    fetch(`/api/tracks/${trackId}/lyrics`)
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (getCurrentTrack()?.track_id === trackId) {
          renderLyrics(data);
        }
      })
      .catch(() => {
        if (getCurrentTrack()?.track_id === trackId) {
          renderLyrics(null);
        }
      });
  }

  function prepareInactiveDeckWithTrack(track) {
    const inactive = getInactiveDeck();
    if (!inactive || !track || !track.audio || !track.audio.stream_url) return;
    if (inactive.track && inactive.track.track_id === track.track_id && inactive.audio.src) {
      return;
    }
    try {
      inactive.audio.pause();
    } catch (_) {}
    inactive.track = track;
    inactive.fadeFactor = 0.0;
    inactive.bassOffsetDb = 0.0;
    inactive.vocalFactor = 1.0;
    inactive.audio.preload = "auto";
    inactive.audio.src = track.audio.stream_url;
    inactive.audio.load();
    applyDeckGains(true);
  }

  function evaluateTransitionCurve(curve, t) {
    const api = window.DjutaVisualTransitionEditor;
    if (api && typeof api.evaluateCurveGain === "function") {
      return api.evaluateCurveGain(curve, t);
    }
    if (!Array.isArray(curve) || curve.length < 2) {
      return 1.0;
    }
    const x = clamp(Number(t) || 0, 0, 1);
    const pts = curve
      .map((pt) => [clamp(Number(pt[0]) || 0, 0, 1), clamp(Number(pt[1]) || 0, 0, 1)])
      .sort((a, b) => a[0] - b[0]);
    if (x <= pts[0][0]) return pts[0][1];
    for (let i = 1; i < pts.length; i++) {
      if (x <= pts[i][0]) {
        const span = Math.max(1e-6, pts[i][0] - pts[i - 1][0]);
        const frac = (x - pts[i - 1][0]) / span;
        return pts[i - 1][1] + (pts[i][1] - pts[i - 1][1]) * frac;
      }
    }
    return pts[pts.length - 1][1];
  }

  function resolveSavedTransitionDurationSec(savedTr, currentTrack) {
    if (!savedTr) return Math.max(0.5, Number(state.crossfadeSec || 8));
    const explicitCf = Number(savedTr.crossfade_sec);
    if (Number.isFinite(explicitCf) && explicitCf > 0.4) {
      return clamp(explicitCf, 0.5, 60);
    }
    const bars = Number(savedTr.bars !== undefined && savedTr.bars !== null ? savedTr.bars : savedTr.overlap_bars);
    const bpm = currentTrack && currentTrack.audio_features ? Number(currentTrack.audio_features.bpm) : 0;
    if (Number.isFinite(bars) && bars > 0) {
      if (window.DjutaVisualTransitionEditor && typeof window.DjutaVisualTransitionEditor.barsToSeconds === "function") {
        return window.DjutaVisualTransitionEditor.barsToSeconds(bpm, bars);
      }
      if (Number.isFinite(bpm) && bpm > 0) {
        return clamp((60.0 / bpm) * 4.0 * bars, 0.5, 60);
      }
    }
    return Math.max(0.5, Number(state.crossfadeSec || 8));
  }

  function parseSavedCurve(tr, arrField, jsonField, fallbackCurve) {
    if (Array.isArray(tr[arrField]) && tr[arrField].length >= 2) return tr[arrField];
    if (tr[jsonField]) {
      try {
        const parsed = JSON.parse(tr[jsonField]);
        if (Array.isArray(parsed) && parsed.length >= 2) return parsed;
      } catch (_) {}
    }
    return fallbackCurve;
  }

  async function fetchAndPreloadNextTrack(currentTrack) {
    if (!currentTrack) {
      clearIncomingCardState();
      return null;
    }
    const knownPool = getAvailableTrackPool();
    if (state.playableCount <= 1 && knownPool.length <= 1 && state.tracksTotal <= 1) {
      clearIncomingCardState();
      return null;
    }
    if (state.crossfade.active) return state.incomingRecommendation;
    if (
      state.incomingRecommendation &&
      state.incomingRecommendation.forTrackId === currentTrack.track_id
    ) {
      return state.incomingRecommendation;
    }
    if (state.preloadInFlightForTrackId === currentTrack.track_id && state.preloadInFlightPromise) {
      return state.preloadInFlightPromise;
    }

    state.preloadInFlightForTrackId = currentTrack.track_id;
    const reqSeq = ++state.preloadRequestSeq;

    const runPromise = (async () => {
      let rec = null;
      const mode = state.listeningModeOverride || "autodj";

      if (mode === "autodj") {
        try {
          const savedRes = await fetch(`/api/mix/transitions/by-track/${currentTrack.track_id}`, { cache: "no-store" });
          if (savedRes.ok) {
            const savedPayload = await savedRes.json();
            const tr = savedPayload && savedPayload.found ? savedPayload.transition : null;
            if (
              tr
              && tr.to_track
              && Number(tr.to_track.track_id) !== Number(currentTrack.track_id)
              && resolveTrackStreamUrl(tr.to_track)
            ) {
              const outSec = Number(tr.out_sec ?? tr.out_point_sec ?? 0);
              const inSec = Number(tr.in_sec ?? tr.in_point_sec ?? 0);
              rec = {
                track: tr.to_track,
                score: Number(tr.compatibility_score || 99.0),
                compatibility_label: "Transición guardada",
                reason: `Auto-DJ guardado (${outSec.toFixed(1)}s → In ${inSec.toFixed(1)}s)`,
                recommended_crossfade_s: resolveSavedTransitionDurationSec(tr, currentTrack),
                savedTransition: tr,
              };
            }
          }
        } catch (_) {}
      }

      const hasExplicitQueueNext =
        (state.queueOverriddenByEntity || mode === "normal") &&
        state.queueIndex >= 0 &&
        state.queueIndex + 1 < state.playQueue.length;

      if (!rec && hasExplicitQueueNext) {
        const queuedNext = state.playQueue[state.queueIndex + 1];
        if (queuedNext && Number(queuedNext.track_id) !== Number(currentTrack.track_id)) {
          rec = {
            track: queuedNext,
            score: 80.0,
            compatibility_label: "En cola",
            reason: "Siguiente en cola",
            recommended_crossfade_s: state.crossfadeSec,
          };
        }
      }

      if (!rec && mode !== "normal") {
        const excludeParam = state.recentTrackIds
          .filter((id) => id !== currentTrack.track_id)
          .slice(-10)
          .join(",");

        const params = new URLSearchParams({
          current_track_id: String(currentTrack.track_id),
          mode,
          prefer_same_language: state.preferSameLanguage ? "true" : "false",
        });
        if (excludeParam) params.set("exclude_ids", excludeParam);

        try {
          const res = await fetch(`/api/dj/next?${params.toString()}`, { cache: "no-store" });
          if (res.ok) {
            const data = await res.json();
            if (data && data.track && data.track.track_id !== currentTrack.track_id) {
              rec = data;
            }
          }
        } catch (_) {}
      }

      if (!rec) {
        const pool = knownPool.length > 1 ? knownPool : await ensureFallbackCatalogPool();
        const seqNext = resolveSequentialNextTrack(currentTrack, knownPool.length > 1 ? null : pool);
        if (seqNext && seqNext.track_id !== currentTrack.track_id) {
          rec = {
            track: seqNext,
            score: 65.0,
            compatibility_label: "Siguiente en lista",
            reason: "Secuencia local",
            recommended_crossfade_s: state.crossfadeSec,
          };
        }
      }

      if (reqSeq !== state.preloadRequestSeq || getCurrentTrack()?.track_id !== currentTrack.track_id) {
        if (state.preloadInFlightForTrackId === currentTrack.track_id) {
          state.preloadInFlightForTrackId = null;
          state.preloadInFlightPromise = null;
        }
        return null;
      }

      state.preloadInFlightForTrackId = null;
      state.preloadInFlightPromise = null;
      if (!rec || !rec.track) {
        clearIncomingCardState();
        return null;
      }

      state.incomingRecommendation = { ...rec, forTrackId: currentTrack.track_id };
      prepareInactiveDeckWithTrack(rec.track);
      renderLibraryNextPreview();
      return state.incomingRecommendation;
    })();

    state.preloadInFlightPromise = runPromise;
    return runPromise;
  }

  function getEffectiveCrossfadeForDuration(durationSec) {
    const requested = Math.max(0, Number(state.crossfadeSec || 0));
    if (requested <= 0 || !Number.isFinite(durationSec) || durationSec <= 1.2) return 0;
    return Math.min(requested, Math.max(0, (durationSec - 0.5) / 2.0));
  }

  function cancelActiveCrossfade() {
    if (!state.crossfade.active) return;
    if (state.crossfade.rafId !== null) {
      window.cancelAnimationFrame(state.crossfade.rafId);
      state.crossfade.rafId = null;
    }
    const fromDeck = state.decks[state.crossfade.fromDeckId] || getActiveDeck();
    const toDeck = state.decks[state.crossfade.toDeckId] || getInactiveDeck();

    if (toDeck && toDeck !== fromDeck) {
      try {
        toDeck.audio.pause();
        toDeck.audio.currentTime = 0;
      } catch (_) {}
      toDeck.fadeFactor = 0.0;
      toDeck.bassOffsetDb = 0.0;
      toDeck.vocalFactor = 1.0;
    }
    if (fromDeck) {
      fromDeck.fadeFactor = 1.0;
      fromDeck.bassOffsetDb = 0.0;
      fromDeck.vocalFactor = 1.0;
    }

    state.crossfade.active = false;
    state.crossfade.fromDeckId = null;
    state.crossfade.toDeckId = null;
    state.crossfade.manualSkip = false;
    state.crossfade.savedTransition = null;
    applyDeckGains(true);
  }

  function promoteIncomingDeck(reasonEnd = "trackdone") {
    const fromDeck = state.decks[state.crossfade.fromDeckId] || getActiveDeck();
    const toDeck = state.decks[state.crossfade.toDeckId] || getInactiveDeck();
    const promotedTrack = toDeck ? toDeck.track : null;

    if (state.crossfade.rafId !== null) {
      window.cancelAnimationFrame(state.crossfade.rafId);
      state.crossfade.rafId = null;
    }
    state.crossfade.active = false;
    state.crossfade.fromDeckId = null;
    state.crossfade.toDeckId = null;
    state.crossfade.manualSkip = false;

    if (!toDeck || !promotedTrack) return;

    const isSkip = reasonEnd === "fwdbtn" || reasonEnd === "backbtn";
    if (state.sessionTrackId) {
      flushPlaySession(reasonEnd, isSkip, false);
    }

    if (fromDeck && fromDeck !== toDeck) {
      if (fromDeck.track && Number(fromDeck.track.track_id) !== Number(promotedTrack.track_id)) {
        pushPlaybackHistory(fromDeck.track);
      }
      try {
        fromDeck.audio.pause();
      } catch (_) {}
      fromDeck.fadeFactor = 0.0;
      fromDeck.bassOffsetDb = 0.0;
      fromDeck.vocalFactor = 1.0;
      fromDeck.track = null;
      fromDeck.audio.removeAttribute("src");
    }

    toDeck.fadeFactor = 1.0;
    toDeck.bassOffsetDb = 0.0;
    toDeck.vocalFactor = 1.0;
    state.activeDeckId = toDeck.id;
    state.crossfade.savedTransition = null;
    applyDeckGains(true);

    // Corrección obligatoria: limpiar A CONTINUACIÓN al instante en cuanto el deck entrante pasa a activo
    clearIncomingCardState();

    const foundIdx = state.tracks.findIndex((t) => Number(t.track_id) === Number(promotedTrack.track_id));
    state.currentIndex = foundIdx;
    const foundQueueIdx = state.playQueue.findIndex((t) => Number(t.track_id) === Number(promotedTrack.track_id));
    if (foundQueueIdx >= 0) {
      state.queueIndex = foundQueueIdx;
    } else {
      state.playQueue.push(promotedTrack);
      state.queueIndex = state.playQueue.length - 1;
    }
    pushRecentTrackId(promotedTrack.track_id);
    beginPlaySession(promotedTrack);
    if (!toDeck.audio.paused) {
      state.sessionPlayStartPerf = performance.now();
    }

    renderCurrentTrackUI(promotedTrack, true);
    renderDrawerList();
    if (state.homeCenterMode !== "overview") {
      renderHomeCenter();
    }
    el.progressSlider.value = "0";
    const curSec = toDeck.audio.currentTime || 0;
    el.timeCurrent.textContent = formatTime(curSec);
    const durSec = Number.isFinite(toDeck.audio.duration) && toDeck.audio.duration > 0
      ? toDeck.audio.duration
      : (promotedTrack.duration_ms ? promotedTrack.duration_ms / 1000 : 0);
    el.timeTotal.textContent = durSec > 0 ? formatTime(durSec) : "0:00";
    if (durSec > 0) {
      el.progressSlider.value = String(Math.round((curSec / durSec) * 1000));
    }

    el.btnPlay.textContent = toDeck.audio.paused ? "▶" : "⏸";
    startVisualizerLoop();
    fetchLyricsForTrack(promotedTrack.track_id);
    fetchAndPreloadNextTrack(promotedTrack);
  }

  async function startCrossfade(
    durationSec,
    reasonEnd = "trackdone",
    manualSkip = false,
    savedTransition = null
  ) {
    if (state.crossfade.active) return true;
    const fromDeck = getActiveDeck();
    const toDeck = getInactiveDeck();
    if (!fromDeck || !toDeck || !toDeck.track || !toDeck.audio.src) return false;

    const safeDur = Math.max(0.25, Number(durationSec) || 1.5);
    ensureAudioContext();

    const rawInSec = savedTransition
      ? Number(savedTransition.in_sec ?? savedTransition.in_point_sec ?? 0)
      : 0;
    const inSec = Number.isFinite(rawInSec) && rawInSec > 0 ? rawInSec : 0;

    state.crossfade = {
      active: true,
      fromDeckId: fromDeck.id,
      toDeckId: toDeck.id,
      durationSec: safeDur,
      startPerfMs: performance.now(),
      reasonEnd,
      manualSkip: Boolean(manualSkip),
      savedTransition: savedTransition || null,
      rafId: null,
    };

    if (inSec > 0 && toDeck.audio.readyState < 1) {
      await waitForAudioCanPlay(toDeck.audio, 2500);
      if (!state.crossfade.active) return false;
      state.crossfade.startPerfMs = performance.now();
    }

    try {
      toDeck.audio.currentTime = inSec;
    } catch (_) {}
    toDeck.audio.preload = "auto";
    toDeck.fadeFactor = 0.0;
    fromDeck.fadeFactor = 1.0;
    toDeck.bassOffsetDb = savedTransition && savedTransition.bass_swap ? -18.0 : 0.0;
    fromDeck.bassOffsetDb = 0.0;
    toDeck.vocalFactor = 1.0;
    fromDeck.vocalFactor = 1.0;
    applyDeckGains(true);

    const started = await playAudioWithRetry(toDeck.audio);
    if (!started) {
      cancelActiveCrossfade();
      return false;
    }

    const volCurveA = savedTransition
      ? parseSavedCurve(savedTransition, "volume_curve_a", "volume_curve_a_json", [[0, 1], [0.5, 0.7], [1, 0]])
      : null;
    const volCurveB = savedTransition
      ? parseSavedCurve(savedTransition, "volume_curve_b", "volume_curve_b_json", [[0, 0], [0.5, 0.7], [1, 1]])
      : null;
    const vocCurveA = savedTransition
      ? parseSavedCurve(savedTransition, "vocal_curve_a", "vocal_curve_a_json", [[0, 1], [0.5, 1], [1, 1]])
      : null;
    const vocCurveB = savedTransition
      ? parseSavedCurve(savedTransition, "vocal_curve_b", "vocal_curve_b_json", [[0, 1], [0.5, 1], [1, 1]])
      : null;
    const useBassSwap = Boolean(savedTransition && savedTransition.bass_swap);

    const tick = (now) => {
      if (!state.crossfade.active) return;
      const elapsedSec = (now - state.crossfade.startPerfMs) / 1000.0;
      const progress = clamp(elapsedSec / state.crossfade.durationSec, 0, 1);

      if (savedTransition && volCurveA && volCurveB) {
        fromDeck.fadeFactor = evaluateTransitionCurve(volCurveA, progress);
        toDeck.fadeFactor = evaluateTransitionCurve(volCurveB, progress);
        fromDeck.vocalFactor = evaluateTransitionCurve(vocCurveA, progress);
        toDeck.vocalFactor = evaluateTransitionCurve(vocCurveB, progress);
        if (useBassSwap) {
          const cutOut = clamp((progress - 0.15) / 0.55, 0, 1);
          const liftIn = clamp((progress - 0.30) / 0.55, 0, 1);
          fromDeck.bassOffsetDb = -18.0 * cutOut;
          toDeck.bassOffsetDb = -18.0 * (1.0 - liftIn);
        } else {
          fromDeck.bassOffsetDb = 0.0;
          toDeck.bassOffsetDb = 0.0;
        }
      } else {
        const angle = progress * (Math.PI * 0.5);
        fromDeck.fadeFactor = Math.cos(angle);
        toDeck.fadeFactor = Math.sin(angle);
        fromDeck.vocalFactor = 1.0;
        toDeck.vocalFactor = 1.0;
        fromDeck.bassOffsetDb = 0.0;
        toDeck.bassOffsetDb = 0.0;
      }
      applyDeckGains(false);

      if (fromDeck.track && toDeck.track) {
        applyBackgroundPalette(fromDeck.track.palette, toDeck.track.palette, smoothstep(progress));
      }

      if (progress >= 1.0 || fromDeck.audio.ended) {
        promoteIncomingDeck(state.crossfade.reasonEnd);
        return;
      }
      state.crossfade.rafId = window.requestAnimationFrame(tick);
    };

    state.crossfade.rafId = window.requestAnimationFrame(tick);
    return true;
  }

  function updateTransitionWindow() {
    const current = getCurrentTrack();
    if (!current) return;
    const activeAudio = getActiveDeck().audio;
    const duration = activeAudio.duration;
    const currentTime = activeAudio.currentTime || 0;
    const mode = state.listeningModeOverride || "autodj";
    const rec = state.incomingRecommendation;
    const nextTrack = rec && rec.forTrackId === current.track_id ? rec.track : null;
    const savedTr = mode === "autodj" && rec && rec.forTrackId === current.track_id && rec.savedTransition
      ? rec.savedTransition
      : null;

    if (savedTr && Number.isFinite(duration) && duration > 0) {
      const cfSec = Math.min(resolveSavedTransitionDurationSec(savedTr, current), Math.max(0.5, duration - 0.5));
      const outSec = clamp(Number(savedTr.out_sec ?? savedTr.out_point_sec ?? 0), 0, Math.max(0, duration - 0.5));
      const markerPct = clamp(((duration - outSec) / duration) * 100, 1, 95);
      el.crossfadeMarker.style.right = `${markerPct}%`;

      if (state.crossfade.active) {
        if (!state.crossfade.manualSkip && currentTime < outSec - 0.8) {
          cancelActiveCrossfade();
        } else {
          renderIncomingCard(rec, Math.max(0, duration - currentTime));
          return;
        }
      }

      if (nextTrack && duration > 2.0) {
        if (!activeAudio.paused && currentTime >= outSec - 0.08 && currentTime < duration - 0.05) {
          renderIncomingCard(rec, Math.max(0, duration - currentTime));
          startCrossfade(cfSec, "trackdone", false, savedTr);
          return;
        }
        const previewLead = Math.max(10.0, cfSec);
        if (currentTime >= Math.max(0, outSec - previewLead) && currentTime < outSec) {
          if (state.paletteAnimFrameId) {
            window.cancelAnimationFrame(state.paletteAnimFrameId);
            state.paletteAnimFrameId = null;
          }
          const untilOut = outSec - currentTime;
          const blendT = smoothstep((previewLead - untilOut) / Math.max(1.0, previewLead));
          renderIncomingCard(rec, untilOut);
          applyBackgroundPalette(current.palette, nextTrack.palette, blendT);
          return;
        }
      }

      hideIncomingCard();
      if (!state.paletteAnimFrameId) {
        applyBackgroundPalette(current.palette, current.palette, 0);
      }
      return;
    }

    const effectiveCf = getEffectiveCrossfadeForDuration(duration);
    const cardWindowSec = Math.max(10.0, effectiveCf);

    if (Number.isFinite(duration) && duration > 0) {
      const markerSec = effectiveCf > 0 ? effectiveCf : 10;
      const markerPct = clamp((markerSec / duration) * 100, 1, 50);
      el.crossfadeMarker.style.right = `${markerPct}%`;
    }

    if (!Number.isFinite(duration) || duration <= 0) {
      hideIncomingCard();
      return;
    }

    const remaining = duration - currentTime;

    if (remaining <= PRELOAD_TRIGGER_SEC && !state.incomingRecommendation && (state.playableCount > 1 || getAvailableTrackPool().length > 1)) {
      fetchAndPreloadNextTrack(current);
    }

    if (state.crossfade.active) {
      if (!state.crossfade.manualSkip && remaining > state.crossfade.durationSec + 0.6) {
        cancelActiveCrossfade();
      } else {
        if (rec) {
          renderIncomingCard(rec, Math.max(0, remaining));
        }
        return;
      }
    }

    if (nextTrack && duration > 4.0) {
      if (effectiveCf > 0 && remaining <= effectiveCf && remaining > 0.08 && !activeAudio.paused) {
        renderIncomingCard(rec, remaining);
        startCrossfade(effectiveCf, "trackdone", false);
        return;
      }

      if ((remaining <= 10.0 || remaining <= cardWindowSec) && remaining >= 0) {
        if (state.paletteAnimFrameId) {
          window.cancelAnimationFrame(state.paletteAnimFrameId);
          state.paletteAnimFrameId = null;
        }
        const blendSpan = Math.max(1.0, cardWindowSec);
        const blendT = smoothstep((blendSpan - remaining) / blendSpan);
        renderIncomingCard(rec, remaining);
        applyBackgroundPalette(current.palette, nextTrack.palette, blendT);
        return;
      }
    }

    hideIncomingCard();
    if (!state.paletteAnimFrameId) {
      applyBackgroundPalette(current.palette, current.palette, 0);
    }
  }

  async function loadTrackObject(track, autoplay = true, reasonEnd = "endplay", options = {}) {
    if (!track) return;
    if (autoplay) {
      ensureAudioContext();
    }
    const reqSeq = ++state.playRequestSeq;
    if (autoplay && window.DJUTA_MIX_STUDIO && typeof window.DJUTA_MIX_STUDIO.pauseAll === "function") {
      window.DJUTA_MIX_STUDIO.pauseAll();
    }
    cancelActiveCrossfade();

    const activeDeck = getActiveDeck();
    const prevTrack = activeDeck.track || getCurrentTrack();
    if (!options.fromHistory && prevTrack && Number(prevTrack.track_id) !== Number(track.track_id)) {
      pushPlaybackHistory(prevTrack);
    }

    if (state.sessionTrackId) {
      const isSkip = reasonEnd === "fwdbtn" || reasonEnd === "backbtn";
      flushPlaySession(reasonEnd, isSkip, false);
    }

    const inactiveDeck = getInactiveDeck();
    try {
      inactiveDeck.audio.pause();
    } catch (_) {}
    inactiveDeck.track = null;
    inactiveDeck.fadeFactor = 0.0;
    inactiveDeck.audio.removeAttribute("src");

    const foundTrackIdx = state.tracks.findIndex((t) => Number(t.track_id) === Number(track.track_id));
    state.currentIndex = foundTrackIdx;

    if (Array.isArray(options.queueTracks) && options.queueTracks.length) {
      state.playQueue = [...options.queueTracks];
    }
    const qIdx = state.playQueue.findIndex((t) => Number(t.track_id) === Number(track.track_id));
    if (qIdx >= 0) {
      state.queueIndex = qIdx;
    } else if (state.tracks.length > 0 && foundTrackIdx >= 0 && !state.queueOverriddenByEntity) {
      state.playQueue = [...state.tracks];
      state.queueIndex = foundTrackIdx;
    } else {
      state.playQueue.push(track);
      state.queueIndex = state.playQueue.length - 1;
    }

    activeDeck.track = track;
    activeDeck.fadeFactor = 1.0;

    clearIncomingCardState();
    pushRecentTrackId(track.track_id);
    renderCurrentTrackUI(track, reasonEnd !== "appload");
    renderDrawerList();
    if (state.homeCenterMode !== "overview") {
      renderHomeCenter();
    }
    el.progressSlider.value = "0";
    el.timeCurrent.textContent = "0:00";
    el.timeTotal.textContent = track.duration_ms ? formatTime(track.duration_ms / 1000) : "0:00";

    const streamUrl = resolveTrackStreamUrl(track);
    if (!streamUrl) {
      activeDeck.audio.removeAttribute("src");
      el.btnPlay.textContent = "▶";
      return;
    }

    beginPlaySession(track);
    activeDeck.audio.preload = autoplay ? "auto" : "metadata";
    activeDeck.audio.src = streamUrl;
    activeDeck.audio.load();
    applyDeckGains(true);

    fetchLyricsForTrack(track.track_id);
    fetchAndPreloadNextTrack(track);

    if (autoplay) {
      await playAudioWithRetry(activeDeck.audio, reqSeq);
    }
  }

  async function loadTrackByIndex(index, autoplay = true, reasonEnd = "endplay", options = {}) {
    if (index < 0 || index >= state.tracks.length) return;
    if (autoplay) {
      ensureAudioContext();
    }
    const track = state.tracks[index];
    const queueOpts = state.tracks.length > 0 && !options.queueTracks
      ? { ...options, queueTracks: state.tracks }
      : options;
    await loadTrackObject(track, autoplay, reasonEnd, queueOpts);
  }

  async function triggerSkipToIncoming() {
    ensureAudioContext();
    if (window.DJUTA_MIX_STUDIO && typeof window.DJUTA_MIX_STUDIO.pauseAll === "function") {
      window.DJUTA_MIX_STUDIO.pauseAll();
    }
    if (state.crossfade.active) {
      promoteIncomingDeck("fwdbtn");
      return;
    }

    const current = getCurrentTrack();
    if (!current) {
      const pool = await ensureFallbackCatalogPool();
      if (pool.length) {
        await loadTrackObject(pool[0], true, "fwdbtn", { queueTracks: pool });
      }
      return;
    }

    const mode = state.listeningModeOverride || "autodj";
    const hasExplicitQueueNext =
      (state.queueOverriddenByEntity || mode === "normal") &&
      state.queueIndex >= 0 &&
      state.queueIndex + 1 < state.playQueue.length;

    let rec = state.incomingRecommendation;
    if (
      !rec ||
      rec.forTrackId !== current.track_id ||
      (hasExplicitQueueNext && Number(rec.track?.track_id) !== Number(state.playQueue[state.queueIndex + 1]?.track_id))
    ) {
      state.incomingRecommendation = null;
      rec = await fetchAndPreloadNextTrack(current);
    }

    const inactive = getInactiveDeck();
    if (rec && rec.track) {
      prepareInactiveDeckWithTrack(rec.track);
      if (inactive.track && inactive.audio.src) {
        if (Number(state.crossfadeSec) <= 0 || getActiveDeck().audio.paused) {
          const reqSeq = ++state.playRequestSeq;
          try {
            inactive.audio.currentTime = 0;
          } catch (_) {}
          const ok = await playAudioWithRetry(inactive.audio, reqSeq);
          if (ok) {
            state.crossfade.fromDeckId = state.activeDeckId;
            state.crossfade.toDeckId = inactive.id;
            promoteIncomingDeck("fwdbtn");
            return;
          }
          await loadTrackObject(rec.track, true, "fwdbtn");
          return;
        }

        const cfStarted = await startCrossfade(1.5, "fwdbtn", true);
        if (!cfStarted) {
          await loadTrackObject(rec.track, true, "fwdbtn");
        }
        return;
      }
      await loadTrackObject(rec.track, true, "fwdbtn");
      return;
    }

    const fallbackPool = await ensureFallbackCatalogPool();
    const seqNext = resolveSequentialNextTrack(current, fallbackPool);
    if (seqNext && Number(seqNext.track_id) !== Number(current.track_id)) {
      await loadTrackObject(seqNext, true, "fwdbtn");
      return;
    }

    commitAudioSeek(0, true);
  }

  async function triggerPreviousTrack() {
    ensureAudioContext();
    if (window.DJUTA_MIX_STUDIO && typeof window.DJUTA_MIX_STUDIO.pauseAll === "function") {
      window.DJUTA_MIX_STUDIO.pauseAll();
    }
    cancelActiveCrossfade();

    const current = getCurrentTrack();
    if (!current) {
      const pool = await ensureFallbackCatalogPool();
      if (pool.length) {
        await loadTrackObject(pool[0], true, "backbtn", { queueTracks: pool });
      }
      return;
    }

    const activeAudio = getActiveDeck().audio;
    if ((activeAudio.currentTime || 0) > 3) {
      commitAudioSeek(0, true);
      return;
    }

    while (state.playbackHistory.length > 0) {
      const histTrack = state.playbackHistory.pop();
      if (histTrack && Number(histTrack.track_id) !== Number(current.track_id) && resolveTrackStreamUrl(histTrack)) {
        await loadTrackObject(histTrack, true, "backbtn", { fromHistory: true });
        return;
      }
    }

    let prevTrack = resolveSequentialPrevTrack(current);
    if (!prevTrack) {
      const pool = await ensureFallbackCatalogPool();
      prevTrack = resolveSequentialPrevTrack(current, pool);
    }

    if (prevTrack && Number(prevTrack.track_id) !== Number(current.track_id)) {
      await loadTrackObject(prevTrack, true, "backbtn", { fromHistory: true });
      return;
    }

    commitAudioSeek(0, true);
  }

  function hasActiveLibraryFilters() {
    return Boolean(
      state.searchQuery ||
      state.selectedMacroGenre ||
      state.selectedGenreFilter ||
      state.selectedAlbumId ||
      state.selectedArtist ||
      state.selectedAlbum ||
      state.selectedCamelot ||
      state.selectedLanguage ||
      (state.selectedSort && state.selectedSort !== "title")
    );
  }

  function isRetentionFilterActive() {
    return state.selectedGenreFilter === "__untagged__" || state.selectedLanguage === "unknown";
  }

  function clearRetainedEditedTracks() {
    state.retainedEditedTrackIds.clear();
    state.retainedEditedTracks.clear();
  }

  function syncSelectionWithVisibleTracks() {
    const visibleIds = new Set(state.tracks.map((t) => Number(t.track_id)));
    for (const tid of Array.from(state.selectedTrackIds)) {
      if (!visibleIds.has(Number(tid))) {
        state.selectedTrackIds.delete(tid);
      }
    }
  }

  function renderUndoButton() {
    if (!el.btnInspectorUndo) return;
    const latest = state.undoStack[state.undoStack.length - 1] || null;
    if (!latest) {
      el.btnInspectorUndo.disabled = true;
      el.btnInspectorUndo.textContent = "↶ Deshacer";
      el.btnInspectorUndo.title = "No hay acciones de lote recientes para revertir";
      return;
    }
    el.btnInspectorUndo.disabled = state.undoInFlight;
    el.btnInspectorUndo.textContent = `↶ Deshacer (${latest.label})`;
    el.btnInspectorUndo.title = `Revertir último cambio: ${latest.label}`;
  }

  function pushUndoAction(action) {
    if (!action || !Array.isArray(action.items) || !action.items.length) return;
    state.undoStack.push(action);
    if (state.undoStack.length > MAX_UNDO_STACK) {
      state.undoStack.splice(0, state.undoStack.length - MAX_UNDO_STACK);
    }
    renderUndoButton();
  }

  function applyTrackMutationsToPools(updatedTracks) {
    if (!Array.isArray(updatedTracks) || !updatedTracks.length) return;
    const mapById = new Map();
    for (const ut of updatedTracks) {
      mapById.set(Number(ut.track_id), ut);
    }
    for (const pool of [state.tracks, state.libAllTracksCache, state.libEntityTracks, state.playQueue]) {
      for (const listItem of pool) {
        if (!listItem) continue;
        const upd = mapById.get(Number(listItem.track_id));
        if (!upd) continue;
        if (upd.genres !== undefined) listItem.genres = upd.genres || [];
        if (upd.genre_items !== undefined) listItem.genre_items = upd.genre_items || [];
        if (upd.language !== undefined) listItem.language = upd.language;
      }
    }
    for (const [tid, retained] of state.retainedEditedTracks.entries()) {
      const upd = mapById.get(Number(tid));
      if (!upd || !retained) continue;
      if (upd.genres !== undefined) retained.genres = upd.genres || [];
      if (upd.genre_items !== undefined) retained.genre_items = upd.genre_items || [];
      if (upd.language !== undefined) retained.language = upd.language;
    }
    for (const deck of [state.decks.A, state.decks.B]) {
      if (deck.track && mapById.has(Number(deck.track.track_id))) {
        const upd = mapById.get(Number(deck.track.track_id));
        if (upd.genres !== undefined) deck.track.genres = upd.genres || [];
        if (upd.genre_items !== undefined) deck.track.genre_items = upd.genre_items || [];
        if (upd.language !== undefined) deck.track.language = upd.language;
      }
    }
    const cur = getCurrentTrack();
    if (cur && mapById.has(Number(cur.track_id))) {
      renderCurrentTrackUI(cur, false);
    }
  }

  async function executeUndoAction() {
    if (state.undoInFlight || !state.undoStack.length) return;
    const action = state.undoStack[state.undoStack.length - 1];
    state.undoInFlight = true;
    renderUndoButton();
    try {
      const res = await fetch("/api/library/batch-restore", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ items: action.items }),
      });
      if (!res.ok) return;
      const data = await res.json();
      state.undoStack.pop();
      applyTrackMutationsToPools(data.updated_tracks || []);
      await Promise.allSettled([checkServerHealth(), loadGenres()]);
      if (isRetentionFilterActive()) {
        for (const ut of data.updated_tracks || []) {
          state.retainedEditedTrackIds.add(Number(ut.track_id));
        }
        renderDrawerList();
      } else {
        await refreshCatalog({ append: false });
      }
      renderHomeCenter();
      if (window.DJUTA_MIX_STUDIO && typeof window.DJUTA_MIX_STUDIO.refreshCatalog === "function") {
        window.DJUTA_MIX_STUDIO.refreshCatalog();
      }
      if (el.wrappedDrawer && !el.wrappedDrawer.classList.contains("hidden")) {
        loadWrappedDashboard();
      }
    } catch (_) {
    } finally {
      state.undoInFlight = false;
      renderUndoButton();
    }
  }

  function syncSearchClearButton() {
    if (!el.btnClearSearch || !el.searchInput) return;
    const hasText = Boolean(el.searchInput.value && el.searchInput.value.trim().length > 0);
    el.btnClearSearch.classList.toggle("hidden", !hasText);
  }

  function clearLibraryFilters() {
    clearRetainedEditedTracks();
    state.searchQuery = "";
    state.selectedMacroGenre = "";
    state.selectedGenreFilter = "";
    state.selectedAlbumId = null;
    state.selectedArtist = "";
    state.selectedAlbum = "";
    state.selectedCamelot = "";
    state.selectedLanguage = "";
    state.selectedSort = "title";
    state.quickSelectionFilter = "";
    state.quickSelectionMessage = "";
    if (el.searchInput) el.searchInput.value = "";
    syncSearchClearButton();
    if (el.filterArtist) el.filterArtist.value = "";
    if (el.filterAlbum) el.filterAlbum.value = "";
    if (el.filterCamelot) el.filterCamelot.value = "";
    if (el.filterLanguage) el.filterLanguage.value = "";
    if (el.filterSort) el.filterSort.value = "title";
    refreshCatalog({ append: false });
    renderBatchGenreBar();
  }

  function syncTrackFavoriteInState(trackId, isFav, likedAtUtc = null) {
    const applyFav = (t) => {
      if (t && t.track_id === trackId) {
        t.is_favorite = Boolean(isFav);
        t.liked_at_utc = likedAtUtc;
      }
    };
    state.tracks.forEach(applyFav);
    state.libEntityTracks.forEach(applyFav);
    state.libAllTracksCache.forEach(applyFav);
    applyFav(state.decks.A.track);
    applyFav(state.decks.B.track);
    const cur = getCurrentTrack();
    if (cur && cur.track_id === trackId) {
      renderCurrentTrackUI(cur, false);
    }
    if ((state.libCenterMode === "favorites" || state.homeCenterMode === "favorites") && !isFav) {
      state.libEntityTracks = state.libEntityTracks.filter((t) => t.track_id !== trackId);
      if (state.libSelectedEntity) {
        state.libSelectedEntity.sub = `${state.libEntityTracks.length} pista${state.libEntityTracks.length === 1 ? "" : "s"} guardada${state.libEntityTracks.length === 1 ? "" : "s"}`;
      }
    }
    renderLibrarySidebar();
    renderDrawerList();
    renderHomeCenter();
  }

  async function toggleFavoriteTrack(trackId) {
    if (!trackId) return;
    try {
      const res = await fetch(`/api/tracks/${trackId}/favorite`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      if (!res.ok) return;
      const data = await res.json();
      state.favoritesPlayableCount = Number(data.favorites_count ?? state.favoritesPlayableCount);
      syncTrackFavoriteInState(trackId, Boolean(data.is_favorite), data.liked_at_utc || null);
      await loadGenres();
      if (state.selectedGenreFilter === "__favorites__" && !data.is_favorite) {
        refreshCatalog({ append: false });
      }
    } catch (_) {}
  }

  function renderMaintenanceCounters() {
    const localTotal = Number(state.playableCount || 0);
    const missingGenres = Number(state.untaggedPlayableCount || 0);
    const missingLangs = Number(state.unknownLanguagePlayableCount || 0);

    if (el.btnSelectMissingGenre) {
      el.btnSelectMissingGenre.textContent = `Sin género (${missingGenres})`;
      el.btnSelectMissingGenre.classList.toggle("is-active", state.quickSelectionFilter === "missing_genre");
    }
    if (el.btnSelectMissingLanguage) {
      el.btnSelectMissingLanguage.textContent = `Sin idioma (${missingLangs})`;
      el.btnSelectMissingLanguage.classList.toggle("is-active", state.quickSelectionFilter === "missing_language");
    }
    if (el.maintenanceLocalCounters) {
      const genreBatchHint = missingGenres > 50
        ? ` (en lotes de 50: ${Math.ceil(missingGenres / 50)} tandas)`
        : "";
      el.maintenanceLocalCounters.textContent =
        `Locales activas: ${localTotal} · Sin género: ${missingGenres}${genreBatchHint} · Sin idioma: ${missingLangs}`;
    }
    if (el.autoTagStatus && !state.autoTagInFlight && !state.autoTagNextOffset) {
      if (missingGenres > 50) {
        el.autoTagStatus.textContent =
          `${missingGenres} pistas locales sin género. Se procesarán en lotes de 50 (aprox. ${Math.ceil(missingGenres / 50)} tandas) sin sobrescribir etiquetas.`;
      } else if (missingGenres > 0) {
        el.autoTagStatus.textContent =
          `${missingGenres} pista${missingGenres === 1 ? "" : "s"} local${missingGenres === 1 ? "" : "es"} sin género lista${missingGenres === 1 ? "" : "s"} para lote (máx. 50) sin sobrescribir.`;
      } else {
        el.autoTagStatus.textContent =
          "Todas las pistas locales activas ya tienen al menos un género asignado.";
      }
    }
  }

  async function selectPendingLocalTracks(kind) {
    clearRetainedEditedTracks();
    const isGenre = kind === "missing_genre";
    state.drawerTab = "tracks";
    state.searchQuery = "";
    state.selectedMacroGenre = "";
    state.selectedAlbumId = null;
    state.selectedArtist = "";
    state.selectedAlbum = "";
    state.selectedCamelot = "";
    state.selectedSort = "title";
    if (el.searchInput) el.searchInput.value = "";
    syncSearchClearButton();
    if (el.filterArtist) el.filterArtist.value = "";
    if (el.filterAlbum) el.filterAlbum.value = "";
    if (el.filterCamelot) el.filterCamelot.value = "";
    if (el.filterSort) el.filterSort.value = "title";
    if (el.drawerList) el.drawerList.scrollTop = 0;

    if (isGenre) {
      state.selectedGenreFilter = "__untagged__";
      state.selectedLanguage = "";
      if (el.filterLanguage) el.filterLanguage.value = "";
    } else {
      state.selectedGenreFilter = "";
      state.selectedLanguage = "unknown";
      if (el.filterLanguage) el.filterLanguage.value = "unknown";
    }

    try {
      const [idsRes] = await Promise.all([
        fetch(`/api/library/filter-ids?kind=${encodeURIComponent(kind)}`, { cache: "no-store" }),
        refreshCatalog({ append: false }),
      ]);
      if (idsRes && idsRes.ok) {
        const data = await idsRes.json();
        const ids = Array.isArray(data.track_ids) ? data.track_ids : [];
        state.selectedTrackIds = new Set(ids);
        syncSelectionWithVisibleTracks();
        state.quickSelectionFilter = kind;
        const label = isGenre ? "sin género" : "sin idioma";
        state.quickSelectionMessage = `${state.selectedTrackIds.size} pista${state.selectedTrackIds.size === 1 ? "" : "s"} ${label} seleccionada${state.selectedTrackIds.size === 1 ? "" : "s"}`;
        if (isGenre) {
          state.untaggedPlayableCount = ids.length;
        } else {
          state.unknownLanguagePlayableCount = ids.length;
        }
      }
    } catch (_) {}

    if (el.drawerList) el.drawerList.scrollTop = 0;
    renderDrawerList();
    renderBatchGenreBar();
    renderMaintenanceCounters();
  }

  async function loadGenres() {
    try {
      const res = await fetch("/api/genres", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      state.genres = Array.isArray(data.items) ? data.items : [];
      state.untaggedPlayableCount = Number(data.untagged_playable_count || 0);
      if (data.unknown_language_playable_count !== undefined) {
        state.unknownLanguagePlayableCount = Number(data.unknown_language_playable_count || 0);
      }
      if (data.playable_tracks_count !== undefined) {
        state.playableCount = Number(data.playable_tracks_count || 0);
      }
      state.favoritesPlayableCount = Number(data.favorites_playable_count || 0);
      renderGenreChips();
      renderBatchGenreBar();
      renderMaintenanceCounters();
    } catch (_) {}
  }

  function renderBatchGenreBar() {
    if (!el.batchGenreBar) return;
    const selCount = state.selectedTrackIds.size;
    const hasSelection = selCount > 0;
    el.batchGenreBar.classList.remove("hidden");

    if (el.batchSelectedCount) {
      el.batchSelectedCount.textContent = `${selCount} pista${selCount === 1 ? "" : "s"} seleccionada${selCount === 1 ? "" : "s"}`;
      el.batchSelectedCount.classList.toggle("has-selection", hasSelection);
    }

    if (el.inspectorFilterSummary) {
      if (state.quickSelectionMessage) {
        el.inspectorFilterSummary.textContent = state.quickSelectionMessage;
        el.inspectorFilterSummary.classList.remove("hidden");
      } else {
        el.inspectorFilterSummary.textContent = "";
        el.inspectorFilterSummary.classList.add("hidden");
      }
    }
    if (el.btnSelectMissingGenre) {
      el.btnSelectMissingGenre.classList.toggle("is-active", state.quickSelectionFilter === "missing_genre");
    }
    if (el.btnSelectMissingLanguage) {
      el.btnSelectMissingLanguage.classList.toggle("is-active", state.quickSelectionFilter === "missing_language");
    }

    if (el.batchEmptyHint) {
      el.batchEmptyHint.classList.toggle("hidden", hasSelection);
    }
    if (el.batchEditorControls) {
      el.batchEditorControls.classList.toggle("is-disabled", !hasSelection);
    }

    if (el.batchGenreChips) {
      el.batchGenreChips.innerHTML = "";
      for (const g of state.genres) {
        const btn = document.createElement("button");
        btn.type = "button";
        const active = state.batchSelectedGenreIds.has(g.genre_id);
        btn.className = `chip-btn ${active ? "active" : ""}`;
        btn.textContent = g.genre_name;
        btn.disabled = !hasSelection;
        btn.addEventListener("click", () => {
          if (!state.selectedTrackIds.size) return;
          if (state.batchSelectedGenreIds.has(g.genre_id)) {
            state.batchSelectedGenreIds.delete(g.genre_id);
          } else {
            state.batchSelectedGenreIds.add(g.genre_id);
          }
          renderBatchGenreBar();
        });
        el.batchGenreChips.appendChild(btn);
      }
    }

    if (el.inputNewGenre) el.inputNewGenre.disabled = !hasSelection;
    if (el.btnCreateGenre) el.btnCreateGenre.disabled = !hasSelection;
    if (el.btnBatchClearSel) el.btnBatchClearSel.disabled = !hasSelection;
    if (el.selectBatchLanguage) el.selectBatchLanguage.disabled = !hasSelection;

    const hasGenrePicked = state.batchSelectedGenreIds.size > 0;
    const hasLangPicked = Boolean(el.selectBatchLanguage && el.selectBatchLanguage.value !== "");

    if (el.btnBatchApplyLanguage) {
      el.btnBatchApplyLanguage.disabled = !hasSelection || !hasLangPicked;
      el.btnBatchApplyLanguage.textContent = hasSelection ? `Aplicar idioma (${selCount})` : "Aplicar idioma";
    }
    if (el.btnBatchAddGenres) {
      el.btnBatchAddGenres.disabled = !hasSelection || !hasGenrePicked;
      el.btnBatchAddGenres.textContent = hasSelection ? `+ Añadir (${selCount})` : "+ Añadir seleccionados";
    }
    if (el.btnBatchRemoveGenres) {
      el.btnBatchRemoveGenres.disabled = !hasSelection || !hasGenrePicked;
      el.btnBatchRemoveGenres.textContent = hasSelection ? `− Quitar (${selCount})` : "− Quitar seleccionados";
    }
    if (el.btnBatchApplyChanges) {
      el.btnBatchApplyChanges.disabled = !hasSelection || (!hasGenrePicked && !hasLangPicked);
      el.btnBatchApplyChanges.textContent = hasSelection ? `Aplicar cambios (${selCount})` : "Aplicar cambios";
    }
    renderUndoButton();
  }

  function markRetainedIfActive(trackIds) {
    if (!isRetentionFilterActive()) return false;
    const idSet = new Set(trackIds.map((id) => Number(id)));
    for (const item of state.tracks) {
      if (idSet.has(Number(item.track_id))) {
        state.retainedEditedTrackIds.add(Number(item.track_id));
        state.retainedEditedTracks.set(Number(item.track_id), item);
      }
    }
    return true;
  }

  async function applyBatchChanges() {
    const trackIds = Array.from(state.selectedTrackIds);
    const genreIds = Array.from(state.batchSelectedGenreIds);
    const language = el.selectBatchLanguage ? String(el.selectBatchLanguage.value || "") : "";
    const applyGenres = genreIds.length > 0;
    const applyLang = language !== "";
    if (!trackIds.length || (!applyGenres && !applyLang)) return;

    if (el.btnBatchApplyChanges) el.btnBatchApplyChanges.disabled = true;
    try {
      let genresData = null;
      let langData = null;

      if (applyGenres) {
        const gRes = await fetch("/api/tracks/batch-genres", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ track_ids: trackIds, add_genre_ids: genreIds }),
        });
        if (gRes.ok) {
          genresData = await gRes.json();
          applyTrackMutationsToPools(genresData.updated_tracks || []);
        }
      }

      if (applyLang) {
        const lRes = await fetch("/api/library/language", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ track_ids: trackIds, language }),
        });
        if (lRes.ok) {
          langData = await lRes.json();
          applyTrackMutationsToPools(trackIds.map((tid) => ({ track_id: tid, language })));
        }
      }

      const combinedMap = new Map();
      if (genresData && Array.isArray(genresData.previous_state)) {
        for (const item of genresData.previous_state) {
          const tid = Number(item.track_id);
          combinedMap.set(tid, { track_id: tid, genre_ids: item.genre_ids });
        }
      }
      if (langData && Array.isArray(langData.previous_state)) {
        for (const item of langData.previous_state) {
          const tid = Number(item.track_id);
          const entry = combinedMap.get(tid) || { track_id: tid };
          entry.language = item.language;
          combinedMap.set(tid, entry);
        }
      }

      if (combinedMap.size > 0) {
        const cnt = combinedMap.size;
        const actionDesc = (genresData && langData)
          ? "cambios"
          : (genresData ? "géneros" : "idioma");
        pushUndoAction({
          kind: (genresData && langData) ? "combined" : (genresData ? "genres" : "language"),
          label: `${actionDesc} en ${cnt} pista${cnt === 1 ? "" : "s"}`,
          items: Array.from(combinedMap.values()),
        });
      }

      if (!genresData && !langData) return;

      // Limpiar solo píldoras y selector de idioma; mantener pistas seleccionadas visibles
      if (genresData) state.batchSelectedGenreIds.clear();
      if (langData && el.selectBatchLanguage) el.selectBatchLanguage.value = "";
      state.quickSelectionFilter = "";
      state.quickSelectionMessage = "";

      const retainInPlace = markRetainedIfActive(trackIds);
      const shouldReloadCatalog = !retainInPlace && Boolean(
        (genresData && state.selectedGenreFilter) || (langData && state.selectedLanguage)
      );

      await Promise.allSettled([checkServerHealth(), loadGenres()]);
      if (shouldReloadCatalog) {
        await refreshCatalog({ append: false });
      } else {
        syncSelectionWithVisibleTracks();
        renderDrawerList();
      }
      renderHomeCenter();
      if (window.DJUTA_MIX_STUDIO && typeof window.DJUTA_MIX_STUDIO.refreshCatalog === "function") {
        window.DJUTA_MIX_STUDIO.refreshCatalog();
      }
      if (el.wrappedDrawer && !el.wrappedDrawer.classList.contains("hidden")) {
        loadWrappedDashboard();
      }
    } catch (_) {
    } finally {
      renderBatchGenreBar();
    }
  }

  async function applyBatchGenres(mode) {
    const trackIds = Array.from(state.selectedTrackIds);
    const genreIds = Array.from(state.batchSelectedGenreIds);
    if (!trackIds.length || !genreIds.length) return;

    const payload = mode === "remove"
      ? { track_ids: trackIds, remove_genre_ids: genreIds }
      : { track_ids: trackIds, add_genre_ids: genreIds };

    try {
      const res = await fetch("/api/tracks/batch-genres", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) return;
      const data = await res.json();

      if (Array.isArray(data.previous_state) && data.previous_state.length) {
        const count = data.previous_state.length;
        const verb = mode === "remove" ? "quitar géneros" : "géneros";
        pushUndoAction({
          kind: "genres",
          label: `${verb} en ${count} pista${count === 1 ? "" : "s"}`,
          items: data.previous_state,
        });
      }

      applyTrackMutationsToPools(data.updated_tracks || []);

      // Cero píldoras pegajosas; conservar selección visible para seguir editando
      state.batchSelectedGenreIds.clear();
      state.quickSelectionFilter = "";
      state.quickSelectionMessage = "";

      const retainInPlace = markRetainedIfActive(trackIds);

      await Promise.allSettled([checkServerHealth(), loadGenres()]);
      if (state.selectedGenreFilter && !retainInPlace) {
        await refreshCatalog({ append: false });
      } else {
        syncSelectionWithVisibleTracks();
        renderDrawerList();
      }
      renderHomeCenter();
      if (window.DJUTA_MIX_STUDIO && typeof window.DJUTA_MIX_STUDIO.refreshCatalog === "function") {
        window.DJUTA_MIX_STUDIO.refreshCatalog();
      }
      if (el.wrappedDrawer && !el.wrappedDrawer.classList.contains("hidden")) {
        loadWrappedDashboard();
      }
    } catch (_) {}
  }

  async function runAutoTagGenres(origin) {
    if (state.autoTagInFlight) return;
    state.autoTagInFlight = true;
    if (el.btnAutoTagLibrary) el.btnAutoTagLibrary.disabled = true;
    if (el.btnAutoTagSettings) el.btnAutoTagSettings.disabled = true;

    const selectedIds = origin === "library" ? Array.from(state.selectedTrackIds) : [];
    const payload = selectedIds.length > 0
      ? { track_ids: selectedIds, only_missing: true, only_untagged: true, batch_size: 50 }
      : { only_missing: true, only_untagged: true, batch_size: 50, offset: state.autoTagNextOffset };

    const progressMsg = selectedIds.length > 0
      ? `Procesando lote (máx. 50 de ${selectedIds.length} sel., sin sobrescribir)…`
      : "Procesando lote de hasta 50 pistas locales sin género…";
    if (el.autoTagStatus) {
      el.autoTagStatus.textContent = progressMsg;
      el.autoTagStatus.classList.remove("hidden");
    }
    if (el.maintenanceStatus) {
      el.maintenanceStatus.textContent = progressMsg;
    }

    try {
      const res = await fetch("/api/library/auto-tag-genres", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      const data = await res.json();
      const mapById = new Map();
      for (const ut of data.updated_tracks || []) {
        mapById.set(ut.track_id, ut);
      }
      for (const pool of [state.tracks, state.libAllTracksCache, state.libEntityTracks]) {
        for (const listItem of pool) {
          const upd = mapById.get(listItem.track_id);
          if (upd) {
            listItem.genres = upd.genres || [];
            listItem.genre_items = upd.genre_items || [];
          }
        }
      }
      for (const deck of [state.decks.A, state.decks.B]) {
        if (deck.track && mapById.has(deck.track.track_id)) {
          const upd = mapById.get(deck.track.track_id);
          deck.track.genres = upd.genres || [];
          deck.track.genre_items = upd.genre_items || [];
        }
      }
      const cur = getCurrentTrack();
      if (cur && mapById.has(cur.track_id)) {
        renderCurrentTrackUI(cur, false);
      }

      if (selectedIds.length === 0) {
        state.autoTagNextOffset = Number(data.next_offset || 0);
      } else if (Number(data.remaining_pending || 0) === 0) {
        state.autoTagNextOffset = 0;
      }

      await Promise.allSettled([
        checkServerHealth(),
        loadGenres(),
        loadLibraryFacets(),
        refreshCatalog({ append: false }),
      ]);
      renderHomeCenter();
      if (el.wrappedDrawer && !el.wrappedDrawer.classList.contains("hidden")) {
        loadWrappedDashboard();
      }

      const errSuffix = data.network_errors ? `, ${data.network_errors} errores de red` : "";
      const rem = Number(data.remaining_pending || 0);
      const pendingSuffix = rem > 0
        ? ` · Pendientes locales: ${rem} (pulsa de nuevo para el siguiente lote de 50)`
        : " · 0 pendientes en library/";
      const summaryTxt = `Lote (${data.processed}): ${data.tagged} etiquetadas, ${data.skipped_no_match} sin coincidencia${errSuffix}${pendingSuffix}`;
      if (el.autoTagStatus) {
        el.autoTagStatus.textContent = summaryTxt;
        el.autoTagStatus.classList.remove("hidden");
      }
      if (el.maintenanceStatus) {
        el.maintenanceStatus.textContent = `Auto-etiquetado: ${summaryTxt}.`;
      }
    } catch (_) {
      const errTxt = "Error al consultar géneros en red.";
      if (el.autoTagStatus) {
        el.autoTagStatus.textContent = errTxt;
        el.autoTagStatus.classList.remove("hidden");
      }
      if (el.maintenanceStatus) {
        el.maintenanceStatus.textContent = errTxt;
      }
    } finally {
      state.autoTagInFlight = false;
      if (el.btnAutoTagLibrary) el.btnAutoTagLibrary.disabled = false;
      if (el.btnAutoTagSettings) el.btnAutoTagSettings.disabled = false;
    }
  }

  function syncSelectVisibleCheckbox() {
    if (!el.chkSelectVisible) return;
    if (state.drawerTab !== "tracks" || !state.tracks.length) {
      el.chkSelectVisible.checked = false;
      el.chkSelectVisible.indeterminate = false;
      el.chkSelectVisible.disabled = true;
      return;
    }
    el.chkSelectVisible.disabled = false;
    const selectedVisible = state.tracks.filter((t) => state.selectedTrackIds.has(t.track_id)).length;
    el.chkSelectVisible.checked = selectedVisible > 0 && selectedVisible === state.tracks.length;
    el.chkSelectVisible.indeterminate = selectedVisible > 0 && selectedVisible < state.tracks.length;
  }

  function populateFacetSelect(selectEl, items, defaultLabel, currentValue) {
    if (!selectEl) return;
    selectEl.innerHTML = "";
    const defOpt = document.createElement("option");
    defOpt.value = "";
    defOpt.textContent = defaultLabel;
    selectEl.appendChild(defOpt);
    for (const val of items) {
      const opt = document.createElement("option");
      opt.value = val;
      opt.textContent = val;
      if (val === currentValue) opt.selected = true;
      selectEl.appendChild(opt);
    }
    if (currentValue && !items.includes(currentValue)) {
      selectEl.value = "";
    }
  }

  async function loadLibraryFacets() {
    try {
      const res = await fetch("/api/library/facets?playable_only=true", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      state.facets = {
        artists: Array.isArray(data.artists) ? data.artists : [],
        albums: Array.isArray(data.albums) ? data.albums : [],
        camelot_keys: Array.isArray(data.camelot_keys) ? data.camelot_keys : [],
        bpm_range: data.bpm_range || { min: null, max: null },
      };
      populateFacetSelect(el.filterArtist, state.facets.artists, "Todos los artistas", state.selectedArtist);
      populateFacetSelect(el.filterAlbum, state.facets.albums, "Todos los álbumes", state.selectedAlbum);
      populateFacetSelect(el.filterCamelot, state.facets.camelot_keys, "Camelot: Todas", state.selectedCamelot);
      rebuildArtistsIndex();
      renderLibrarySidebar();
    } catch (_) {}
  }

  function rebuildArtistsIndex() {
    const map = new Map();
    for (const name of state.facets.artists || []) {
      if (name) {
        map.set(name.toLowerCase(), { name, count: 0, coverUrl: null });
      }
    }
    const sourceTracks = state.libAllTracksCache.length ? state.libAllTracksCache : state.tracks;
    for (const t of sourceTracks) {
      const names = [t.primary_artist, ...(Array.isArray(t.featured_artists) ? t.featured_artists : [])].filter(Boolean);
      const seenTrackArtists = new Set();
      for (const rawName of names) {
        const key = String(rawName).trim().toLowerCase();
        if (!key || seenTrackArtists.has(key)) continue;
        seenTrackArtists.add(key);
        let entry = map.get(key);
        if (!entry) {
          entry = { name: String(rawName).trim(), count: 0, coverUrl: null };
          map.set(key, entry);
        }
        entry.count += 1;
        if (!entry.coverUrl && t.palette && t.palette.url) {
          entry.coverUrl = t.palette.url;
        }
      }
    }
    state.libArtistsIndex = Array.from(map.values()).sort((a, b) => a.name.localeCompare(b.name));
  }

  async function loadLibrarySidebarData() {
    try {
      const [libRes, setsRes] = await Promise.allSettled([
        fetch("/api/library?playable_only=true&limit=300&sort=title", { cache: "no-store" }),
        fetch("/api/mix/sets", { cache: "no-store" }),
      ]);
      if (libRes.status === "fulfilled" && libRes.value.ok) {
        const lData = await libRes.value.json();
        state.libAllTracksCache = Array.isArray(lData.items) ? lData.items : [];
        rebuildArtistsIndex();
      }
      if (setsRes.status === "fulfilled" && setsRes.value.ok) {
        const sData = await setsRes.value.json();
        state.libSets = Array.isArray(sData.items) ? sData.items : [];
      }
    } catch (_) {}
    renderLibrarySidebar();
    renderHomeDashboard();
  }

  async function loadHomeWrappedArtists() {
    try {
      const res = await fetch("/api/wrapped?scope=local", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      state.homeTopArtists = Array.isArray(data.top_artists) ? data.top_artists : [];
      renderHomeDashboard();
    } catch (_) {}
  }

  function resolveAlbumCoverUrl(alb) {
    if (!alb) return null;
    if (alb.cover_url) return alb.cover_url;
    if (alb.palette && alb.palette.url) return alb.palette.url;
    const pool = state.libAllTracksCache.length ? state.libAllTracksCache : state.tracks;
    const targetId = alb.album_id != null ? Number(alb.album_id) : null;
    const targetTitle = String(alb.album_title || "").trim().toLowerCase();
    for (const t of pool) {
      if (!t) continue;
      const url = t.cover_url || (t.palette && t.palette.url) || null;
      if (!url) continue;
      if (targetId !== null && t.album_id != null && Number(t.album_id) === targetId) {
        return url;
      }
      if (targetTitle && String(t.album_title || "").trim().toLowerCase() === targetTitle) {
        return url;
      }
    }
    return null;
  }

  function renderLibrarySidebar() {
    if (!el.libSidebarList) return;
    if (el.btnHomeOverview) {
      el.btnHomeOverview.classList.toggle("is-active", state.homeCenterMode === "overview");
    }
    if (el.btnLibAllTracks) {
      el.btnLibAllTracks.classList.toggle("is-active", state.activeMainView === "library");
    }
    if (el.libQuickFilters) {
      el.libQuickFilters.querySelectorAll("[data-lib-section]").forEach((btn) => {
        const sec = btn.getAttribute("data-lib-section");
        btn.classList.toggle("active", sec === state.libSidebarSection);
      });
    }

    el.libSidebarList.innerHTML = "";
    const sec = state.libSidebarSection;

    if (sec === "albums") {
      if (!state.albums.length) {
        el.libSidebarList.innerHTML = `<div class="lyrics-empty"><p>No hay álbumes indexados.</p></div>`;
        return;
      }
      for (const alb of state.albums) {
        const isAct = state.homeCenterMode === "album" && state.libSelectedEntity && state.libSelectedEntity.id === alb.album_id;
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = `lib-sidebar-item ${isAct ? "active" : ""}`;
        const albCoverUrl = resolveAlbumCoverUrl(alb);
        const thumb = albCoverUrl
          ? `<img class="lib-sidebar-thumb" src="${albCoverUrl}" alt="" loading="lazy" />`
          : `<div class="lib-sidebar-thumb">💿</div>`;
        btn.innerHTML = `
          ${thumb}
          <div class="lib-meta">
            <div class="lib-title">${escapeHtml(alb.album_title)}</div>
            <div class="lib-sub">${escapeHtml(alb.primary_artist)} · ${alb.playable_track_count} pistas</div>
          </div>
        `;
        btn.addEventListener("click", () => openLibraryAlbum(alb));
        el.libSidebarList.appendChild(btn);
      }
      return;
    }

    if (sec === "artists") {
      if (!state.libArtistsIndex.length) {
        rebuildArtistsIndex();
      }
      if (!state.libArtistsIndex.length) {
        el.libSidebarList.innerHTML = `<div class="lyrics-empty"><p>No hay artistas disponibles.</p></div>`;
        return;
      }
      for (const art of state.libArtistsIndex) {
        const isAct = state.homeCenterMode === "artist" && state.libSelectedEntity && state.libSelectedEntity.id === art.name;
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = `lib-sidebar-item ${isAct ? "active" : ""}`;
        const thumb = art.coverUrl
          ? `<img class="lib-sidebar-thumb is-artist" src="${art.coverUrl}" alt="" loading="lazy" />`
          : `<div class="lib-sidebar-thumb is-artist">🎤</div>`;
        const countTxt = art.count > 0 ? `${art.count} pista${art.count === 1 ? "" : "s"}` : "Artista";
        btn.innerHTML = `
          ${thumb}
          <div class="lib-meta">
            <div class="lib-title">${escapeHtml(art.name)}</div>
            <div class="lib-sub">${countTxt}</div>
          </div>
        `;
        btn.addEventListener("click", () => openLibraryArtist(art));
        el.libSidebarList.appendChild(btn);
      }
      return;
    }

    if (sec === "setlists") {
      if (!state.libSets.length) {
        const emptyWrap = document.createElement("div");
        emptyWrap.className = "lyrics-empty";
        emptyWrap.innerHTML = `<p>No tienes setlists guardados aún. Créalos desde Mix Studio.</p>`;
        el.libSidebarList.appendChild(emptyWrap);
        return;
      }
      for (const s of state.libSets) {
        const isAct = state.homeCenterMode === "setlist" && state.libSelectedEntity && Number(state.libSelectedEntity.setId) === Number(s.set_id);
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = `lib-sidebar-item ${isAct ? "active" : ""}`;
        const cnt = Number(s.item_count ?? 0);
        btn.innerHTML = `
          <div class="lib-sidebar-thumb">🎛</div>
          <div class="lib-meta">
            <div class="lib-title">${escapeHtml(s.name)}</div>
            <div class="lib-sub">Setlist · ${cnt} pista${cnt === 1 ? "" : "s"}</div>
          </div>
        `;
        btn.addEventListener("click", () => openLibrarySetlist(s.set_id));
        el.libSidebarList.appendChild(btn);
      }
      return;
    }

    if (sec === "favorites") {
      const favCollectionBtn = document.createElement("button");
      favCollectionBtn.type = "button";
      const isFavView = state.homeCenterMode === "favorites";
      favCollectionBtn.className = `lib-sidebar-item ${isFavView ? "active" : ""}`;
      favCollectionBtn.innerHTML = `
        <div class="lib-sidebar-thumb">♥</div>
        <div class="lib-meta">
          <div class="lib-title">Canciones Favoritas</div>
          <div class="lib-sub">${state.favoritesPlayableCount} pista${state.favoritesPlayableCount === 1 ? "" : "s"}</div>
        </div>
      `;
      favCollectionBtn.addEventListener("click", () => openLibraryFavorites());
      el.libSidebarList.appendChild(favCollectionBtn);

      const favPool = (state.libAllTracksCache.length ? state.libAllTracksCache : state.tracks).filter((t) => Boolean(t.is_favorite));
      for (const ft of favPool) {
        const itemBtn = document.createElement("button");
        itemBtn.type = "button";
        itemBtn.className = "lib-sidebar-item";
        const thumb = ft.palette?.url
          ? `<img class="lib-sidebar-thumb" src="${ft.palette.url}" alt="" loading="lazy" />`
          : `<div class="lib-sidebar-thumb">♪</div>`;
        itemBtn.innerHTML = `
          ${thumb}
          <div class="lib-meta">
            <div class="lib-title">${escapeHtml(ft.title)}</div>
            <div class="lib-sub">${escapeHtml(ft.primary_artist)}</div>
          </div>
        `;
        itemBtn.addEventListener("click", async () => {
          ensureAudioContext();
          await openLibraryFavorites();
          const idx = state.libEntityTracks.findIndex((x) => x.track_id === ft.track_id);
          if (idx >= 0) playTrackFromEntityList(idx);
        });
        el.libSidebarList.appendChild(itemBtn);
      }
    }
  }

  function renderHomeDashboard() {
    if (el.homeTopArtistsGrid) {
      el.homeTopArtistsGrid.innerHTML = "";
      const artistMetaByKey = new Map();
      for (const a of state.libArtistsIndex) {
        if (a && a.name) artistMetaByKey.set(a.name.trim().toLowerCase(), a);
      }

      const playedArtists = (state.homeTopArtists || [])
        .filter((a) => Number(a.play_count || 0) > 0)
        .sort((a, b) => (Number(b.play_count || 0) - Number(a.play_count || 0)) || (Number(b.track_count || 0) - Number(a.track_count || 0)));

      let entries = [];
      if (playedArtists.length > 0) {
        if (el.homeTopArtistsSub) el.homeTopArtistsSub.textContent = "Ordenados por reproducciones locales";
        entries = playedArtists.slice(0, 6).map((a) => {
          const meta = artistMetaByKey.get(String(a.artist_name || "").trim().toLowerCase());
          return {
            name: a.artist_name,
            count: Number(a.track_count || (meta ? meta.count : 0)),
            playCount: Number(a.play_count || 0),
            coverUrl: a.cover_url || (meta ? meta.coverUrl : null),
          };
        });
      } else {
        if (el.homeTopArtistsSub) el.homeTopArtistsSub.textContent = "Por cantidad de pistas en tu biblioteca";
        if (!state.libArtistsIndex.length) rebuildArtistsIndex();
        entries = [...state.libArtistsIndex]
          .sort((a, b) => (b.count - a.count) || a.name.localeCompare(b.name))
          .slice(0, 6)
          .map((a) => ({
            name: a.name,
            count: a.count,
            playCount: 0,
            coverUrl: a.coverUrl,
          }));
      }

      if (!entries.length) {
        el.homeTopArtistsGrid.innerHTML = `<div class="lyrics-empty"><p>Escanea tu carpeta de música para ver tus artistas destacados.</p></div>`;
      } else {
        for (const art of entries) {
          const card = document.createElement("button");
          card.type = "button";
          card.className = "home-artist-card";
          const avatarHtml = art.coverUrl
            ? `<img class="home-artist-avatar" src="${art.coverUrl}" alt="" loading="lazy" />`
            : `<div class="home-artist-avatar">🎤</div>`;
          const statTxt = art.playCount > 0
            ? `${art.playCount} reprod. · ${art.count} pista${art.count === 1 ? "" : "s"}`
            : `${art.count} pista${art.count === 1 ? "" : "s"}`;
          card.innerHTML = `
            ${avatarHtml}
            <div class="home-artist-meta">
              <div class="home-artist-name">${escapeHtml(art.name)}</div>
              <div class="home-artist-stat">${escapeHtml(statTxt)}</div>
            </div>
          `;
          card.addEventListener("click", () => openLibraryArtist(art));
          el.homeTopArtistsGrid.appendChild(card);
        }
      }
    }

    if (el.homeAlbumsGrid) {
      el.homeAlbumsGrid.innerHTML = "";
      const sortedAlbums = [...state.albums].sort((a, b) => {
        const yDiff = Number(b.release_year || 0) - Number(a.release_year || 0);
        if (yDiff !== 0) return yDiff;
        return Number(b.playable_track_count || 0) - Number(a.playable_track_count || 0);
      }).slice(0, 12);

      if (!sortedAlbums.length) {
        el.homeAlbumsGrid.innerHTML = `<div class="lyrics-empty"><p>No hay álbumes con pistas reproducibles.</p></div>`;
      } else {
        for (const alb of sortedAlbums) {
          const card = document.createElement("div");
          card.className = "home-album-card";
          card.setAttribute("role", "button");
          card.setAttribute("tabindex", "0");
          const albCoverUrl = resolveAlbumCoverUrl(alb);
          const coverHtml = albCoverUrl
            ? `<img class="home-album-cover" src="${albCoverUrl}" alt="" loading="lazy" />`
            : `<div class="home-album-fallback">💿</div>`;
          card.innerHTML = `
            <div class="home-album-cover-wrap">
              ${coverHtml}
              <button type="button" class="home-card-play-btn" title="Reproducir ${escapeHtml(alb.album_title)}" aria-label="Reproducir ${escapeHtml(alb.album_title)}">▶</button>
            </div>
            <div class="home-album-title">${escapeHtml(alb.album_title)}</div>
            <div class="home-album-sub">${escapeHtml(alb.primary_artist)} · ${alb.playable_track_count} pistas</div>
          `;
          const quickBtn = card.querySelector(".home-card-play-btn");
          if (quickBtn) {
            quickBtn.addEventListener("click", (evt) => {
              evt.stopPropagation();
              playAlbumQuick(alb);
            });
          }
          card.addEventListener("click", () => openLibraryAlbum(alb));
          card.addEventListener("keydown", (evt) => {
            if (evt.key === "Enter" || evt.key === " ") {
              evt.preventDefault();
              openLibraryAlbum(alb);
            }
          });
          el.homeAlbumsGrid.appendChild(card);
        }
      }
    }

    if (el.homeSetlistsSection && el.homeSetlistsGrid) {
      const hasSets = Array.isArray(state.libSets) && state.libSets.length > 0;
      el.homeSetlistsSection.classList.toggle("hidden", !hasSets);
      el.homeSetlistsGrid.innerHTML = "";
      if (hasSets) {
        for (const s of state.libSets) {
          const card = document.createElement("button");
          card.type = "button";
          card.className = "home-setlist-card";
          const cnt = Number(s.item_count ?? 0);
          card.innerHTML = `
            <div class="lib-sidebar-thumb">🎛</div>
            <div class="lib-meta">
              <div class="lib-title">${escapeHtml(s.name)}</div>
              <div class="lib-sub">Setlist · ${cnt} pista${cnt === 1 ? "" : "s"}</div>
            </div>
          `;
          card.addEventListener("click", () => openLibrarySetlist(s.set_id));
          el.homeSetlistsGrid.appendChild(card);
        }
      }
    }
  }

  async function playAlbumQuick(alb) {
    ensureAudioContext();
    if (!alb || !alb.album_id) return;
    try {
      const res = await fetch(`/api/library?album_id=${encodeURIComponent(alb.album_id)}&playable_only=true&limit=300&sort=artist_album`, {
        cache: "no-store",
      });
      const data = res.ok ? await res.json() : { items: [] };
      const items = Array.isArray(data.items) ? data.items : [];
      if (!items.length) return;
      if (window.DJUTA_MIX_STUDIO && typeof window.DJUTA_MIX_STUDIO.isOpen === "function" && window.DJUTA_MIX_STUDIO.isOpen()) {
        window.DJUTA_MIX_STUDIO.close({ skipViewRestore: true });
      }
      state.tracks = items;
      state.tracksTotal = items.length;
      state.tracksHasMore = false;
      state.queueOverriddenByEntity = true;
      state.playQueue = [...items];
      await loadTrackByIndex(0, true, "clickrow", { queueTracks: items });
    } catch (err) {
      console.error("[DJUTA Audio] Error al reproducir álbum desde Inicio:", err);
    }
  }

  function renderHomeCenter() {
    if (!el.homeDashboard || !el.homeEntityView) return;
    if (el.btnHomeOverview) {
      el.btnHomeOverview.classList.toggle("is-active", state.homeCenterMode === "overview");
    }
    if (el.btnLibAllTracks) {
      el.btnLibAllTracks.classList.toggle("is-active", state.activeMainView === "library");
    }

    const isEntity = state.homeCenterMode !== "overview" && Boolean(state.libSelectedEntity);
    el.homeDashboard.classList.toggle("hidden", isEntity);
    el.homeEntityView.classList.toggle("hidden", !isEntity);

    if (!isEntity) {
      renderHomeDashboard();
      return;
    }

    const ent = state.libSelectedEntity;
    if (el.libEntityType) el.libEntityType.textContent = ent.type || "COLECCIÓN";
    if (el.libEntityTitle) el.libEntityTitle.textContent = ent.title || "—";
    if (el.libEntitySub) el.libEntitySub.textContent = ent.sub || `${state.libEntityTracks.length} pistas`;
    if (el.libEntityCover && el.libEntityCoverFallback) {
      if (ent.coverUrl) {
        el.libEntityCover.src = ent.coverUrl;
        el.libEntityCover.classList.remove("hidden");
        el.libEntityCoverFallback.classList.add("hidden");
      } else {
        el.libEntityCover.classList.add("hidden");
        el.libEntityCoverFallback.textContent = ent.fallbackIcon || "💿";
        el.libEntityCoverFallback.classList.remove("hidden");
      }
    }
    if (el.btnLibPlayEntity) {
      el.btnLibPlayEntity.disabled = state.libEntityTracks.length === 0;
    }
    if (el.btnLibOpenMixStudio) {
      el.btnLibOpenMixStudio.classList.toggle("hidden", state.homeCenterMode !== "setlist");
    }

    if (!el.homeEntityList) return;
    el.homeEntityList.innerHTML = "";
    if (!state.libEntityTracks.length) {
      const emptyMsg = state.homeCenterMode === "setlist"
        ? "Este setlist aún no tiene pistas. Ábrelo en Mix Studio para añadir canciones."
        : "No hay pistas disponibles en esta selección.";
      el.homeEntityList.innerHTML = `<div class="lyrics-empty"><p>${escapeHtml(emptyMsg)}</p></div>`;
      return;
    }

    state.libEntityTracks.forEach((t, idx) => {
      const row = buildTrackRowElement(t, idx, {
        allowSelect: false,
        showOrderNumber: true,
        onPlay: () => playTrackFromEntityList(idx),
      });
      el.homeEntityList.appendChild(row);
    });
  }

  function switchToHomeOverview() {
    state.homeCenterMode = "overview";
    state.libCenterMode = "all";
    state.libSelectedEntity = null;
    if (state.activeMainView !== "home") {
      setActiveMainView("home");
      return;
    }
    renderLibrarySidebar();
    renderHomeCenter();
  }

  async function switchToAllTracksView() {
    state.libCenterMode = "all";
    state.drawerTab = "tracks";
    if (state.selectedAlbumId !== null) {
      state.selectedAlbumId = null;
    }
    setActiveMainView("library");
    await refreshCatalog({ append: false });
  }

  async function openLibraryAlbum(alb) {
    if (!alb) return;
    try {
      const res = await fetch(`/api/library?album_id=${encodeURIComponent(alb.album_id)}&playable_only=true&limit=300&sort=artist_album`, {
        cache: "no-store",
      });
      const data = res.ok ? await res.json() : { items: [] };
      const items = Array.isArray(data.items) ? data.items : [];
      state.homeCenterMode = "album";
      state.libCenterMode = "album";
      state.libEntityTracks = items;
      state.libSelectedEntity = {
        type: "ÁLBUM",
        id: alb.album_id,
        title: alb.album_title,
        sub: `${alb.primary_artist}${alb.release_year ? " · " + alb.release_year : ""} · ${items.length} pista${items.length === 1 ? "" : "s"}`,
        coverUrl: resolveAlbumCoverUrl(alb) || (items[0] && (items[0].cover_url || (items[0].palette && items[0].palette.url))) || null,
        fallbackIcon: "💿",
        setId: null,
      };
      if (state.activeMainView !== "home") {
        state.activeMainView = "home";
        state.lastExploreView = "home";
        syncTopNavTabs();
      }
      renderLibrarySidebar();
      renderHomeCenter();
    } catch (_) {}
  }

  async function openLibraryArtist(art) {
    if (!art || !art.name) return;
    try {
      const res = await fetch(`/api/library?artist=${encodeURIComponent(art.name)}&playable_only=true&limit=300&sort=artist_album`, {
        cache: "no-store",
      });
      const data = res.ok ? await res.json() : { items: [] };
      const rawItems = Array.isArray(data.items) ? data.items : [];
      const targetLow = art.name.trim().toLowerCase();
      const exactItems = rawItems.filter((t) => {
        if (String(t.primary_artist || "").trim().toLowerCase() === targetLow) return true;
        if (Array.isArray(t.featured_artists) && t.featured_artists.some((fa) => String(fa || "").trim().toLowerCase() === targetLow)) {
          return true;
        }
        return false;
      });
      const items = exactItems.length ? exactItems : rawItems;
      state.homeCenterMode = "artist";
      state.libCenterMode = "artist";
      state.libEntityTracks = items;
      state.libSelectedEntity = {
        type: "ARTISTA",
        id: art.name,
        title: art.name,
        sub: `${items.length} pista${items.length === 1 ? "" : "s"} en tu biblioteca local`,
        coverUrl: art.coverUrl || (items[0] && items[0].palette && items[0].palette.url) || null,
        fallbackIcon: "🎤",
        setId: null,
      };
      if (state.activeMainView !== "home") {
        state.activeMainView = "home";
        state.lastExploreView = "home";
        syncTopNavTabs();
      }
      renderLibrarySidebar();
      renderHomeCenter();
    } catch (_) {}
  }

  async function openLibrarySetlist(setId) {
    if (!setId) return;
    try {
      const res = await fetch(`/api/mix/sets/${encodeURIComponent(setId)}`, { cache: "no-store" });
      if (!res.ok) return;
      const detail = await res.json();
      const orderedTracks = (detail.items || []).map((it) => it.track).filter(Boolean);
      const avgTxt = detail.items && detail.items.length > 1
        ? ` · Compatibilidad media ${Number(detail.average_score || 0).toFixed(1)}/100`
        : "";
      state.homeCenterMode = "setlist";
      state.libCenterMode = "setlist";
      state.libEntityTracks = orderedTracks;
      state.libSelectedEntity = {
        type: "SETLIST · MIX STUDIO",
        id: detail.set_id,
        setId: detail.set_id,
        title: detail.name,
        sub: `${orderedTracks.length} pista${orderedTracks.length === 1 ? "" : "s"} ordenadas${avgTxt}`,
        coverUrl: (orderedTracks[0] && orderedTracks[0].palette && orderedTracks[0].palette.url) || null,
        fallbackIcon: "🎛",
      };
      if (state.activeMainView !== "home") {
        state.activeMainView = "home";
        state.lastExploreView = "home";
        syncTopNavTabs();
      }
      renderLibrarySidebar();
      renderHomeCenter();
    } catch (_) {}
  }

  async function openLibraryFavorites() {
    try {
      const res = await fetch("/api/library?favorites_only=true&playable_only=true&limit=300&sort=recent", {
        cache: "no-store",
      });
      const data = res.ok ? await res.json() : { items: [] };
      const items = Array.isArray(data.items) ? data.items : [];
      state.homeCenterMode = "favorites";
      state.libCenterMode = "favorites";
      state.libEntityTracks = items;
      state.libSelectedEntity = {
        type: "FAVORITAS",
        id: "favorites",
        setId: null,
        title: "Canciones Favoritas",
        sub: `${items.length} pista${items.length === 1 ? "" : "s"} guardada${items.length === 1 ? "" : "s"}`,
        coverUrl: (items[0] && items[0].palette && items[0].palette.url) || null,
        fallbackIcon: "♥",
      };
      if (state.activeMainView !== "home") {
        state.activeMainView = "home";
        state.lastExploreView = "home";
        syncTopNavTabs();
      }
      renderLibrarySidebar();
      renderHomeCenter();
    } catch (_) {}
  }

  function playTrackFromEntityList(idx) {
    ensureAudioContext();
    if (!state.libEntityTracks.length || idx < 0 || idx >= state.libEntityTracks.length) return;
    if (window.DJUTA_MIX_STUDIO && typeof window.DJUTA_MIX_STUDIO.isOpen === "function" && window.DJUTA_MIX_STUDIO.isOpen()) {
      window.DJUTA_MIX_STUDIO.close({ skipViewRestore: true });
    }
    state.tracks = [...state.libEntityTracks];
    state.tracksTotal = state.tracks.length;
    state.tracksHasMore = false;
    state.queueOverriddenByEntity = true;
    state.playQueue = [...state.libEntityTracks];
    loadTrackByIndex(idx, true, "clickrow", { queueTracks: state.libEntityTracks });
  }

  function renderGenreChips() {
    el.genreChips.innerHTML = "";
    const makeChip = (label, isActive, onClick) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `chip-btn ${isActive ? "active" : ""}`;
      btn.textContent = label;
      btn.addEventListener("click", onClick);
      el.genreChips.appendChild(btn);
    };

    makeChip("Todos", state.selectedGenreFilter === "" && state.selectedMacroGenre === "", () => {
      clearRetainedEditedTracks();
      state.selectedGenreFilter = "";
      state.selectedMacroGenre = "";
      state.selectedAlbumId = null;
      refreshCatalog({ append: false });
    });

    makeChip(`♥ Favoritas (${state.favoritesPlayableCount})`, state.selectedGenreFilter === "__favorites__", () => {
      clearRetainedEditedTracks();
      state.selectedGenreFilter = "__favorites__";
      state.selectedMacroGenre = "";
      state.selectedAlbumId = null;
      refreshCatalog({ append: false });
    });

    makeChip(`Sin género (${state.untaggedPlayableCount})`, state.selectedGenreFilter === "__untagged__", () => {
      clearRetainedEditedTracks();
      state.selectedGenreFilter = "__untagged__";
      state.selectedMacroGenre = "";
      state.selectedAlbumId = null;
      refreshCatalog({ append: false });
    });

    for (const g of state.genres) {
      if (!g.playable_track_count && state.selectedGenreFilter !== g.genre_slug) continue;
      makeChip(`${g.genre_name} (${g.playable_track_count})`, state.selectedGenreFilter === g.genre_slug, () => {
        clearRetainedEditedTracks();
        state.selectedGenreFilter = g.genre_slug;
        state.selectedMacroGenre = "";
        state.selectedAlbumId = null;
        refreshCatalog({ append: false });
      });
    }
  }

  function buildTrackRowElement(t, idx, options = {}) {
    const currentId = getCurrentTrack()?.track_id;
    const allowSelect = Boolean(options.allowSelect);
    const showOrderNumber = Boolean(options.showOrderNumber);
    const onPlay = typeof options.onPlay === "function" ? options.onPlay : () => {};

    const isEdited = Boolean(options.allowSelect && state.retainedEditedTrackIds.has(Number(t.track_id)));
    const row = document.createElement("div");
    row.className = `lib-row ${t.track_id === currentId ? "active" : ""} ${isEdited ? "is-recently-edited" : ""}`;

    if (allowSelect) {
      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.className = "lib-checkbox";
      chk.checked = state.selectedTrackIds.has(t.track_id);
      chk.setAttribute("aria-label", `Seleccionar ${t.title}`);
      chk.addEventListener("click", (evt) => {
        evt.stopPropagation();
      });
      chk.addEventListener("change", () => {
        if (chk.checked) {
          state.selectedTrackIds.add(t.track_id);
        } else {
          state.selectedTrackIds.delete(t.track_id);
        }
        state.quickSelectionFilter = "";
        state.quickSelectionMessage = "";
        syncSelectVisibleCheckbox();
        renderBatchGenreBar();
      });
      row.appendChild(chk);
    } else if (showOrderNumber) {
      const pos = document.createElement("span");
      pos.className = "lib-track-pos";
      pos.textContent = String(idx + 1);
      row.appendChild(pos);
    }

    const hit = document.createElement("button");
    hit.type = "button";
    hit.className = "lib-main-hit";
    const thumbHtml = t.palette?.url
      ? `<img class="lib-thumb" src="${t.palette.url}" alt="" loading="lazy" />`
      : `<div class="lib-thumb">♪</div>`;
    const realGenres = Array.isArray(t.genres) ? t.genres.filter((gn) => gn && String(gn).toLowerCase() !== "otro") : [];
    const genreTagsHtml = realGenres.length
      ? realGenres.map((gn) => `<span class="lib-genre-tag">${escapeHtml(gn)}</span>`).join("")
      : `<span class="lib-genre-tag lib-genre-tag-empty">Sin género</span>`;
    const langVal = String(t.language || "unknown").toLowerCase();
    const langCodeMap = LANG_BADGE_MAP;
    const langBadgeHtml = langCodeMap[langVal]
      ? `<span class="lang-badge" title="Idioma: ${langCodeMap[langVal]}">${langCodeMap[langVal]}</span>`
      : "";
    const editedBadgeHtml = isEdited
      ? `<span class="lib-edited-badge" title="Editada en este filtro">Editada</span>`
      : "";

    hit.innerHTML = `
      ${thumbHtml}
      <div class="lib-meta">
        <div class="lib-title">${escapeHtml(t.title)}</div>
        <div class="lib-sub">${escapeHtml(t.primary_artist)}${t.album_title ? " · " + escapeHtml(t.album_title) : ""}</div>
        <div class="lib-genre-row">${editedBadgeHtml}${langBadgeHtml}${genreTagsHtml}</div>
      </div>
    `;
    hit.addEventListener("click", onPlay);

    const favBtn = document.createElement("button");
    favBtn.type = "button";
    const isFav = Boolean(t.is_favorite);
    favBtn.className = `fav-btn ${isFav ? "is-favorite" : ""}`;
    favBtn.textContent = isFav ? "♥" : "♡";
    favBtn.title = isFav ? "Quitar de Favoritas" : "Añadir a Favoritas";
    favBtn.setAttribute("aria-label", favBtn.title);
    favBtn.addEventListener("click", (evt) => {
      evt.stopPropagation();
      toggleFavoriteTrack(t.track_id);
    });

    const badges = document.createElement("div");
    badges.className = "lib-badges";
    const bpmCam = t.audio_features?.bpm
      ? `${Math.round(t.audio_features.bpm)} BPM · ${t.audio_features.camelot_code || "--"}`
      : `-- BPM · ${t.audio_features?.camelot_code || "--"}`;
    const isExcluded = Boolean(t.exclude_from_wrapped || t.exclude_from_stats || t.is_study_background);
    if (isExcluded) {
      const studyBadge = document.createElement("span");
      studyBadge.className = "lib-pill lib-pill-study";
      studyBadge.title = "Excluida de estadísticas (Estudio/Piano)";
      studyBadge.textContent = "Sin stats";
      badges.appendChild(studyBadge);
    }
    const pill = document.createElement("span");
    pill.className = "lib-pill";
    pill.textContent = bpmCam;
    badges.appendChild(pill);

    const durMs = Number(t.duration_ms || (t.audio && t.audio.duration_ms) || 0);
    const durEl = document.createElement("span");
    durEl.className = "lib-duration";
    durEl.textContent = durMs > 0 ? formatTime(durMs / 1000) : "—";

    row.appendChild(hit);
    row.appendChild(badges);
    row.appendChild(durEl);
    row.appendChild(favBtn);
    return row;
  }

  function renderDrawerList() {
    if (!el.drawerList) return;
    el.drawerList.innerHTML = "";

    if (el.btnClearFilters) {
      el.btnClearFilters.classList.toggle("hidden", !hasActiveLibraryFilters());
    }

    if (state.drawerTab === "albums") {
      if (el.libraryCounter) {
        el.libraryCounter.textContent = `Mostrando ${state.albums.length} álbumes`;
      }
      if (el.btnLoadMore) {
        el.btnLoadMore.classList.add("hidden");
      }
      for (const alb of state.albums) {
        const row = document.createElement("button");
        row.type = "button";
        row.className = "lib-row";
        const albCoverUrl = resolveAlbumCoverUrl(alb);
        const thumbHtml = albCoverUrl
          ? `<img class="lib-thumb" src="${albCoverUrl}" alt="" loading="lazy" />`
          : `<div class="lib-thumb">💿</div>`;
        row.innerHTML = `
          ${thumbHtml}
          <div class="lib-meta">
            <div class="lib-title">${escapeHtml(alb.album_title)}</div>
            <div class="lib-sub">${escapeHtml(alb.primary_artist)} · ${alb.release_year || "—"}</div>
          </div>
          <span class="lib-pill">${alb.playable_track_count} pistas</span>
        `;
        row.addEventListener("click", () => openLibraryAlbum(alb));
        el.drawerList.appendChild(row);
      }
      if (!state.albums.length) {
        el.drawerList.innerHTML = `<div class="lyrics-empty"><p>No hay álbumes con audio disponible.</p></div>`;
      }
      return;
    }

    const totalCount = Math.max(state.tracksTotal, state.tracks.length);
    if (el.libraryCounter) {
      el.libraryCounter.textContent = `Mostrando ${state.tracks.length} de ${totalCount}`;
    }
    if (el.btnLoadMore) {
      el.btnLoadMore.classList.toggle("hidden", !state.tracksHasMore);
      el.btnLoadMore.disabled = state.tracksLoadingMore;
      el.btnLoadMore.textContent = state.tracksLoadingMore ? "Cargando…" : `Cargar más (${state.tracks.length}/${totalCount})`;
    }

    state.tracks.forEach((t, idx) => {
      const row = buildTrackRowElement(t, idx, {
        allowSelect: true,
        showOrderNumber: false,
        onPlay: () => {
          if (window.DJUTA_MIX_STUDIO && typeof window.DJUTA_MIX_STUDIO.isOpen === "function" && window.DJUTA_MIX_STUDIO.isOpen()) {
            window.DJUTA_MIX_STUDIO.close({ skipViewRestore: true });
          }
          state.queueOverriddenByEntity = false;
          state.playQueue = [...state.tracks];
          loadTrackByIndex(idx, true, "clickrow", { queueTracks: state.tracks });
        },
      });
      el.drawerList.appendChild(row);
    });

    if (!state.tracks.length) {
      el.drawerList.innerHTML = `<div class="lyrics-empty"><p>No hay pistas que coincidan con los filtros actuales.</p></div>`;
    }

    syncSelectVisibleCheckbox();
    renderBatchGenreBar();
  }

  function escapeHtml(text) {
    return String(text || "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  async function refreshCatalog(options = {}) {
    const append = Boolean(options && options.append);
    const offset = append ? state.tracks.length : 0;

    const params = new URLSearchParams({
      playable_only: "true",
      limit: String(LIBRARY_PAGE_SIZE),
      offset: String(offset),
      sort: state.selectedSort || "title",
    });
    if (state.searchQuery) params.set("q", state.searchQuery);
    if (state.selectedMacroGenre) params.set("macro_genre", state.selectedMacroGenre);
    if (state.selectedGenreFilter === "__favorites__") {
      params.set("favorites_only", "true");
    } else if (state.selectedGenreFilter === "__untagged__") {
      params.set("untagged_only", "true");
    } else if (state.selectedGenreFilter) {
      params.set("genre", state.selectedGenreFilter);
    }
    if (state.selectedAlbumId) params.set("album_id", String(state.selectedAlbumId));
    if (state.selectedArtist) params.set("artist", state.selectedArtist);
    if (state.selectedAlbum) params.set("album", state.selectedAlbum);
    if (state.selectedCamelot) params.set("camelot", state.selectedCamelot);
    if (state.selectedLanguage) params.set("language", state.selectedLanguage);

    const albParams = new URLSearchParams({ playable_only: "true" });
    if (state.searchQuery) albParams.set("q", state.searchQuery);
    if (state.selectedMacroGenre) albParams.set("macro_genre", state.selectedMacroGenre);

    const catSeq = append ? state.catalogRequestSeq : ++state.catalogRequestSeq;
    if (append) {
      state.tracksLoadingMore = true;
      renderDrawerList();
    }

    try {
      const requests = [fetch(`/api/tracks?${params.toString()}`)];
      if (!append) {
        requests.push(fetch(`/api/albums?${albParams.toString()}`));
      }
      const [tracksRes, albumsRes] = await Promise.all(requests);
      if (catSeq !== state.catalogRequestSeq) {
        return;
      }

      if (tracksRes && tracksRes.ok) {
        const data = await tracksRes.json();
        if (catSeq !== state.catalogRequestSeq) {
          return;
        }
        const prevTrackId = getCurrentTrack()?.track_id;
        const incomingItems = Array.isArray(data.items) ? data.items : [];

        if (append) {
          const seen = new Set(state.tracks.map((t) => t.track_id));
          for (const item of incomingItems) {
            if (!seen.has(item.track_id)) {
              state.tracks.push(item);
              seen.add(item.track_id);
            }
          }
        } else {
          state.tracks = incomingItems;
          if (!state.queueOverriddenByEntity && (!state.playQueue.length || !hasActiveLibraryFilters())) {
            state.playQueue = [...incomingItems];
          }
          syncSelectionWithVisibleTracks();
          if (el.drawerList) el.drawerList.scrollTop = 0;
        }

        state.tracksTotal = Number(data.total || state.tracks.length);
        state.tracksHasMore = Boolean(data.has_more);

        if (!hasActiveLibraryFilters()) {
          state.playableCount = state.tracksTotal;
        }
        if (state.connectionMode !== "online") {
          setConnectionState("online", `En línea · ${state.playableCount} pistas`);
        }
        if (prevTrackId) {
          const found = state.tracks.findIndex((t) => t.track_id === prevTrackId);
          state.currentIndex = found;
        }
        if (!append && state.currentIndex < 0 && state.tracks.length > 0 && !getActiveDeck().audio.src) {
          await loadTrackByIndex(0, false, "appload");
        }
      }

      if (albumsRes && albumsRes.ok) {
        const albData = await albumsRes.json();
        state.albums = albData.items || [];
      }
    } finally {
      state.tracksLoadingMore = false;
    }

    renderGenreChips();
    renderLibrarySidebar();
    renderDrawerList();
    renderHomeDashboard();
    if (state.quickQueueOpen) {
      renderQuickQueueList(false);
    }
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
      opt.textContent = p.headphone_model;
      if (p.profile_slug === state.activeEqSlug) opt.selected = true;
      el.selectEq.appendChild(opt);
    }
  }

  function setSettingsPopoverOpen(open) {
    state.settingsOpen = Boolean(open);
    if (el.settingsPopover) {
      el.settingsPopover.classList.toggle("hidden", !state.settingsOpen);
    }
    if (el.btnSettings) {
      el.btnSettings.classList.toggle("is-active", state.settingsOpen);
      el.btnSettings.setAttribute("aria-expanded", state.settingsOpen ? "true" : "false");
    }
    if (state.settingsOpen) {
      updateTrackStatsPolicyUI(getCurrentTrack());
    }
  }

  function syncCleanScreenUI(active) {
    state.cleanScreenActive = Boolean(active);
    document.body.classList.toggle("is-clean-screen", state.cleanScreenActive);
    el.btnFullscreen.classList.toggle("is-active", state.cleanScreenActive);
    el.btnFullscreen.setAttribute("aria-pressed", state.cleanScreenActive ? "true" : "false");
  }

  function getDesktopApi() {
    if (window.pywebview && window.pywebview.api) {
      return window.pywebview.api;
    }
    return null;
  }

  async function initDesktopBridge() {
    const api = getDesktopApi();
    if (!api || typeof api.get_desktop_info !== "function") {
      return;
    }
    try {
      const info = await api.get_desktop_info();
      if (!info || !info.is_desktop) return;
      state.desktopMode = true;
      document.body.classList.add("is-desktop-app");
      if (el.desktopSettingsDivider) el.desktopSettingsDivider.classList.remove("hidden");
      if (el.desktopSettingsSection) el.desktopSettingsSection.classList.remove("hidden");
      if (el.desktopModeBadge) {
        el.desktopModeBadge.textContent = "Modo Escritorio";
      }
    } catch (_) {}
  }

  function toggleFullscreen() {
    const nextActive = !state.cleanScreenActive;
    const api = getDesktopApi();
    if (api && typeof api.toggle_fullscreen === "function") {
      syncCleanScreenUI(nextActive);
      Promise.resolve(api.toggle_fullscreen())
        .then((res) => {
          if (res && typeof res.fullscreen === "boolean") {
            syncCleanScreenUI(res.fullscreen);
          }
        })
        .catch(() => {});
      return;
    }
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

  async function loadWrappedDashboard() {
    if (window.DJUTA_WRAPPED && typeof window.DJUTA_WRAPPED.refresh === "function") {
      await window.DJUTA_WRAPPED.refresh();
    }
  }

  async function bootstrap() {
    setConnectionState("connecting", "Conectando…");
    document.body.classList.toggle("is-tab-hidden", Boolean(document.hidden));
    syncSearchClearButton();
    loadUiPrefs();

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

    await Promise.allSettled([
      loadEqProfiles(),
      loadLibraryFacets(),
      loadGenres(),
      refreshCatalog({ append: false }),
      loadLibrarySidebarData(),
      loadHomeWrappedArtists(),
    ]);
    renderHomeCenter();
    renderLibraryNowPlaying(getCurrentTrack());
    renderLibraryLyricsPreview();
    renderLibraryNextPreview();
    startHealthMonitor();
  }

  async function togglePlay() {
    ensureAudioContext();
    if (!state.tracks.length) {
      if (state.libEntityTracks.length > 0) {
        state.tracks = [...state.libEntityTracks];
        state.tracksTotal = state.tracks.length;
        state.tracksHasMore = false;
        state.queueOverriddenByEntity = true;
        await loadTrackByIndex(0, true, "clickrow");
      }
      return;
    }

    const currentTrack = getCurrentTrack();
    if (!currentTrack) {
      await loadTrackByIndex(0, true, "appload");
      return;
    }

    const activeDeck = getActiveDeck();
    const activeAudio = activeDeck.audio;
    if (activeAudio.paused) {
      if (window.DJUTA_MIX_STUDIO && typeof window.DJUTA_MIX_STUDIO.pauseAll === "function") {
        window.DJUTA_MIX_STUDIO.pauseAll();
      }
      const streamUrl = resolveTrackStreamUrl(currentTrack);
      if (!streamUrl) {
        console.error("[DJUTA Audio] La pista actual no tiene stream_url reproducible:", currentTrack);
        el.btnPlay.textContent = "▶";
        return;
      }
      if (!activeAudio.getAttribute("src") || activeAudio.error || activeAudio.readyState === 0) {
        activeAudio.preload = "auto";
        activeAudio.src = streamUrl;
        activeAudio.load();
        applyDeckGains(true);
      } else {
        activeAudio.preload = "auto";
      }
      const reqSeq = ++state.playRequestSeq;
      await playAudioWithRetry(activeAudio, reqSeq);
    } else {
      cancelActiveCrossfade();
      activeAudio.pause();
    }
  }

  el.btnPlay.addEventListener("click", togglePlay);

  el.btnNext.addEventListener("click", () => {
    triggerSkipToIncoming();
  });

  el.btnSkipIncoming.addEventListener("click", () => {
    triggerSkipToIncoming();
  });

  el.btnPrev.addEventListener("click", () => {
    triggerPreviousTrack();
  });

  function commitAudioSeek(targetSec, syncUi = true) {
    const activeAudio = getActiveDeck().audio;
    const dur = activeAudio.duration;
    const clampedTarget = Number.isFinite(dur) && dur > 0
      ? clamp(targetSec, 0, Math.max(0, dur - 0.05))
      : Math.max(0, targetSec);

    if (state.crossfade.active && Number.isFinite(dur) && (dur - clampedTarget) > (state.crossfade.durationSec + 0.5)) {
      cancelActiveCrossfade();
    }

    try {
      activeAudio.currentTime = clampedTarget;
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

  function bindDeckEvents(deck) {
    const audio = deck.audio;

    audio.addEventListener("loadedmetadata", () => {
      if (state.activeDeckId !== deck.id) return;
      if (Number.isFinite(audio.duration) && audio.duration > 0) {
        el.timeTotal.textContent = formatTime(audio.duration);
      }
    });

    audio.addEventListener("play", () => {
      if (state.activeDeckId !== deck.id) return;
      el.btnPlay.textContent = "⏸";
      resumeAudioGraphIfNeeded();
      if (state.sessionPlayStartPerf === null) {
        state.sessionPlayStartPerf = performance.now();
      }
      startVisualizerLoop();
    });

    audio.addEventListener("playing", () => {
      if (state.activeDeckId !== deck.id) return;
      el.btnPlay.textContent = "⏸";
      resumeAudioGraphIfNeeded();
      startVisualizerLoop();
    });

    audio.addEventListener("seeked", () => {
      if (state.activeDeckId !== deck.id) return;
      if (!audio.paused) {
        resumeAudioGraphIfNeeded();
        startVisualizerLoop();
      }
    });

    audio.addEventListener("pause", () => {
      if (state.activeDeckId !== deck.id) return;
      if (state.crossfade.active) return;
      el.btnPlay.textContent = "▶";
      if (state.sessionPlayStartPerf !== null) {
        state.sessionAccumulatedMs += Math.max(0, performance.now() - state.sessionPlayStartPerf);
        state.sessionPlayStartPerf = null;
      }
      stopVisualizerLoop();
    });

    audio.addEventListener("ended", async () => {
      if (state.activeDeckId !== deck.id) return;
      stopVisualizerLoop();

      if (state.crossfade.active && state.crossfade.toDeckId) {
        promoteIncomingDeck(state.crossfade.reasonEnd);
        return;
      }

      const inactive = getInactiveDeck();
      if (inactive && inactive.track && inactive.audio.src) {
        try {
          ensureWebAudioGraph();
          resumeAudioGraphIfNeeded();
          inactive.audio.currentTime = 0;
          await inactive.audio.play();
          state.crossfade.fromDeckId = deck.id;
          state.crossfade.toDeckId = inactive.id;
          promoteIncomingDeck("trackdone");
          return;
        } catch (_) {}
      }

      const seqNext = resolveSequentialNextTrack(deck.track || getCurrentTrack());
      if (seqNext && Number(seqNext.track_id) !== Number((deck.track || getCurrentTrack())?.track_id)) {
        await loadTrackObject(seqNext, true, "trackdone");
        return;
      }
      flushPlaySession("trackdone", false, false);
    });

    audio.addEventListener("error", () => {
      if (state.activeDeckId !== deck.id) return;
      if (!audio.getAttribute("src")) return;
      const mediaErr = audio.error;
      console.error("[DJUTA Audio] Error de decodificación/carga en deck:", deck.id, mediaErr);
      el.btnPlay.textContent = "▶";
      stopVisualizerLoop();
    });

    audio.addEventListener("timeupdate", () => {
      if (state.activeDeckId !== deck.id) return;
      if (state.isScrubbing) return;
      const cur = audio.currentTime || 0;
      const dur = audio.duration;
      el.timeCurrent.textContent = formatTime(cur);
      if (Number.isFinite(dur) && dur > 0) {
        el.timeTotal.textContent = formatTime(dur);
        el.progressSlider.value = String(Math.round((cur / dur) * 1000));
      }
      syncLyricsAtTime(cur, false);
      updateTransitionWindow();
    });
  }

  bindDeckEvents(state.decks.A);
  bindDeckEvents(state.decks.B);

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
    const activeAudio = getActiveDeck().audio;
    const dur = activeAudio.duration;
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
        const curAudio = getActiveDeck().audio;
        if (Number.isFinite(curAudio.duration) && curAudio.duration > 0) {
          const latestTarget = (Number(el.progressSlider.value) / 1000) * curAudio.duration;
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
    const dur = getActiveDeck().audio.duration;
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
    applyDeckGains(false);
    saveUiPrefs();
  });

  el.btnMute.addEventListener("click", () => {
    state.muted = !state.muted;
    el.btnMute.textContent = state.muted ? "🔇" : "🔊";
    applyDeckGains(false);
    saveUiPrefs();
  });

  el.selectMode.addEventListener("change", () => {
    state.listeningModeOverride = el.selectMode.value;
    saveUiPrefs();
    updateTrackStatsPolicyUI(getCurrentTrack());
    const cur = getCurrentTrack();
    if (cur && !state.crossfade.active) {
      clearIncomingCardState();
      fetchAndPreloadNextTrack(cur);
    }
  });

  el.selectCrossfade.addEventListener("change", () => {
    state.crossfadeSec = Math.max(0, Number(el.selectCrossfade.value || 0));
    saveUiPrefs();
    updateTransitionWindow();
  });

  if (el.selectRiverMode) {
    el.selectRiverMode.addEventListener("change", () => {
      applyRiverMode(el.selectRiverMode.value);
      saveUiPrefs();
    });
  }

  if (el.toggleLufsNorm) {
    el.toggleLufsNorm.addEventListener("click", () => {
      state.lufsNormEnabled = !state.lufsNormEnabled;
      updateLufsToggleUI();
      saveUiPrefs();
      applyDeckGains(false);
      const cur = getCurrentTrack();
      if (cur) renderCurrentTrackUI(cur, false);
    });
  }

  if (el.btnFavoriteCurrent) {
    el.btnFavoriteCurrent.addEventListener("click", () => {
      const cur = getCurrentTrack();
      if (cur) toggleFavoriteTrack(cur.track_id);
    });
  }

  if (el.btnRecalcLufs) {
    el.btnRecalcLufs.addEventListener("click", async () => {
      el.btnRecalcLufs.disabled = true;
      if (el.maintenanceStatus) {
        el.maintenanceStatus.textContent = "Calculando -18 LUFS (BS.1770-4) en CPU…";
      }
      try {
        const res = await fetch("/api/library/analyze-lufs", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ force: false }),
        });
        if (res.ok) {
          const data = await res.json();
          if (el.maintenanceStatus) {
            el.maintenanceStatus.textContent = `LUFS listo: ${data.files_analyzed} analizados, ${data.files_failed} fallos.`;
          }
          await refreshCatalog({ append: false });
          const cur = getCurrentTrack();
          if (cur) {
            const trRes = await fetch(`/api/tracks/${cur.track_id}`, { cache: "no-store" });
            if (trRes.ok) {
              const fresh = await trRes.json();
              const deck = getActiveDeck();
              if (deck.track && deck.track.track_id === fresh.track_id) {
                deck.track = fresh;
                renderCurrentTrackUI(fresh, false);
                applyDeckGains(false);
              }
            }
          }
        }
      } catch (_) {
        if (el.maintenanceStatus) el.maintenanceStatus.textContent = "Error al recalcular LUFS.";
      } finally {
        el.btnRecalcLufs.disabled = false;
      }
    });
  }

  if (el.btnCleanupOrphans) {
    el.btnCleanupOrphans.addEventListener("click", async () => {
      el.btnCleanupOrphans.disabled = true;
      if (el.maintenanceStatus) {
        el.maintenanceStatus.textContent = "Verificando disco vs SQLite…";
      }
      try {
        const res = await fetch("/api/library/cleanup-orphans", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ dry_run: false }),
        });
        if (res.ok) {
          const data = await res.json();
          if (el.maintenanceStatus) {
            el.maintenanceStatus.textContent = `Limpieza OK: ${data.orphan_audio_files_removed} archivos huérfanos y ${data.orphan_tracks_removed} pistas limpiadas (${data.disk_files_count} en disco).`;
          }
          await Promise.allSettled([checkServerHealth(), loadLibraryFacets(), loadGenres(), refreshCatalog({ append: false })]);
        }
      } catch (_) {
        if (el.maintenanceStatus) el.maintenanceStatus.textContent = "Error al limpiar registros huérfanos.";
      } finally {
        el.btnCleanupOrphans.disabled = false;
      }
    });
  }

  if (el.btnSettings) {
    el.btnSettings.addEventListener("click", (evt) => {
      evt.stopPropagation();
      setSettingsPopoverOpen(!state.settingsOpen);
    });
  }

  if (el.btnCloseSettings) {
    el.btnCloseSettings.addEventListener("click", () => {
      setSettingsPopoverOpen(false);
    });
  }

  document.addEventListener("click", (evt) => {
    if (state.settingsOpen && el.settingsPopover) {
      if (!el.settingsPopover.contains(evt.target) && !(el.btnSettings && el.btnSettings.contains(evt.target))) {
        setSettingsPopoverOpen(false);
      }
    }
    if (state.quickQueueOpen && el.quickQueuePanel) {
      const inPanel = el.quickQueuePanel.contains(evt.target);
      const inBtn = el.btnQuickQueue && el.btnQuickQueue.contains(evt.target);
      const inControls = el.zoneControls && el.zoneControls.contains(evt.target);
      if (!inPanel && !inBtn && !inControls) {
        setQuickQueueOpen(false);
      }
    }
  });

  if (el.btnToggleTrackStats) {
    el.btnToggleTrackStats.addEventListener("click", async () => {
      const curTrack = getCurrentTrack();
      if (!curTrack) return;
      const nextExclude = !Boolean(curTrack.exclude_from_wrapped || curTrack.exclude_from_stats);
      el.btnToggleTrackStats.disabled = true;
      try {
        const res = await fetch(`/api/tracks/${curTrack.track_id}/stats-policy`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ exclude_from_stats: nextExclude }),
        });
        if (res.ok) {
          const updated = await res.json();
          const flag = Boolean(updated.exclude_from_wrapped);
          curTrack.exclude_from_wrapped = flag;
          curTrack.exclude_from_stats = flag;
          for (const deck of [state.decks.A, state.decks.B]) {
            if (deck.track && deck.track.track_id === curTrack.track_id) {
              deck.track.exclude_from_wrapped = flag;
              deck.track.exclude_from_stats = flag;
            }
          }
          for (const item of state.tracks) {
            if (item.track_id === curTrack.track_id) {
              item.exclude_from_wrapped = flag;
              item.exclude_from_stats = flag;
            }
          }
          updateTrackStatsPolicyUI(curTrack);
          renderDrawerList();
        }
      } catch (_) {}
      el.btnToggleTrackStats.disabled = false;
    });
  }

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
          applyDeckGains(false);
        }
      }
    }
  });

  el.btnFullscreen.addEventListener("click", toggleFullscreen);

  if (el.btnOpenMusicFolder) {
    el.btnOpenMusicFolder.addEventListener("click", async () => {
      const api = getDesktopApi();
      if (!api || typeof api.open_music_folder !== "function") return;
      try {
        const res = await api.open_music_folder();
        if (el.maintenanceStatus) {
          if (res && res.ok) {
            el.maintenanceStatus.textContent = `Carpeta de música abierta: ${res.path || ""}`;
          } else {
            el.maintenanceStatus.textContent = "No se encontró la carpeta de música configurada.";
          }
        }
      } catch (_) {
        if (el.maintenanceStatus) {
          el.maintenanceStatus.textContent = "No se pudo abrir la carpeta de música.";
        }
      }
    });
  }

  if (el.btnHome) {
    el.btnHome.addEventListener("click", () => {
      setActiveMainView("home");
    });
  }

  if (el.btnPlayer) {
    el.btnPlayer.addEventListener("click", () => {
      setActiveMainView("player");
    });
  }

  if (el.btnExpandPlayer) {
    el.btnExpandPlayer.addEventListener("click", () => {
      if (state.activeMainView === "player") {
        setActiveMainView(state.lastExploreView || "home");
      } else {
        setActiveMainView("player");
      }
    });
  }

  if (el.btnQuickQueue) {
    el.btnQuickQueue.addEventListener("click", (evt) => {
      evt.stopPropagation();
      setQuickQueueOpen(!state.quickQueueOpen);
    });
  }
  if (el.btnCloseQuickQueue) {
    el.btnCloseQuickQueue.addEventListener("click", () => setQuickQueueOpen(false));
  }
  if (el.quickQueueSearch) {
    el.quickQueueSearch.addEventListener("input", () => {
      state.quickQueueQuery = el.quickQueueSearch.value || "";
      renderQuickQueueList(false);
    });
  }

  if (el.toggleAutoDjSameLang) {
    el.toggleAutoDjSameLang.addEventListener("click", () => {
      state.preferSameLanguage = !state.preferSameLanguage;
      updateAutoDjLangToggleUI();
      saveUiPrefs();
      state.incomingRecommendation = null;
      const cur = getCurrentTrack();
      if (cur) fetchAndPreloadNextTrack(cur);
    });
  }

  if (el.btnDetectLanguages) {
    el.btnDetectLanguages.addEventListener("click", async () => {
      el.btnDetectLanguages.disabled = true;
      if (el.maintenanceStatus) {
        el.maintenanceStatus.textContent = "Detectando idiomas offline en pistas locales de library/…";
      }
      try {
        const res = await fetch("/api/library/detect-languages", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ only_missing: true, batch_size: 50, process_all_batches: true }),
        });
        if (res.ok) {
          const data = await res.json();
          if (el.maintenanceStatus) {
            el.maintenanceStatus.textContent =
              `Idiomas: ${data.updated} detectadas de ${data.processed} locales pendientes (${data.unknown} sin letra/indeterminadas).`;
          }
          await Promise.allSettled([
            checkServerHealth(),
            loadGenres(),
            refreshCatalog({ append: false }),
          ]);
          if (window.DJUTA_MIX_STUDIO && typeof window.DJUTA_MIX_STUDIO.refreshCatalog === "function") {
            window.DJUTA_MIX_STUDIO.refreshCatalog();
          }
        } else if (el.maintenanceStatus) {
          el.maintenanceStatus.textContent = "Error al detectar idiomas offline.";
        }
      } catch (_) {
        if (el.maintenanceStatus) el.maintenanceStatus.textContent = "Error de red al detectar idiomas.";
      } finally {
        el.btnDetectLanguages.disabled = false;
      }
    });
  }

  if (el.btnBackfillHistoryLanguages) {
    el.btnBackfillHistoryLanguages.addEventListener("click", async () => {
      el.btnBackfillHistoryLanguages.disabled = true;
      if (el.maintenanceStatus) {
        el.maintenanceStatus.textContent = "Clasificando histórico de Wrapped (100 % offline)…";
      }
      try {
        const res = await fetch("/api/wrapped/backfill-history-languages", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ dry_run: false }),
        });
        if (res.ok) {
          const data = await res.json();
          if (el.maintenanceStatus) {
            el.maintenanceStatus.textContent =
              `Histórico Wrapped: ${data.updated} clasificadas (${data.updated_by_artist} artista, ${data.updated_by_title} título); locales sin cambios.`;
          }
          await checkServerHealth();
          if (el.wrappedDrawer && !el.wrappedDrawer.classList.contains("hidden")) {
            loadWrappedDashboard();
          }
        } else if (el.maintenanceStatus) {
          el.maintenanceStatus.textContent = "Error al clasificar histórico offline.";
        }
      } catch (_) {
        if (el.maintenanceStatus) el.maintenanceStatus.textContent = "Error de red al clasificar histórico.";
      } finally {
        el.btnBackfillHistoryLanguages.disabled = false;
      }
    });
  }

  el.btnLibrary.addEventListener("click", () => {
    setActiveMainView("library");
  });
  if (el.btnCloseLibrary) {
    el.btnCloseLibrary.addEventListener("click", () => {
      setActiveMainView("player");
    });
  }

  if (el.btnHomeOverview) {
    el.btnHomeOverview.addEventListener("click", () => {
      switchToHomeOverview();
    });
  }
  if (el.btnLibAllTracks) {
    el.btnLibAllTracks.addEventListener("click", () => {
      setActiveMainView("library");
    });
  }
  if (el.btnLibBackAll) {
    el.btnLibBackAll.addEventListener("click", () => {
      switchToHomeOverview();
    });
  }
  if (el.libQuickFilters) {
    el.libQuickFilters.querySelectorAll("[data-lib-section]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const sec = btn.getAttribute("data-lib-section") || "albums";
        state.libSidebarSection = sec;
        if (sec === "setlists") {
          await loadLibrarySidebarData();
        } else if (sec === "favorites") {
          await openLibraryFavorites();
          return;
        }
        renderLibrarySidebar();
      });
    });
  }
  if (el.btnLibPlayEntity) {
    el.btnLibPlayEntity.addEventListener("click", () => {
      playTrackFromEntityList(0);
    });
  }
  if (el.btnLibOpenMixStudio) {
    el.btnLibOpenMixStudio.addEventListener("click", () => {
      const setId = state.libSelectedEntity && state.libSelectedEntity.setId ? state.libSelectedEntity.setId : null;
      if (window.DJUTA_MIX_STUDIO && typeof window.DJUTA_MIX_STUDIO.open === "function") {
        window.DJUTA_MIX_STUDIO.open({ initialBottomTab: "setlist", targetSetId: setId });
      }
    });
  }
  if (el.btnHideNowPlaying) {
    el.btnHideNowPlaying.addEventListener("click", () => {
      state.libNowPlayingCollapsed = true;
      for (const node of [el.homeView, el.libraryDrawer]) {
        if (node) {
          node.classList.remove("force-np-open");
          node.classList.add("is-np-collapsed");
        }
      }
    });
  }
  const handleShowNowPlaying = () => {
    state.libNowPlayingCollapsed = false;
    for (const node of [el.homeView, el.libraryDrawer]) {
      if (node) {
        node.classList.remove("is-np-collapsed");
        node.classList.add("force-np-open");
      }
    }
  };
  if (el.btnShowNowPlaying) el.btnShowNowPlaying.addEventListener("click", handleShowNowPlaying);
  if (el.btnShowNowPlayingHero) el.btnShowNowPlayingHero.addEventListener("click", handleShowNowPlaying);

  if (el.btnLibNpFavorite) {
    el.btnLibNpFavorite.addEventListener("click", () => {
      const cur = getCurrentTrack();
      if (cur) toggleFavoriteTrack(cur.track_id);
    });
  }
  if (el.libNpNextBody) {
    el.libNpNextBody.style.cursor = "pointer";
    el.libNpNextBody.addEventListener("click", () => {
      triggerSkipToIncoming();
    });
  }

  if (el.btnWrapped && el.wrappedDrawer) {
    el.btnWrapped.addEventListener("click", () => {
      setSettingsPopoverOpen(false);
      setQuickQueueOpen(false);
      if (window.DJUTA_MIX_STUDIO && typeof window.DJUTA_MIX_STUDIO.isOpen === "function" && window.DJUTA_MIX_STUDIO.isOpen()) {
        window.DJUTA_MIX_STUDIO.close({ skipViewRestore: true });
      }
      if (window.DJUTA_WRAPPED && typeof window.DJUTA_WRAPPED.open === "function") {
        window.DJUTA_WRAPPED.open();
      } else {
        el.wrappedDrawer.classList.remove("hidden");
        el.wrappedDrawer.setAttribute("aria-hidden", "false");
        syncTopNavTabs();
        loadWrappedDashboard();
      }
    });
  }
  if (el.btnRefreshWrapped) {
    el.btnRefreshWrapped.addEventListener("click", loadWrappedDashboard);
  }

  if (el.chkSelectVisible) {
    el.chkSelectVisible.addEventListener("change", () => {
      if (el.chkSelectVisible.checked) {
        state.tracks.forEach((t) => state.selectedTrackIds.add(t.track_id));
      } else {
        state.tracks.forEach((t) => state.selectedTrackIds.delete(t.track_id));
      }
      state.quickSelectionFilter = "";
      state.quickSelectionMessage = "";
      renderDrawerList();
    });
  }
  if (el.btnInspectorUndo) {
    el.btnInspectorUndo.addEventListener("click", () => {
      executeUndoAction();
    });
  }
  if (el.btnRefreshLibrary) {
    el.btnRefreshLibrary.addEventListener("click", async () => {
      clearRetainedEditedTracks();
      await Promise.allSettled([checkServerHealth(), loadGenres(), refreshCatalog({ append: false })]);
      renderBatchGenreBar();
    });
  }
  if (el.btnBatchClearSel) {
    el.btnBatchClearSel.addEventListener("click", () => {
      state.selectedTrackIds.clear();
      state.batchSelectedGenreIds.clear();
      state.quickSelectionFilter = "";
      state.quickSelectionMessage = "";
      state.autoTagNextOffset = 0;
      renderDrawerList();
    });
  }
  if (el.btnSelectMissingGenre) {
    el.btnSelectMissingGenre.addEventListener("click", () => selectPendingLocalTracks("missing_genre"));
  }
  if (el.btnSelectMissingLanguage) {
    el.btnSelectMissingLanguage.addEventListener("click", () => selectPendingLocalTracks("missing_language"));
  }
  if (el.btnCreateGenre && el.inputNewGenre) {
    let pendingGenreCreate = null;

    const hideGenreConfirm = () => {
      pendingGenreCreate = null;
      if (el.genreCreateConfirm) el.genreCreateConfirm.classList.add("hidden");
      if (el.genreCreateConfirmMsg) el.genreCreateConfirmMsg.textContent = "";
    };

    const showGenreConfirm = (data) => {
      pendingGenreCreate = {
        requestedName: String(data.requested_name || el.inputNewGenre.value.trim()),
        suggestedGenreId: data.suggested_genre_id ? Number(data.suggested_genre_id) : null,
        suggestedGenreName: String(data.suggested_genre_name || data.genre_name || ""),
        warning: String(data.warning || ""),
      };
      if (!el.genreCreateConfirm || !el.genreCreateConfirmMsg) {
        if (window.confirm(pendingGenreCreate.warning || `¿Crear "${pendingGenreCreate.requestedName}" de todas formas?`)) {
          handleCreateGenre(true);
        } else {
          hideGenreConfirm();
        }
        return;
      }
      el.genreCreateConfirmMsg.textContent = pendingGenreCreate.warning;
      if (el.btnConfirmGenreLiteral) {
        el.btnConfirmGenreLiteral.textContent = `Crear "${pendingGenreCreate.requestedName}"`;
      }
      if (el.btnConfirmGenreSuggested) {
        if (pendingGenreCreate.suggestedGenreId) {
          el.btnConfirmGenreSuggested.classList.remove("hidden");
          el.btnConfirmGenreSuggested.textContent = `Usar "${pendingGenreCreate.suggestedGenreName}"`;
        } else {
          el.btnConfirmGenreSuggested.classList.add("hidden");
        }
      }
      el.genreCreateConfirm.classList.remove("hidden");
    };

    const handleCreateGenre = async (forceLiteral = false) => {
      const rawName = forceLiteral && pendingGenreCreate
        ? pendingGenreCreate.requestedName
        : el.inputNewGenre.value.trim();
      if (!rawName) return;
      try {
        const res = await fetch("/api/genres", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name: rawName, force_literal: Boolean(forceLiteral) }),
        });
        if (!res.ok) return;
        const result = await res.json();
        if (result && result.needs_confirmation && !forceLiteral) {
          showGenreConfirm(result);
          return;
        }
        hideGenreConfirm();
        el.inputNewGenre.value = "";
        if (result && result.genre_id) {
          state.batchSelectedGenreIds.add(Number(result.genre_id));
        }
        await loadGenres();
      } catch (_) {}
    };

    el.btnCreateGenre.addEventListener("click", () => handleCreateGenre(false));
    el.inputNewGenre.addEventListener("keydown", (evt) => {
      if (evt.key === "Enter") {
        evt.preventDefault();
        handleCreateGenre(false);
      } else if (evt.key === "Escape") {
        hideGenreConfirm();
      }
    });
    el.inputNewGenre.addEventListener("input", () => {
      if (pendingGenreCreate) hideGenreConfirm();
    });
    if (el.btnConfirmGenreLiteral) {
      el.btnConfirmGenreLiteral.addEventListener("click", () => handleCreateGenre(true));
    }
    if (el.btnConfirmGenreSuggested) {
      el.btnConfirmGenreSuggested.addEventListener("click", () => {
        if (pendingGenreCreate && pendingGenreCreate.suggestedGenreId) {
          state.batchSelectedGenreIds.add(Number(pendingGenreCreate.suggestedGenreId));
          el.inputNewGenre.value = "";
          hideGenreConfirm();
          renderBatchGenreBar();
        }
      });
    }
    if (el.btnCancelGenreConfirm) {
      el.btnCancelGenreConfirm.addEventListener("click", hideGenreConfirm);
    }
    if (el.btnBatchClearSel) {
      el.btnBatchClearSel.addEventListener("click", hideGenreConfirm);
    }
  }
  if (el.btnBatchAddGenres) {
    el.btnBatchAddGenres.addEventListener("click", () => applyBatchGenres("add"));
  }
  if (el.btnBatchRemoveGenres) {
    el.btnBatchRemoveGenres.addEventListener("click", () => applyBatchGenres("remove"));
  }
  if (el.btnBatchApplyChanges) {
    el.btnBatchApplyChanges.addEventListener("click", () => applyBatchChanges());
  }
  if (el.selectBatchLanguage) {
    el.selectBatchLanguage.addEventListener("change", () => renderBatchGenreBar());
  }
  if (el.btnBatchApplyLanguage && el.selectBatchLanguage) {
    el.btnBatchApplyLanguage.addEventListener("click", async () => {
      const trackIds = Array.from(state.selectedTrackIds);
      const language = el.selectBatchLanguage.value || "";
      if (!trackIds.length || !language) return;
      el.btnBatchApplyLanguage.disabled = true;
      try {
        const res = await fetch("/api/library/language", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ track_ids: trackIds, language }),
        });
        if (res.ok) {
          const data = await res.json();
          if (Array.isArray(data.previous_state) && data.previous_state.length) {
            const cnt = data.previous_state.length;
            pushUndoAction({
              kind: "language",
              label: `idioma en ${cnt} pista${cnt === 1 ? "" : "s"}`,
              items: data.previous_state,
            });
          }

          const updatedPayload = trackIds.map((tid) => ({ track_id: tid, language }));
          applyTrackMutationsToPools(updatedPayload);

          el.selectBatchLanguage.value = "";
          state.quickSelectionFilter = "";
          state.quickSelectionMessage = "";

          const retainInPlace = markRetainedIfActive(trackIds);

          await Promise.allSettled([checkServerHealth(), loadGenres()]);
          if (state.selectedLanguage && !retainInPlace) {
            await refreshCatalog({ append: false });
          } else {
            syncSelectionWithVisibleTracks();
            renderDrawerList();
          }
          renderHomeCenter();
          if (window.DJUTA_MIX_STUDIO && typeof window.DJUTA_MIX_STUDIO.refreshCatalog === "function") {
            window.DJUTA_MIX_STUDIO.refreshCatalog();
          }
          if (el.wrappedDrawer && !el.wrappedDrawer.classList.contains("hidden")) {
            loadWrappedDashboard();
          }
        }
      } catch (_) {}
      renderBatchGenreBar();
    });
  }
  if (el.btnAutoTagLibrary) {
    el.btnAutoTagLibrary.addEventListener("click", () => runAutoTagGenres("library"));
  }
  if (el.btnAutoTagSettings) {
    el.btnAutoTagSettings.addEventListener("click", () => runAutoTagGenres("settings"));
  }

  if (el.tabTracks) {
    el.tabTracks.addEventListener("click", () => {
      switchToAllTracksView();
    });
  }
  if (el.tabAlbums) {
    el.tabAlbums.addEventListener("click", () => {
      state.drawerTab = "albums";
      state.libCenterMode = "all";
      state.libSelectedEntity = null;
      el.tabAlbums.classList.add("active");
      if (el.tabTracks) el.tabTracks.classList.remove("active");
      renderDrawerList();
    });
  }

  let searchDebounce = null;
  el.searchInput.addEventListener("input", () => {
    syncSearchClearButton();
    window.clearTimeout(searchDebounce);
    searchDebounce = window.setTimeout(() => {
      clearRetainedEditedTracks();
      state.searchQuery = el.searchInput.value.trim();
      refreshCatalog({ append: false });
    }, 200);
  });

  if (el.btnClearSearch) {
    el.btnClearSearch.addEventListener("click", () => {
      window.clearTimeout(searchDebounce);
      if (el.searchInput) el.searchInput.value = "";
      syncSearchClearButton();
      clearRetainedEditedTracks();
      state.searchQuery = "";
      refreshCatalog({ append: false });
      if (el.searchInput) el.searchInput.focus();
    });
  }

  if (el.filterArtist) {
    el.filterArtist.addEventListener("change", () => {
      clearRetainedEditedTracks();
      state.selectedArtist = el.filterArtist.value;
      state.selectedAlbumId = null;
      refreshCatalog({ append: false });
    });
  }
  if (el.filterAlbum) {
    el.filterAlbum.addEventListener("change", () => {
      clearRetainedEditedTracks();
      state.selectedAlbum = el.filterAlbum.value;
      state.selectedAlbumId = null;
      refreshCatalog({ append: false });
    });
  }
  if (el.filterCamelot) {
    el.filterCamelot.addEventListener("change", () => {
      clearRetainedEditedTracks();
      state.selectedCamelot = el.filterCamelot.value;
      refreshCatalog({ append: false });
    });
  }
  if (el.filterLanguage) {
    el.filterLanguage.addEventListener("change", () => {
      clearRetainedEditedTracks();
      state.selectedLanguage = el.filterLanguage.value;
      refreshCatalog({ append: false });
    });
  }
  if (el.filterSort) {
    el.filterSort.addEventListener("change", () => {
      clearRetainedEditedTracks();
      state.selectedSort = el.filterSort.value || "title";
      refreshCatalog({ append: false });
    });
  }
  if (el.btnClearFilters) {
    el.btnClearFilters.addEventListener("click", clearLibraryFilters);
  }
  if (el.btnLoadMore) {
    el.btnLoadMore.addEventListener("click", () => {
      if (!state.tracksLoadingMore && state.tracksHasMore) {
        refreshCatalog({ append: true });
      }
    });
  }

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
    if (evt.code === "F11" || evt.key === "F11") {
      evt.preventDefault();
      toggleFullscreen();
      return;
    }
    if (evt.code === "Escape") {
      if (state.settingsOpen) {
        setSettingsPopoverOpen(false);
        return;
      }
      if (state.quickQueueOpen) {
        setQuickQueueOpen(false);
        return;
      }
      if (el.wrappedDrawer && !el.wrappedDrawer.classList.contains("hidden")) {
        if (window.DJUTA_WRAPPED && typeof window.DJUTA_WRAPPED.close === "function") {
          window.DJUTA_WRAPPED.close({ skipSync: true });
        } else {
          el.wrappedDrawer.classList.add("hidden");
          el.wrappedDrawer.setAttribute("aria-hidden", "true");
        }
        syncTopNavTabs();
        return;
      }
      if (state.activeMainView === "home" && state.homeCenterMode !== "overview") {
        switchToHomeOverview();
        return;
      }
      if (state.activeMainView === "library") {
        setActiveMainView("home");
        return;
      }
      syncTopNavTabs();
      return;
    }
    if (window.DJUTA_PLAYER && window.DJUTA_PLAYER.isMixStudioOpen()) return;
    if (evt.target && ["INPUT", "SELECT", "TEXTAREA"].includes(evt.target.tagName)) return;
    if (evt.code === "Space") {
      evt.preventDefault();
      el.btnPlay.click();
    } else if (evt.code === "ArrowRight") {
      commitAudioSeek((getActiveDeck().audio.currentTime || 0) + 5, true);
    } else if (evt.code === "ArrowLeft") {
      commitAudioSeek((getActiveDeck().audio.currentTime || 0) - 5, true);
    } else if (evt.shiftKey && evt.code === "KeyN") {
      el.btnNext.click();
    } else if (evt.shiftKey && evt.code === "KeyP") {
      el.btnPrev.click();
    }
  });

  window.addEventListener("pagehide", () => {
    flushPlaySession("endplay", false, true);
  });

  window.DJUTA_PLAYER = {
    pauseMainPlayer() {
      cancelActiveCrossfade();
      for (const deck of [state.decks.A, state.decks.B]) {
        try {
          if (deck && deck.audio && !deck.audio.paused) {
            deck.audio.pause();
          }
        } catch (_) {}
      }
    },
    isLufsNormEnabled() {
      return Boolean(state.lufsNormEnabled);
    },
    getActiveTrack() {
      return getCurrentTrack();
    },
    getVolume() {
      return state.muted ? 0 : state.volume;
    },
    isMixStudioOpen() {
      const view = document.getElementById("mix-studio-view");
      return Boolean(view && !view.classList.contains("hidden"));
    },
    closeQuickQueue() {
      setQuickQueueOpen(false);
    },
    async playTrackById(trackId) {
      ensureAudioContext();
      const targetId = Number(trackId);
      if (!targetId) return;
      let idx = state.tracks.findIndex((t) => Number(t.track_id) === targetId);
      let trackObj = idx >= 0 ? state.tracks[idx] : null;
      if (!trackObj) {
        trackObj = state.libAllTracksCache.find((t) => Number(t.track_id) === targetId) || null;
        if (!trackObj) {
          try {
            const res = await fetch(`/api/tracks/${encodeURIComponent(targetId)}`, { cache: "no-store" });
            if (res.ok) trackObj = await res.json();
          } catch (err) {
            console.error("[DJUTA Audio] Error consultando pista por ID:", err);
          }
        }
        if (!resolveTrackStreamUrl(trackObj)) return;
        state.tracks.unshift(trackObj);
        state.tracksTotal = Math.max(state.tracksTotal, state.tracks.length);
      }
      await loadTrackObject(trackObj, true, "clickrow");
    },
    playNextTrack: triggerSkipToIncoming,
    playPrevTrack: triggerPreviousTrack,
    refreshHomeWrappedArtists() {
      loadHomeWrappedArtists();
    },
    setActiveMainView,
    syncTopNavTabs,
  };

  window.addEventListener("pywebviewready", () => {
    initDesktopBridge();
  });

  syncTopNavTabs();
  initDesktopBridge();
  bootstrap();
})();
