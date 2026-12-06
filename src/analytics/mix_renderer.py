"""Motor de renderizado DSP en CPU y gestor de trabajos en segundo plano para Setlists (Fase 5C)."""

from __future__ import annotations

import math
import re
import shutil
import sqlite3
import subprocess
import threading
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

import numpy as np
import soundfile as sf

from src.analytics.mix_engine import (
    DEFAULT_BARS_FALLBACK_SEC,
    bars_to_seconds,
    get_transition_curve_presets,
    parse_transition_curve,
)
from src.core.config import DjutaConfig
from src.core.db import open_db
from src.player.audio_engine import compute_effective_gain
from src.web.security import resolve_safe_subpath

TARGET_SAMPLE_RATE = 44100
TARGET_CHANNELS = 2
SOFT_LIMIT_CEILING = float(10.0 ** (-0.5 / 20.0))  # -0.5 dBFS (~0.94406)
BASS_CUTOFF_HZ = 200.0
VALID_EXPORT_FORMATS: frozenset[str] = frozenset({"wav", "flac", "mp3"})

try:
    from scipy.signal import lfilter as _scipy_lfilter  # type: ignore[import-untyped]
except Exception:
    _scipy_lfilter = None


def sanitize_export_stem(name: str | None) -> str:
    """Convierte el nombre del set en un prefijo seguro para nombres de archivo."""
    raw = str(name or "").strip()
    if not raw:
        return "djuta_set"
    normalized = unicodedata.normalize("NFKD", raw)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", ascii_text).strip("_").lower()
    if not cleaned:
        return "djuta_set"
    return cleaned[:64]


def ensure_ffmpeg_for_format(fmt: str) -> str | None:
    """Valida el formato y asegura ffmpeg para flac/mp3."""
    clean_fmt = str(fmt or "").strip().lower()
    if clean_fmt not in VALID_EXPORT_FORMATS:
        raise ValueError(f"Formato de exportación inválido: '{fmt}'. Usa wav, flac o mp3.")
    if clean_fmt == "wav":
        return None
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError(
            f"ffmpeg no está disponible en el entorno para exportar en formato {clean_fmt.upper()}."
        )
    return ffmpeg_bin


def _normalize_channels_and_rate(
    data: np.ndarray,
    src_sr: int,
    target_sr: int = TARGET_SAMPLE_RATE,
) -> np.ndarray:
    arr = np.asarray(data, dtype=np.float32)
    if arr.ndim == 1:
        arr = np.column_stack((arr, arr))
    elif arr.shape[1] == 1:
        arr = np.repeat(arr, 2, axis=1)
    elif arr.shape[1] > 2:
        arr = arr[:, :2]

    arr = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32, copy=False)
    if src_sr <= 0 or arr.shape[0] == 0:
        return np.zeros((0, TARGET_CHANNELS), dtype=np.float32)

    if int(src_sr) == int(target_sr):
        return arr

    src_len = int(arr.shape[0])
    dst_len = max(1, int(round(src_len * float(target_sr) / float(src_sr))))
    x_old = np.linspace(0.0, 1.0, src_len, endpoint=False, dtype=np.float64)
    x_new = np.linspace(0.0, 1.0, dst_len, endpoint=False, dtype=np.float64)
    left = np.interp(x_new, x_old, arr[:, 0].astype(np.float64))
    right = np.interp(x_new, x_old, arr[:, 1].astype(np.float64))
    return np.column_stack((left, right)).astype(np.float32)


