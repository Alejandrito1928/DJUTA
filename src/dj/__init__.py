"""Motor armónico Auto-DJ y exportador offline de mezclas para DJUTA (Fase 3)."""

from src.dj.autodj import (
    DjPlanResult,
    DjRecommendation,
    DjTransitionSpec,
    build_dj_plan,
    parse_camelot,
    recommend_next_track,
    score_bpm_compatibility,
    score_camelot_compatibility,
    score_transition,
)
from src.dj.mix_exporter import (
    MixExportResult,
    MixTrackEntry,
    compute_safe_crossfades,
    compute_track_start_timestamps,
    ensure_ffmpeg_available,
    export_mix_entries,
    export_mix_from_db,
    resolve_mix_entries_from_db,
)

__all__ = [
    "DjPlanResult",
    "DjRecommendation",
    "DjTransitionSpec",
    "MixExportResult",
    "MixTrackEntry",
    "build_dj_plan",
    "compute_safe_crossfades",
    "compute_track_start_timestamps",
    "ensure_ffmpeg_available",
    "export_mix_entries",
    "export_mix_from_db",
    "parse_camelot",
    "recommend_next_track",
    "resolve_mix_entries_from_db",
    "score_bpm_compatibility",
    "score_camelot_compatibility",
    "score_transition",
]
