(() => {
  "use strict";

  const el = {
    tabSetlist: document.getElementById("mix-tab-setlist"),
    panelSetlist: document.getElementById("mix-panel-setlist"),
    setSelect: document.getElementById("mix-setlist-select"),
    setNameInput: document.getElementById("mix-setlist-name"),
    btnNewSet: document.getElementById("mix-setlist-new"),
    btnSaveName: document.getElementById("mix-setlist-save-name"),
    btnDeleteSet: document.getElementById("mix-setlist-delete"),
    btnOptimize: document.getElementById("mix-setlist-optimize"),
    summaryLabel: document.getElementById("mix-setlist-summary"),
    setlistList: document.getElementById("mix-setlist-list"),

    btnAutoPlay: document.getElementById("mix-automix-play"),
    btnAutoStop: document.getElementById("mix-automix-stop"),
    autoStatus: document.getElementById("mix-automix-status"),

    exportFormat: document.getElementById("mix-export-format"),
    exportBtn: document.getElementById("mix-export-btn"),
    exportDownload: document.getElementById("mix-export-download"),
    exportProgressWrap: document.getElementById("mix-export-progress-wrap"),
    exportProgressFill: document.getElementById("mix-export-progress-fill"),
    exportProgressText: document.getElementById("mix-export-progress-text"),
  };

  if (!el.panelSetlist || !el.setlistList) {
    return;
  }

  const PRESET_LABELS = {
    late_vocal_cut: "Corte tardío de voz",
    equal_power: "Mezcla suave",
    drop_swap: "Corte rápido / Drop",
    smooth_in: "Entrada progresiva B",
    custom: "Personalizada",
  };

  const state = {
    sets: [],
    activeSet: null,
    editingContext: null, // { setId, index }
    pollTimerId: null,
    activeJobId: null,
    autoMix: {
      active: false,
      phase: "idle", // idle | playing | crossfading
      currentIndex: 0,
      currentDeck: "A",
      nextDeck: "B",
      rafId: null,
      fadeStartPerf: 0,
      preloadedIndex: -1,
      linkSpec: null,
    },
  };

  function studio() {
    return window.DJUTA_MIX_STUDIO || null;
  }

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

  function setStatus(msg) {
    const api = studio();
    if (api && typeof api.setStatus === "function") {
      api.setStatus(msg);
    }
  }

  function setAutoMixBanner(msg) {
    if (el.autoStatus) {
      el.autoStatus.textContent = msg;
    }
  }

  function serializeItemsForUpdate(items) {
    return (items || []).map((it) => ({
      track_id: Number(it.track_id),
      transition_id: it.transition_id !== null && it.transition_id !== undefined ? Number(it.transition_id) : null,
      out_point_sec: it.out_point_sec !== null && it.out_point_sec !== undefined ? Number(it.out_point_sec) : null,
      in_point_sec: it.in_point_sec !== null && it.in_point_sec !== undefined ? Number(it.in_point_sec) : null,
      crossfade_sec: it.crossfade_sec !== null && it.crossfade_sec !== undefined ? Number(it.crossfade_sec) : null,
      overlap_bars: it.overlap_bars !== null && it.overlap_bars !== undefined ? Number(it.overlap_bars) : null,
      transition_preset: it.transition_preset || null,
      deck_a_curve_json: it.deck_a_curve_json || (Array.isArray(it.deck_a_curve) ? JSON.stringify(it.deck_a_curve) : null),
      deck_b_curve_json: it.deck_b_curve_json || (Array.isArray(it.deck_b_curve) ? JSON.stringify(it.deck_b_curve) : null),
      bass_swap: it.bass_swap !== null && it.bass_swap !== undefined ? Boolean(it.bass_swap) : null,
      bpm_sync: it.bpm_sync !== null && it.bpm_sync !== undefined ? Boolean(it.bpm_sync) : null,
    }));
  }

  function updateSetlistHeaderUI() {
    const active = state.activeSet;
    const count = active ? Number(active.item_count || (active.items ? active.items.length : 0)) : 0;
    if (el.tabSetlist) {
      el.tabSetlist.textContent = `Setlist & Auto-Mix (${count})`;
    }
    if (el.setNameInput) {
      el.setNameInput.value = active ? active.name : "";
    }
    if (el.summaryLabel) {
      if (!active || !count) {
        el.summaryLabel.textContent = "0 pistas · Media --/100";
      } else if (count === 1) {
        el.summaryLabel.textContent = "1 pista · Añade otra para mezclar";
      } else {
        const avg = Number(active.average_score || 0).toFixed(1);
        el.summaryLabel.textContent = `${count} pistas · Compatibilidad media ${avg}/100`;
      }
    }
    if (el.setSelect) {
      el.setSelect.innerHTML = "";
      if (!state.sets.length) {
        const opt = document.createElement("option");
        opt.value = "";
        opt.textContent = "Sin setlists";
        el.setSelect.appendChild(opt);
      } else {
        for (const s of state.sets) {
          const opt = document.createElement("option");
          opt.value = String(s.set_id);
          opt.textContent = `${s.name} (${s.item_count ?? 0})`;
          if (active && Number(s.set_id) === Number(active.set_id)) {
            opt.selected = true;
          }
          el.setSelect.appendChild(opt);
        }
      }
    }
  }

  function renderSetlistItems() {
    updateSetlistHeaderUI();
    const active = state.activeSet;
    el.setlistList.innerHTML = "";

    if (!active || !Array.isArray(active.items) || !active.items.length) {
      el.setlistList.innerHTML = `<div class="lyrics-empty"><p>Este setlist está vacío. Usa «+ Al Set» en el Catálogo o «+ Par al Set» en Transiciones guardadas.</p></div>`;
      return;
    }

    const items = active.items;
    const links = Array.isArray(active.links) ? active.links : [];
    const langCodeMap = { es: "ES", en: "EN", pt: "PT", it: "IT", fr: "FR", ja: "JA", multi: "MULTI", instrumental: "INST" };

    for (let idx = 0; idx < items.length; idx++) {
      const item = items[idx];
      const track = item.track || {};
      const title = track.title || `Track #${item.track_id}`;
      const artist = track.primary_artist || "Unknown Artist";
      const bpm = track.audio_features && track.audio_features.bpm ? `${Math.round(Number(track.audio_features.bpm))} BPM` : "-- BPM";
      const cam = track.audio_features && track.audio_features.camelot_code ? track.audio_features.camelot_code : "--";
      const langVal = String(track.language || "unknown").toLowerCase();
      const langBadge = langCodeMap[langVal] ? `<span class="lang-badge">${langCodeMap[langVal]}</span>` : "";

      const thumbHtml = track.palette && track.palette.url
        ? `<img class="lib-thumb" src="${track.palette.url}" alt="" loading="lazy" />`
        : `<div class="lib-thumb">♪</div>`;

      const row = document.createElement("div");
      row.className = "mix-setlist-row";
      row.innerHTML = `
        <div class="mix-row-left">
          <span class="mix-set-pos">${idx + 1}</span>
          ${thumbHtml}
          <div class="lib-meta">
            <div class="lib-title">${escapeHtml(title)}</div>
            <div class="lib-sub">${escapeHtml(artist)} · ${bpm} · ${escapeHtml(cam)} ${langBadge}</div>
          </div>
        </div>
        <div class="mix-row-right">
          <button type="button" class="mix-nudge-btn" data-action="up" ${idx === 0 ? "disabled" : ""} title="Subir posición">↑</button>
          <button type="button" class="mix-nudge-btn" data-action="down" ${idx === items.length - 1 ? "disabled" : ""} title="Bajar posición">↓</button>
          <button type="button" class="mix-row-btn mix-row-btn-danger" data-action="remove">Quitar</button>
        </div>
      `;

      row.querySelector('[data-action="up"]').addEventListener("click", () => moveItem(idx, -1));
      row.querySelector('[data-action="down"]').addEventListener("click", () => moveItem(idx, 1));
      row.querySelector('[data-action="remove"]').addEventListener("click", () => removeItem(idx));
      el.setlistList.appendChild(row);

      if (idx < items.length - 1) {
        const link = links[idx] || {};
        const scoreNum = Math.round(Number(link.score || 0));
        const scoreCls = scoreNum >= 82 ? "is-harmonic" : (scoreNum >= 62 ? "is-energy" : (scoreNum < 45 ? "mix-compat-badge-low" : "is-free"));
        const barsVal = item.overlap_bars !== null && item.overlap_bars !== undefined
          ? item.overlap_bars
          : active.default_overlap_bars;
        const presetKey = item.transition_preset || active.default_preset || "equal_power";
        const presetLabel = PRESET_LABELS[presetKey] || presetKey;
        const bassFlag = item.bass_swap !== null && item.bass_swap !== undefined
          ? item.bass_swap
          : active.default_bass_swap;
        const xfadeTxt = item.crossfade_sec !== null && item.crossfade_sec !== undefined
          ? `${Number(item.crossfade_sec).toFixed(1)}s`
          : (Number(barsVal) > 0 ? `${barsVal} barras` : "Manual");
        const linkedBadge = item.transition_id ? `<span class="compat-badge is-harmonic">Transición #${item.transition_id}</span>` : "";

        const linkEl = document.createElement("div");
        linkEl.className = "mix-setlist-link";
        linkEl.innerHTML = `
          <div class="mix-setlist-link-info">
            <span class="compat-badge ${scoreCls}">${scoreNum}/100</span>
            <span class="mix-setlist-link-reason">${escapeHtml(link.reason || "Enlace listo")}</span>
            <span class="lib-pill">${escapeHtml(presetLabel)} · ${escapeHtml(xfadeTxt)}${bassFlag ? " · Bass Swap" : ""}${item.bpm_sync ? " · Sync BPM" : ""}</span>
            ${linkedBadge}
          </div>
          <button type="button" class="mix-row-btn" data-action="edit-pair">Editar cruce en Decks</button>
        `;
        linkEl.querySelector('[data-action="edit-pair"]').addEventListener("click", () => editPairInDecks(idx));
        el.setlistList.appendChild(linkEl);
      }
    }
  }

  async function refreshSetListAndSelect(targetSetId = null) {
    try {
      const res = await fetch("/api/mix/sets", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      state.sets = Array.isArray(data.items) ? data.items : [];

      let chosenId = targetSetId !== null ? Number(targetSetId) : (state.activeSet ? Number(state.activeSet.set_id) : null);
      if (chosenId && !state.sets.some((s) => Number(s.set_id) === chosenId)) {
        chosenId = null;
      }
      if (!chosenId && state.sets.length) {
        chosenId = Number(state.sets[0].set_id);
      }

      if (chosenId) {
        await loadSetDetail(chosenId);
      } else {
        state.activeSet = null;
        renderSetlistItems();
      }
    } catch (_) {}
  }

  async function loadSetDetail(setId) {
    try {
      const res = await fetch(`/api/mix/sets/${setId}`, { cache: "no-store" });
      if (!res.ok) return null;
      state.activeSet = await res.json();
      const idx = state.sets.findIndex((s) => Number(s.set_id) === Number(setId));
      if (idx >= 0) {
        state.sets[idx] = {
          ...state.sets[idx],
          name: state.activeSet.name,
          item_count: state.activeSet.item_count,
        };
      }
      renderSetlistItems();
      return state.activeSet;
    } catch (_) {
      return null;
    }
  }

  async function ensureActiveSet(defaultName = "Mi Set DJUTA") {
    if (state.activeSet) return state.activeSet;
    if (state.sets.length) {
      return await loadSetDetail(state.sets[0].set_id);
    }
    const res = await fetch("/api/mix/sets", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: defaultName }),
    });
    if (!res.ok) return null;
    const created = await res.json();
    state.activeSet = created;
    await refreshSetListAndSelect(created.set_id);
    return state.activeSet;
  }

  async function createNewSet() {
    const rawName = el.setNameInput ? el.setNameInput.value.trim() : "";
    const existingNames = new Set(state.sets.map((s) => String(s.name || "").toLowerCase()));
    let name = rawName && (!state.activeSet || rawName !== state.activeSet.name) ? rawName : `Setlist ${state.sets.length + 1}`;
    while (existingNames.has(name.toLowerCase())) {
      name = `${name} (${state.sets.length + 1})`;
    }
    try {
      const res = await fetch("/api/mix/sets", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name }),
      });
      if (!res.ok) {
        setStatus("No se pudo crear el setlist.");
        return;
      }
      const created = await res.json();
      await refreshSetListAndSelect(created.set_id);
      setStatus(`Nuevo setlist creado: ${created.name}`);
    } catch (_) {
      setStatus("Error de red al crear setlist.");
    }
  }

  async function saveSetName() {
    if (!state.activeSet) {
      await createNewSet();
      return;
    }
    const name = el.setNameInput ? el.setNameInput.value.trim() : "";
    if (!name) {
      setStatus("Escribe un nombre válido para el setlist.");
      return;
    }
    try {
      const res = await fetch(`/api/mix/sets/${state.activeSet.set_id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name }),
      });
      if (!res.ok) {
        setStatus("No se pudo guardar el nombre del setlist.");
        return;
      }
      state.activeSet = await res.json();
      await refreshSetListAndSelect(state.activeSet.set_id);
      setStatus(`Setlist renombrado: ${state.activeSet.name}`);
    } catch (_) {}
  }

  async function deleteCurrentSet() {
    if (!state.activeSet) return;
    stopAutoMix(false);
    const id = state.activeSet.set_id;
    try {
      const res = await fetch(`/api/mix/sets/${id}`, { method: "DELETE" });
      if (res.ok) {
        state.activeSet = null;
        await refreshSetListAndSelect(null);
        setStatus("Setlist eliminado.");
      }
    } catch (_) {}
  }

  async function saveUpdatedItems(nextItems, statusMsg = null) {
    if (!state.activeSet) return null;
    try {
      const res = await fetch(`/api/mix/sets/${state.activeSet.set_id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ items: serializeItemsForUpdate(nextItems) }),
      });
      if (!res.ok) {
        setStatus("Error al actualizar las pistas del setlist.");
        return null;
      }
      state.activeSet = await res.json();
      await refreshSetListAndSelect(state.activeSet.set_id);
      if (statusMsg) setStatus(statusMsg);
      return state.activeSet;
    } catch (_) {
      return null;
    }
  }

  async function addTrack(track) {
    if (!track || !track.track_id) return;
    const active = await ensureActiveSet();
    if (!active) return;
    const nextItems = [...(active.items || []), { track_id: track.track_id }];
    await saveUpdatedItems(nextItems, `Añadida al set "${active.name}": ${track.title}`);
  }

  async function addTransitionPair(tr) {
    if (!tr || !tr.from_track_id || !tr.to_track_id) return;
    const active = await ensureActiveSet();
    if (!active) return;

    const currentItems = [...(active.items || [])];
    const transitionFields = {
      transition_id: tr.id,
      out_point_sec: tr.out_point_sec,
      in_point_sec: tr.in_point_sec,
      crossfade_sec: tr.crossfade_sec,
      overlap_bars: tr.overlap_bars,
      transition_preset: tr.transition_preset,
      deck_a_curve_json: tr.deck_a_curve_json,
      deck_b_curve_json: tr.deck_b_curve_json,
      bass_swap: tr.bass_swap,
      bpm_sync: tr.bpm_sync,
    };

    const lastIdx = currentItems.length - 1;
    if (lastIdx >= 0 && Number(currentItems[lastIdx].track_id) === Number(tr.from_track_id)) {
      currentItems[lastIdx] = { ...currentItems[lastIdx], ...transitionFields };
      currentItems.push({ track_id: tr.to_track_id });
    } else {
      currentItems.push({ track_id: tr.from_track_id, ...transitionFields });
      currentItems.push({ track_id: tr.to_track_id });
    }

    const fromName = tr.from_track ? tr.from_track.title : `#${tr.from_track_id}`;
    const toName = tr.to_track ? tr.to_track.title : `#${tr.to_track_id}`;
    await saveUpdatedItems(currentItems, `Par añadido al set: ${fromName} → ${toName}`);
  }

  async function moveItem(index, delta) {
    if (!state.activeSet || !Array.isArray(state.activeSet.items)) return;
    const items = [...state.activeSet.items];
    const target = index + delta;
    if (target < 0 || target >= items.length) return;
    const tmp = items[index];
    items[index] = items[target];
    items[target] = tmp;
    await saveUpdatedItems(items);
  }

  async function removeItem(index) {
    if (!state.activeSet || !Array.isArray(state.activeSet.items)) return;
    const items = state.activeSet.items.filter((_, idx) => idx !== index);
    await saveUpdatedItems(items, "Pista retirada del setlist.");
  }

  async function optimizeCurrentSet() {
    if (!state.activeSet) {
      setStatus("Crea o selecciona un setlist primero.");
      return;
    }
    if (!state.activeSet.items || state.activeSet.items.length < 2) {
      setStatus("Añade al menos 2 pistas para optimizar el orden armónico.");
      return;
    }
    try {
      const res = await fetch(`/api/mix/sets/${state.activeSet.set_id}/optimize`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ keep_first: true }),
      });
      if (!res.ok) {
        setStatus("Error al optimizar el setlist.");
        return;
      }
      state.activeSet = await res.json();
      await refreshSetListAndSelect(state.activeSet.set_id);
      setStatus(`Setlist ordenado armónicamente · Media ${Number(state.activeSet.average_score || 0).toFixed(1)}/100`);
    } catch (_) {
      setStatus("Error de red al optimizar el setlist.");
    }
  }

  async function editPairInDecks(index) {
    const api = studio();
    if (!api || !state.activeSet || !state.activeSet.items) return;
    const items = state.activeSet.items;
    if (index < 0 || index >= items.length - 1) return;

    stopAutoMix(false);
    const itA = items[index];
    const itB = items[index + 1];
    state.editingContext = { setId: state.activeSet.set_id, index };

    const syntheticTr = {
      id: itA.transition_id || null,
      from_track_id: itA.track_id,
      to_track_id: itB.track_id,
      from_track: itA.track || null,
      to_track: itB.track || null,
      out_point_sec: itA.out_point_sec !== null && itA.out_point_sec !== undefined ? itA.out_point_sec : 0,
      in_point_sec: itA.in_point_sec !== null && itA.in_point_sec !== undefined ? itA.in_point_sec : 0,
      crossfade_sec: itA.crossfade_sec !== null && itA.crossfade_sec !== undefined
        ? itA.crossfade_sec
        : api.computeBarsDurationSec(
            itA.track && itA.track.audio_features ? itA.track.audio_features.bpm : null,
            itA.overlap_bars !== null && itA.overlap_bars !== undefined ? itA.overlap_bars : state.activeSet.default_overlap_bars
          ),
      curve_type: "equal_power",
      overlap_bars: itA.overlap_bars !== null && itA.overlap_bars !== undefined ? itA.overlap_bars : state.activeSet.default_overlap_bars,
      transition_preset: itA.transition_preset || state.activeSet.default_preset || "equal_power",
      deck_a_curve: itA.deck_a_curve,
      deck_b_curve: itA.deck_b_curve,
      deck_a_curve_json: itA.deck_a_curve_json,
      deck_b_curve_json: itA.deck_b_curve_json,
      bass_swap: itA.bass_swap !== null && itA.bass_swap !== undefined ? itA.bass_swap : state.activeSet.default_bass_swap,
      bpm_sync: Boolean(itA.bpm_sync),
      notes: "",
    };

    if (itA.out_point_sec === null || itA.out_point_sec === undefined) {
      const durA = itA.track && itA.track.duration_ms ? Number(itA.track.duration_ms) / 1000.0 : 0;
      if (durA > syntheticTr.crossfade_sec + 2) {
        syntheticTr.out_point_sec = Number(Math.max(0, durA - syntheticTr.crossfade_sec - 2).toFixed(1));
      }
    }

    await api.loadSavedTransitionIntoDecks(syntheticTr);
    setStatus(`Editando cruce ${index + 1} → ${index + 2}. Pulsa «Guardar Transición» para fijarlo en el setlist.`);
  }

  async function onTransitionSaved(createdTr) {
    if (!createdTr || !state.activeSet || !state.editingContext) return;
    if (Number(state.editingContext.setId) !== Number(state.activeSet.set_id)) return;
    const idx = state.editingContext.index;
    const items = [...(state.activeSet.items || [])];
    if (idx >= 0 && idx < items.length - 1) {
      const itA = items[idx];
      const itB = items[idx + 1];
      if (Number(itA.track_id) === Number(createdTr.from_track_id) && Number(itB.track_id) === Number(createdTr.to_track_id)) {
        items[idx] = {
          ...itA,
          transition_id: createdTr.id,
          out_point_sec: createdTr.out_point_sec,
          in_point_sec: createdTr.in_point_sec,
          crossfade_sec: createdTr.crossfade_sec,
          overlap_bars: createdTr.overlap_bars,
          transition_preset: createdTr.transition_preset,
          deck_a_curve_json: createdTr.deck_a_curve_json,
          deck_b_curve_json: createdTr.deck_b_curve_json,
          bass_swap: createdTr.bass_swap,
          bpm_sync: createdTr.bpm_sync,
        };
        await saveUpdatedItems(items);
        const api = studio();
        if (api && typeof api.setBottomTab === "function") {
          api.setBottomTab("setlist");
        }
      }
    }
    state.editingContext = null;
  }

  function resolveLinkSpec(itemA, itemB, deckAudioA, activeSet) {
    const api = studio();
    const presets = api && typeof api.getPresets === "function" ? api.getPresets() : {};
    const trackA = itemA.track || {};
    const bpmA = trackA.audio_features ? Number(trackA.audio_features.bpm) : null;
    const bars = itemA.overlap_bars !== null && itemA.overlap_bars !== undefined
      ? Number(itemA.overlap_bars)
      : Number(activeSet.default_overlap_bars || 4);

    let crossfadeSec = itemA.crossfade_sec !== null && itemA.crossfade_sec !== undefined
      ? Number(itemA.crossfade_sec)
      : (api ? api.computeBarsDurationSec(bpmA, bars) : 8.0);
    crossfadeSec = Math.max(0.5, crossfadeSec);

    const durA = (deckAudioA && Number.isFinite(deckAudioA.duration) && deckAudioA.duration > 0)
      ? deckAudioA.duration
      : (trackA.duration_ms ? Number(trackA.duration_ms) / 1000.0 : 0);

    let outSec;
    if (itemA.out_point_sec !== null && itemA.out_point_sec !== undefined && Number(itemA.out_point_sec) > 0) {
      outSec = Number(itemA.out_point_sec);
      if (durA > 0) outSec = Math.min(outSec, Math.max(0.2, durA - 0.5));
    } else if (durA > 0) {
      const margin = Math.min(Math.max(0.5, crossfadeSec), Math.max(0.5, durA * 0.45));
      outSec = Math.max(0.1, durA - margin);
    } else {
      outSec = 10.0;
    }

    if (durA > 0) {
      crossfadeSec = Math.min(crossfadeSec, Math.max(0.4, durA - outSec));
    }

    const inSec = itemA.in_point_sec !== null && itemA.in_point_sec !== undefined
      ? Math.max(0, Number(itemA.in_point_sec))
      : 0.0;

    const presetName = itemA.transition_preset || activeSet.default_preset || "equal_power";
    const presetObj = presets[presetName] || presets.equal_power || {};
    const curveA = Array.isArray(itemA.deck_a_curve) && itemA.deck_a_curve.length >= 2
      ? itemA.deck_a_curve
      : (presetObj.deck_a || [[0, 1], [1, 0]]);
    const curveB = Array.isArray(itemA.deck_b_curve) && itemA.deck_b_curve.length >= 2
      ? itemA.deck_b_curve
      : (presetObj.deck_b || [[0, 0], [1, 1]]);

    const bassSwap = itemA.bass_swap !== null && itemA.bass_swap !== undefined
      ? Boolean(itemA.bass_swap)
      : Boolean(activeSet.default_bass_swap);
    const bpmSync = Boolean(itemA.bpm_sync);

    return {
      outSec,
      inSec,
      crossfadeSec: Math.max(0.4, crossfadeSec),
      curveA,
      curveB,
      bassSwap,
      bpmSync,
    };
  }

  function syncAutoMixButtonsUI(running) {
    if (el.btnAutoPlay) {
      el.btnAutoPlay.classList.toggle("is-running", running);
      el.btnAutoPlay.disabled = running;
    }
    if (el.btnAutoStop) {
      el.btnAutoStop.disabled = !running;
    }
  }

  function stopAutoMix(pauseDecks = true) {
    if (state.autoMix.rafId !== null) {
      window.cancelAnimationFrame(state.autoMix.rafId);
      state.autoMix.rafId = null;
    }
    const wasActive = state.autoMix.active;
    state.autoMix.active = false;
    state.autoMix.phase = "idle";
    state.autoMix.preloadedIndex = -1;
    state.autoMix.linkSpec = null;
    syncAutoMixButtonsUI(false);

    if (pauseDecks) {
      const api = studio();
      if (api) {
        const decks = api.getDecks();
        try { decks.A.audio.pause(); } catch (_) {}
        try { decks.B.audio.pause(); } catch (_) {}
        api.updateDeckUI("A");
        api.updateDeckUI("B");
        api.setSingleDeckSolo("A");
      }
    }
    if (wasActive) {
      setAutoMixBanner("Auto-Mix detenido.");
    }
  }

  async function preloadNextDeckForAutoMix(nextIdx, targetDeckId) {
    const api = studio();
    if (!api || !state.activeSet || !state.activeSet.items) return;
    if (nextIdx >= state.activeSet.items.length) return;
    if (state.autoMix.preloadedIndex === nextIdx) return;

    const nextItem = state.activeSet.items[nextIdx];
    if (!nextItem || !nextItem.track) return;
    state.autoMix.preloadedIndex = nextIdx;
    await api.loadTrackIntoDeck(targetDeckId, nextItem.track, {
      keepAutoMix: true,
      skipCompatRefresh: true,
      skipMixerReset: true,
      skipVisualSync: true,
      skipSyncRefresh: true,
    });
  }

  async function startAutoMix() {
    const api = studio();
    if (!api) return;
    const active = state.activeSet;
    if (!active || !Array.isArray(active.items) || !active.items.length) {
      setStatus("Añade pistas al setlist antes de reproducir en Auto-Mix.");
      return;
    }

    const playableMissing = active.items.find((it) => !it.track || !it.track.audio || !it.track.audio.stream_url);
    if (playableMissing) {
      setStatus("Una o más pistas del setlist no tienen archivo de audio disponible.");
      return;
    }

    stopAutoMix(false);
    api.stopPreview();
    api.pauseMainPlayer();
    api.ensureAudioGraph();

    state.autoMix.active = true;
    state.autoMix.phase = "playing";
    state.autoMix.currentIndex = 0;
    state.autoMix.currentDeck = "A";
    state.autoMix.nextDeck = "B";
    state.autoMix.preloadedIndex = -1;
    syncAutoMixButtonsUI(true);

    const firstItem = active.items[0];
    await api.loadTrackIntoDeck("A", firstItem.track, {
      keepAutoMix: true,
      skipCompatRefresh: true,
      skipMixerReset: true,
      skipVisualSync: true,
      skipSyncRefresh: true,
    });

    const decks = api.getDecks();
    api.applySyncRateToDeck("A", null, firstItem.track, false);
    api.setSingleDeckSolo("A");
    try {
      decks.A.audio.currentTime = 0;
      await decks.A.audio.play();
      api.startWaveformLoop();
    } catch (_) {
      stopAutoMix(false);
      setStatus("No se pudo iniciar la reproducción del setlist.");
      return;
    }

    if (active.items.length > 1) {
      await preloadNextDeckForAutoMix(1, "B");
    }

    const tickAutoMix = async (nowPerf) => {
      if (!state.autoMix.active) return;
      const curSet = state.activeSet;
      if (!curSet || !Array.isArray(curSet.items) || !curSet.items.length) {
        stopAutoMix(true);
        return;
      }

      const idx = state.autoMix.currentIndex;
      const total = curSet.items.length;
      const curItem = curSet.items[idx];
      const nextItem = idx + 1 < total ? curSet.items[idx + 1] : null;
      const curDeckId = state.autoMix.currentDeck;
      const nextDeckId = state.autoMix.nextDeck;
      const curDeck = decks[curDeckId];
      const nextDeck = decks[nextDeckId];
      const curSec = curDeck.audio.currentTime || 0;

      if (state.autoMix.phase === "playing") {
        if (!nextItem) {
          setAutoMixBanner(`Pista ${idx + 1}/${total} · Última canción: ${curItem.track.title}`);
          if (curDeck.audio.ended) {
            stopAutoMix(false);
            setAutoMixBanner(`Setlist completado (${total}/${total} pistas).`);
            setStatus(`Sesión Auto-Mix finalizada: ${curSet.name}`);
            return;
          }
        } else {
          const spec = resolveLinkSpec(curItem, nextItem, curDeck.audio, curSet);
          state.autoMix.linkSpec = spec;
          const remaining = Math.max(0, Math.ceil(spec.outSec - curSec));
          setAutoMixBanner(
            `Pista ${idx + 1}/${total} · Siguiente: ${nextItem.track.title} · Próxima mezcla en ${remaining}s`
          );

          if (curSec >= spec.outSec || curDeck.audio.ended) {
            state.autoMix.phase = "crossfading";
            state.autoMix.fadeStartPerf = nowPerf;
            if (state.autoMix.preloadedIndex !== idx + 1) {
              await preloadNextDeckForAutoMix(idx + 1, nextDeckId);
            }
            api.applySyncRateToDeck(nextDeckId, curItem.track, nextItem.track, spec.bpmSync);
            try {
              nextDeck.audio.currentTime = spec.inSec;
              const gOut0 = api.evaluateCurveGain(spec.curveA, 0);
              const gIn0 = api.evaluateCurveGain(spec.curveB, 0);
              api.applyDirectedCurveGains(curDeckId, nextDeckId, gOut0, gIn0, 0, spec.bassSwap, true);
              await nextDeck.audio.play();
              api.startWaveformLoop();
            } catch (_) {
              stopAutoMix(true);
              setStatus("Error al iniciar la siguiente pista en Auto-Mix.");
              return;
            }
          }
        }
      } else if (state.autoMix.phase === "crossfading") {
        const spec = state.autoMix.linkSpec || {
          crossfadeSec: 8.0,
          curveA: [[0, 1], [1, 0]],
          curveB: [[0, 0], [1, 1]],
          bassSwap: false,
        };
        const elapsedSec = (nowPerf - state.autoMix.fadeStartPerf) / 1000.0;
        const progress = clamp(elapsedSec / Math.max(0.4, spec.crossfadeSec), 0, 1);
        const gOut = api.evaluateCurveGain(spec.curveA, progress);
        const gIn = api.evaluateCurveGain(spec.curveB, progress);
        api.applyDirectedCurveGains(curDeckId, nextDeckId, gOut, gIn, progress, spec.bassSwap, false);
        setAutoMixBanner(
          `Mezclando ${idx + 1} → ${idx + 2}/${total} · ${Math.round(progress * 100)}% (${nextItem ? nextItem.track.title : ""})`
        );

        if (progress >= 1.0) {
          try {
            curDeck.audio.pause();
          } catch (_) {}
          api.updateDeckUI(curDeckId);
          api.setSingleDeckSolo(nextDeckId);

          state.autoMix.phase = "playing";
          state.autoMix.currentIndex = idx + 1;
          state.autoMix.currentDeck = nextDeckId;
          state.autoMix.nextDeck = curDeckId;
          state.autoMix.linkSpec = null;

          if (state.autoMix.currentIndex + 1 < total) {
            preloadNextDeckForAutoMix(state.autoMix.currentIndex + 1, curDeckId);
          }
        }
      }

      state.autoMix.rafId = window.requestAnimationFrame(tickAutoMix);
    };

    state.autoMix.rafId = window.requestAnimationFrame(tickAutoMix);
  }

  function clearExportPoll() {
    if (state.pollTimerId !== null) {
      window.clearTimeout(state.pollTimerId);
      state.pollTimerId = null;
    }
  }

  function updateExportProgressUI(job) {
    if (!el.exportProgressWrap || !el.exportProgressFill || !el.exportProgressText) return;
    el.exportProgressWrap.classList.remove("hidden");
    const pct = clamp(Number(job.progress || 0), 0, 100);
    el.exportProgressFill.style.width = `${pct}%`;
    el.exportProgressText.textContent = `${pct}% · ${job.current_step || job.status}`;

    if (el.exportDownload) {
      if (job.status === "done" && job.download_url) {
        el.exportDownload.href = job.download_url;
        el.exportDownload.download = job.filename || "djuta_mix";
        el.exportDownload.classList.remove("hidden");
      } else {
        el.exportDownload.classList.add("hidden");
      }
    }
  }

  async function pollExportJob(jobId) {
    clearExportPoll();
    try {
      const res = await fetch(`/api/mix/export-jobs/${jobId}`, { cache: "no-store" });
      if (!res.ok) return;
      const job = await res.json();
      updateExportProgressUI(job);

      if (job.status === "done") {
        if (el.exportBtn) el.exportBtn.disabled = false;
        setStatus(`Exportación lista: ${job.filename} (${Number(job.duration_sec || 0).toFixed(1)}s)`);
        return;
      }
      if (job.status === "error") {
        if (el.exportBtn) el.exportBtn.disabled = false;
        setStatus(`Error al exportar mix: ${job.error || "desconocido"}`);
        return;
      }
      state.pollTimerId = window.setTimeout(() => pollExportJob(jobId), 350);
    } catch (_) {
      if (el.exportBtn) el.exportBtn.disabled = false;
    }
  }

  async function startLocalExport() {
    if (!state.activeSet) {
      setStatus("Selecciona o crea un setlist primero.");
      return;
    }
    if (!state.activeSet.items || !state.activeSet.items.length) {
      setStatus("Añade al menos una pista al setlist para exportar.");
      return;
    }
    const fmt = el.exportFormat ? el.exportFormat.value : "wav";
    if (el.exportDownload) el.exportDownload.classList.add("hidden");
    if (el.exportBtn) el.exportBtn.disabled = true;

    try {
      const res = await fetch(`/api/mix/sets/${state.activeSet.set_id}/export`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ format: fmt }),
      });
      const payload = await res.json();
      if (!res.ok) {
        if (el.exportBtn) el.exportBtn.disabled = false;
        setStatus(payload.detail || "No se pudo iniciar la exportación.");
        return;
      }
      state.activeJobId = payload.job_id;
      updateExportProgressUI(payload);
      pollExportJob(payload.job_id);
    } catch (_) {
      if (el.exportBtn) el.exportBtn.disabled = false;
      setStatus("Error de red al iniciar la exportación.");
    }
  }

  if (el.setSelect) {
    el.setSelect.addEventListener("change", () => {
      const val = Number(el.setSelect.value || 0);
      if (val > 0) loadSetDetail(val);
    });
  }
  if (el.btnNewSet) el.btnNewSet.addEventListener("click", createNewSet);
  if (el.btnSaveName) el.btnSaveName.addEventListener("click", saveSetName);
  if (el.btnDeleteSet) el.btnDeleteSet.addEventListener("click", deleteCurrentSet);
  if (el.btnOptimize) el.btnOptimize.addEventListener("click", optimizeCurrentSet);
  if (el.btnAutoPlay) el.btnAutoPlay.addEventListener("click", startAutoMix);
  if (el.btnAutoStop) el.btnAutoStop.addEventListener("click", () => stopAutoMix(true));
  if (el.exportBtn) el.exportBtn.addEventListener("click", startLocalExport);

  window.DJUTA_MIX_SETLIST = {
    onStudioOpen: (targetSetId = null) => refreshSetListAndSelect(targetSetId),
    selectSet: (setId) => refreshSetListAndSelect(setId),
    addTrack,
    addTransitionPair,
    stopAutoMix,
    onTransitionSaved,
    isAutoMixActive: () => Boolean(state.autoMix.active),
  };
})();
