(() => {
  "use strict";

  const CONTEXT_PRE_SEC = 3.0;
  const CONTEXT_POST_SEC = 3.0;
  const DEFAULT_BARS_FALLBACK_SEC = 8.0;
  const NODE_HIT_RADIUS_PX = 13;
  const NODE_DRAW_RADIUS_PX = 6.5;

  const DEFAULT_CURVE_PRESETS = {
    late_vocal_cut: {
      label: "Corte tardío de voz",
      description: "Mantiene Deck A al 100% durante el primer 70% mientras Deck B entra por detrás, y corta la voz al final.",
      curve_type: "equal_power",
      deck_a: [[0.0, 1.0], [0.7, 1.0], [0.85, 0.55], [1.0, 0.0]],
      deck_b: [[0.0, 0.0], [0.25, 0.55], [0.65, 0.85], [1.0, 1.0]],
    },
    equal_power: {
      label: "Mezcla suave",
      description: "Cruce simétrico equilibrado de potencia constante entre Deck A y Deck B.",
      curve_type: "equal_power",
      deck_a: [[0.0, 1.0], [0.33, 0.87], [0.67, 0.5], [1.0, 0.0]],
      deck_b: [[0.0, 0.0], [0.33, 0.5], [0.67, 0.87], [1.0, 1.0]],
    },
    drop_swap: {
      label: "Corte rápido / Drop",
      description: "Aguanta Deck A hasta pasado el punto medio y realiza un intercambio directo hacia Deck B.",
      curve_type: "fast_cut",
      deck_a: [[0.0, 1.0], [0.55, 1.0], [0.68, 0.15], [1.0, 0.0]],
      deck_b: [[0.0, 0.0], [0.5, 0.25], [0.65, 1.0], [1.0, 1.0]],
    },
    smooth_in: {
      label: "Entrada progresiva B",
      description: "Deck B sube gradualmente desde el inicio mientras Deck A aguanta y cae en el tramo final.",
      curve_type: "linear",
      deck_a: [[0.0, 1.0], [0.55, 0.92], [0.82, 0.45], [1.0, 0.0]],
      deck_b: [[0.0, 0.0], [0.35, 0.45], [0.75, 0.9], [1.0, 1.0]],
    },
  };

  function clamp(val, min, max) {
    return Math.max(min, Math.min(max, val));
  }

  function cloneCurve(curve) {
    if (!Array.isArray(curve) || curve.length < 2) {
      return [[0.0, 1.0], [0.33, 0.87], [0.67, 0.5], [1.0, 0.0]];
    }
    return curve
      .map((pt) => [
        Number(clamp(Number(pt[0]) || 0, 0, 1).toFixed(4)),
        Number(clamp(Number(pt[1]) || 0, 0, 1).toFixed(4)),
      ])
      .sort((a, b) => a[0] - b[0]);
  }

  function barsToSeconds(bpm, bars) {
    const b = Number(bars);
    const tempo = Number(bpm);
    if (!Number.isFinite(b) || b <= 0 || !Number.isFinite(tempo) || tempo <= 0) {
      return DEFAULT_BARS_FALLBACK_SEC;
    }
    const raw = (60.0 / tempo) * 4.0 * b;
    return Number(clamp(raw, 0.5, 60.0).toFixed(2));
  }

  function evaluateCurveGain(curve, t) {
    if (!Array.isArray(curve) || curve.length === 0) return 1.0;
    const x = clamp(Number(t) || 0, 0, 1);
    if (x <= curve[0][0]) return clamp(Number(curve[0][1]) || 0, 0, 1);
    const last = curve[curve.length - 1];
    if (x >= last[0]) return clamp(Number(last[1]) || 0, 0, 1);

    for (let i = 0; i < curve.length - 1; i++) {
      const p0 = curve[i];
      const p1 = curve[i + 1];
      if (x >= p0[0] && x <= p1[0]) {
        const span = p1[0] - p0[0];
        if (span <= 1e-6) return clamp(Number(p1[1]) || 0, 0, 1);
        const frac = (x - p0[0]) / span;
        const g0 = clamp(Number(p0[1]) || 0, 0, 1);
        const g1 = clamp(Number(p1[1]) || 0, 0, 1);
        return clamp(g0 + (g1 - g0) * frac, 0, 1);
      }
    }
    return clamp(Number(last[1]) || 0, 0, 1);
  }

  function samplePeakAtSec(peaks, durationSec, sec) {
    if (!Array.isArray(peaks) || peaks.length === 0 || durationSec <= 0) return 0.14;
    if (sec < 0 || sec > durationSec) return 0.0;
    const exactIdx = (sec / durationSec) * (peaks.length - 1);
    const i0 = clamp(Math.floor(exactIdx), 0, peaks.length - 1);
    const i1 = clamp(i0 + 1, 0, peaks.length - 1);
    const frac = exactIdx - i0;
    const v0 = clamp(Number(peaks[i0]) || 0.08, 0.03, 1.0);
    const v1 = clamp(Number(peaks[i1]) || 0.08, 0.03, 1.0);
    return v0 + (v1 - v0) * frac;
  }

  function formatMinSecTenth(sec) {
    const safe = Math.max(0, Number(sec) || 0);
    const m = Math.floor(safe / 60);
    const rem = safe - m * 60;
    const sStr = rem.toFixed(1).padStart(4, "0");
    return `${m}:${sStr}`;
  }

  function create(options) {
    const canvas = options && options.canvas ? options.canvas : null;
    if (!canvas) return null;
    const ctx = canvas.getContext("2d");
    if (!ctx) return null;

    const onCurvesChange = typeof options.onCurvesChange === "function" ? options.onCurvesChange : () => {};
    const onOutPointChange = typeof options.onOutPointChange === "function" ? options.onOutPointChange : () => {};
    const onInPointChange = typeof options.onInPointChange === "function" ? options.onInPointChange : () => {};

    const state = {
      deckA: { peaks: null, durationSec: 0, bpm: null, title: "Deck A" },
      deckB: { peaks: null, durationSec: 0, bpm: null, title: "Deck B", rate: 1.0 },
      outPointSec: 0.0,
      inPointSec: 0.0,
      crossfadeSec: 8.0,
      overlapBars: 4,
      deckACurve: cloneCurve(DEFAULT_CURVE_PRESETS.equal_power.deck_a),
      deckBCurve: cloneCurve(DEFAULT_CURVE_PRESETS.equal_power.deck_b),
      playheadRelSec: null,
      playheadPhase: "idle",
      hoverNode: null, // { lane: 'A'|'B', index: number }
      drag: null,      // { kind: 'node'|'wave', lane: 'A'|'B', index?: number, startX: number, origCueSec: number }
      tooltipText: null,
      tooltipX: 0,
      tooltipY: 0,
    };

    function getMetrics() {
      const rect = canvas.getBoundingClientRect();
      const width = Math.max(320, Math.round(rect.width || canvas.clientWidth || 1120));
      const height = Math.max(170, Math.round(rect.height || canvas.clientHeight || 185));
      const dpr = clamp(window.devicePixelRatio || 1, 1, 2);
      if (canvas.width !== Math.round(width * dpr) || canvas.height !== Math.round(height * dpr)) {
        canvas.width = Math.round(width * dpr);
        canvas.height = Math.round(height * dpr);
      }

      const padX = 18;
      const topHeaderH = 26;
      const laneGap = 10;
      const bottomPad = 14;
      const usableW = Math.max(120, width - padX * 2);
      const laneH = Math.max(60, Math.floor((height - topHeaderH - laneGap - bottomPad) / 2));

      const boxSec = Math.max(0.5, Number(state.crossfadeSec) || 8.0);
      const totalWindowSec = CONTEXT_PRE_SEC + boxSec + CONTEXT_POST_SEC;
      const pxPerSec = usableW / totalWindowSec;
      const boxStartX = padX + CONTEXT_PRE_SEC * pxPerSec;
      const boxEndX = boxStartX + boxSec * pxPerSec;

      const laneAY = topHeaderH;
      const laneBY = topHeaderH + laneH + laneGap;

      return {
        width,
        height,
        dpr,
        padX,
        usableW,
        topHeaderH,
        laneGap,
        laneH,
        laneAY,
        laneBY,
        boxSec,
        totalWindowSec,
        pxPerSec,
        boxStartX,
        boxEndX,
      };
    }

    function curveToCanvasPoint(m, lane, pt) {
      const yTop = lane === "A" ? m.laneAY + 14 : m.laneBY + 14;
      const yBot = (lane === "A" ? m.laneAY : m.laneBY) + m.laneH - 12;
      const x = m.boxStartX + clamp(pt[0], 0, 1) * (m.boxEndX - m.boxStartX);
      const y = yBot - clamp(pt[1], 0, 1) * (yBot - yTop);
      return { x, y, yTop, yBot };
    }

    function drawLaneWaveform(m, lane) {
      const isA = lane === "A";
      const laneY = isA ? m.laneAY : m.laneBY;
      const deck = isA ? state.deckA : state.deckB;
      const rate = isA ? 1.0 : Math.max(0.5, Number(deck.rate) || 1.0);
      const cueSec = isA ? state.outPointSec : state.inPointSec;
      const peaks = deck.peaks;
      const dur = Number(deck.durationSec) || 0;

      // Fondo de pista
      ctx.fillStyle = isA ? "rgba(38, 16, 26, 0.72)" : "rgba(14, 30, 24, 0.72)";
      ctx.fillRect(m.padX, laneY, m.usableW, m.laneH);

      // Barras de forma de onda alineadas en tiempo real
      const stepPx = 3;
      const barW = 2;
      const midY = laneY + m.laneH * 0.5;
      const maxAmpH = Math.max(20, m.laneH - 22);

      for (let x = m.padX; x < m.padX + m.usableW; x += stepPx) {
        const relSec = (x - m.boxStartX) / m.pxPerSec;
        const trackSec = cueSec + relSec * rate;
        const inPreContext = relSec < 0;
        const inPostContext = relSec > m.boxSec;
        const outsideTrack = dur > 0 ? (trackSec < 0 || trackSec > dur) : true;

        if (!isA && inPreContext && trackSec < cueSec) {
          // Deck B antes de entrar: atenuado si tiene audio previo al In
          const ampPre = outsideTrack ? 0.04 : samplePeakAtSec(peaks, dur, trackSec);
          const barH = Math.max(3, ampPre * maxAmpH * 0.75);
          ctx.fillStyle = "rgba(134, 239, 172, 0.14)";
          ctx.fillRect(x, midY - barH * 0.5, barW, barH);
          continue;
        }

        const amp = outsideTrack ? 0.05 : samplePeakAtSec(peaks, dur, trackSec);
        const barH = Math.max(3, amp * maxAmpH);

        if (inPreContext || inPostContext) {
          ctx.fillStyle = isA ? "rgba(244, 114, 182, 0.24)" : "rgba(74, 222, 128, 0.22)";
        } else {
          ctx.fillStyle = isA ? "rgba(244, 114, 182, 0.62)" : "rgba(74, 222, 128, 0.58)";
        }
        ctx.fillRect(x, midY - barH * 0.5, barW, barH);
      }

      // Atenuación visual fuera de la caja de mezcla
      ctx.fillStyle = "rgba(10, 7, 12, 0.42)";
      ctx.fillRect(m.padX, laneY, m.boxStartX - m.padX, m.laneH);
      ctx.fillRect(m.boxEndX, laneY, (m.padX + m.usableW) - m.boxEndX, m.laneH);

      // Etiqueta de pista
      ctx.font = "bold 10px system-ui, sans-serif";
      ctx.fillStyle = isA ? "#FDA4AF" : "#86EFAC";
      const prefix = isA ? "DECK A · SALIDA" : "DECK B · ENTRADA";
      const title = deck.title ? ` — ${deck.title}` : "";
      ctx.fillText(`${prefix}${title}`.slice(0, 48), m.padX + 8, laneY + 13);
    }

    function drawLaneCurve(m, lane) {
      const isA = lane === "A";
      const curve = isA ? state.deckACurve : state.deckBCurve;
      if (!Array.isArray(curve) || curve.length < 2) return;

      const pts = curve.map((pt) => curveToCanvasPoint(m, lane, pt));
      const strokeColor = isA ? "#F472B6" : "#4ADE80";
      const fillColor = isA ? "rgba(244, 114, 182, 0.14)" : "rgba(74, 222, 128, 0.14)";
      const startGainY = pts[0].y;
      const endGainY = pts[pts.length - 1].y;

      // Extensión suave hacia contexto previo y posterior
      ctx.save();
      ctx.strokeStyle = isA ? "rgba(244, 114, 182, 0.42)" : "rgba(74, 222, 128, 0.42)";
      ctx.lineWidth = 1.6;
      ctx.setLineDash([4, 4]);
      ctx.beginPath();
      ctx.moveTo(m.padX, startGainY);
      ctx.lineTo(m.boxStartX, startGainY);
      ctx.moveTo(m.boxEndX, endGainY);
      ctx.lineTo(m.padX + m.usableW, endGainY);
      ctx.stroke();
      ctx.restore();

      // Área bajo la curva dentro de la caja
      ctx.beginPath();
      ctx.moveTo(pts[0].x, pts[0].yBot);
      for (const p of pts) {
        ctx.lineTo(p.x, p.y);
      }
      ctx.lineTo(pts[pts.length - 1].x, pts[0].yBot);
      ctx.closePath();
      ctx.fillStyle = fillColor;
      ctx.fill();

      // Línea luminosa principal
      ctx.save();
      ctx.strokeStyle = strokeColor;
      ctx.lineWidth = 2.6;
      ctx.lineJoin = "round";
      ctx.lineCap = "round";
      ctx.beginPath();
      pts.forEach((p, idx) => {
        if (idx === 0) ctx.moveTo(p.x, p.y);
        else ctx.lineTo(p.x, p.y);
      });
      ctx.stroke();
      ctx.restore();

      // Nodos de control arrastrables
      pts.forEach((p, idx) => {
        const isHot =
          (state.drag && state.drag.kind === "node" && state.drag.lane === lane && state.drag.index === idx) ||
          (state.hoverNode && state.hoverNode.lane === lane && state.hoverNode.index === idx);

        ctx.beginPath();
        ctx.arc(p.x, p.y, isHot ? NODE_DRAW_RADIUS_PX + 2 : NODE_DRAW_RADIUS_PX, 0, Math.PI * 2);
        ctx.fillStyle = "#141014";
        ctx.fill();
        ctx.lineWidth = 2.4;
        ctx.strokeStyle = isHot ? "#FFFFFF" : strokeColor;
        ctx.stroke();

        ctx.beginPath();
        ctx.arc(p.x, p.y, 2.3, 0, Math.PI * 2);
        ctx.fillStyle = strokeColor;
        ctx.fill();
      });
    }

    function drawBarGridAndBox(m) {
      const boxTop = m.laneAY;
      const boxBottom = m.laneBY + m.laneH;
      const boxW = m.boxEndX - m.boxStartX;

      // Rejilla de barras reales dentro de la caja de mezcla
      const barsCount = Number(state.overlapBars) > 0 ? Number(state.overlapBars) : 0;
      if (barsCount > 0) {
        const totalBeats = barsCount * 4;
        for (let b = 0; b <= totalBeats; b++) {
          const x = m.boxStartX + (b / totalBeats) * boxW;
          const isBar = b % 4 === 0;
          ctx.save();
          if (isBar) {
            ctx.strokeStyle = "rgba(255, 255, 255, 0.24)";
            ctx.lineWidth = 1.2;
          } else {
            ctx.strokeStyle = "rgba(255, 255, 255, 0.08)";
            ctx.lineWidth = 1;
            ctx.setLineDash([2, 3]);
          }
          ctx.beginPath();
          ctx.moveTo(x, boxTop);
          ctx.lineTo(x, boxBottom);
          ctx.stroke();
          ctx.restore();

          if (isBar && b < totalBeats) {
            const barNum = Math.floor(b / 4) + 1;
            const barW = (4 / totalBeats) * boxW;
            ctx.save();
            ctx.font = "600 10px system-ui, sans-serif";
            ctx.fillStyle = "rgba(245, 247, 250, 0.72)";
            ctx.textAlign = "center";
            ctx.fillText(`B${barNum}`, x + barW * 0.5, 16);
            ctx.restore();
          }
        }
      } else {
        // Modo manual: marcas por segundo
        const stepSec = m.boxSec > 16 ? 2 : 1;
        for (let s = 0; s <= m.boxSec; s += stepSec) {
          const x = m.boxStartX + (s / m.boxSec) * boxW;
          ctx.strokeStyle = "rgba(255, 255, 255, 0.14)";
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(x, boxTop);
          ctx.lineTo(x, boxBottom);
          ctx.stroke();
          if (s > 0 && s < m.boxSec) {
            ctx.font = "600 10px system-ui, sans-serif";
            ctx.fillStyle = "rgba(245, 247, 250, 0.6)";
            ctx.fillText(`${s}s`, x + 3, 16);
          }
        }
      }

      // Marco de la caja de transición
      ctx.strokeStyle = "rgba(212, 106, 126, 0.85)";
      ctx.lineWidth = 1.8;
      ctx.strokeRect(m.boxStartX, boxTop, boxW, boxBottom - boxTop);

      // Etiquetas de cabecera (-3s, OUT/IN, +3s) sin solapamiento con B1
      ctx.save();
      ctx.font = "700 10px system-ui, sans-serif";
      ctx.textAlign = "left";
      ctx.fillStyle = "rgba(245, 247, 250, 0.56)";
      ctx.fillText(`-${CONTEXT_PRE_SEC.toFixed(0)}s`, m.padX, 16);
      ctx.fillStyle = "#FBBF24";
      ctx.textAlign = "right";
      ctx.fillText("OUT / IN", Math.max(m.padX + 74, m.boxStartX - 6), 16);
      ctx.textAlign = "left";
      ctx.fillStyle = "rgba(245, 247, 250, 0.56)";
      ctx.fillText(`+${CONTEXT_POST_SEC.toFixed(0)}s`, Math.max(m.boxEndX + 6, m.padX + m.usableW - 24), 16);
      ctx.restore();
    }

    function drawPlayhead(m) {
      if (state.playheadRelSec === null || !Number.isFinite(state.playheadRelSec)) return;
      const x = m.boxStartX + state.playheadRelSec * m.pxPerSec;
      if (x < m.padX - 2 || x > m.padX + m.usableW + 2) return;

      const clampedX = clamp(x, m.padX, m.padX + m.usableW);
      const yTop = m.laneAY - 4;
      const yBot = m.laneBY + m.laneH + 4;

      ctx.save();
      ctx.strokeStyle = "#22D3EE";
      ctx.lineWidth = 2.4;
      ctx.beginPath();
      ctx.moveTo(clampedX, yTop);
      ctx.lineTo(clampedX, yBot);
      ctx.stroke();

      // Cabeza triangular superior verde/cian
      ctx.fillStyle = "#4ADE80";
      ctx.beginPath();
      ctx.moveTo(clampedX, yTop + 6);
      ctx.lineTo(clampedX - 5, yTop - 3);
      ctx.lineTo(clampedX + 5, yTop - 3);
      ctx.closePath();
      ctx.fill();
      ctx.restore();
    }

    function drawTooltip(m) {
      if (!state.tooltipText) return;
      ctx.save();
      ctx.font = "600 11px system-ui, sans-serif";
      const tw = ctx.measureText(state.tooltipText).width;
      const boxW = tw + 14;
      const boxH = 22;
      const tx = clamp(state.tooltipX - boxW * 0.5, m.padX, m.padX + m.usableW - boxW);
      const ty = clamp(state.tooltipY - 28, 4, m.height - boxH - 4);

      ctx.fillStyle = "rgba(14, 11, 18, 0.94)";
      ctx.strokeStyle = "#D46A7E";
      ctx.lineWidth = 1;
      ctx.fillRect(tx, ty, boxW, boxH);
      ctx.strokeRect(tx, ty, boxW, boxH);

      ctx.fillStyle = "#F5F7FA";
      ctx.fillText(state.tooltipText, tx + 7, ty + 15);
      ctx.restore();
    }

    function render() {
      const m = getMetrics();
      ctx.save();
      ctx.scale(m.dpr, m.dpr);

      ctx.fillStyle = "#100B12";
      ctx.fillRect(0, 0, m.width, m.height);

      drawLaneWaveform(m, "A");
      drawLaneWaveform(m, "B");
      drawBarGridAndBox(m);
      drawLaneCurve(m, "A");
      drawLaneCurve(m, "B");
      drawPlayhead(m);
      drawTooltip(m);

      ctx.restore();
    }

    function getLocalCoords(evt) {
      const rect = canvas.getBoundingClientRect();
      return {
        x: evt.clientX - rect.left,
        y: evt.clientY - rect.top,
      };
    }

    function hitTestNode(m, x, y) {
      let best = null;
      let bestDist = NODE_HIT_RADIUS_PX;
      for (const lane of ["A", "B"]) {
        const curve = lane === "A" ? state.deckACurve : state.deckBCurve;
        for (let i = 0; i < curve.length; i++) {
          const p = curveToCanvasPoint(m, lane, curve[i]);
          const dist = Math.hypot(x - p.x, y - p.y);
          if (dist <= bestDist) {
            bestDist = dist;
            best = { lane, index: i, point: p };
          }
        }
      }
      return best;
    }

    function hitTestLane(m, y) {
      if (y >= m.laneAY && y <= m.laneAY + m.laneH) return "A";
      if (y >= m.laneBY && y <= m.laneBY + m.laneH) return "B";
      return null;
    }

    function onPointerDown(evt) {
      const m = getMetrics();
      const { x, y } = getLocalCoords(evt);
      const nodeHit = hitTestNode(m, x, y);
      if (nodeHit) {
        state.drag = {
          kind: "node",
          lane: nodeHit.lane,
          index: nodeHit.index,
          startX: x,
          origCueSec: 0,
        };
        if (canvas.setPointerCapture) {
          try {
            canvas.setPointerCapture(evt.pointerId);
          } catch (_) {}
        }
        canvas.style.cursor = "grabbing";
        const pt = (nodeHit.lane === "A" ? state.deckACurve : state.deckBCurve)[nodeHit.index];
        state.tooltipText = `${nodeHit.lane} · ${Math.round(pt[0] * 100)}% · Vol ${Math.round(pt[1] * 100)}%`;
        state.tooltipX = x;
        state.tooltipY = y;
        render();
        return;
      }

      const lane = hitTestLane(m, y);
      if (lane) {
        state.drag = {
          kind: "wave",
          lane,
          startX: x,
          origCueSec: lane === "A" ? state.outPointSec : state.inPointSec,
        };
        if (canvas.setPointerCapture) {
          try {
            canvas.setPointerCapture(evt.pointerId);
          } catch (_) {}
        }
        canvas.style.cursor = "ew-resize";
        state.tooltipText = lane === "A"
          ? `Out A: ${formatMinSecTenth(state.outPointSec)}`
          : `In B: ${formatMinSecTenth(state.inPointSec)}`;
        state.tooltipX = x;
        state.tooltipY = y;
        render();
      }
    }

    function onPointerMove(evt) {
      const m = getMetrics();
      const { x, y } = getLocalCoords(evt);

      if (state.drag) {
        if (state.drag.kind === "node") {
          const isA = state.drag.lane === "A";
          const curve = isA ? state.deckACurve : state.deckBCurve;
          const idx = state.drag.index;
          const boxW = Math.max(1, m.boxEndX - m.boxStartX);
          const refPt = curveToCanvasPoint(m, state.drag.lane, curve[idx]);
          const spanY = Math.max(1, refPt.yBot - refPt.yTop);

          let newT = clamp((x - m.boxStartX) / boxW, 0, 1);
          if (idx === 0) {
            newT = 0.0;
          } else if (idx === curve.length - 1) {
            newT = 1.0;
          } else {
            const minT = curve[idx - 1][0] + 0.04;
            const maxT = curve[idx + 1][0] - 0.04;
            newT = clamp(newT, minT, maxT);
          }

          const newGain = clamp((refPt.yBot - y) / spanY, 0, 1);
          curve[idx] = [Number(newT.toFixed(4)), Number(newGain.toFixed(4))];
          state.tooltipText = `${state.drag.lane} · ${Math.round(newT * 100)}% · Vol ${Math.round(newGain * 100)}%`;
          state.tooltipX = x;
          state.tooltipY = y;
          render();
          onCurvesChange(cloneCurve(state.deckACurve), cloneCurve(state.deckBCurve), "custom");
          return;
        }

        if (state.drag.kind === "wave") {
          const dx = x - state.drag.startX;
          const isA = state.drag.lane === "A";
          const rate = isA ? 1.0 : Math.max(0.5, Number(state.deckB.rate) || 1.0);
          const deltaSec = -(dx / Math.max(1, m.pxPerSec)) * rate;
          const dur = isA ? Number(state.deckA.durationSec) || 0 : Number(state.deckB.durationSec) || 0;
          let nextCue = Math.max(0, state.drag.origCueSec + deltaSec);
          if (dur > 0) nextCue = Math.min(dur, nextCue);
          nextCue = Number(nextCue.toFixed(1));

          if (isA) {
            state.outPointSec = nextCue;
            state.tooltipText = `Out A: ${formatMinSecTenth(nextCue)}`;
            onOutPointChange(nextCue);
          } else {
            state.inPointSec = nextCue;
            state.tooltipText = `In B: ${formatMinSecTenth(nextCue)}`;
            onInPointChange(nextCue);
          }
          state.tooltipX = x;
          state.tooltipY = y;
          render();
          return;
        }
      }

      const hoverHit = hitTestNode(m, x, y);
      const prevHover = state.hoverNode;
      state.hoverNode = hoverHit ? { lane: hoverHit.lane, index: hoverHit.index } : null;
      if (hoverHit) {
        canvas.style.cursor = "grab";
        const pt = (hoverHit.lane === "A" ? state.deckACurve : state.deckBCurve)[hoverHit.index];
        state.tooltipText = `${hoverHit.lane} · ${Math.round(pt[0] * 100)}% · Vol ${Math.round(pt[1] * 100)}%`;
        state.tooltipX = x;
        state.tooltipY = y;
      } else {
        const lane = hitTestLane(m, y);
        canvas.style.cursor = lane ? "ew-resize" : "crosshair";
        state.tooltipText = null;
      }

      const changedHover =
        (prevHover === null) !== (state.hoverNode === null) ||
        (prevHover && state.hoverNode && (prevHover.lane !== state.hoverNode.lane || prevHover.index !== state.hoverNode.index));
      if (changedHover || hoverHit) {
        render();
      }
    }

    function endDrag(evt) {
      if (!state.drag) return;
      if (evt && canvas.releasePointerCapture) {
        try {
          canvas.releasePointerCapture(evt.pointerId);
        } catch (_) {}
      }
      state.drag = null;
      state.tooltipText = null;
      canvas.style.cursor = "crosshair";
      render();
    }

    function onPointerLeave() {
      if (!state.drag) {
        state.hoverNode = null;
        state.tooltipText = null;
        render();
      }
    }

    canvas.addEventListener("pointerdown", onPointerDown);
    canvas.addEventListener("pointermove", onPointerMove);
    canvas.addEventListener("pointerup", endDrag);
    canvas.addEventListener("pointercancel", endDrag);
    canvas.addEventListener("pointerleave", onPointerLeave);

    function setState(partial) {
      if (!partial || typeof partial !== "object") return;
      if (partial.deckA) state.deckA = { ...state.deckA, ...partial.deckA };
      if (partial.deckB) state.deckB = { ...state.deckB, ...partial.deckB };
      if (typeof partial.outPointSec === "number") state.outPointSec = Math.max(0, partial.outPointSec);
      if (typeof partial.inPointSec === "number") state.inPointSec = Math.max(0, partial.inPointSec);
      if (typeof partial.crossfadeSec === "number") state.crossfadeSec = Math.max(0.5, partial.crossfadeSec);
      if (typeof partial.overlapBars === "number") state.overlapBars = partial.overlapBars;
      if (Array.isArray(partial.deckACurve)) state.deckACurve = cloneCurve(partial.deckACurve);
      if (Array.isArray(partial.deckBCurve)) state.deckBCurve = cloneCurve(partial.deckBCurve);
      render();
    }

    function setPlayhead(relSec, phase = "idle") {
      state.playheadRelSec = relSec;
      state.playheadPhase = phase;
      render();
    }

    function destroy() {
      canvas.removeEventListener("pointerdown", onPointerDown);
      canvas.removeEventListener("pointermove", onPointerMove);
      canvas.removeEventListener("pointerup", endDrag);
      canvas.removeEventListener("pointercancel", endDrag);
      canvas.removeEventListener("pointerleave", onPointerLeave);
    }

    render();

    return {
      setState,
      setPlayhead,
      render,
      destroy,
    };
  }

  window.DjutaVisualTransitionEditor = {
    DEFAULT_CURVE_PRESETS,
    barsToSeconds,
    evaluateCurveGain,
    cloneCurve,
    create,
  };
})();