def _decode_with_ffmpeg(audio_path: Path, target_sr: int = TARGET_SAMPLE_RATE) -> np.ndarray:
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg no disponible para decodificación de respaldo.")
    cmd = [
        ffmpeg_bin,
        "-v",
        "error",
        "-i",
        str(audio_path),
        "-vn",
        "-ac",
        str(TARGET_CHANNELS),
        "-ar",
        str(int(target_sr)),
        "-f",
        "f32le",
        "pipe:1",
    ]
    proc = subprocess.run(cmd, capture_output=True, check=False)
    if proc.returncode != 0 or not proc.stdout:
        stderr = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg no pudo decodificar {audio_path.name}: {stderr or 'sin salida'}")

    raw = np.frombuffer(proc.stdout, dtype=np.float32)
    frames = raw.size // TARGET_CHANNELS
    if frames <= 0:
        raise ValueError(f"Audio vacío tras decodificar {audio_path.name}")
    stereo = raw[: frames * TARGET_CHANNELS].reshape(frames, TARGET_CHANNELS)
    return np.nan_to_num(stereo, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)


def decode_audio_stereo_f32(
    audio_path: Path,
    target_sr: int = TARGET_SAMPLE_RATE,
) -> np.ndarray:
    """Decodifica un archivo de audio a float32 estéreo (44100 Hz) usando soundfile con fallback a ffmpeg."""
    if not audio_path.is_file():
        raise FileNotFoundError(f"Archivo de audio no encontrado: {audio_path}")

    try:
        data, src_sr = sf.read(str(audio_path), dtype="float32", always_2d=True)
        stereo = _normalize_channels_and_rate(data, int(src_sr), target_sr=target_sr)
        if stereo.shape[0] > 0:
            return stereo
    except Exception:
        pass

    return _decode_with_ffmpeg(audio_path, target_sr=target_sr)


def evaluate_curve_samples(
    curve: list[list[float]] | None,
    preset_name: str | None,
    num_samples: int,
    lane: str,
) -> np.ndarray:
    """Interpola muestra a muestra una curva normalizada [[t, gain], ...] en [0.0, 1.0]."""
    n = max(0, int(num_samples))
    if n == 0:
        return np.zeros(0, dtype=np.float32)

    pts = curve if (isinstance(curve, list) and len(curve) >= 2) else None
    if pts is None:
        presets = get_transition_curve_presets()
        spec = presets.get(str(preset_name or "equal_power")) or presets["equal_power"]
        lane_key = "deck_a" if lane == "A" else "deck_b"
        pts = spec[lane_key]

    ordered = sorted(
        [(max(0.0, min(1.0, float(p[0]))), max(0.0, min(1.0, float(p[1])))) for p in pts],
        key=lambda pair: pair[0],
    )
    xs = np.array([p[0] for p in ordered], dtype=np.float64)
    ys = np.array([p[1] for p in ordered], dtype=np.float64)
    grid = np.linspace(0.0, 1.0, n, endpoint=True, dtype=np.float64)
    vals = np.interp(grid, xs, ys)
    return np.clip(vals, 0.0, 1.0).astype(np.float32)


def lowpass_bass_stereo(
    audio: np.ndarray,
    sr: int = TARGET_SAMPLE_RATE,
    cutoff_hz: float = BASS_CUTOFF_HZ,
) -> np.ndarray:
    """Filtro paso-bajo de primer orden (media exponencial) para separar graves (< ~200 Hz) en CPU."""
    if audio.shape[0] == 0:
        return audio.astype(np.float32, copy=False)

    alpha = 1.0 - math.exp(-2.0 * math.pi * float(cutoff_hz) / float(max(1, sr)))
    alpha = max(1e-4, min(0.99, alpha))

    if _scipy_lfilter is not None:
        filtered = _scipy_lfilter([alpha], [1.0, -(1.0 - alpha)], audio.astype(np.float64), axis=0)
        return np.nan_to_num(filtered, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)

    # Fallback puro en numpy mediante respuesta impulsional exponencial causal truncada
    kernel_len = min(512, max(64, int(round(sr / max(1.0, cutoff_hz) * 1.5))))
    idx = np.arange(kernel_len, dtype=np.float64)
    kernel = alpha * ((1.0 - alpha) ** idx)
    kernel /= max(1e-12, float(np.sum(kernel)))

    n_frames = int(audio.shape[0])
    out = np.empty_like(audio, dtype=np.float32)
    for ch in range(audio.shape[1]):
        conv = np.convolve(audio[:, ch].astype(np.float64), kernel, mode="full")[:n_frames]
        out[:, ch] = conv.astype(np.float32)
    return np.nan_to_num(out, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)


