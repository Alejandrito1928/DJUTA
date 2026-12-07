(() => {
  "use strict";

  const ACCENT_PALETTE = [
    "#E11D48", // carmesí vivo
    "#38BDF8", // cian luminoso
    "#F59E0B", // ámbar oro
    "#EC4899", // magenta
    "#10B981", // esmeralda
    "#A855F7", // violeta suave
    "#FB7185", // coral
    "#22D3EE", // turquesa
    "#84CC16", // lima
  ];

  const LANG_LABELS = {
    es: "Español (ES)",
    en: "Inglés (EN)",
    pt: "Portugués (PT)",
    it: "Italiano (IT)",
    fr: "Francés (FR)",
    ja: "Japonés (JA)",
    multi: "Multilingüe (MULTI)",
    instrumental: "Instrumental",
    unknown: "Sin clasificar",
  };

  const state = {
    year: "all",
    scope: "all",
    rankingTab: "artists",
    activityTab: "monthly",
    hideUnknownLanguage: true,
    exclusionsOpen: false,
    data: null,
    exclusions: { artists: [], tracks: [], total: 0 },
    loading: false,
    requestSeq: 0,
    statusTimer: null,
  };

  const el = {
    drawer: document.getElementById("wrapped-drawer"),
    view: document.getElementById("wrapped-view"),
    subtitle: document.getElementById("wrapped-subtitle"),
    yearFilters: document.getElementById("wrapped-year-filters"),
    scopeAll: document.getElementById("wrapped-scope-all"),
    scopeLocal: document.getElementById("wrapped-scope-local"),
    btnExclusions: document.getElementById("btn-wrapped-exclusions"),
    btnRefresh: document.getElementById("btn-refresh-wrapped"),
    exclusionsPanel: document.getElementById("wrapped-exclusions-panel"),
    btnCloseExclusions: document.getElementById("btn-close-exclusions"),
    excludedArtists: document.getElementById("wrapped-excluded-artists"),
    excludedTracks: document.getElementById("wrapped-excluded-tracks"),
    statusBanner: document.getElementById("wrapped-status-banner"),
    kpiGrid: document.getElementById("wrapped-kpi-grid"),
    donutsGrid: document.getElementById("wrapped-donuts-grid"),
    tabArtists: document.getElementById("wrapped-tab-artists"),
    tabTracks: document.getElementById("wrapped-tab-tracks"),
    tabAlbums: document.getElementById("wrapped-tab-albums"),
    podium: document.getElementById("wrapped-podium"),
    top10List: document.getElementById("wrapped-top10-list"),
    chartGenres: document.getElementById("wrapped-chart-genres"),
    chartLanguages: document.getElementById("wrapped-chart-languages"),
    langCoverage: document.getElementById("wrapped-lang-coverage"),
    btnHideUnknownLang: document.getElementById("btn-wrapped-hide-unknown-lang"),
    btnBackfillHistoryLang: document.getElementById("btn-wrapped-backfill-lang"),
    actMonthlyBtn: document.getElementById("wrapped-act-monthly"),
    actHourlyBtn: document.getElementById("wrapped-act-hourly"),
    activitySub: document.getElementById("wrapped-activity-sub"),
    chartActivity: document.getElementById("wrapped-chart-activity"),
    chartWeekday: document.getElementById("wrapped-chart-weekday"),
    bpmSub: document.getElementById("wrapped-bpm-sub"),
    chartBpm: document.getElementById("wrapped-chart-bpm"),
    camelotLufs: document.getElementById("wrapped-camelot-lufs"),
    rageSkips: document.getElementById("wrapped-rage-skips"),
    tooltip: document.getElementById("wrapped-tooltip"),
  };

  function escapeHtml(value) {
    return String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  function fmtInt(n) {
    return Math.round(Number(n || 0)).toLocaleString("es-ES");
  }

  function fmtDec(n, digits = 1) {
    return Number(n || 0).toLocaleString("es-ES", {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    });
  }

  function fmtDurationFromMin(minVal) {
    const mins = Math.max(0, Number(minVal || 0));
    if (mins >= 120) {
      return `${fmtDec(mins / 60, 1)} h`;
    }
    return `${fmtDec(mins, 1)} min`;
  }

  function getInitials(name) {
    const clean = String(name || "?").trim();
    if (!clean) return "?";
    const words = clean.split(/\s+/).filter(Boolean);
    if (words.length >= 2) {
      return (words[0][0] + words[1][0]).toUpperCase();
    }
    return clean.slice(0, 2).toUpperCase();
  }

  function gradientForName(name) {
    let hash = 0;
    const text = String(name || "djuta");
    for (let i = 0; i < text.length; i += 1) {
      hash = ((hash << 5) - hash + text.charCodeAt(i)) | 0;
    }
    const hueA = Math.abs(hash) % 360;
    const hueB = (hueA + 42) % 360;
    return `linear-gradient(135deg, hsl(${hueA}, 62%, 34%) 0%, hsl(${hueB}, 68%, 22%) 100%)`;
  }

  function buildAvatarHtml(coverUrl, label, isArtist) {
    if (coverUrl) {
      return `<img src="${escapeHtml(coverUrl)}" alt="${escapeHtml(label)}" loading="lazy" />`;
    }
    const bg = gradientForName(label);
    const initials = getInitials(label);
    return `<div class="wrapped-initials-avatar${isArtist ? " is-artist" : ""}" style="background:${bg}">${escapeHtml(initials)}</div>`;
  }

  function showStatus(msg, options = {}) {
    if (!el.statusBanner) return;
    if (state.statusTimer) {
      window.clearTimeout(state.statusTimer);
      state.statusTimer = null;
    }
    if (!msg) {
      el.statusBanner.classList.add("hidden");
      el.statusBanner.classList.remove("is-error");
      el.statusBanner.textContent = "";
      return;
    }
    el.statusBanner.textContent = msg;
    el.statusBanner.classList.toggle("is-error", Boolean(options && options.isError));
    el.statusBanner.classList.remove("hidden");
    if (!options || !options.sticky) {
      state.statusTimer = window.setTimeout(() => {
        if (el.statusBanner) {
          el.statusBanner.classList.add("hidden");
          el.statusBanner.classList.remove("is-error");
        }
      }, 4200);
    }
  }

  function renderLoadingState() {
    if (state.data) return;
    if (el.kpiGrid) {
      el.kpiGrid.innerHTML = `<div class="wrapped-loading-box"><span>Calculando estadísticas de DJUTA Wrapped…</span></div>`;
    }
    if (el.donutsGrid) el.donutsGrid.innerHTML = "";
    if (el.podium) el.podium.innerHTML = "";
    if (el.top10List) el.top10List.innerHTML = "";
  }

  function renderErrorState(message) {
    if (state.data) return;
    if (el.kpiGrid) {
      el.kpiGrid.innerHTML = `
        <div class="wrapped-error-box">
          <span>${escapeHtml(message)}</span>
          <button type="button" class="wrapped-retry-btn" data-wrapped-retry="1">↻ Reintentar</button>
        </div>
      `;
    }
  }

  function isOpen() {
    return Boolean(el.drawer && !el.drawer.classList.contains("hidden"));
  }

  function syncFilterControls() {
    const availableYears = Array.isArray(state.data?.filters?.available_years)
      ? state.data.filters.available_years
      : [];

    if (el.yearFilters) {
      const chips = [
        { val: "all", label: "Todo el historial" },
        ...availableYears.map((y) => ({ val: String(y), label: String(y) })),
      ];
      el.yearFilters.innerHTML = "";
      for (const ch of chips) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = `wrapped-chip ${state.year === ch.val ? "active" : ""}`;
        btn.dataset.year = ch.val;
        btn.textContent = ch.label;
        btn.addEventListener("click", () => {
          if (state.year === ch.val) return;
          state.year = ch.val;
          refresh();
        });
        el.yearFilters.appendChild(btn);
      }
    }

    if (el.scopeAll && el.scopeLocal) {
      const isLocal = state.scope === "local";
      el.scopeAll.classList.toggle("is-active", !isLocal);
      el.scopeAll.setAttribute("aria-pressed", !isLocal ? "true" : "false");
      el.scopeLocal.classList.toggle("is-active", isLocal);
      el.scopeLocal.setAttribute("aria-pressed", isLocal ? "true" : "false");
    }

    if (el.subtitle) {
      const yearText = state.year === "all" ? "Todo el historial" : `Año ${state.year}`;
      const scopeText = state.scope === "local" ? "Solo biblioteca local" : "Historial importado + Biblioteca local";
      el.subtitle.textContent = `${yearText} · ${scopeText}`;
    }
  }

  function renderExclusionsPanel() {
    const ex = state.exclusions || { artists: [], tracks: [], total: 0 };
    if (el.btnExclusions) {
      el.btnExclusions.textContent = `Excluidos (${Number(ex.total || 0)})`;
      el.btnExclusions.classList.toggle("is-active", state.exclusionsOpen);
      el.btnExclusions.setAttribute("aria-expanded", state.exclusionsOpen ? "true" : "false");
    }
    if (el.exclusionsPanel) {
      el.exclusionsPanel.classList.toggle("hidden", !state.exclusionsOpen);
    }
    if (!el.excludedArtists || !el.excludedTracks) return;

    const artists = Array.isArray(ex.artists) ? ex.artists : [];
    const tracks = Array.isArray(ex.tracks) ? ex.tracks : [];

    el.excludedArtists.innerHTML = artists.length
      ? artists
          .map(
            (a) => `
          <div class="wrapped-excl-item">
            <div class="wrapped-excl-meta">
              <span class="wrapped-excl-name">${escapeHtml(a.name)}</span>
              <span class="wrapped-excl-sub">${fmtInt(a.excluded_plays)} reprod. ocultas · ${fmtDurationFromMin(a.excluded_minutes)}</span>
            </div>
            <button type="button" class="wrapped-restore-btn" data-restore-type="artist" data-restore-id="${Number(a.id)}" data-restore-label="${escapeHtml(a.name)}">
              ↺ Restaurar
            </button>
          </div>`
          )
          .join("")
      : `<div class="wrapped-empty-box">No hay artistas excluidos.</div>`;

    el.excludedTracks.innerHTML = tracks.length
      ? tracks
          .map(
            (t) => `
          <div class="wrapped-excl-item">
            <div class="wrapped-excl-meta">
              <span class="wrapped-excl-name">${escapeHtml(t.title)}</span>
              <span class="wrapped-excl-sub">${escapeHtml(t.artist || "Artista")} · ${fmtInt(t.excluded_plays)} reprod. ocultas</span>
            </div>
            <button type="button" class="wrapped-restore-btn" data-restore-type="track" data-restore-id="${Number(t.id)}" data-restore-label="${escapeHtml(t.title)}">
              ↺ Restaurar
            </button>
          </div>`
          )
          .join("")
      : `<div class="wrapped-empty-box">No hay canciones excluidas.</div>`;
  }

  function renderHeroAndDonuts(data) {
    const ov = data.overview || {};
    const validPlays = Number(ov.valid_plays ?? ov.total_plays ?? 0);
    const totalMinutes = Number(ov.total_minutes ?? ov.total_listening_minutes ?? 0);
    const totalHours = Number(ov.total_hours ?? ov.total_listening_hours ?? 0);
    const uniqueArtists = Number(ov.unique_artists ?? 0);
    const uniqueTracks = Number(ov.unique_tracks ?? 0);
    const likedCount = Number(ov.liked_count ?? ov.favorites_count ?? 0);
    const excludedPlays = Number(ov.excluded_plays ?? 0);
    const excludedMin = Number(ov.excluded_minutes ?? ov.excluded_study_minutes ?? 0);
    const completionPct = Math.max(0, Math.min(100, Number(ov.completion_rate_pct ?? 0)));
    const skippedPlays = Number(ov.skipped_plays ?? 0);
    const completedPlays = Number(ov.completed_plays ?? 0);
    const listeningFillPct = validPlays > 0
      ? Math.max(12, Math.min(100, Math.round((uniqueTracks * 100) / Math.max(1, validPlays))))
      : 0;

    if (el.kpiGrid) {
      el.kpiGrid.innerHTML = `
        <article class="wrapped-kpi-card">
          <span class="wrapped-kpi-kicker">REPRODUCCIONES VÁLIDAS</span>
          <strong class="wrapped-kpi-val">${fmtInt(validPlays)}</strong>
          <span class="wrapped-kpi-lbl">${fmtInt(excludedPlays)} excluidas (${fmtDurationFromMin(excludedMin)})</span>
        </article>
        <article class="wrapped-kpi-card">
          <span class="wrapped-kpi-kicker">TIEMPO DE ESCUCHA</span>
          <strong class="wrapped-kpi-val">${fmtDec(totalHours, 1)} h</strong>
          <span class="wrapped-kpi-lbl">${fmtDec(totalMinutes, 1)} min acumulados</span>
        </article>
        <article class="wrapped-kpi-card">
          <span class="wrapped-kpi-kicker">CATÁLOGO ESCUCHADO</span>
          <strong class="wrapped-kpi-val">${fmtInt(uniqueArtists)} art.</strong>
          <span class="wrapped-kpi-lbl">${fmtInt(uniqueTracks)} pistas distintas</span>
        </article>
        <article class="wrapped-kpi-card">
          <span class="wrapped-kpi-kicker">FAVORITAS EN BIBLIOTECA</span>
          <strong class="wrapped-kpi-val">♥ ${fmtInt(likedCount)}</strong>
          <span class="wrapped-kpi-lbl">${fmtInt(Number(ov.total_tracks ?? 0))} pistas locales disponibles</span>
        </article>
      `;
    }

    if (el.donutsGrid) {
      const r = 46;
      const circ = 2 * Math.PI * r;
      const donuts = [
        {
          id: "completion",
          title: "Escucha completa",
          pct: completionPct,
          centerText: `${Math.round(completionPct)}%`,
          color: "#10B981",
          desc: `${fmtInt(completedPlays)} completas frente a ${fmtInt(skippedPlays)} saltadas.`,
        },
        {
          id: "listening",
          title: "Minutos / Pistas escuchadas",
          pct: listeningFillPct,
          centerText: fmtInt(uniqueTracks),
          color: "#38BDF8",
          desc: `${fmtDec(totalMinutes, 1)} min acumulados en ${fmtInt(uniqueTracks)} pistas distintas (${fmtInt(validPlays)} reprod.).`,
        },
      ];

      el.donutsGrid.innerHTML = donuts
        .map((d) => {
          const targetOffset = circ * (1 - d.pct / 100);
          return `
            <article class="wrapped-donut-card">
              <div class="wrapped-donut-svg-wrap">
                <svg class="wrapped-donut-svg" viewBox="0 0 120 120" aria-label="${escapeHtml(d.title)}: ${escapeHtml(d.centerText)}">
                  <circle cx="60" cy="60" r="${r}" fill="none" stroke="rgba(255,255,255,0.09)" stroke-width="10" />
                  <circle
                    class="wrapped-donut-ring-fill"
                    cx="60"
                    cy="60"
                    r="${r}"
                    fill="none"
                    stroke="${d.color}"
                    stroke-width="10"
                    stroke-linecap="round"
                    stroke-dasharray="${circ.toFixed(2)}"
                    stroke-dashoffset="${circ.toFixed(2)}"
                    data-target-offset="${targetOffset.toFixed(2)}"
                    transform="rotate(-90 60 60)"
                  />
                  <text x="60" y="64" text-anchor="middle" fill="#FFFFFF" font-size="18" font-weight="800">${escapeHtml(d.centerText)}</text>
                </svg>
              </div>
              <div class="wrapped-donut-meta">
                <h3>${escapeHtml(d.title)}</h3>
                <p>${escapeHtml(d.desc)}</p>
              </div>
            </article>
          `;
        })
        .join("");

      window.requestAnimationFrame(() => {
        el.donutsGrid.querySelectorAll(".wrapped-donut-ring-fill").forEach((node) => {
          const tgt = node.getAttribute("data-target-offset");
          if (tgt !== null) {
            node.setAttribute("stroke-dashoffset", tgt);
          }
        });
      });
    }
  }

  function normalizeRankingItems(data, tab) {
    if (tab === "tracks") {
      return (Array.isArray(data.top_tracks) ? data.top_tracks : []).map((t) => ({
        kind: "track",
        id: Number(t.track_id),
        title: String(t.title || "Sin título"),
        sub: `${t.artist || t.artist_name || "Artista"}${t.album ? " · " + t.album : ""}`,
        plays: Number(t.plays ?? t.play_count ?? 0),
        minutes: Number(t.minutes ?? t.listening_minutes ?? 0),
        isLocal: Boolean(t.is_local),
        coverUrl: t.cover_url || null,
        isArtist: false,
        canExclude: true,
      }));
    }
    if (tab === "albums") {
      return (Array.isArray(data.top_albums) ? data.top_albums : []).map((a) => ({
        kind: "album",
        id: Number(a.album_id),
        title: String(a.title || a.album_title || "Sin álbum"),
        sub: `${a.artist || "Artista"} · ${fmtInt(a.track_count || 0)} pistas`,
        plays: Number(a.plays ?? 0),
        minutes: Number(a.minutes ?? 0),
        isLocal: Boolean(a.is_local),
        coverUrl: a.cover_url || null,
        isArtist: false,
        canExclude: false,
      }));
    }
    return (Array.isArray(data.top_artists) ? data.top_artists : []).map((ar) => ({
      kind: "artist",
      id: Number(ar.artist_id),
      title: String(ar.name || ar.artist_name || "Artista"),
      sub: `${fmtInt(ar.track_count || 0)} pistas (${fmtInt(ar.local_track_count || 0)} locales)`,
      plays: Number(ar.plays ?? ar.play_count ?? 0),
      minutes: Number(ar.minutes ?? ar.listening_minutes ?? 0),
      isLocal: Number(ar.local_track_count || 0) > 0,
      coverUrl: ar.cover_url || null,
      isArtist: true,
      canExclude: true,
    }));
  }

  function renderRankings(data) {
    if (el.tabArtists && el.tabTracks && el.tabAlbums) {
      const map = [
        [el.tabArtists, "artists"],
        [el.tabTracks, "tracks"],
        [el.tabAlbums, "albums"],
      ];
      for (const [btn, key] of map) {
        const active = state.rankingTab === key;
        btn.classList.toggle("is-active", active);
        btn.setAttribute("aria-selected", active ? "true" : "false");
      }
    }

    const items = normalizeRankingItems(data, state.rankingTab);
    if (!items.length) {
      if (el.podium) el.podium.innerHTML = `<div class="wrapped-empty-box">Sin datos en este periodo o alcance.</div>`;
      if (el.top10List) el.top10List.innerHTML = "";
      return;
    }

    // Podio: #2 (izq), #1 (centro), #3 (der)
    const podiumSlots = [];
    if (items[1]) podiumSlots.push({ rank: 2, item: items[1], medal: "#2 PLATA" });
    if (items[0]) podiumSlots.push({ rank: 1, item: items[0], medal: "#1 ORO" });
    if (items[2]) podiumSlots.push({ rank: 3, item: items[2], medal: "#3 BRONCE" });

    if (el.podium) {
      el.podium.innerHTML = podiumSlots
        .map(({ rank, item, medal }) => {
          const playAction =
            item.kind === "track" && item.isLocal
              ? `<button type="button" class="wrapped-play-btn" data-play-track-id="${item.id}" title="Reproducir en DJUTA">▶ Reproducir</button>`
              : "";
          const localPill = item.isLocal ? `<span class="wrapped-local-badge">Local</span>` : "";
          const exclBtn = item.canExclude
            ? `<button type="button" class="wrapped-exclude-btn" data-exclude-type="${item.kind}" data-exclude-id="${item.id}" data-exclude-label="${escapeHtml(item.title)}">✕ Excluir</button>`
            : "";

          return `
            <article class="wrapped-podium-card rank-${rank}">
              <span class="wrapped-podium-badge">${medal}</span>
              <div class="wrapped-podium-avatar ${item.isArtist ? "is-artist" : ""}">
                ${buildAvatarHtml(item.coverUrl, item.title, item.isArtist)}
              </div>
              <div class="wrapped-podium-title" title="${escapeHtml(item.title)}">${escapeHtml(item.title)}</div>
              <div class="wrapped-podium-sub" title="${escapeHtml(item.sub)}">${escapeHtml(item.sub)}</div>
              <div class="wrapped-podium-stats">${fmtInt(item.plays)} reprod. · ${fmtDurationFromMin(item.minutes)}</div>
              <div class="wrapped-podium-actions">${localPill}${playAction}${exclBtn}</div>
            </article>
          `;
        })
        .join("");
    }

    // Lista Top 10 completa (#1..#10)
    if (el.top10List) {
      const maxPlays = Math.max(1, ...items.map((x) => x.plays));
      el.top10List.innerHTML = items
        .slice(0, 10)
        .map((item, idx) => {
          const pct = Math.max(4, Math.round((item.plays / maxPlays) * 100));
          const titleHtml =
            item.kind === "track" && item.isLocal
              ? `<button type="button" class="wrapped-rank-title-btn" data-play-track-id="${item.id}" title="Reproducir ${escapeHtml(item.title)}">${escapeHtml(item.title)}</button>`
              : `<span class="wrapped-rank-title" title="${escapeHtml(item.title)}">${escapeHtml(item.title)}</span>`;
          const localPill = item.isLocal ? `<span class="wrapped-local-badge">Local</span>` : "";
          const playBtn =
            item.kind === "track" && item.isLocal
              ? `<button type="button" class="wrapped-play-btn" data-play-track-id="${item.id}" title="Reproducir">▶</button>`
              : "";
          const exclBtn = item.canExclude
            ? `<button type="button" class="wrapped-exclude-btn" data-exclude-type="${item.kind}" data-exclude-id="${item.id}" data-exclude-label="${escapeHtml(item.title)}">✕ Excluir</button>`
            : "";

          return `
            <div class="wrapped-rank-row">
              <span class="wrapped-rank-num">#${idx + 1}</span>
              <div class="wrapped-rank-thumb ${item.isArtist ? "is-artist" : ""}">
                ${buildAvatarHtml(item.coverUrl, item.title, item.isArtist)}
              </div>
              <div class="wrapped-rank-info">
                <div class="wrapped-rank-title-row">
                  ${titleHtml}
                  ${localPill}
                </div>
                <div class="wrapped-rank-sub">${escapeHtml(item.sub)}</div>
              </div>
              <div class="wrapped-rank-bar-wrap">
                <div class="wrapped-bar-track">
                  <div class="wrapped-bar-fill" style="width:${pct}%"></div>
                </div>
                <div class="wrapped-rank-metrics">
                  <span>${fmtInt(item.plays)} reprod.</span>
                  <span>${fmtDurationFromMin(item.minutes)}</span>
                </div>
              </div>
              <div class="wrapped-rank-actions">
                ${playBtn}
                ${exclBtn}
              </div>
            </div>
          `;
        })
        .join("");
    }
  }

  function renderGenreBubblesSvg(data) {
    if (!el.chartGenres) return;
    const raw = Array.isArray(data.genre_distribution) ? data.genre_distribution : [];
    const top = raw.slice(0, 5);
    if (!top.length) {
      el.chartGenres.innerHTML = `<div class="wrapped-empty-box">Asigna géneros en Biblioteca para visualizar tu mapa de géneros.</div>`;
      return;
    }

    const totalShare = top.reduce((acc, g) => acc + Math.max(0.1, Number(g.share_pct ?? g.pct_of_library ?? 0)), 0) || 1;
    const cx = 160;
    const cy = 128;
    const ringR = 104;
    const ringCirc = 2 * Math.PI * ringR;
    let ringOffset = 0;

    const ringSegments = top
      .map((g, i) => {
        const weight = Math.max(0.1, Number(g.share_pct ?? g.pct_of_library ?? 0));
        const segLen = (weight / totalShare) * ringCirc;
        const color = ACCENT_PALETTE[i % ACCENT_PALETTE.length];
        const segHtml = `
          <circle
            cx="${cx}" cy="${cy}" r="${ringR}"
            fill="none"
            stroke="${color}"
            stroke-width="8"
            stroke-dasharray="${Math.max(2, segLen - 3).toFixed(2)} ${ringCirc.toFixed(2)}"
            stroke-dashoffset="${(-ringOffset).toFixed(2)}"
            transform="rotate(-90 ${cx} ${cy})"
            data-tip-title="${escapeHtml(g.genre || g.genre_name)}"
            data-tip-body="${fmtInt(g.plays || 0)} reprod. · ${fmtDurationFromMin(g.minutes || 0)} · ${fmtDec(g.share_pct ?? g.pct_of_library ?? 0, 1)}%"
          />
        `;
        ringOffset += segLen;
        return segHtml;
      })
      .join("");

    const offsets = [
      [0, 0],
      [-46, -24],
      [48, -18],
      [-34, 42],
      [40, 38],
    ];
    const maxWeight = Math.max(1, ...top.map((g) => Number(g.share_pct ?? g.pct_of_library ?? 1)));

    const bubblesHtml = top
      .map((g, i) => {
        const w = Math.max(0.5, Number(g.share_pct ?? g.pct_of_library ?? 1));
        const r = Math.round(24 + 30 * Math.sqrt(w / maxWeight));
        const [dx, dy] = offsets[i] || [0, 0];
        const bx = cx + dx;
        const by = cy + dy;
        const color = ACCENT_PALETTE[i % ACCENT_PALETTE.length];
        const pctTxt = `${Math.round(Number(g.share_pct ?? g.pct_of_library ?? 0))}%`;
        const gName = String(g.genre || g.genre_name || "");
        const shortName = gName.length > 13 ? `${gName.slice(0, 12)}…` : gName;

        return `
          <g class="wrapped-svg-bubble"
             data-tip-title="${escapeHtml(gName)}"
             data-tip-body="${fmtInt(g.plays || 0)} reprod. · ${fmtDurationFromMin(g.minutes || 0)} · ${fmtInt(g.track_count || 0)} pistas">
            <circle cx="${bx}" cy="${by}" r="${r}" fill="${color}" fill-opacity="0.34" stroke="${color}" stroke-width="2" />
            <text x="${bx}" y="${by - 2}" text-anchor="middle" fill="#FFFFFF" font-size="${r > 40 ? 12 : 10}" font-weight="800">${escapeHtml(shortName)}</text>
            <text x="${bx}" y="${by + 12}" text-anchor="middle" fill="#FDE8EC" font-size="10" font-weight="700">${pctTxt}</text>
          </g>
        `;
      })
      .join("");

    const legendHtml = raw
      .slice(0, 6)
      .map((g, i) => {
        const color = ACCENT_PALETTE[i % ACCENT_PALETTE.length];
        const label = g.genre || g.genre_name;
        const pct = fmtDec(g.share_pct ?? g.pct_of_library ?? 0, 1);
        return `
          <span class="wrapped-legend-item">
            <span class="wrapped-legend-dot" style="background:${color}"></span>
            <span>${escapeHtml(label)} · ${pct}% (${fmtInt(g.plays || 0)} repr.)</span>
          </span>
        `;
      })
      .join("");

    el.chartGenres.innerHTML = `
      <svg class="wrapped-chart-svg" viewBox="0 0 320 256" role="img" aria-label="Distribución de géneros">
        <circle cx="${cx}" cy="${cy}" r="${ringR}" fill="rgba(16,6,10,0.65)" stroke="rgba(255,255,255,0.06)" stroke-width="8" />
        ${ringSegments}
        ${bubblesHtml}
      </svg>
      <div class="wrapped-chart-legend">${legendHtml}</div>
    `;
  }

  function renderLanguageArcsSvg(data) {
    if (!el.chartLanguages) return;
    const rawLangs = Array.isArray(data.language_distribution) ? data.language_distribution : [];
    const cov = data.language_coverage || (() => {
      const totPlays = rawLangs.reduce((acc, x) => acc + Number(x.plays || 0), 0);
      const unk = rawLangs.find((x) => x.language === "unknown");
      const unkPlays = unk ? Number(unk.plays || 0) : 0;
      const clsPlays = Math.max(0, totPlays - unkPlays);
      const totTracks = rawLangs.reduce((acc, x) => acc + Number(x.track_count || 0), 0);
      const unkTracks = unk ? Number(unk.track_count || 0) : 0;
      const clsTracks = Math.max(0, totTracks - unkTracks);
      return {
        total_plays: totPlays,
        classified_plays: clsPlays,
        unclassified_plays: unkPlays,
        coverage_pct: totPlays > 0 ? Math.round((clsPlays * 1000) / totPlays) / 10 : 0,
        total_tracks: totTracks,
        classified_tracks: clsTracks,
        unclassified_tracks: unkTracks,
        track_coverage_pct: totTracks > 0 ? Math.round((clsTracks * 1000) / totTracks) / 10 : 0,
      };
    })();

    if (el.langCoverage) {
      if (Number(cov.total_plays || 0) > 0) {
        el.langCoverage.textContent =
          `Cobertura: ${fmtDec(cov.coverage_pct || 0, 1)}% del historial clasificado · ${fmtInt(cov.unclassified_plays || 0)} reprod. sin clasificar`;
      } else if (Number(cov.total_tracks || 0) > 0) {
        el.langCoverage.textContent =
          `Cobertura: ${fmtDec(cov.track_coverage_pct || 0, 1)}% del catálogo clasificado · ${fmtInt(cov.unclassified_tracks || 0)} pistas sin clasificar`;
      } else {
        el.langCoverage.textContent = "Arcos concéntricos por cuota de escucha";
      }
    }

    if (el.btnHideUnknownLang) {
      const includeUnknown = !state.hideUnknownLanguage;
      el.btnHideUnknownLang.classList.toggle("is-active", includeUnknown);
      el.btnHideUnknownLang.setAttribute("aria-pressed", includeUnknown ? "true" : "false");
      el.btnHideUnknownLang.textContent = 'Incluir "Sin clasificar"';
    }

    let sourceLangs = rawLangs;
    if (state.hideUnknownLanguage) {
      if (Array.isArray(data.language_distribution_classified)) {
        sourceLangs = data.language_distribution_classified;
      } else {
        const filtered = rawLangs.filter((x) => x.language !== "unknown");
        const usePlays = filtered.some((x) => Number(x.plays || 0) > 0);
        const denom = Math.max(
          1,
          filtered.reduce((acc, x) => acc + Number(usePlays ? (x.plays || 0) : (x.track_count || 0)), 0)
        );
        sourceLangs = filtered.map((x) => ({
          ...x,
          share_pct: Math.round(((Number(usePlays ? (x.plays || 0) : (x.track_count || 0)) * 1000) / denom)) / 10,
        }));
      }
    }

    const langs = sourceLangs.slice(0, 8);
    if (!langs.length) {
      el.chartLanguages.innerHTML = state.hideUnknownLanguage
        ? `<div class="wrapped-empty-box">No hay reproducciones con idioma clasificado todavía. Pulsa "Clasificar histórico" para etiquetarlas offline.</div>`
        : `<div class="wrapped-empty-box">Sin distribución de idiomas disponible en este alcance.</div>`;
      return;
    }

    const cx = 148;
    const cy = 128;
    const maxAngleDeg = 285;
    const ringStep = langs.length > 6 ? 11 : 14;

    const arcsHtml = langs
      .map((item, idx) => {
        const r = 104 - idx * ringStep;
        if (r < 20) return "";
        const circ = 2 * Math.PI * r;
        const maxTrackLen = circ * (maxAngleDeg / 360);
        const pct = Math.max(0, Math.min(100, Number(item.share_pct || 0)));
        const fillLen = Math.max(4, maxTrackLen * (pct / 100));
        const color = item.language === "unknown" ? "#64748B" : ACCENT_PALETTE[idx % ACCENT_PALETTE.length];
        const label = LANG_LABELS[item.language] || String(item.language || "").toUpperCase();

        return `
          <g data-tip-title="${escapeHtml(label)}"
             data-tip-body="${fmtDec(pct, 1)}% · ${fmtInt(item.plays || 0)} reprod. · ${fmtDurationFromMin(item.minutes || 0)}">
            <circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="rgba(255,255,255,0.08)" stroke-width="${langs.length > 6 ? 7.5 : 9}"
              stroke-dasharray="${maxTrackLen.toFixed(2)} ${circ.toFixed(2)}"
              stroke-linecap="round"
              transform="rotate(-90 ${cx} ${cy})" />
            <circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="${color}" stroke-width="${langs.length > 6 ? 7.5 : 9}"
              stroke-dasharray="${fillLen.toFixed(2)} ${circ.toFixed(2)}"
              stroke-linecap="round"
              transform="rotate(-90 ${cx} ${cy})" />
          </g>
        `;
      })
      .join("");

    const legendHtml = langs
      .map((item, idx) => {
        const color = item.language === "unknown" ? "#64748B" : ACCENT_PALETTE[idx % ACCENT_PALETTE.length];
        const label = LANG_LABELS[item.language] || String(item.language || "").toUpperCase();
        return `
          <span class="wrapped-legend-item">
            <span class="wrapped-legend-dot" style="background:${color}"></span>
            <span>${escapeHtml(label)} · ${fmtDec(item.share_pct || 0, 1)}% (${fmtDurationFromMin(item.minutes || 0)})</span>
          </span>
        `;
      })
      .join("");

    const centerSub = state.hideUnknownLanguage ? "Sobre clasificadas" : "Cuota total";
    el.chartLanguages.innerHTML = `
      <svg class="wrapped-chart-svg" viewBox="0 0 300 256" role="img" aria-label="Balance de idiomas">
        ${arcsHtml}
        <text x="${cx}" y="${cy - 4}" text-anchor="middle" fill="#FFFFFF" font-size="14" font-weight="800">${langs.length} idiomas</text>
        <text x="${cx}" y="${cy + 14}" text-anchor="middle" fill="#F6B2BE" font-size="10" font-weight="600">${centerSub}</text>
      </svg>
      <div class="wrapped-chart-legend">${legendHtml}</div>
    `;
  }

  function catmullRomToBezierPath(pts) {
    if (!pts.length) return "";
    if (pts.length === 1) return `M ${pts[0].x.toFixed(1)} ${pts[0].y.toFixed(1)}`;
    let d = `M ${pts[0].x.toFixed(1)} ${pts[0].y.toFixed(1)}`;
    for (let i = 0; i < pts.length - 1; i += 1) {
      const p0 = pts[i - 1] || pts[i];
      const p1 = pts[i];
      const p2 = pts[i + 1];
      const p3 = pts[i + 2] || p2;
      const cp1x = p1.x + (p2.x - p0.x) / 6;
      const cp1y = p1.y + (p2.y - p0.y) / 6;
      const cp2x = p2.x - (p3.x - p1.x) / 6;
      const cp2y = p2.y - (p3.y - p1.y) / 6;
      d += ` C ${cp1x.toFixed(1)} ${cp1y.toFixed(1)}, ${cp2x.toFixed(1)} ${cp2y.toFixed(1)}, ${p2.x.toFixed(1)} ${p2.y.toFixed(1)}`;
    }
    return d;
  }

  function renderActivityWaveSvg(data) {
    if (!el.chartActivity) return;
    const isHourly = state.activityTab === "hourly";
    if (el.actMonthlyBtn && el.actHourlyBtn) {
      el.actMonthlyBtn.classList.toggle("is-active", !isHourly);
      el.actMonthlyBtn.setAttribute("aria-pressed", !isHourly ? "true" : "false");
      el.actHourlyBtn.classList.toggle("is-active", isHourly);
      el.actHourlyBtn.setAttribute("aria-pressed", isHourly ? "true" : "false");
    }
    if (el.activitySub) {
      el.activitySub.textContent = isHourly
        ? "Ritmo circadiano de escucha (00h a 23h)"
        : "Evolución mensual de reproducciones";
    }

    const rawSeries = isHourly
      ? (Array.isArray(data.hourly_activity) ? data.hourly_activity : []).map((h) => ({
          label: `${String(h.hour).padStart(2, "0")}h`,
          plays: Number(h.plays || 0),
          minutes: Number(h.minutes || 0),
        }))
      : (Array.isArray(data.monthly_activity) ? data.monthly_activity : []).map((m) => ({
          label: String(m.month || ""),
          plays: Number(m.plays || 0),
          minutes: Number(m.minutes || 0),
        }));

    if (!rawSeries.length || rawSeries.every((s) => s.plays === 0)) {
      el.chartActivity.innerHTML = `<div class="wrapped-empty-box">Sin actividad registrada para esta selección.</div>`;
      return;
    }

    const w = 640;
    const h = 246;
    const padL = 42;
    const padR = 18;
    const padT = 18;
    const padB = 34;
    const plotW = w - padL - padR;
    const plotH = h - padT - padB;
    const maxVal = Math.max(1, ...rawSeries.map((p) => p.plays));

    const pts = rawSeries.map((pt, idx) => {
      const x = rawSeries.length === 1 ? padL + plotW / 2 : padL + (idx / (rawSeries.length - 1)) * plotW;
      const y = padT + plotH - (pt.plays / maxVal) * plotH;
      return { x, y, ...pt };
    });

    const linePath = catmullRomToBezierPath(pts);
    const areaPath = `${linePath} L ${pts[pts.length - 1].x.toFixed(1)} ${(padT + plotH).toFixed(1)} L ${pts[0].x.toFixed(1)} ${(padT + plotH).toFixed(1)} Z`;

    const gridLines = [0, 0.25, 0.5, 0.75, 1]
      .map((frac) => {
        const y = padT + plotH * (1 - frac);
        const val = Math.round(maxVal * frac);
        return `
          <line x1="${padL}" y1="${y.toFixed(1)}" x2="${w - padR}" y2="${y.toFixed(1)}" stroke="rgba(255,255,255,0.08)" stroke-dasharray="3 3" />
          <text x="${padL - 6}" y="${(y + 3).toFixed(1)}" text-anchor="end" fill="rgba(245,247,250,0.6)" font-size="10">${fmtInt(val)}</text>
        `;
      })
      .join("");

    const maxLabels = 8;
    const step = Math.max(1, Math.ceil(pts.length / maxLabels));
    const xLabels = pts
      .filter((_, idx) => idx % step === 0 || idx === pts.length - 1)
      .map(
        (pt) => `<text x="${pt.x.toFixed(1)}" y="${h - 10}" text-anchor="middle" fill="rgba(245,247,250,0.68)" font-size="10">${escapeHtml(pt.label)}</text>`
      )
      .join("");

    const colW = pts.length > 1 ? Math.max(10, plotW / pts.length) : 28;
    const nodesHtml = pts
      .map(
        (pt) => `
          <g data-tip-title="${escapeHtml(pt.label)}"
             data-tip-body="${fmtInt(pt.plays)} reprod. · ${fmtDurationFromMin(pt.minutes)}">
            <rect x="${(pt.x - colW / 2).toFixed(1)}" y="${padT}" width="${colW.toFixed(1)}" height="${plotH}" fill="transparent" />
            <circle cx="${pt.x.toFixed(1)}" cy="${pt.y.toFixed(1)}" r="3.4" fill="#38BDF8" stroke="#16080C" stroke-width="1.5" />
          </g>
        `
      )
      .join("");

    el.chartActivity.innerHTML = `
      <svg class="wrapped-chart-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="Curva de actividad">
        <defs>
          <linearGradient id="wrapped-wave-fill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="#38BDF8" stop-opacity="0.42" />
            <stop offset="65%" stop-color="#D46A7E" stop-opacity="0.18" />
            <stop offset="100%" stop-color="#16080C" stop-opacity="0.02" />
          </linearGradient>
          <linearGradient id="wrapped-wave-stroke" x1="0" y1="0" x2="1" y2="0">
            <stop offset="0%" stop-color="#E11D48" />
            <stop offset="50%" stop-color="#EC4899" />
            <stop offset="100%" stop-color="#38BDF8" />
          </linearGradient>
        </defs>
        ${gridLines}
        <path d="${areaPath}" fill="url(#wrapped-wave-fill)" />
        <path d="${linePath}" fill="none" stroke="url(#wrapped-wave-stroke)" stroke-width="2.6" stroke-linecap="round" />
        ${xLabels}
        ${nodesHtml}
      </svg>
    `;
  }

  function renderWeekdayEqualizerSvg(data) {
    if (!el.chartWeekday) return;
    const days = Array.isArray(data.weekday_activity) ? data.weekday_activity : [];
    if (!days.length) {
      el.chartWeekday.innerHTML = `<div class="wrapped-empty-box">Sin datos semanales disponibles.</div>`;
      return;
    }

    const totalPlays = days.reduce((acc, d) => acc + Number(d.plays || 0), 0);
    const maxPlays = Math.max(1, ...days.map((d) => Number(d.plays || 0)));
    const w = 420;
    const h = 236;
    const rows = 10;
    const colSpan = w / days.length;

    const colsHtml = days
      .map((day, colIdx) => {
        const cx = colSpan * colIdx + colSpan / 2;
        const plays = Number(day.plays || 0);
        const litCount = plays > 0 ? Math.max(1, Math.round((plays / maxPlays) * rows)) : 0;
        const sharePct = totalPlays > 0 ? Math.round((plays * 100) / totalPlays) : 0;

        let dots = "";
        for (let r = 0; r < rows; r += 1) {
          const cy = 178 - r * 16;
          const isLit = r < litCount;
          let color = "rgba(255,255,255,0.09)";
          if (isLit) {
            if (r >= 8) color = "#F59E0B";
            else if (r >= 5) color = "#38BDF8";
            else color = "#E11D48";
          }
          dots += `<circle cx="${cx.toFixed(1)}" cy="${cy}" r="5.6" fill="${color}" />`;
        }

        return `
          <g data-tip-title="${escapeHtml(day.label || "")}"
             data-tip-body="${fmtInt(plays)} reprod. (${sharePct}%) · ${fmtDurationFromMin(day.minutes || 0)}">
            <rect x="${(colSpan * colIdx + 4).toFixed(1)}" y="14" width="${(colSpan - 8).toFixed(1)}" height="210" fill="transparent" />
            ${dots}
            <text x="${cx.toFixed(1)}" y="204" text-anchor="middle" fill="#FFFFFF" font-size="11.5" font-weight="700">${escapeHtml(day.label || "")}</text>
            <text x="${cx.toFixed(1)}" y="220" text-anchor="middle" fill="#F6B2BE" font-size="10">${sharePct}%</text>
          </g>
        `;
      })
      .join("");

    el.chartWeekday.innerHTML = `
      <svg class="wrapped-chart-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="Intensidad semanal">
        ${colsHtml}
      </svg>
    `;
  }

  function renderBpmBarsSvg(data) {
    if (!el.chartBpm) return;
    const bpm = data.bpm_distribution || {};
    const buckets = Array.isArray(bpm.buckets) ? bpm.buckets : [];

    if (el.bpmSub) {
      el.bpmSub.textContent =
        bpm.analyzed_count > 0
          ? `Promedio: ${bpm.avg_bpm ?? "—"} BPM (rango ${bpm.min_bpm ?? "—"}–${bpm.max_bpm ?? "—"})`
          : "Sin pistas locales con BPM analizado";
    }

    if (!buckets.length || !bpm.analyzed_count) {
      el.chartBpm.innerHTML = `<div class="wrapped-empty-box">Ejecuta análisis BPM para visualizar esta distribución.</div>`;
      return;
    }

    const w = 360;
    const h = 210;
    const padB = 34;
    const padT = 24;
    const plotH = h - padB - padT;
    const maxCnt = Math.max(1, ...buckets.map((b) => Number(b.track_count || 0)));
    const colSpan = w / buckets.length;
    const barW = Math.min(34, colSpan * 0.56);

    const barsHtml = buckets
      .map((b, idx) => {
        const cnt = Number(b.track_count || 0);
        const bh = cnt > 0 ? Math.max(6, (cnt / maxCnt) * plotH) : 3;
        const x = colSpan * idx + (colSpan - barW) / 2;
        const y = padT + plotH - bh;
        return `
          <g data-tip-title="${escapeHtml(b.label)} BPM"
             data-tip-body="${fmtInt(cnt)} pista${cnt === 1 ? "" : "s"} locales">
            <rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${bh.toFixed(1)}" rx="6" fill="url(#wrapped-bpm-grad)" />
            <text x="${(x + barW / 2).toFixed(1)}" y="${Math.max(13, y - 6).toFixed(1)}" text-anchor="middle" fill="#FFFFFF" font-size="10.5" font-weight="700">${fmtInt(cnt)}</text>
            <text x="${(x + barW / 2).toFixed(1)}" y="${h - 11}" text-anchor="middle" fill="rgba(245,247,250,0.78)" font-size="9.5">${escapeHtml(b.label)}</text>
          </g>
        `;
      })
      .join("");

    el.chartBpm.innerHTML = `
      <svg class="wrapped-chart-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="Distribución BPM">
        <defs>
          <linearGradient id="wrapped-bpm-grad" x1="0" y1="1" x2="0" y2="0">
            <stop offset="0%" stop-color="#9D2739" />
            <stop offset="100%" stop-color="#38BDF8" />
          </linearGradient>
        </defs>
        ${barsHtml}
      </svg>
    `;
  }

  function renderCamelotAndLufs(data) {
    if (!el.camelotLufs) return;
    const ov = data.overview || {};
    const loud = data.lufs_summary || data.loudness_summary || {};
    const camelots = Array.isArray(data.camelot_distribution) ? data.camelot_distribution : [];
    const lufsPct = Math.max(0, Math.min(100, Number(ov.lufs_coverage_pct ?? 0)));
    const lufsAnalyzed = Number(ov.lufs_analyzed_tracks ?? 0);
    const localTotalTracks = Number(ov.total_tracks ?? 0);
    const localPlays = Number(ov.local_plays ?? 0);
    const externalPlays = Number(ov.external_plays ?? 0);

    const avgLufs = loud.avg_lufs_integrated !== null && loud.avg_lufs_integrated !== undefined ? `${loud.avg_lufs_integrated} LUFS` : "—";
    const avgGain = loud.avg_gain_db !== null && loud.avg_gain_db !== undefined ? `${loud.avg_gain_db > 0 ? "+" : ""}${loud.avg_gain_db} dB` : "—";

    const camHtml = camelots.length
      ? camelots
          .map((c) => {
            const isMajor = String(c.camelot_code || "").endsWith("B");
            return `<span class="wrapped-camelot-pill ${isMajor ? "is-major" : ""}" data-tip-title="${escapeHtml(c.camelot_code)} · ${escapeHtml(c.musical_key_name)}" data-tip-body="${fmtInt(c.track_count)} pista(s) locales">${escapeHtml(c.camelot_code)} · ${fmtInt(c.track_count)}</span>`;
          })
          .join("")
      : `<div class="wrapped-empty-box">Sin claves Camelot analizadas todavía.</div>`;

    el.camelotLufs.innerHTML = `
      <div class="wrapped-lufs-box">
        <div class="wrapped-lufs-stat">
          <strong>${escapeHtml(avgLufs)}</strong>
          <span>Sonoridad media (-18 LUFS obj.) · ${fmtInt(lufsAnalyzed)}/${fmtInt(localTotalTracks)} calibradas (${fmtDec(lufsPct, 0)}%)</span>
        </div>
        <div class="wrapped-lufs-stat">
          <strong>${escapeHtml(avgGain)}</strong>
          <span>Ganancia media · ${fmtInt(loud.clipping_protected_count || 0)} anti-clipping · Origen: ${fmtInt(localPlays)} local / ${fmtInt(externalPlays)} historial externo</span>
        </div>
      </div>
      <div class="wrapped-camelot-grid">${camHtml}</div>
    `;
  }

  function renderRageSkips(data) {
    if (!el.rageSkips) return;
    const skips = Array.isArray(data.rage_skips) ? data.rage_skips : [];
    if (!skips.length) {
      el.rageSkips.innerHTML = `<div class="wrapped-empty-box">Sin rage skips (&lt; 15 s) registrados en este filtro.</div>`;
      return;
    }

    el.rageSkips.innerHTML = skips
      .map((item) => {
        const playBtn = item.is_local
          ? `<button type="button" class="wrapped-play-btn" data-play-track-id="${Number(item.track_id)}" title="Reproducir">▶</button>`
          : "";
        return `
          <div class="wrapped-rage-row">
            <div class="wrapped-rage-meta">
              <span class="wrapped-rage-title" title="${escapeHtml(item.title)}">${escapeHtml(item.title)}</span>
              <span class="wrapped-rage-sub">${escapeHtml(item.artist || "Artista")} · ${fmtInt(item.rage_skips)} saltos (${fmtDec(item.skip_rate_pct || 0, 1)}% de ${fmtInt(item.total_plays)})</span>
            </div>
            <div class="wrapped-rage-actions">
              ${playBtn}
              <button type="button" class="wrapped-exclude-btn" data-exclude-type="track" data-exclude-id="${Number(item.track_id)}" data-exclude-label="${escapeHtml(item.title)}">✕ Excluir</button>
            </div>
          </div>
        `;
      })
      .join("");
  }

  function renderAll() {
    syncFilterControls();
    renderExclusionsPanel();
    if (!state.data) return;
    renderHeroAndDonuts(state.data);
    renderRankings(state.data);
    renderGenreBubblesSvg(state.data);
    renderLanguageArcsSvg(state.data);
    renderActivityWaveSvg(state.data);
    renderWeekdayEqualizerSvg(state.data);
    renderBpmBarsSvg(state.data);
    renderCamelotAndLufs(state.data);
    renderRageSkips(state.data);
  }

  async function fetchExclusions() {
    try {
      const res = await fetch("/api/wrapped/exclusions", { cache: "no-store" });
      if (!res.ok) return;
      state.exclusions = await res.json();
      renderExclusionsPanel();
    } catch (_) {}
  }

  async function fetchWrapped() {
    const seq = ++state.requestSeq;
    state.loading = true;
    renderLoadingState();
    const params = new URLSearchParams({
      year: state.year,
      scope: state.scope,
    });
    let payload = null;
    try {
      const res = await fetch(`/api/wrapped?${params.toString()}`, { cache: "no-store" });
      if (seq !== state.requestSeq) return;
      if (!res.ok) {
        const msg = `No se pudo cargar DJUTA Wrapped (HTTP ${res.status}).`;
        showStatus(msg, { sticky: true, isError: true });
        renderErrorState(msg);
        return;
      }
      payload = await res.json();
    } catch (_) {
      if (seq === state.requestSeq) {
        const msg = "Error de red al consultar /api/wrapped.";
        showStatus(msg, { sticky: true, isError: true });
        renderErrorState(msg);
      }
      return;
    } finally {
      if (seq === state.requestSeq) {
        state.loading = false;
      }
    }

    if (seq !== state.requestSeq || !payload) return;
    try {
      state.data = payload;
      showStatus("");
      renderAll();
    } catch (err) {
      const detail = err && err.message ? err.message : "Error inesperado";
      const msg = `No se pudo renderizar DJUTA Wrapped (${detail}).`;
      showStatus(msg, { sticky: true, isError: true });
      renderErrorState(msg);
    }
  }

  async function refresh() {
    await Promise.allSettled([fetchWrapped(), fetchExclusions()]);
  }

  async function excludeItem(type, id, label) {
    if (!type || !id) return;
    try {
      const res = await fetch("/api/wrapped/exclusions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ type, id: Number(id), excluded: true }),
      });
      if (!res.ok) {
        showStatus(`No se pudo excluir "${label || id}".`);
        return;
      }
      showStatus(`Excluido "${label || id}" de Wrapped.`);
      await refresh();
      if (window.DJUTA_PLAYER && typeof window.DJUTA_PLAYER.refreshHomeWrappedArtists === "function") {
        window.DJUTA_PLAYER.refreshHomeWrappedArtists();
      }
    } catch (_) {
      showStatus("Error de red al guardar la exclusión.");
    }
  }

  async function restoreItem(type, id, label) {
    if (!type || !id) return;
    try {
      const res = await fetch(`/api/wrapped/exclusions/${encodeURIComponent(type)}/${encodeURIComponent(id)}`, {
        method: "DELETE",
      });
      if (!res.ok) {
        showStatus(`No se pudo restaurar "${label || id}".`);
        return;
      }
      showStatus(`Restaurado "${label || id}" en Wrapped.`);
      await refresh();
      if (window.DJUTA_PLAYER && typeof window.DJUTA_PLAYER.refreshHomeWrappedArtists === "function") {
        window.DJUTA_PLAYER.refreshHomeWrappedArtists();
      }
    } catch (_) {
      showStatus("Error de red al restaurar el elemento.");
    }
  }

  function showTooltip(title, body, clientX, clientY) {
    if (!el.tooltip) return;
    el.tooltip.innerHTML = `<strong>${escapeHtml(title)}</strong><span>${escapeHtml(body)}</span>`;
    el.tooltip.classList.remove("hidden");
    el.tooltip.setAttribute("aria-hidden", "false");
    const rect = el.tooltip.getBoundingClientRect();
    const x = Math.min(window.innerWidth - rect.width - 12, Math.max(12, clientX + 14));
    const y = Math.min(window.innerHeight - rect.height - 12, Math.max(12, clientY - rect.height - 12));
    el.tooltip.style.left = `${x}px`;
    el.tooltip.style.top = `${y}px`;
  }

  function hideTooltip() {
    if (!el.tooltip) return;
    el.tooltip.classList.add("hidden");
    el.tooltip.setAttribute("aria-hidden", "true");
  }

  function bindEvents() {
    if (el.scopeAll) {
      el.scopeAll.addEventListener("click", () => {
        if (state.scope === "all") return;
        state.scope = "all";
        refresh();
      });
    }
    if (el.scopeLocal) {
      el.scopeLocal.addEventListener("click", () => {
        if (state.scope === "local") return;
        state.scope = "local";
        refresh();
      });
    }
    if (el.btnExclusions) {
      el.btnExclusions.addEventListener("click", () => {
        state.exclusionsOpen = !state.exclusionsOpen;
        renderExclusionsPanel();
        if (state.exclusionsOpen) {
          fetchExclusions();
        }
      });
    }
    if (el.btnCloseExclusions) {
      el.btnCloseExclusions.addEventListener("click", () => {
        state.exclusionsOpen = false;
        renderExclusionsPanel();
      });
    }

    for (const [btn, key] of [
      [el.tabArtists, "artists"],
      [el.tabTracks, "tracks"],
      [el.tabAlbums, "albums"],
    ]) {
      if (!btn) continue;
      btn.addEventListener("click", () => {
        if (state.rankingTab === key) return;
        state.rankingTab = key;
        if (state.data) renderRankings(state.data);
      });
    }

    for (const [btn, key] of [
      [el.actMonthlyBtn, "monthly"],
      [el.actHourlyBtn, "hourly"],
    ]) {
      if (!btn) continue;
      btn.addEventListener("click", () => {
        if (state.activityTab === key) return;
        state.activityTab = key;
        if (state.data) renderActivityWaveSvg(state.data);
      });
    }

    if (el.btnHideUnknownLang) {
      el.btnHideUnknownLang.addEventListener("click", () => {
        state.hideUnknownLanguage = !state.hideUnknownLanguage;
        if (state.data) renderLanguageArcsSvg(state.data);
      });
    }

    if (el.btnBackfillHistoryLang) {
      el.btnBackfillHistoryLang.addEventListener("click", async () => {
        el.btnBackfillHistoryLang.disabled = true;
        showStatus("Clasificando pistas históricas sin idioma (100 % offline)…", { sticky: true });
        try {
          const res = await fetch("/api/wrapped/backfill-history-languages", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ dry_run: false }),
          });
          if (!res.ok) {
            showStatus(`No se pudo clasificar el histórico (HTTP ${res.status}).`, { isError: true });
            return;
          }
          const summary = await res.json();
          await refresh();
          showStatus(
            `Histórico clasificado offline: ${fmtInt(summary.updated || 0)} pistas (${fmtInt(summary.updated_by_artist || 0)} por artista, ${fmtInt(summary.updated_by_title || 0)} por título).`
          );
        } catch (_) {
          showStatus("Error de red al clasificar el histórico.", { isError: true });
        } finally {
          el.btnBackfillHistoryLang.disabled = false;
        }
      });
    }

    if (el.view) {
      el.view.addEventListener("click", (evt) => {
        const retryBtn = evt.target.closest("[data-wrapped-retry]");
        if (retryBtn) {
          refresh();
          return;
        }

        const playBtn = evt.target.closest("[data-play-track-id]");
        if (playBtn) {
          const tid = Number(playBtn.getAttribute("data-play-track-id"));
          if (tid > 0 && window.DJUTA_PLAYER && typeof window.DJUTA_PLAYER.playTrackById === "function") {
            window.DJUTA_PLAYER.playTrackById(tid);
          }
          return;
        }

        const exclBtn = evt.target.closest("[data-exclude-type]");
        if (exclBtn) {
          const exType = exclBtn.getAttribute("data-exclude-type");
          const exId = Number(exclBtn.getAttribute("data-exclude-id"));
          const exLabel = exclBtn.getAttribute("data-exclude-label") || "";
          excludeItem(exType, exId, exLabel);
          return;
        }

        const restBtn = evt.target.closest("[data-restore-type]");
        if (restBtn) {
          const rType = restBtn.getAttribute("data-restore-type");
          const rId = Number(restBtn.getAttribute("data-restore-id"));
          const rLabel = restBtn.getAttribute("data-restore-label") || "";
          restoreItem(rType, rId, rLabel);
        }
      });

      el.view.addEventListener("pointermove", (evt) => {
        const target = evt.target.closest("[data-tip-title]");
        if (!target) {
          hideTooltip();
          return;
        }
        const title = target.getAttribute("data-tip-title") || "";
        const body = target.getAttribute("data-tip-body") || "";
        showTooltip(title, body, evt.clientX, evt.clientY);
      });

      el.view.addEventListener("pointerleave", hideTooltip);
    }
  }

  function ensureVisibleLayoutFallback() {
    if (!el.drawer || typeof window.getComputedStyle !== "function") return;
    const cs = window.getComputedStyle(el.drawer);
    if (cs.position === "static" || cs.display === "none" || cs.opacity === "0" || cs.visibility === "hidden") {
      el.drawer.style.position = "fixed";
      el.drawer.style.top = "var(--header-h, 56px)";
      el.drawer.style.left = "0";
      el.drawer.style.right = "0";
      el.drawer.style.bottom = "var(--footer-h, 112px)";
      el.drawer.style.zIndex = "22";
      el.drawer.style.display = "block";
      el.drawer.style.opacity = "1";
      el.drawer.style.visibility = "visible";
      el.drawer.style.transform = "none";
      el.drawer.style.overflowY = "auto";
      el.drawer.style.overflowX = "hidden";
      el.drawer.style.padding = "14px 20px 28px";
      el.drawer.style.background = "#16080c";
    } else {
      el.drawer.style.removeProperty("position");
      el.drawer.style.removeProperty("top");
      el.drawer.style.removeProperty("left");
      el.drawer.style.removeProperty("right");
      el.drawer.style.removeProperty("bottom");
      el.drawer.style.removeProperty("z-index");
      el.drawer.style.removeProperty("display");
      el.drawer.style.removeProperty("opacity");
      el.drawer.style.removeProperty("visibility");
      el.drawer.style.removeProperty("transform");
      el.drawer.style.removeProperty("overflow-y");
      el.drawer.style.removeProperty("overflow-x");
      el.drawer.style.removeProperty("padding");
      el.drawer.style.removeProperty("background");
    }
  }

  function open() {
    if (el.drawer) {
      el.drawer.classList.remove("hidden");
      el.drawer.setAttribute("aria-hidden", "false");
      ensureVisibleLayoutFallback();
    }
    if (window.DJUTA_PLAYER && typeof window.DJUTA_PLAYER.syncTopNavTabs === "function") {
      window.DJUTA_PLAYER.syncTopNavTabs();
    }
    refresh();
  }

  function close(options = {}) {
    hideTooltip();
    if (el.drawer) {
      el.drawer.classList.add("hidden");
      el.drawer.setAttribute("aria-hidden", "true");
    }
    if ((!options || !options.skipSync) && window.DJUTA_PLAYER && typeof window.DJUTA_PLAYER.syncTopNavTabs === "function") {
      window.DJUTA_PLAYER.syncTopNavTabs();
    }
  }

  bindEvents();

  window.DJUTA_WRAPPED = {
    open,
    close,
    refresh,
    isOpen,
  };
})();
