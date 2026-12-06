"""Motor de compatibilidad armónica Camelot/BPM y generador ligero de ondas en CPU (Fase 5A)."""

from __future__ import annotations

import copy
import json
import math
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np
import soundfile as sf

DEFAULT_WAVEFORM_BINS = 240
DEFAULT_BARS_FALLBACK_SEC = 8.0
VALID_OVERLAP_BARS: frozenset[int] = frozenset({0, 2, 4, 8})
VALID_TRANSITION_PRESETS: frozenset[str] = frozenset(
    {"late_vocal_cut", "equal_power", "drop_swap", "smooth_in", "custom"}
)
BPM_HALF_DOUBLE_TOLERANCE = 0.08
SYNC_RATE_MIN = 0.88
SYNC_RATE_MAX = 1.12
_FALLBACK_PEAK_VALUE = 0.18

_CAMELOT_RE = re.compile(r"^\s*(1[0-2]|[1-9])\s*([AB])\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class CamelotEvaluation:
    """Resultado de compatibilidad armónica sobre la rueda Camelot."""

    score: float
    relation: str
    label: str
    tier: str


@dataclass(frozen=True)
class BpmEvaluation:
    """Resultado de cercanía de BPM (incluyendo ×2 / ÷2 dentro de ±8 %)."""

    score: float
    delta_bpm: float | None
    delta_pct: float | None
    relation: str
    effective_bpm_b: float | None
    recommended_rate: float


@dataclass(frozen=True)
class CompatibilityEvaluation:
    """Evaluación compuesta A → B (Camelot + BPM + multi-género)."""

    score: float
    delta_bpm: float | None
    delta_bpm_pct: float | None
    tempo_relation: str
    recommended_rate: float
    camelot_score: float
    bpm_score: float
    genre_score: float
    harmonic_relation: str
    harmonic_label: str
    harmonic_tier: str
    shared_genres: tuple[str, ...]
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "score": self.score,
            "delta_bpm": self.delta_bpm,
            "delta_bpm_pct": self.delta_bpm_pct,
            "tempo_relation": self.tempo_relation,
            "recommended_rate": self.recommended_rate,
            "camelot_score": self.camelot_score,
            "bpm_score": self.bpm_score,
            "genre_score": self.genre_score,
            "harmonic_relation": self.harmonic_relation,
            "harmonic_label": self.harmonic_label,
            "harmonic_tier": self.harmonic_tier,
            "shared_genres": list(self.shared_genres),
            "reason": self.reason,
        }


def parse_camelot(code: str | None) -> tuple[int, str] | None:
    """Parsea un código Camelot '1A'..'12B' en (wheel_number, wheel_letter)."""
    if not code:
        return None
    match = _CAMELOT_RE.match(str(code))
    if not match:
        return None
    return int(match.group(1)), match.group(2).upper()


def evaluate_camelot_compatibility(
    code_a: str | None,
    code_b: str | None,
) -> CamelotEvaluation:
    """Evalúa compatibilidad armónica real sobre la rueda Camelot (1A–12A, 1B–12B)."""
    parsed_a = parse_camelot(code_a)
    parsed_b = parse_camelot(code_b)
    if parsed_a is None or parsed_b is None:
        return CamelotEvaluation(
            score=50.0,
            relation="unknown_key",
            label="Clave sin analizar",
            tier="neutral",
        )

    num_a, let_a = parsed_a
    num_b, let_b = parsed_b
    cw_step = (num_b - num_a) % 12
    circ_dist = min(cw_step, 12 - cw_step)

    if num_a == num_b and let_a == let_b:
        return CamelotEvaluation(
            score=100.0,
            relation="exact_match",
            label="Armónica perfecta",
            tier="perfect",
        )

    if let_a == let_b and circ_dist == 1:
        return CamelotEvaluation(
            score=94.0,
            relation="adjacent_fifth",
            label="Armónica perfecta",
            tier="high",
        )

    if num_a == num_b and let_a != let_b:
        return CamelotEvaluation(
            score=92.0,
            relation="relative_mode",
            label="Relativo armónico",
            tier="high",
        )

    if let_a == let_b and cw_step in (2, 7):
        return CamelotEvaluation(
            score=78.0,
            relation="energy_boost",
            label=f"Salto energético (+{cw_step})",
            tier="energy",
        )

    if let_a == let_b and cw_step == 10:
        return CamelotEvaluation(
            score=72.0,
            relation="energy_shift",
            label="Salto energético (-2)",
            tier="energy",
        )

    low_score = round(max(15.0, 38.0 - 4.0 * circ_dist - (5.0 if let_a != let_b else 0.0)), 1)
    return CamelotEvaluation(
        score=low_score,
        relation="harmonic_warning",
        label="Advertencia armónica",
        tier="low",
    )