def apply_soft_limiter(
    audio: np.ndarray,
    ceiling: float = SOFT_LIMIT_CEILING,
) -> np.ndarray:
    """Limitador suave basado en tanh con techo seguro (-0.5 dBFS) y limpieza de NaN/Inf."""
    if audio.size == 0:
        return audio.astype(np.float32, copy=False)

    clean = np.nan_to_num(audio.astype(np.float64), nan=0.0, posinf=0.0, neginf=0.0)
    knee = 0.80 * float(ceiling)
    headroom = max(1e-6, float(ceiling) - knee)

    abs_x = np.abs(clean)
    over = abs_x > knee
    if np.any(over):
        excess = (abs_x[over] - knee) / headroom
        compressed = knee + headroom * np.tanh(excess)
        clean[over] = np.sign(clean[over]) * compressed

    limited = np.clip(clean, -float(ceiling), float(ceiling))
    return limited.astype(np.float32)


def mix_overlap_window(
    seg_a: np.ndarray,
    seg_b: np.ndarray,
    *,
    curve_a: list[list[float]] | None,
    curve_b: list[list[float]] | None,
    preset_name: str | None,
    bass_swap: bool,
    sr: int = TARGET_SAMPLE_RATE,
) -> np.ndarray:
    """Combina un segmento de solapamiento usando curvas reales A/B y Bass Swap opcional."""
    n = min(int(seg_a.shape[0]), int(seg_b.shape[0]))
    if n <= 0:
        return np.zeros((0, TARGET_CHANNELS), dtype=np.float32)

    a = seg_a[:n]
    b = seg_b[:n]
    gain_a = evaluate_curve_samples(curve_a, preset_name, n, "A")
    gain_b = evaluate_curve_samples(curve_b, preset_name, n, "B")

    if not bass_swap:
        mixed = a * gain_a[:, None] + b * gain_b[:, None]
        return np.nan_to_num(mixed, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)

    low_a = lowpass_bass_stereo(a, sr=sr, cutoff_hz=BASS_CUTOFF_HZ)
    high_a = a - low_a
    low_b = lowpass_bass_stereo(b, sr=sr, cutoff_hz=BASS_CUTOFF_HZ)
    high_b = b - low_b

    t = np.linspace(0.0, 1.0, n, endpoint=True, dtype=np.float64)
    cut_a = np.clip((t - 0.15) / 0.55, 0.0, 1.0)
    lift_b = np.clip((t - 0.30) / 0.55, 0.0, 1.0)
    bass_gain_a = (10.0 ** ((-18.0 * cut_a) / 20.0)).astype(np.float32)
    bass_gain_b = (10.0 ** ((-18.0 * (1.0 - lift_b)) / 20.0)).astype(np.float32)

    out_a = (high_a + low_a * bass_gain_a[:, None]) * gain_a[:, None]
    out_b = (high_b + low_b * bass_gain_b[:, None]) * gain_b[:, None]
    mixed = out_a + out_b
    return np.nan_to_num(mixed, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)


def _unique_export_path(output_dir: Path, stem: str, fmt: str) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    candidate = output_dir / f"{stem}_{ts}.{fmt}"
    counter = 1
    while candidate.exists():
        counter += 1
        candidate = output_dir / f"{stem}_{ts}_{counter}.{fmt}"
    return candidate


