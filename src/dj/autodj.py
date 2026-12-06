"""Motor determinista Auto-DJ armónico (rueda Camelot, BPM x2/÷2 y continuidad)."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from typing import Any, Literal, Sequence

from src.player.audio_engine import EqProfileSpec, get_active_eq_profile
from src.web import repository

DjMode = Literal["normal", "autodj", "study_bg", "sleep"]

_CAMELOT_RE = re.compile(r"^\s*(1[0-2]|[1-9])\s*([AB])\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class DjRecommendation:
    """Recomendación determinista de la siguiente pista con puntuación transparente."""

    track: dict[str, Any]
    score: float
    compatibility_label: str
    reason: str
    recommended_crossfade_s: float
    camelot_score: float
    bpm_score: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "track": self.track,
            "score": self.score,
            "compatibility_label": self.compatibility_label,
            "reason": self.reason,
            "recommended_crossfade_s": self.recommended_crossfade_s,
            "camelot_score": self.camelot_score,
            "bpm_score": self.bpm_score,
        }


@dataclass(frozen=True)
class DjTransitionSpec:
    """Métrica de transición entre dos pistas consecutivas de una sesión."""

    index: int
    from_track_id: int
    to_track_id: int
    from_title: str
    to_title: str
    score: float
    compatibility_label: str
    reason: str
    recommended_crossfade_s: float
    effective_crossfade_s: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "from_track_id": self.from_track_id,
            "to_track_id": self.to_track_id,
            "from_title": self.from_title,
            "to_title": self.to_title,
            "score": self.score,
            "compatibility_label": self.compatibility_label,
            "reason": self.reason,
            "recommended_crossfade_s": self.recommended_crossfade_s,
            "effective_crossfade_s": self.effective_crossfade_s,
        }


@dataclass(frozen=True)
class DjPlanResult:
    """Plan ordenado de sesión Auto-DJ con métricas por transición."""

    mode: str
    requested_count: int
    requested_crossfade_s: float
    tracks: tuple[dict[str, Any], ...]
    transitions: tuple[DjTransitionSpec, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "requested_count": self.requested_count,
            "actual_count": len(self.tracks),
            "requested_crossfade_s": self.requested_crossfade_s,
            "tracks": list(self.tracks),
            "transitions": [t.to_dict() for t in self.transitions],
        }


def parse_camelot(code: str | None) -> tuple[int, str] | None:
    """Parsea un código Camelot '1A'..'12B' en (wheel_number, wheel_letter)."""
    if not code:
        return None
    match = _CAMELOT_RE.match(str(code))
    if not match:
        return None
    return int(match.group(1)), match.group(2).upper()


def score_camelot_compatibility(
    code_a: str | None,
    code_b: str | None,
) -> tuple[float, str, str]:
    """Evalúa compatibilidad armónica Camelot devolviendo (score_0_100, relation, label)."""
    parsed_a = parse_camelot(code_a)
    parsed_b = parse_camelot(code_b)
    if parsed_a is None or parsed_b is None:
        return 50.0, "unknown_key", "Transición libre"

    num_a, let_a = parsed_a
    num_b, let_b = parsed_b
    circ_dist = min((num_b - num_a) % 12, (num_a - num_b) % 12)

    if num_a == num_b and let_a == let_b:
        return 100.0, "exact_match", "Armónico"

    if let_a == let_b and circ_dist == 1:
        return 92.0, "adjacent_fifth", "Armónico"

    if num_a == num_b and let_a != let_b:
        return 90.0, "relative_mode", "Armónico"

    if let_a == let_b and circ_dist == 2:
        return 74.0, "energy_shift", "Cambio de energía"

    if let_a != let_b and circ_dist == 1:
        return 70.0, "energy_shift", "Cambio de energía"

    if (let_a == let_b and circ_dist == 3) or (let_a != let_b and circ_dist == 2):
        return 42.0, "moderate_shift", "Transición libre"

    penalty_score = max(10.0, 35.0 - 5.0 * max(0, circ_dist - 3) - (4.0 if let_a != let_b else 0.0))
    return round(penalty_score, 2), "distant_key", "Transición libre"


def _bpm_score_from_abs_pct(abs_pct: float) -> float:
    if abs_pct <= 3.0:
        return 100.0 - abs_pct * 1.5
    if abs_pct <= 6.0:
        return 95.5 - (abs_pct - 3.0) * 3.5
    if abs_pct <= 12.0:
        return 85.0 - (abs_pct - 6.0) * 4.5
    if abs_pct <= 20.0:
        return 58.0 - (abs_pct - 12.0) * 3.5
    return max(5.0, 30.0 - (abs_pct - 20.0) * 1.2)


def score_bpm_compatibility(
    bpm_a: float | None,
    bpm_b: float | None,
) -> tuple[float, float | None, str]:
    """Evalúa compatibilidad BPM directa y en doble/mitad de tempo (x2 / ÷2)."""
    if bpm_a is None or bpm_b is None or float(bpm_a) <= 0.0 or float(bpm_b) <= 0.0:
        return 50.0, None, "unknown_bpm"

    a = float(bpm_a)
    b = float(bpm_b)

    candidates: tuple[tuple[str, float, float], ...] = (
        ("direct", b, 0.0),
        ("double_time", b * 2.0, 2.0),
        ("half_time", b * 0.5, 2.0),
    )

    best_score = -1.0
    best_delta_pct = 0.0
    best_relation = "direct"

    for relation, effective_b, penalty in candidates:
        delta_pct = ((effective_b - a) / a) * 100.0
        raw_score = _bpm_score_from_abs_pct(abs(delta_pct))
        adj_score = max(5.0, raw_score - penalty) if penalty > 0.0 else raw_score
        if adj_score > best_score:
            best_score = adj_score
            best_delta_pct = delta_pct
            best_relation = relation

    return round(best_score, 2), round(best_delta_pct, 2), best_relation


def _clamp_crossfade_for_tracks(
    rec_crossfade_s: float,
    track_a: dict[str, Any],
    track_b: dict[str, Any],
) -> float:
    durations: list[float] = []
    for t in (track_a, track_b):
        dur_ms = t.get("duration_ms")
        if dur_ms is None and isinstance(t.get("audio"), dict):
            dur_ms = t["audio"].get("duration_ms")
        if dur_ms is not None and float(dur_ms) > 0:
            durations.append(float(dur_ms) / 1000.0)
    if not durations:
        return round(max(0.0, rec_crossfade_s), 2)
    min_dur_s = min(durations)
    max_safe = max(0.0, (min_dur_s - 0.5) / 2.0)
    return round(max(0.0, min(rec_crossfade_s, max_safe)), 2)


def _format_bpm_reason(delta_pct: float | None, tempo_relation: str) -> str:
    if delta_pct is None or tempo_relation == "unknown_bpm":
        return "BPM libre"
    rounded = int(round(delta_pct))
    sign = "+" if rounded > 0 else ""
    suffix = ""
    if tempo_relation == "double_time":
        suffix = " (×2)"
    elif tempo_relation == "half_time":
        suffix = " (÷2)"
    return f"ΔBPM {sign}{rounded}%{suffix}"


def _format_key_reason(cam_a: str | None, cam_b: str | None) -> str:
    if cam_a and cam_b:
        return f"{cam_a} → {cam_b}"
    if cam_b:
        return f"Clave {cam_b}"
    if cam_a:
        return f"{cam_a} → ?"
    return "Clave libre"


def score_transition(
    track_a: dict[str, Any],
    track_b: dict[str, Any],
    *,
    mode: DjMode = "autodj",
    prefer_same_language: bool = True,
) -> DjRecommendation:
    """Calcula la puntuación compuesta (0-100) y motivo legible entre dos pistas."""
    feat_a = track_a.get("audio_features") or {}
    feat_b = track_b.get("audio_features") or {}

    cam_a = feat_a.get("camelot_code")
    cam_b = feat_b.get("camelot_code")
    bpm_a = feat_a.get("bpm")
    bpm_b = feat_b.get("bpm")

    cam_score, cam_rel, _ = score_camelot_compatibility(cam_a, cam_b)
    bpm_score, delta_pct, tempo_rel = score_bpm_compatibility(bpm_a, bpm_b)

    e_a = feat_a.get("energy_normalized")
    e_b = feat_b.get("energy_normalized")
    if e_a is not None and e_b is not None:
        energy_score = 100.0 * (1.0 - min(1.0, abs(float(e_a) - float(e_b))))
    else:
        energy_score = 60.0

    mg_a = track_a.get("macro_genre_slug")
    mg_b = track_b.get("macro_genre_slug")
    same_genre = bool(mg_a and mg_b and mg_a == mg_b)
    genre_bonus = 7.0 if same_genre else 0.0

    lang_a = str(track_a.get("language") or "unknown").lower()
    lang_b = str(track_b.get("language") or "unknown").lower()
    lang_adj = 0.0
    same_lang = False
    if prefer_same_language and lang_a != "unknown" and lang_b != "unknown":
        if lang_a == lang_b:
            lang_adj = 8.0
            same_lang = True
        else:
            lang_adj = -10.0

    mode_adj = 0.0
    is_bg_b = bool(track_b.get("is_study_background")) or mg_b in ("piano_estudio", "instrumental_fondo")
    if mode == "study_bg":
        mode_adj = 10.0 if is_bg_b else -12.0
    elif mode == "sleep":
        low_tempo = bpm_b is not None and float(bpm_b) <= 95.0
        low_energy = e_b is not None and float(e_b) <= 0.45
        if is_bg_b or low_tempo or low_energy:
            mode_adj = 10.0
        elif bpm_b is not None and float(bpm_b) >= 125.0:
            mode_adj = -10.0

    raw_total = (0.50 * cam_score) + (0.35 * bpm_score) + (0.08 * energy_score) + genre_bonus + lang_adj + mode_adj
    final_score = round(max(0.0, min(100.0, raw_total)), 1)

    if final_score >= 78.0 and cam_rel in ("exact_match", "adjacent_fifth", "relative_mode"):
        compat_label = "Armónico"
    elif final_score >= 62.0 or cam_rel == "energy_shift":
        compat_label = "Cambio de energía"
    else:
        compat_label = "Transición libre"

    if compat_label == "Armónico":
        base_cf = 12.0 if mode == "sleep" else 10.0
    elif compat_label == "Cambio de energía":
        base_cf = 8.0
    else:
        base_cf = 4.0

    rec_cf = _clamp_crossfade_for_tracks(base_cf, track_a, track_b)

    reason_parts = [
        _format_key_reason(cam_a, cam_b),
        _format_bpm_reason(delta_pct, tempo_rel),
    ]
    if same_genre:
        reason_parts.append("Mismo género")
    if same_lang:
        reason_parts.append("Mismo idioma")

    return DjRecommendation(
        track=track_b,
        score=final_score,
        compatibility_label=compat_label,
        reason=" · ".join(reason_parts),
        recommended_crossfade_s=rec_cf,
        camelot_score=cam_score,
        bpm_score=bpm_score,
    )


def _pick_initial_track(tracks: Sequence[dict[str, Any]], mode: DjMode) -> dict[str, Any]:
    if mode == "study_bg":
        bg = [
            t
            for t in tracks
            if t.get("is_study_background") or t.get("macro_genre_slug") in ("piano_estudio", "instrumental_fondo")
        ]
        if bg:
            return bg[0]
    elif mode == "sleep":
        calm = sorted(
            tracks,
            key=lambda t: (
                0 if (t.get("is_study_background") or t.get("macro_genre_slug") in ("piano_estudio", "instrumental_fondo")) else 1,
                float((t.get("audio_features") or {}).get("energy_normalized") or 0.5),
                float((t.get("audio_features") or {}).get("bpm") or 90.0),
                int(t["track_id"]),
            ),
        )
        return calm[0]
    return tracks[0]


def recommend_next_track(
    con: sqlite3.Connection,
    *,
    current_track_id: int | None = None,
    mode: DjMode = "autodj",
    exclude_ids: Sequence[int] = (),
    prefer_tier: str = "flac_archive",
    active_eq: EqProfileSpec | None = None,
    prefer_same_language: bool = True,
) -> DjRecommendation | None:
    """Selecciona la siguiente pista óptima manteniendo anti-repetición y caso borde de 2 pistas."""
    eq = active_eq or get_active_eq_profile(con)
    playable_tracks = repository.list_all_playable_tracks(
        con,
        active_eq=eq,
        prefer_tier=prefer_tier,
    )
    if not playable_tracks:
        return None

    by_id = {int(t["track_id"]): t for t in playable_tracks}

    if current_track_id is None:
        chosen = _pick_initial_track(playable_tracks, mode)
        return DjRecommendation(
            track=chosen,
            score=100.0,
            compatibility_label="Inicio de sesión",
            reason="Primera pista disponible para la sesión",
            recommended_crossfade_s=10.0,
            camelot_score=100.0,
            bpm_score=100.0,
        )

    cur_id = int(current_track_id)
    current_track = by_id.get(cur_id)
    if current_track is None:
        exists_row = con.execute(
            "SELECT 1 FROM tracks WHERE track_id = ? LIMIT 1;",
            (cur_id,),
        ).fetchone()
        if exists_row is None:
            raise LookupError(f"Track no encontrado: track_id={cur_id}")
        current_track = repository.get_track_detail(
            con,
            cur_id,
            active_eq=eq,
            prefer_tier=prefer_tier,
        )
        if current_track is None:
            raise LookupError(f"Track no encontrado: track_id={cur_id}")

    exclude_order = [int(x) for x in exclude_ids if int(x) != cur_id]
    exclude_set = set(exclude_order)

    # Nivel 1: candidatas reproducibles distintas de la actual y fuera de exclude_ids
    candidates = [t for t in playable_tracks if int(t["track_id"]) != cur_id and int(t["track_id"]) not in exclude_set]

    # Nivel 2 (caso borde bibliotecas pequeñas / 2 pistas): nunca devolver vacío ni repetir la misma pista
    if not candidates:
        candidates = [t for t in playable_tracks if int(t["track_id"]) != cur_id]

    if not candidates:
        return None

    recency_rank = {tid: idx for idx, tid in enumerate(exclude_order)}

    scored: list[DjRecommendation] = [
        score_transition(
            current_track,
            cand,
            mode=mode,
            prefer_same_language=prefer_same_language,
        )
        for cand in candidates
    ]
    scored.sort(
        key=lambda rec: (
            -rec.score,
            recency_rank.get(int(rec.track["track_id"]), -1),
            -rec.camelot_score,
            -rec.bpm_score,
            int(rec.track["track_id"]),
        )
    )
    return scored[0]


def build_dj_plan(
    con: sqlite3.Connection,
    *,
    seed_track_id: int | None = None,
    count: int = 5,
    mode: DjMode = "autodj",
    crossfade_s: float = 10.0,
    prefer_tier: str = "flac_archive",
    active_eq: EqProfileSpec | None = None,
    prefer_same_language: bool = True,
) -> DjPlanResult:
    """Planifica una secuencia ordenada de pistas con métricas entre cada par consecutivo."""
    eq = active_eq or get_active_eq_profile(con)
    playable_tracks = repository.list_all_playable_tracks(
        con,
        active_eq=eq,
        prefer_tier=prefer_tier,
    )
    if not playable_tracks:
        raise LookupError("No hay pistas reproducibles disponibles en la biblioteca.")

    by_id = {int(t["track_id"]): t for t in playable_tracks}
    if seed_track_id is not None:
        seed_track = by_id.get(int(seed_track_id))
        if seed_track is None:
            raise LookupError(f"Seed track no encontrada o sin audio disponible: track_id={seed_track_id}")
    else:
        seed_track = _pick_initial_track(playable_tracks, mode)

    safe_count = max(1, min(100, int(count)))
    target_total = min(safe_count, len(playable_tracks))
    req_cf = max(0.0, float(crossfade_s))

    sequence: list[dict[str, Any]] = [seed_track]
    transitions: list[DjTransitionSpec] = []
    visited_ids: set[int] = {int(seed_track["track_id"])}

    while len(sequence) < target_total:
        current = sequence[-1]
        remaining = [t for t in playable_tracks if int(t["track_id"]) not in visited_ids]
        if not remaining:
            break

        scored = [
            score_transition(
                current,
                cand,
                mode=mode,
                prefer_same_language=prefer_same_language,
            )
            for cand in remaining
        ]
        scored.sort(
            key=lambda rec: (
                -rec.score,
                -rec.camelot_score,
                -rec.bpm_score,
                int(rec.track["track_id"]),
            )
        )
        best = scored[0]
        next_track = best.track
        eff_cf = _clamp_crossfade_for_tracks(req_cf, current, next_track)

        transitions.append(
            DjTransitionSpec(
                index=len(transitions) + 1,
                from_track_id=int(current["track_id"]),
                to_track_id=int(next_track["track_id"]),
                from_title=str(current["title"]),
                to_title=str(next_track["title"]),
                score=best.score,
                compatibility_label=best.compatibility_label,
                reason=best.reason,
                recommended_crossfade_s=best.recommended_crossfade_s,
                effective_crossfade_s=eff_cf,
            )
        )
        sequence.append(next_track)
        visited_ids.add(int(next_track["track_id"]))

    return DjPlanResult(
        mode=mode,
        requested_count=safe_count,
        requested_crossfade_s=round(req_cf, 2),
        tracks=tuple(sequence),
        transitions=tuple(transitions),
    )
