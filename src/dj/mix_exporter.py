"""Exportador offline de mezclas continuas con ffmpeg (acrossfade equal-power) y tracklists."""

from __future__ import annotations

import json
import math
import shutil
import sqlite3
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from src.dj.autodj import DjMode, build_dj_plan
from src.importers.local_scanner import SUPPORTED_AUDIO_EXTENSIONS
from src.player.audio_engine import compute_effective_gain, get_active_eq_profile
from src.web import repository
from src.web.security import resolve_safe_subpath

ALLOWED_INPUT_AUDIO_EXTENSIONS: frozenset[str] = SUPPORTED_AUDIO_EXTENSIONS | frozenset({".ogg", ".wav"})

SUPPORTED_EXPORT_FORMATS: dict[str, tuple[str, tuple[str, ...]]] = {
    "opus": (".opus", ("-c:a", "libopus", "-b:a", "192k")),
    "flac": (".flac", ("-c:a", "flac", "-compression_level", "5")),
    "mp3": (".mp3", ("-c:a", "libmp3lame", "-b:a", "320k")),
}


@dataclass(frozen=True)
class MixTrackEntry:
    """Pista preparada para exportación con ruta validada, duración y ganancia -18 LUFS."""

    track_id: int
    audio_file_id: int
    title: str
    artist: str
    file_path: Path
    duration_s: float
    gain_db: float
    bpm: float | None = None
    camelot_code: str | None = None


@dataclass(frozen=True)
class MixTrackCueEntry:
    """Entrada del tracklist final con timestamp real considerando solapamiento crossfade."""

    position: int
    track_id: int
    title: str
    artist: str
    start_s: float
    start_timestamp: str
    duration_s: float
    crossfade_in_s: float
    gain_db: float
    bpm: float | None
    camelot_code: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "position": self.position,
            "track_id": self.track_id,
            "title": self.title,
            "artist": self.artist,
            "start_s": round(self.start_s, 3),
            "start_timestamp": self.start_timestamp,
            "duration_s": round(self.duration_s, 3),
            "crossfade_in_s": round(self.crossfade_in_s, 3),
            "gain_db": round(self.gain_db, 3),
            "bpm": self.bpm,
            "camelot_code": self.camelot_code,
        }


@dataclass(frozen=True)
class MixExportResult:
    """Resultado completo de exportación offline de mezcla."""

    audio_path: Path
    tracklist_txt_path: Path
    cue_path: Path
    format: str
    requested_crossfade_s: float
    effective_crossfades_s: tuple[float, ...]
    total_duration_s: float
    tracks: tuple[MixTrackCueEntry, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "audio_path": str(self.audio_path),
            "audio_filename": self.audio_path.name,
            "tracklist_txt_path": str(self.tracklist_txt_path),
            "tracklist_txt_filename": self.tracklist_txt_path.name,
            "cue_path": str(self.cue_path),
            "cue_filename": self.cue_path.name,
            "format": self.format,
            "requested_crossfade_s": round(self.requested_crossfade_s, 3),
            "effective_crossfades_s": [round(x, 3) for x in self.effective_crossfades_s],
            "total_duration_s": round(self.total_duration_s, 3),
            "total_duration_formatted": format_timestamp(self.total_duration_s),
            "tracks": [t.to_dict() for t in self.tracks],
        }