def _bpm_score_from_abs_pct(abs_pct: float) -> float:
    if abs_pct <= 2.0:
        return 100.0 - abs_pct * 1.5
    if abs_pct <= 5.0:
        return 97.0 - (abs_pct - 2.0) * 3.0
    if abs_pct <= 8.0:
        return 88.0 - (abs_pct - 5.0) * 4.5
    if abs_pct <= 12.0:
        return 74.5 - (abs_pct - 8.0) * 7.5
    return max(5.0, 44.5 - (abs_pct - 12.0) * 2.0)


def evaluate_bpm_compatibility(
    bpm_a: float | None,
    bpm_b: float | None,
) -> BpmEvaluation:
    """Evalúa cercanía de BPM incluyendo mitad/doble tempo dentro de tolerancia ±8 %."""
    if bpm_a is None or bpm_b is None:
        return BpmEvaluation(
            score=50.0,
            delta_bpm=None,
            delta_pct=None,
            relation="unknown_bpm",
            effective_bpm_b=None,
            recommended_rate=1.0,
        )

    a = float(bpm_a)
    b = float(bpm_b)
    if not (math.isfinite(a) and math.isfinite(b)) or a <= 0.0 or b <= 0.0:
        return BpmEvaluation(
            score=50.0,
            delta_bpm=None,
            delta_pct=None,
            relation="unknown_bpm",
            effective_bpm_b=None,
            recommended_rate=1.0,
        )

    candidates: list[tuple[str, float, float]] = [("direct", b, 0.0)]
    for rel, eff in (("double_time", b * 2.0), ("half_time", b * 0.5)):
        if abs((eff - a) / a) <= BPM_HALF_DOUBLE_TOLERANCE:
            candidates.append((rel, eff, 3.0))

    best_score = -1.0
    best_rel = "direct"
    best_eff = b
    best_pct = 0.0

    for rel, eff, penalty in candidates:
        delta_pct = ((eff - a) / a) * 100.0
        raw_score = _bpm_score_from_abs_pct(abs(delta_pct))
        adj_score = max(5.0, raw_score - penalty) if penalty > 0.0 else raw_score
        if adj_score > best_score:
            best_score = adj_score
            best_rel = rel
            best_eff = eff
            best_pct = delta_pct

    raw_rate = a / best_eff
    clamped_rate = round(max(SYNC_RATE_MIN, min(SYNC_RATE_MAX, raw_rate)), 4)

    return BpmEvaluation(
        score=round(best_score, 1),
        delta_bpm=round(best_eff - a, 1),
        delta_pct=round(best_pct, 2),
        relation=best_rel,
        effective_bpm_b=round(best_eff, 2),
        recommended_rate=clamped_rate,
    )


def _clean_real_genres(genres: Iterable[str] | None) -> list[str]:
    if not genres:
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for g in genres:
        text = str(g or "").strip()
        if not text:
            continue
        low = text.lower()
        if low == "otro":
            continue
        if low not in seen:
            seen.add(low)
            cleaned.append(text)
    return cleaned


def evaluate_genre_affinity(
    genres_a: Iterable[str] | None,
    genres_b: Iterable[str] | None,
    *,
    macro_a: str | None = None,
    macro_b: str | None = None,
) -> tuple[float, tuple[str, ...]]:
    """Calcula afinidad multi-género sobre etiquetas reales (excluyendo 'Otro')."""
    real_a = _clean_real_genres(genres_a)
    real_b = _clean_real_genres(genres_b)

    if real_a and real_b:
        map_a = {g.lower(): g for g in real_a}
        map_b = {g.lower(): g for g in real_b}
        inter_keys = [k for k in map_a if k in map_b]
        if inter_keys:
            union_count = len(set(map_a) | set(map_b))
            overlap = len(inter_keys) / max(1, union_count)
            score = round(65.0 + 35.0 * overlap, 1)
            return score, tuple(map_a[k] for k in inter_keys)
        if macro_a and macro_b and macro_a != "otro" and macro_a == macro_b:
            return 55.0, ()
        return 35.0, ()

    if macro_a and macro_b and macro_a != "otro" and macro_a == macro_b:
        return 60.0, ()
    return 50.0, ()