def _encode_output_file(
    samples: np.ndarray,
    out_path: Path,
    *,
    fmt: str,
    sr: int = TARGET_SAMPLE_RATE,
) -> Path:
    clean_fmt = str(fmt).strip().lower()
    if clean_fmt == "wav":
        sf.write(str(out_path), samples, int(sr), subtype="PCM_16")
        return out_path

    ffmpeg_bin = ensure_ffmpeg_for_format(clean_fmt)
    assert ffmpeg_bin is not None
    tmp_wav = out_path.with_suffix(".tmp_render.wav")
    try:
        sf.write(str(tmp_wav), samples, int(sr), subtype="FLOAT")
        if clean_fmt == "flac":
            cmd = [
                ffmpeg_bin,
                "-v",
                "error",
                "-y",
                "-i",
                str(tmp_wav),
                "-c:a",
                "flac",
                "-compression_level",
                "5",
                str(out_path),
            ]
        else:  # mp3 320k
            cmd = [
                ffmpeg_bin,
                "-v",
                "error",
                "-y",
                "-i",
                str(tmp_wav),
                "-c:a",
                "libmp3lame",
                "-b:a",
                "320k",
                str(out_path),
            ]
        proc = subprocess.run(cmd, capture_output=True, check=False)
        if proc.returncode != 0:
            stderr = proc.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"Error codificando {clean_fmt.upper()} con ffmpeg: {stderr}")
        return out_path
    finally:
        if tmp_wav.exists():
            try:
                tmp_wav.unlink()
            except OSError:
                pass