def ensure_ffmpeg_available() -> str:
    """Valida que ffmpeg esté en PATH y devuelve su ruta ejecutable."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError(
            "ffmpeg no está instalado o no se encuentra en PATH. "
            "Instala ffmpeg y verifica ejecutando 'ffmpeg -version'."
        )
    return ffmpeg_bin


def format_timestamp(seconds: float) -> str:
    """Formatea segundos en MM:SS o HH:MM:SS."""
    total = max(0, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def format_cue_timestamp(seconds: float) -> str:
    """Formatea segundos en MM:SS:FF (75 frames/s estándar CUE)."""
    clamped = max(0.0, float(seconds))
    total_frames = int(round(clamped * 75.0))
    total_secs, frames = divmod(total_frames, 75)
    minutes, secs = divmod(total_secs, 60)
    return f"{minutes:02d}:{secs:02d}:{frames:02d}"


def probe_audio_duration_s(file_path: Path, fallback_ms: int | None = None) -> float:
    """Obtiene la duración real en segundos usando ffprobe, con respaldo seguro de metadatos."""
    ffprobe_bin = shutil.which("ffprobe")
    if ffprobe_bin and file_path.is_file():
        proc = subprocess.run(
            [
                ffprobe_bin,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                str(file_path),
            ],
            capture_output=True,
            check=False,
        )
        if proc.returncode == 0:
            try:
                data = json.loads(proc.stdout.decode("utf-8", errors="replace"))
                raw_dur = float((data.get("format") or {}).get("duration") or 0.0)
                if raw_dur > 0.0:
                    return raw_dur
            except (ValueError, TypeError, json.JSONDecodeError):
                pass
    if fallback_ms is not None and fallback_ms > 0:
        return float(fallback_ms) / 1000.0
    raise RuntimeError(f"No se pudo determinar la duración del archivo de audio: {file_path}")


def compute_safe_crossfades(
    durations_s: Sequence[float],
    requested_crossfade_s: float,
) -> list[float]:
    """Recorta automáticamente crossfades en pistas cortas para que acrossfade nunca falle."""
    if len(durations_s) <= 1:
        return []

    req = max(0.0, float(requested_crossfade_s))
    effective: list[float] = []
    accum_dur = float(durations_s[0])

    for i in range(len(durations_s) - 1):
        dur_a = max(0.0, float(durations_s[i]))
        dur_b = max(0.0, float(durations_s[i + 1]))

        max_pair = min(
            max(0.0, (dur_a - 0.5) / 2.0),
            max(0.0, (dur_b - 0.5) / 2.0),
            max(0.0, accum_dur - 0.25),
        )
        cf = min(req, max_pair)
        cf = math.floor(cf * 1000.0) / 1000.0
        if cf < 0.05:
            cf = 0.0

        effective.append(cf)
        accum_dur = max(0.0, accum_dur + dur_b - cf)

    return effective


def compute_track_start_timestamps(
    durations_s: Sequence[float],
    effective_crossfades_s: Sequence[float],
) -> list[float]:
    """Calcula el instante exacto de entrada (segundos) de cada pista en la mezcla final."""
    if not durations_s:
        return []
    starts: list[float] = [0.0]
    for i in range(1, len(durations_s)):
        cf = effective_crossfades_s[i - 1] if (i - 1) < len(effective_crossfades_s) else 0.0
        starts.append(max(0.0, starts[-1] + float(durations_s[i - 1]) - float(cf)))
    return starts


def build_ffmpeg_filter_complex(
    gain_dbs: Sequence[float],
    effective_crossfades_s: Sequence[float],
) -> tuple[str, str]:
    """Construye el grafo filter_complex de ffmpeg con compensación de ganancia y acrossfade."""
    if not gain_dbs:
        raise ValueError("Se requiere al menos una pista para construir el filtro ffmpeg.")

    stages: list[str] = []
    for idx, gain_db in enumerate(gain_dbs):
        chain = [
            "aresample=48000",
            "aformat=sample_rates=48000:channel_layouts=stereo",
            "asetpts=PTS-STARTPTS",
        ]
        if abs(float(gain_db)) > 1e-4:
            chain.append(f"volume={float(gain_db):.2f}dB")
        stages.append(f"[{idx}:a]{','.join(chain)}[s{idx}]")

    if len(gain_dbs) == 1:
        return ";".join(stages), "[s0]"

    current_label = "[s0]"
    for idx in range(1, len(gain_dbs)):
        cf = float(effective_crossfades_s[idx - 1])
        out_label = f"[m{idx}]"
        if cf > 0.0:
            stages.append(
                f"{current_label}[s{idx}]acrossfade=d={cf:.3f}:c1=qsin:c2=qsin{out_label}"
            )
        else:
            stages.append(f"{current_label}[s{idx}]concat=n=2:v=0:a=1{out_label}")
        current_label = out_label

    return ";".join(stages), current_label


def write_tracklist_files(
    audio_out_path: Path,
    entries: Sequence[MixTrackCueEntry],
    effective_crossfades_s: Sequence[float],
    total_duration_s: float,
    fmt: str,
) -> tuple[Path, Path]:
    """Genera los archivos hermanos .txt y .cue con timestamps exactos de entrada."""
    txt_path = audio_out_path.with_suffix(".txt")
    cue_path = audio_out_path.with_suffix(".cue")

    lines: list[str] = [
        f"DJUTA Mix Tracklist ({fmt.upper()})",
        f"Archivo: {audio_out_path.name}",
        f"Duración total estimada: {format_timestamp(total_duration_s)} ({total_duration_s:.2f}s)",
        f"Pistas: {len(entries)}",
        "",
    ]
    for idx, item in enumerate(entries):
        meta_bits: list[str] = []
        if item.bpm is not None:
            meta_bits.append(f"{int(round(item.bpm))} BPM")
        if item.camelot_code:
            meta_bits.append(item.camelot_code)
        if abs(item.gain_db) > 0.01:
            meta_bits.append(f"{item.gain_db:+.2f} dB")
        meta_str = f" [{' · '.join(meta_bits)}]" if meta_bits else ""
        cf_note = ""
        if idx > 0:
            cf_val = effective_crossfades_s[idx - 1]
            cf_note = f" (crossfade in {cf_val:.2f}s)"
        lines.append(
            f"{item.position:02d}. [{item.start_timestamp}] {item.artist} - {item.title}{meta_str}{cf_note}"
        )

    txt_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    cue_lines: list[str] = [
        'TITLE "DJUTA Auto-DJ Mix"',
        f'FILE "{audio_out_path.name}" {fmt.upper()}',
    ]
    for item in entries:
        safe_title = item.title.replace('"', "'")
        safe_artist = item.artist.replace('"', "'")
        cue_lines.extend(
            [
                f"  TRACK {item.position:02d} AUDIO",
                f'    TITLE "{safe_title}"',
                f'    PERFORMER "{safe_artist}"',
                f"    INDEX 01 {format_cue_timestamp(item.start_s)}",
            ]
        )
    cue_path.write_text("\n".join(cue_lines) + "\n", encoding="utf-8")
    return txt_path, cue_path


def _hydrate_entry_from_track_dict(
    track: dict[str, Any],
    *,
    media_root: Path,
) -> MixTrackEntry:
    audio = track.get("audio")
    if not isinstance(audio, dict) or not audio.get("relative_posix_path"):
        raise LookupError(f"La pista track_id={track.get('track_id')} no tiene audio disponible.")

    safe_audio_path = resolve_safe_subpath(
        media_root,
        str(audio["relative_posix_path"]),
        allow_nested=True,
        allowed_extensions=ALLOWED_INPUT_AUDIO_EXTENSIONS,
    )
    if not safe_audio_path.is_file():
        raise FileNotFoundError(f"Archivo de audio no encontrado en disco: {safe_audio_path}")

    gain_spec = compute_effective_gain(
        codec=str(audio.get("codec") or ""),
        r128_track_gain_db=audio.get("r128_track_gain_db"),
        replaygain_track_gain_db=audio.get("replaygain_track_gain_db"),
        normalized_gain_db=audio.get("normalized_gain_db"),
        replaygain_track_peak=audio.get("replaygain_track_peak"),
        eq_preamp_db=0.0,
        prevent_clipping=True,
    )
    dur_ms = audio.get("duration_ms") or track.get("duration_ms")
    duration_s = probe_audio_duration_s(
        safe_audio_path,
        fallback_ms=int(dur_ms) if dur_ms is not None else None,
    )
    feats = track.get("audio_features") or {}
    return MixTrackEntry(
        track_id=int(track["track_id"]),
        audio_file_id=int(audio["audio_file_id"]),
        title=str(track.get("title") or "Sin título"),
        artist=str(track.get("primary_artist") or "Unknown Artist"),
        file_path=safe_audio_path,
        duration_s=duration_s,
        gain_db=float(gain_spec.applied_gain_db),
        bpm=float(feats["bpm"]) if feats.get("bpm") is not None else None,
        camelot_code=str(feats["camelot_code"]) if feats.get("camelot_code") else None,
    )


def resolve_mix_entries_from_db(
    con: sqlite3.Connection,
    *,
    media_root: Path,
    track_ids: Sequence[int] | None = None,
    seed_track_id: int | None = None,
    count: int = 5,
    mode: DjMode = "autodj",
    crossfade_s: float = 10.0,
    prefer_tier: str = "flac_archive",
) -> list[MixTrackEntry]:
    """Resuelve las pistas ordenadas desde SQLite y calcula ganancia/duración antes de cerrar BD."""
    active_eq = get_active_eq_profile(con)
    selected_tracks: list[dict[str, Any]] = []

    if track_ids:
        for tid in track_ids:
            detail = repository.get_track_detail(
                con,
                int(tid),
                active_eq=active_eq,
                prefer_tier=prefer_tier,
            )
            if detail is None:
                raise LookupError(f"Track no encontrado: track_id={tid}")
            selected_tracks.append(detail)
    else:
        plan = build_dj_plan(
            con,
            seed_track_id=seed_track_id,
            count=count,
            mode=mode,
            crossfade_s=crossfade_s,
            prefer_tier=prefer_tier,
            active_eq=active_eq,
        )
        selected_tracks = list(plan.tracks)

    if not selected_tracks:
        raise LookupError("No se seleccionaron pistas para exportar la mezcla.")

    return [_hydrate_entry_from_track_dict(t, media_root=media_root) for t in selected_tracks]


def export_mix_entries(
    entries: Sequence[MixTrackEntry],
    output_path: Path,
    *,
    crossfade_s: float = 10.0,
    fmt: str = "opus",
) -> MixExportResult:
    """Ejecuta ffmpeg offline sobre entradas resueltas y escribe el tracklist .txt/.cue."""
    if not entries:
        raise ValueError("Se requiere al menos una pista para exportar.")

    norm_fmt = fmt.strip().lower()
    if norm_fmt not in SUPPORTED_EXPORT_FORMATS:
        raise ValueError(
            f"Formato no soportado '{fmt}'. Usa uno de: {', '.join(sorted(SUPPORTED_EXPORT_FORMATS))}."
        )

    ffmpeg_bin = ensure_ffmpeg_available()
    expected_ext, codec_args = SUPPORTED_EXPORT_FORMATS[norm_fmt]

    resolved_out = output_path
    if resolved_out.suffix.lower() != expected_ext:
        resolved_out = resolved_out.with_suffix(expected_ext)
    resolved_out.parent.mkdir(parents=True, exist_ok=True)

    durations_s = [max(0.1, float(e.duration_s)) for e in entries]
    gain_dbs = [float(e.gain_db) for e in entries]
    effective_cfs = compute_safe_crossfades(durations_s, crossfade_s)
    starts_s = compute_track_start_timestamps(durations_s, effective_cfs)
    total_duration_s = max(0.0, starts_s[-1] + durations_s[-1])

    filter_complex, final_map = build_ffmpeg_filter_complex(gain_dbs, effective_cfs)

    cmd: list[str] = [ffmpeg_bin, "-v", "error", "-y"]
    for entry in entries:
        cmd.extend(["-i", str(entry.file_path)])
    cmd.extend(
        [
            "-filter_complex",
            filter_complex,
            "-map",
            final_map,
            *codec_args,
            str(resolved_out),
        ]
    )

    proc = subprocess.run(cmd, capture_output=True, check=False)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg falló al exportar la mezcla (código {proc.returncode}): {err}")

    cue_entries: list[MixTrackCueEntry] = []
    for idx, entry in enumerate(entries):
        cf_in = effective_cfs[idx - 1] if idx > 0 else 0.0
        cue_entries.append(
            MixTrackCueEntry(
                position=idx + 1,
                track_id=entry.track_id,
                title=entry.title,
                artist=entry.artist,
                start_s=starts_s[idx],
                start_timestamp=format_timestamp(starts_s[idx]),
                duration_s=durations_s[idx],
                crossfade_in_s=cf_in,
                gain_db=entry.gain_db,
                bpm=entry.bpm,
                camelot_code=entry.camelot_code,
            )
        )

    txt_path, cue_path = write_tracklist_files(
        resolved_out,
        cue_entries,
        effective_cfs,
        total_duration_s,
        norm_fmt,
    )

    return MixExportResult(
        audio_path=resolved_out,
        tracklist_txt_path=txt_path,
        cue_path=cue_path,
        format=norm_fmt,
        requested_crossfade_s=float(crossfade_s),
        effective_crossfades_s=tuple(effective_cfs),
        total_duration_s=total_duration_s,
        tracks=tuple(cue_entries),
    )


def export_mix_from_db(
    con: sqlite3.Connection,
    *,
    media_root: Path,
    output_path: Path,
    track_ids: Sequence[int] | None = None,
    seed_track_id: int | None = None,
    count: int = 5,
    mode: DjMode = "autodj",
    crossfade_s: float = 10.0,
    fmt: str = "opus",
    prefer_tier: str = "flac_archive",
) -> MixExportResult:
    """Resuelve pistas desde SQLite y ejecuta la exportación offline con ffmpeg."""
    ensure_ffmpeg_available()
    entries = resolve_mix_entries_from_db(
        con,
        media_root=media_root,
        track_ids=track_ids,
        seed_track_id=seed_track_id,
        count=count,
        mode=mode,
        crossfade_s=crossfade_s,
        prefer_tier=prefer_tier,
    )
    return export_mix_entries(
        entries,
        output_path,
        crossfade_s=crossfade_s,
        fmt=fmt,
    )