def _extract_track_genres(track: dict[str, Any]) -> list[str]:
    genre_items = track.get("genre_items")
    if isinstance(genre_items, list) and genre_items:
        raw = [str(item.get("genre_name") or "") for item in genre_items if isinstance(item, dict)]
        cleaned = _clean_real_genres(raw)
        if cleaned:
            return cleaned
    return _clean_real_genres(track.get("genres"))


def _format_bpm_delta_spanish(bpm_eval: BpmEvaluation) -> str:
    if bpm_eval.delta_bpm is None:
        return "BPM sin analizar"
    abs_delta = abs(bpm_eval.delta_bpm)
    delta_txt = str(int(round(abs_delta))) if abs(abs_delta - round(abs_delta)) < 0.05 else f"{abs_delta:.1f}"
    suffix = ""
    if bpm_eval.relation == "double_time":
        suffix = " (×2)"
    elif bpm_eval.relation == "half_time":
        suffix = " (÷2)"
    return f"Δ {delta_txt} BPM{suffix}"


def evaluate_track_compatibility(
    track_a: dict[str, Any],
    track_b: dict[str, Any],
) -> CompatibilityEvaluation:
    """Calcula compatibilidad integral A → B (Camelot + BPM + multi-género) en español."""
    feat_a = track_a.get("audio_features") or {}
    feat_b = track_b.get("audio_features") or {}

    cam_a = feat_a.get("camelot_code")
    cam_b = feat_b.get("camelot_code")
    bpm_a = feat_a.get("bpm")
    bpm_b = feat_b.get("bpm")

    cam = evaluate_camelot_compatibility(cam_a, cam_b)
    bpm = evaluate_bpm_compatibility(bpm_a, bpm_b)
    genre_score, shared_genres = evaluate_genre_affinity(
        _extract_track_genres(track_a),
        _extract_track_genres(track_b),
        macro_a=track_a.get("macro_genre_slug"),
        macro_b=track_b.get("macro_genre_slug"),
    )

    total_score = round(
        max(0.0, min(100.0, (0.50 * cam.score) + (0.35 * bpm.score) + (0.15 * genre_score))),
        1,
    )

    if cam_a and cam_b:
        key_part = f"{cam.label} ({str(cam_a).upper()} → {str(cam_b).upper()})"
    elif cam_b:
        key_part = f"{cam.label} (? → {str(cam_b).upper()})"
    elif cam_a:
        key_part = f"{cam.label} ({str(cam_a).upper()} → ?)"
    else:
        key_part = cam.label

    parts = [key_part, _format_bpm_delta_spanish(bpm)]
    if shared_genres:
        parts.append(f"Género común: {', '.join(shared_genres[:2])}")

    return CompatibilityEvaluation(
        score=total_score,
        delta_bpm=bpm.delta_bpm,
        delta_bpm_pct=bpm.delta_pct,
        tempo_relation=bpm.relation,
        recommended_rate=bpm.recommended_rate,
        camelot_score=cam.score,
        bpm_score=bpm.score,
        genre_score=genre_score,
        harmonic_relation=cam.relation,
        harmonic_label=cam.label,
        harmonic_tier=cam.tier,
        shared_genres=shared_genres,
        reason=" · ".join(parts),
    )


def _normalize_waveform_envelope(raw_bins: np.ndarray) -> list[float]:
    if raw_bins.size == 0:
        return []
    positive = raw_bins[raw_bins > 1e-6]
    if positive.size == 0:
        return [0.0 for _ in range(int(raw_bins.size))]
    ref = float(np.percentile(positive, 98))
    if not math.isfinite(ref) or ref <= 1e-6:
        ref = float(np.max(positive))
    if ref <= 1e-6:
        return [0.0 for _ in range(int(raw_bins.size))]
    norm = np.clip(raw_bins / ref, 0.0, 1.0)
    return [round(float(v), 4) for v in norm]