def render_setlist_tracks(
    entries: Sequence[dict[str, Any]],
    output_dir: Path,
    *,
    set_name: str = "djuta_set",
    fmt: str = "wav",
    default_overlap_bars: int = 4,
    default_preset: str = "equal_power",
    default_bass_swap: bool = False,
    sr: int = TARGET_SAMPLE_RATE,
    progress_callback: Callable[[int, str], None] | None = None,
) -> dict[str, Any]:
    """Renderiza en CPU una secuencia de pistas con curvas visuales, Bass Swap y -18 LUFS."""
    clean_fmt = str(fmt or "wav").strip().lower()
    ensure_ffmpeg_for_format(clean_fmt)

    if not entries:
        raise ValueError("El setlist no contiene pistas para renderizar.")

    def _notify(pct: int, step: str) -> None:
        if progress_callback is not None:
            progress_callback(max(0, min(100, int(pct))), step)

    total_tracks = len(entries)
    decoded_buffers: list[np.ndarray] = []

    for idx, entry in enumerate(entries):
        title = str(entry.get("title") or f"Pista {idx + 1}")
        _notify(5 + int((idx / max(1, total_tracks)) * 50), f"Decodificando {idx + 1}/{total_tracks}: {title}")
        audio_path = Path(entry["audio_path"])
        buf = decode_audio_stereo_f32(audio_path, target_sr=sr)
        gain_db = float(entry.get("gain_db") or 0.0)
        if math.isfinite(gain_db) and abs(gain_db) > 1e-4:
            lin = float(10.0 ** (gain_db / 20.0))
            buf = (buf * lin).astype(np.float32)
        decoded_buffers.append(buf)

    chunks: list[np.ndarray] = []
    cursor_sample = 0

    for idx in range(total_tracks - 1):
        entry_a = entries[idx]
        entry_b = entries[idx + 1]
        buf_a = decoded_buffers[idx]
        buf_b = decoded_buffers[idx + 1]
        len_a = int(buf_a.shape[0])
        len_b = int(buf_b.shape[0])

        _notify(
            55 + int((idx / max(1, total_tracks - 1)) * 28),
            f"Mezclando enlace {idx + 1} → {idx + 2}",
        )

        raw_xfade = entry_a.get("crossfade_sec")
        if raw_xfade is not None:
            desired_xfade_sec = max(0.0, float(raw_xfade))
        else:
            bars = entry_a.get("overlap_bars")
            use_bars = int(bars) if bars is not None else int(default_overlap_bars or 4)
            if use_bars <= 0:
                desired_xfade_sec = DEFAULT_BARS_FALLBACK_SEC
            else:
                desired_xfade_sec = bars_to_seconds(entry_a.get("bpm"), use_bars)

        raw_in = entry_a.get("in_point_sec")
        in_sec = max(0.0, float(raw_in)) if raw_in is not None else 0.0
        in_sample = min(max(0, len_b - 1), int(round(in_sec * sr))) if len_b > 0 else 0

        raw_out = entry_a.get("out_point_sec")
        if raw_out is not None:
            out_sample = int(round(max(0.0, float(raw_out)) * sr))
            out_sample = max(cursor_sample, min(len_a, out_sample))
        else:
            xfade_est = int(round(desired_xfade_sec * sr))
            out_sample = max(cursor_sample, len_a - xfade_est)

        max_avail_a = max(0, len_a - out_sample)
        max_avail_b = max(0, len_b - in_sample)
        xfade_samples = min(int(round(desired_xfade_sec * sr)), max_avail_a, max_avail_b)

        if out_sample > cursor_sample:
            chunks.append(buf_a[cursor_sample:out_sample])

        if xfade_samples > 0:
            seg_a = buf_a[out_sample : out_sample + xfade_samples]
            seg_b = buf_b[in_sample : in_sample + xfade_samples]
            preset_name = str(entry_a.get("transition_preset") or default_preset or "equal_power")
            bass_flag = (
                bool(entry_a.get("bass_swap"))
                if entry_a.get("bass_swap") is not None
                else bool(default_bass_swap)
            )
            mixed_seg = mix_overlap_window(
                seg_a,
                seg_b,
                curve_a=entry_a.get("deck_a_curve"),
                curve_b=entry_a.get("deck_b_curve"),
                preset_name=preset_name,
                bass_swap=bass_flag,
                sr=sr,
            )
            chunks.append(mixed_seg)

        cursor_sample = min(len_b, in_sample + xfade_samples)

    last_buf = decoded_buffers[-1]
    if cursor_sample < int(last_buf.shape[0]):
        chunks.append(last_buf[cursor_sample:])

    _notify(86, "Aplicando limitador suave (-0.5 dBFS)…")
    if chunks:
        full_mix = np.concatenate(chunks, axis=0)
    else:
        full_mix = np.zeros((0, TARGET_CHANNELS), dtype=np.float32)

    limited_mix = apply_soft_limiter(full_mix, ceiling=SOFT_LIMIT_CEILING)

    _notify(92, f"Codificando archivo {clean_fmt.upper()}…")
    stem = sanitize_export_stem(set_name)
    out_path = _unique_export_path(output_dir, stem, clean_fmt)
    _encode_output_file(limited_mix, out_path, fmt=clean_fmt, sr=sr)

    duration_sec = round(float(limited_mix.shape[0]) / float(sr), 3)
    file_size = int(out_path.stat().st_size) if out_path.is_file() else 0
    _notify(100, "Exportación completada")

    return {
        "output_path": str(out_path),
        "filename": out_path.name,
        "format": clean_fmt,
        "duration_sec": duration_sec,
        "sample_rate": int(sr),
        "channels": TARGET_CHANNELS,
        "track_count": total_tracks,
        "file_size_bytes": file_size,
    }


def _load_set_entries_from_db(
    con: sqlite3.Connection,
    *,
    set_id: int,
    media_root: Path,
    prefer_tier: str = "flac_archive",
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    set_row = con.execute(
        """
        SELECT set_id, name, default_overlap_bars, default_preset, default_bass_swap
        FROM mix_sets
        WHERE set_id = ?
        LIMIT 1;
        """,
        (int(set_id),),
    ).fetchone()
    if set_row is None:
        raise LookupError(f"Setlist no encontrado: set_id={set_id}")

    item_rows = con.execute(
        """
        SELECT
            msi.item_id, msi.position, msi.track_id, msi.transition_id,
            msi.out_point_sec, msi.in_point_sec, msi.crossfade_sec,
            msi.overlap_bars, msi.transition_preset,
            msi.deck_a_curve_json, msi.deck_b_curve_json,
            msi.bass_swap, msi.bpm_sync,
            t.canonical_title,
            taf.bpm
        FROM mix_set_items msi
        JOIN tracks t ON t.track_id = msi.track_id
        LEFT JOIN track_audio_features taf ON taf.track_id = msi.track_id
        WHERE msi.set_id = ?
        ORDER BY msi.position ASC, msi.item_id ASC;
        """,
        (int(set_id),),
    ).fetchall()

    if not item_rows:
        raise ValueError(f"El setlist {set_id} no tiene pistas.")

    tier_priority = 0 if prefer_tier == "flac_archive" else 1
    entries: list[dict[str, Any]] = []
    for row in item_rows:
        tid = int(row["track_id"])
        af_row = con.execute(
            """
            SELECT *
            FROM audio_files
            WHERE track_id = ? AND is_available = 1
            ORDER BY
                CASE
                    WHEN ? = 0 AND storage_tier = 'flac_archive' THEN 0
                    WHEN ? = 1 AND storage_tier = 'opus_daily' THEN 0
                    ELSE 1
                END ASC,
                CASE codec
                    WHEN 'flac' THEN 0
                    WHEN 'opus' THEN 1
                    WHEN 'wav' THEN 2
                    WHEN 'aac' THEN 3
                    WHEN 'vorbis' THEN 4
                    ELSE 5
                END ASC,
                audio_file_id ASC
            LIMIT 1;
            """,
            (tid, tier_priority, tier_priority),
        ).fetchone()
        if af_row is None:
            raise FileNotFoundError(
                f"La pista '{row['canonical_title']}' (track_id={tid}) no tiene archivo de audio disponible."
            )

        audio_path = resolve_safe_subpath(
            media_root,
            str(af_row["relative_posix_path"]),
            allow_nested=True,
        )
        if not audio_path.is_file():
            raise FileNotFoundError(f"Archivo de audio faltante en disco: {audio_path}")

        gain_spec = compute_effective_gain(
            codec=str(af_row["codec"]),
            r128_track_gain_db=af_row["r128_track_gain_db"],
            replaygain_track_gain_db=af_row["replaygain_track_gain_db"],
            normalized_gain_db=af_row["normalized_gain_db"],
            replaygain_track_peak=af_row["replaygain_track_peak"],
            lufs_integrated=af_row["lufs_integrated"],
            peak_db=af_row["peak_db"],
            loudness_method=af_row["loudness_method"],
            eq_preamp_db=0.0,
            prevent_clipping=True,
        )

        entries.append(
            {
                "item_id": int(row["item_id"]),
                "position": int(row["position"]),
                "track_id": tid,
                "title": str(row["canonical_title"]),
                "audio_path": audio_path,
                "gain_db": float(gain_spec.applied_gain_db),
                "bpm": float(row["bpm"]) if row["bpm"] is not None else None,
                "out_point_sec": float(row["out_point_sec"]) if row["out_point_sec"] is not None else None,
                "in_point_sec": float(row["in_point_sec"]) if row["in_point_sec"] is not None else None,
                "crossfade_sec": float(row["crossfade_sec"]) if row["crossfade_sec"] is not None else None,
                "overlap_bars": int(row["overlap_bars"]) if row["overlap_bars"] is not None else None,
                "transition_preset": row["transition_preset"],
                "deck_a_curve": parse_transition_curve(row["deck_a_curve_json"]),
                "deck_b_curve": parse_transition_curve(row["deck_b_curve_json"]),
                "bass_swap": bool(int(row["bass_swap"])) if row["bass_swap"] is not None else None,
            }
        )

    set_meta = {
        "set_id": int(set_row["set_id"]),
        "name": str(set_row["name"]),
        "default_overlap_bars": int(set_row["default_overlap_bars"]),
        "default_preset": str(set_row["default_preset"]),
        "default_bass_swap": bool(int(set_row["default_bass_swap"])),
    }
    return set_meta, entries


def render_mix_set_from_db(
    con: sqlite3.Connection,
    *,
    set_id: int,
    media_root: Path,
    output_dir: Path,
    fmt: str = "wav",
    prefer_tier: str = "flac_archive",
    progress_callback: Callable[[int, str], None] | None = None,
) -> dict[str, Any]:
    """Carga un setlist desde SQLite y ejecuta el renderizado completo en CPU."""
    set_meta, entries = _load_set_entries_from_db(
        con,
        set_id=set_id,
        media_root=media_root,
        prefer_tier=prefer_tier,
    )
    result = render_setlist_tracks(
        entries,
        output_dir,
        set_name=set_meta["name"],
        fmt=fmt,
        default_overlap_bars=set_meta["default_overlap_bars"],
        default_preset=set_meta["default_preset"],
        default_bass_swap=set_meta["default_bass_swap"],
        progress_callback=progress_callback,
    )
    result["set_id"] = set_meta["set_id"]
    result["set_name"] = set_meta["name"]
    return result


class MixExportJobManager:
    """Gestor en memoria de trabajos asíncronos de exportación de setlists."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, dict[str, Any]] = {}

    def _update_job(self, job_id: str, **fields: Any) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job.update(fields)

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job is not None else None

    def start_job(
        self,
        cfg: DjutaConfig,
        *,
        set_id: int,
        fmt: str,
        exports_dir: Path,
        prefer_tier: str = "flac_archive",
    ) -> dict[str, Any]:
        clean_fmt = str(fmt or "wav").strip().lower()
        ensure_ffmpeg_for_format(clean_fmt)

        # Verificación síncrona rápida de existencia de setlist y pistas antes de lanzar hilo
        with open_db(cfg.db_path) as con:
            set_meta, entries = _load_set_entries_from_db(
                con,
                set_id=set_id,
                media_root=cfg.media_root,
                prefer_tier=prefer_tier,
            )

        job_id = uuid.uuid4().hex[:16]
        initial_state: dict[str, Any] = {
            "job_id": job_id,
            "set_id": int(set_id),
            "set_name": set_meta["name"],
            "format": clean_fmt,
            "status": "queued",
            "progress": 0,
            "current_step": "En cola para renderizado…",
            "duration_sec": None,
            "filename": None,
            "file_size_bytes": None,
            "download_url": None,
            "error": None,
        }
        with self._lock:
            self._jobs[job_id] = initial_state

        def _worker() -> None:
            self._update_job(
                job_id,
                status="running",
                progress=2,
                current_step="Iniciando motor DSP en CPU…",
            )
            try:
                res = render_setlist_tracks(
                    entries,
                    exports_dir,
                    set_name=set_meta["name"],
                    fmt=clean_fmt,
                    default_overlap_bars=set_meta["default_overlap_bars"],
                    default_preset=set_meta["default_preset"],
                    default_bass_swap=set_meta["default_bass_swap"],
                    progress_callback=lambda pct, step: self._update_job(
                        job_id,
                        status="running",
                        progress=pct,
                        current_step=step,
                    ),
                )
                self._update_job(
                    job_id,
                    status="done",
                    progress=100,
                    current_step="Mix exportado listo para descargar",
                    duration_sec=res["duration_sec"],
                    filename=res["filename"],
                    file_size_bytes=res["file_size_bytes"],
                    download_url=f"/api/mix/export-jobs/{job_id}/download",
                    error=None,
                )
            except Exception as exc:
                self._update_job(
                    job_id,
                    status="error",
                    current_step="Error en renderizado",
                    error=str(exc),
                )

        thread = threading.Thread(target=_worker, name=f"djuta-mix-export-{job_id}", daemon=True)
        thread.start()
        return self.get_job(job_id) or initial_state