def _waveform_from_soundfile(audio_path: Path, bins: int) -> list[float]:
    with sf.SoundFile(str(audio_path)) as snd:
        total_frames = int(snd.frames)
        if total_frames <= 0 or int(snd.samplerate) <= 0:
            raise ValueError("Archivo sin frames legibles en soundfile")

        sum_sq = np.zeros(bins, dtype=np.float64)
        counts = np.zeros(bins, dtype=np.int64)
        peaks = np.zeros(bins, dtype=np.float64)

        chunk_size = 65536
        offset = 0
        while offset < total_frames:
            block = snd.read(frames=chunk_size, dtype="float32", always_2d=True)
            if block.size == 0:
                break
            mono = np.mean(block, axis=1, dtype=np.float32) if block.shape[1] > 1 else block[:, 0]
            n = int(mono.shape[0])
            idx = np.minimum(
                bins - 1,
                ((np.arange(offset, offset + n, dtype=np.int64) * bins) // max(1, total_frames)),
            )
            abs_mono = np.abs(mono).astype(np.float64)
            np.add.at(sum_sq, idx, abs_mono * abs_mono)
            np.add.at(counts, idx, 1)
            np.maximum.at(peaks, idx, abs_mono)
            offset += n

    valid = counts > 0
    rms = np.zeros(bins, dtype=np.float64)
    rms[valid] = np.sqrt(sum_sq[valid] / counts[valid])
    combined = 0.65 * rms + 0.35 * peaks
    return _normalize_waveform_envelope(combined)


def _waveform_from_ffmpeg(audio_path: Path, bins: int) -> list[float]:
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(audio_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "8000",
        "-f",
        "f32le",
        "pipe:1",
    ]
    proc = subprocess.run(cmd, capture_output=True, check=False)
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError("ffmpeg no pudo decodificar el archivo para waveform")

    samples = np.frombuffer(proc.stdout, dtype=np.float32)
    total = int(samples.size)
    if total <= 0:
        raise ValueError("Buffer vacío tras decodificación ffmpeg")

    raw_bins = np.zeros(bins, dtype=np.float64)
    for b in range(bins):
        start = (b * total) // bins
        end = max(start + 1, ((b + 1) * total) // bins)
        seg = np.abs(samples[start : min(total, end)]).astype(np.float64)
        if seg.size > 0:
            rms = float(np.sqrt(np.mean(seg * seg)))
            pk = float(np.max(seg))
            raw_bins[b] = 0.65 * rms + 0.35 * pk
    return _normalize_waveform_envelope(raw_bins)


def fallback_waveform_peaks(bins: int = DEFAULT_WAVEFORM_BINS) -> list[float]:
    """Devuelve un perfil de onda seguro cuando el audio no puede decodificarse."""
    safe_bins = max(16, int(bins))
    return [_FALLBACK_PEAK_VALUE for _ in range(safe_bins)]


def compute_waveform_peaks(
    audio_path: Path | None,
    *,
    bins: int = DEFAULT_WAVEFORM_BINS,
) -> tuple[list[float], bool]:
    """Calcula ~240 barras normalizadas (0.0–1.0) en CPU sin lanzar excepciones."""
    safe_bins = max(16, min(1024, int(bins)))
    if audio_path is None or not audio_path.is_file():
        return fallback_waveform_peaks(safe_bins), True

    try:
        peaks = _waveform_from_soundfile(audio_path, safe_bins)
        if len(peaks) == safe_bins:
            return peaks, False
    except Exception:
        pass

    try:
        peaks = _waveform_from_ffmpeg(audio_path, safe_bins)
        if len(peaks) == safe_bins:
            return peaks, False
    except Exception:
        pass

    return fallback_waveform_peaks(safe_bins), True


_CURVE_PRESETS_DATA: dict[str, dict[str, Any]] = {
    "late_vocal_cut": {
        "label": "Corte tardío de voz",
        "description": "Mantiene Deck A al 100% durante el primer 70% mientras Deck B entra por detrás, y corta la voz al final.",
        "curve_type": "equal_power",
        "deck_a": [[0.0, 1.0], [0.7, 1.0], [0.85, 0.55], [1.0, 0.0]],
        "deck_b": [[0.0, 0.0], [0.25, 0.55], [0.65, 0.85], [1.0, 1.0]],
    },
    "equal_power": {
        "label": "Mezcla suave",
        "description": "Cruce simétrico equilibrado de potencia constante entre Deck A y Deck B.",
        "curve_type": "equal_power",
        "deck_a": [[0.0, 1.0], [0.33, 0.87], [0.67, 0.5], [1.0, 0.0]],
        "deck_b": [[0.0, 0.0], [0.33, 0.5], [0.67, 0.87], [1.0, 1.0]],
    },
    "drop_swap": {
        "label": "Corte rápido / Drop",
        "description": "Aguanta Deck A hasta pasado el punto medio y realiza un intercambio directo hacia Deck B.",
        "curve_type": "fast_cut",
        "deck_a": [[0.0, 1.0], [0.55, 1.0], [0.68, 0.15], [1.0, 0.0]],
        "deck_b": [[0.0, 0.0], [0.5, 0.25], [0.65, 1.0], [1.0, 1.0]],
    },
    "smooth_in": {
        "label": "Entrada progresiva B",
        "description": "Deck B sube gradualmente desde el inicio mientras Deck A aguanta y cae en el tramo final.",
        "curve_type": "linear",
        "deck_a": [[0.0, 1.0], [0.55, 0.92], [0.82, 0.45], [1.0, 0.0]],
        "deck_b": [[0.0, 0.0], [0.35, 0.45], [0.75, 0.9], [1.0, 1.0]],
    },
}


def bars_to_seconds(
    bpm: float | None,
    bars: int = 4,
    *,
    fallback_sec: float = DEFAULT_BARS_FALLBACK_SEC,
) -> float:
    """Calcula la duración en segundos de N compases 4/4 con fallback seguro si no hay BPM válido."""
    if isinstance(bars, bool) or not isinstance(bars, int) or bars <= 0:
        return round(float(fallback_sec), 2)
    if bpm is None or isinstance(bpm, bool):
        return round(float(fallback_sec), 2)
    try:
        bpm_val = float(bpm)
    except (TypeError, ValueError):
        return round(float(fallback_sec), 2)
    if not math.isfinite(bpm_val) or bpm_val <= 0.0:
        return round(float(fallback_sec), 2)
    raw = (60.0 / bpm_val) * 4.0 * int(bars)
    return round(max(0.5, min(60.0, raw)), 2)


def get_transition_curve_presets() -> dict[str, dict[str, Any]]:
    """Devuelve copias limpias de los presets de curvas normalizadas (0.0..1.0)."""
    return copy.deepcopy(_CURVE_PRESETS_DATA)


def sanitize_transition_curve(raw_curve: Any) -> list[list[float]] | None:
    """Valida y normaliza una curva de nodos [[t, gain], ...] en rango 0.0..1.0."""
    if raw_curve is None:
        return None
    data = raw_curve
    if isinstance(raw_curve, str):
        stripped = raw_curve.strip()
        if not stripped:
            return None
        try:
            data = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise ValueError("Curva JSON inválida.") from exc

    if not isinstance(data, (list, tuple)) or len(data) < 2 or len(data) > 32:
        raise ValueError("La curva debe contener entre 2 y 32 nodos [t, gain].")

    cleaned: list[list[float]] = []
    for item in data:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise ValueError("Cada nodo de curva debe ser un par [t, gain].")
        raw_t, raw_g = item[0], item[1]
        if isinstance(raw_t, bool) or isinstance(raw_g, bool):
            raise ValueError("Los valores de nodo no pueden ser booleanos.")
        try:
            t_val = float(raw_t)
            g_val = float(raw_g)
        except (TypeError, ValueError) as exc:
            raise ValueError("Los valores [t, gain] deben ser numéricos.") from exc
        if not (math.isfinite(t_val) and math.isfinite(g_val)):
            raise ValueError("Los valores [t, gain] deben ser finitos.")
        t_clamped = round(max(0.0, min(1.0, t_val)), 4)
        g_clamped = round(max(0.0, min(1.0, g_val)), 4)
        cleaned.append([t_clamped, g_clamped])

    cleaned.sort(key=lambda pt: pt[0])
    return cleaned


def serialize_transition_curve(raw_curve: Any) -> str | None:
    """Valida y serializa una curva de transición a JSON compacto."""
    pts = sanitize_transition_curve(raw_curve)
    if pts is None:
        return None
    return json.dumps(pts, separators=(",", ":"))


def parse_transition_curve(raw_json: str | None) -> list[list[float]] | None:
    """Parsea de forma segura una curva guardada en SQLite."""
    if not raw_json:
        return None
    try:
        return sanitize_transition_curve(raw_json)
    except ValueError:
        return None


DEFAULT_SAME_LANGUAGE_BONUS = 6.0


def evaluate_setlist_link(
    track_a: dict[str, Any],
    track_b: dict[str, Any],
    *,
    language_bonus: float = DEFAULT_SAME_LANGUAGE_BONUS,
) -> dict[str, Any]:
    """Evalúa enlace dirigido A → B combinando Camelot/BPM/género y afinidad moderada de idioma."""
    ev = evaluate_track_compatibility(track_a, track_b)
    lang_a = str(track_a.get("language") or "unknown").strip().lower()
    lang_b = str(track_b.get("language") or "unknown").strip().lower()
    same_language = bool(lang_a and lang_a != "unknown" and lang_a == lang_b)
    bonus = round(float(language_bonus), 1) if same_language else 0.0
    final_score = round(min(100.0, max(0.0, ev.score + bonus)), 1)

    reason = ev.reason
    if same_language:
        reason = f"{reason} · Mismo idioma ({lang_a.upper()})"

    payload = ev.to_dict()
    payload.update(
        {
            "from_track_id": track_a.get("track_id"),
            "to_track_id": track_b.get("track_id"),
            "base_score": ev.score,
            "language_bonus": bonus,
            "same_language": same_language,
            "language_a": lang_a or "unknown",
            "language_b": lang_b or "unknown",
            "score": final_score,
            "reason": reason,
        }
    )
    return payload


def _path_score(order: Sequence[int], pair_eval: dict[tuple[int, int], dict[str, Any]]) -> float:
    return sum(float(pair_eval[(order[i], order[i + 1])]["score"]) for i in range(len(order) - 1))


def optimize_setlist_order(
    tracks: Sequence[dict[str, Any]],
    *,
    keep_first: bool = True,
    language_bonus: float = DEFAULT_SAME_LANGUAGE_BONUS,
) -> dict[str, Any]:
    """Calcula una secuencia armónica greedy + búsqueda local (2-opt / Or-opt-1) sobre índices."""
    n = len(tracks)
    if n == 0:
        return {
            "ordered_indices": [],
            "ordered_tracks": [],
            "links": [],
            "total_score": 0.0,
            "average_score": 0.0,
        }
    if n == 1:
        return {
            "ordered_indices": [0],
            "ordered_tracks": [tracks[0]],
            "links": [],
            "total_score": 0.0,
            "average_score": 0.0,
        }

    pair_eval: dict[tuple[int, int], dict[str, Any]] = {}
    for i in range(n):
        for j in range(n):
            if i == j:
                continue
            pair_eval[(i, j)] = evaluate_setlist_link(
                tracks[i],
                tracks[j],
                language_bonus=language_bonus,
            )

    def _greedy_from(start_idx: int) -> list[int]:
        order = [start_idx]
        remaining = [idx for idx in range(n) if idx != start_idx]
        while remaining:
            cur = order[-1]
            best_next = max(
                remaining,
                key=lambda cand_idx: (
                    float(pair_eval[(cur, cand_idx)]["score"]),
                    float(pair_eval[(cur, cand_idx)]["camelot_score"]),
                    float(pair_eval[(cur, cand_idx)]["bpm_score"]),
                    -cand_idx,
                ),
            )
            order.append(best_next)
            remaining.remove(best_next)
        return order

    start_candidates = [0] if keep_first else list(range(n))
    best_order = _greedy_from(start_candidates[0])
    best_total = _path_score(best_order, pair_eval)
    for start_idx in start_candidates[1:]:
        cand_order = _greedy_from(start_idx)
        cand_total = _path_score(cand_order, pair_eval)
        if cand_total > best_total + 1e-6:
            best_order = cand_order
            best_total = cand_total

    min_mutable_pos = 1 if keep_first else 0
    for _ in range(20):
        improved = False

        # 2-opt segment reversal
        for i in range(min_mutable_pos, n - 1):
            for j in range(i + 1, n):
                cand = best_order[:i] + list(reversed(best_order[i : j + 1])) + best_order[j + 1 :]
                cand_total = _path_score(cand, pair_eval)
                if cand_total > best_total + 1e-6:
                    best_order = cand
                    best_total = cand_total
                    improved = True

        # Or-opt-1 single-item relocation
        for i in range(min_mutable_pos, n):
            node = best_order[i]
            rest = best_order[:i] + best_order[i + 1 :]
            for pos in range(min_mutable_pos, len(rest) + 1):
                if pos == i:
                    continue
                cand = rest[:pos] + [node] + rest[pos:]
                cand_total = _path_score(cand, pair_eval)
                if cand_total > best_total + 1e-6:
                    best_order = cand
                    best_total = cand_total
                    improved = True
                    break
            if improved:
                break

        if not improved:
            break

    links = [pair_eval[(best_order[k], best_order[k + 1])] for k in range(n - 1)]
    total_score = round(sum(float(link["score"]) for link in links), 1)
    average_score = round(total_score / max(1, len(links)), 1)
    return {
        "ordered_indices": best_order,
        "ordered_tracks": [tracks[idx] for idx in best_order],
        "links": links,
        "total_score": total_score,
        "average_score": average_score,
    }
