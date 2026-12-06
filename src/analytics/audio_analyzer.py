"""Analizador acústico offline en CPU (0 MB VRAM): BPM + Clave Camelot Krumhansl-Schmuckler."""

from __future__ import annotations

import math
import re
import sqlite3
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from scipy import signal

ANALYZER_VERSION = "scipy-ks-v1"
TARGET_SR = 22050
MAX_ANALYSIS_SECONDS = 180.0
TARGET_LUFS = -18.0
TRUE_PEAK_CEILING_DBFS = -1.0
LOUDNESS_METHOD_LUFS18 = "lufs-18"
LOUDNESS_MIN_GAIN_DB = -24.0
LOUDNESS_MAX_GAIN_DB = 12.0

# Perfiles tonales Krumhansl-Schmuckler (C=0, C#=1, ..., B=11)
KRUMHANSL_MAJOR = np.array(
    [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88],
    dtype=np.float64,
)
KRUMHANSL_MINOR = np.array(
    [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17],
    dtype=np.float64,
)

# Mapa exacto contra la tabla camelot_keys de docs/schema_3fn.sql
PITCH_MODE_TO_CAMELOT: dict[tuple[int, str], str] = {
    (8, "minor"): "1A",
    (11, "major"): "1B",
    (3, "minor"): "2A",
    (6, "major"): "2B",
    (10, "minor"): "3A",
    (1, "major"): "3B",
    (5, "minor"): "4A",
    (8, "major"): "4B",
    (0, "minor"): "5A",
    (3, "major"): "5B",
    (7, "minor"): "6A",
    (10, "major"): "6B",
    (2, "minor"): "7A",
    (5, "major"): "7B",
    (9, "minor"): "8A",
    (0, "major"): "8B",
    (4, "minor"): "9A",
    (7, "major"): "9B",
    (11, "minor"): "10A",
    (2, "major"): "10B",
    (6, "minor"): "11A",
    (9, "major"): "11B",
    (1, "minor"): "12A",
    (4, "major"): "12B",
}

_NOTE_TO_PITCH: dict[str, int] = {
    "c": 0,
    "b#": 0,
    "c#": 1,
    "db": 1,
    "d": 2,
    "d#": 3,
    "eb": 3,
    "e": 4,
    "fb": 4,
    "f": 5,
    "e#": 5,
    "f#": 6,
    "gb": 6,
    "g": 7,
    "g#": 8,
    "ab": 8,
    "a": 9,
    "a#": 10,
    "bb": 10,
    "b": 11,
    "cb": 11,
}

_CAMELOT_RE = re.compile(r"^\s*(1[0-2]|[1-9])\s*([abAB])\s*$")
_MUSICAL_KEY_RE = re.compile(
    r"^\s*([A-Ga-g][#b♯♭]?)\s*(minor|min|m|major|maj|M)?\s*$"
)


@dataclass(frozen=True)
class AudioAnalysisResult:
    """Métricas acústicas calculadas en CPU para una pista."""

    bpm: float | None
    bpm_confidence: float | None
    camelot_code: str | None
    key_confidence: float | None
    rms_energy: float
    energy_normalized: float
    dynamic_range_lu: float | None
    spectral_centroid_hz: float | None
    onset_strength_mean: float | None


@dataclass(frozen=True)
class AnalyzeBatchResult:
    """Resumen de un lote incremental de análisis acústico."""

    tracks_queued: int
    tracks_analyzed: int
    tracks_failed: int


@dataclass(frozen=True)
class LoudnessAnalysisResult:
    """Resultado de sonoridad integrada ITU-R BS.1770-4 (-18 LUFS) y pico máximo."""

    lufs_integrated: float | None
    peak_db: float | None
    peak_linear: float | None
    gain_db: float
    clipping_prevented: bool
    method: str = LOUDNESS_METHOD_LUFS18


@dataclass(frozen=True)
class LufsBatchResult:
    """Resumen de recálculo seguro de -18 LUFS sobre archivos disponibles."""

    files_queued: int
    files_analyzed: int
    files_skipped: int
    files_failed: int

    def to_dict(self) -> dict[str, int]:
        return {
            "files_queued": self.files_queued,
            "files_analyzed": self.files_analyzed,
            "files_skipped": self.files_skipped,
            "files_failed": self.files_failed,
        }


def parse_initial_key_to_camelot(raw_key: str | None) -> str | None:
    """Convierte tags INITIALKEY/TKEY ('8A', 'Am', 'C major', 'F#m') a Camelot '1A'..'12B'."""
    if not raw_key:
        return None
    cleaned = raw_key.strip().replace("♯", "#").replace("♭", "b")
    if not cleaned:
        return None

    m_cam = _CAMELOT_RE.match(cleaned)
    if m_cam:
        return f"{int(m_cam.group(1))}{m_cam.group(2).upper()}"

    m_key = _MUSICAL_KEY_RE.match(cleaned)
    if not m_key:
        return None

    note = m_key.group(1).lower()
    qual = m_key.group(2)
    pitch = _NOTE_TO_PITCH.get(note)
    if pitch is None:
        return None

    if qual and qual.lower() in ("m", "min", "minor") and qual != "M":
        mode = "minor"
    else:
        mode = "major"

    return PITCH_MODE_TO_CAMELOT.get((pitch, mode))


def _slice_representative_window(y: np.ndarray, sr: int, max_seconds: float) -> np.ndarray:
    max_samples = int(max_seconds * sr)
    if len(y) <= max_samples:
        return y
    start = max(0, (len(y) - max_samples) // 2)
    return y[start : start + max_samples]


def _load_via_ffmpeg(audio_path: Path, target_sr: int, max_duration_s: float) -> np.ndarray:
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
        str(target_sr),
        "-t",
        f"{max_duration_s:.1f}",
        "-f",
        "f32le",
        "pipe:1",
    ]
    proc = subprocess.run(cmd, capture_output=True, check=False)
    if proc.returncode != 0 or not proc.stdout:
        stderr_msg = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg no pudo decodificar {audio_path}: {stderr_msg}")
    return np.frombuffer(proc.stdout, dtype=np.float32).copy()


def load_audio_mono(
    audio_path: Path,
    target_sr: int = TARGET_SR,
    max_duration_s: float = MAX_ANALYSIS_SECONDS,
) -> tuple[np.ndarray, int]:
    """Carga audio mono float32 usando soundfile + scipy y fallback seguro a ffmpeg (sin shell)."""
    try:
        info = sf.info(str(audio_path))
        sr = int(info.samplerate)
        total_frames = int(info.frames)
        max_frames = int(max_duration_s * sr) if sr > 0 else 0
        start_frame = max(0, (total_frames - max_frames) // 2) if (max_frames and total_frames > max_frames) else 0
        frames_to_read = max_frames if (max_frames and total_frames > max_frames) else -1

        data, read_sr = sf.read(
            str(audio_path),
            start=start_frame,
            frames=frames_to_read,
            dtype="float32",
            always_2d=True,
        )
        y = np.mean(data, axis=1, dtype=np.float32)
        src_sr = int(read_sr)
        if src_sr != target_sr and len(y) > 0:
            g = math.gcd(src_sr, target_sr)
            y = signal.resample_poly(y, target_sr // g, src_sr // g).astype(np.float32)
        return np.asarray(y, dtype=np.float32), target_sr
    except Exception:
        y = _load_via_ffmpeg(audio_path, target_sr=target_sr, max_duration_s=max_duration_s)
        y = _slice_representative_window(y, target_sr, max_duration_s)
        return y, target_sr


def _load_multichannel_via_ffmpeg(audio_path: Path, target_sr: int = 48000) -> tuple[np.ndarray, int]:
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(audio_path),
        "-vn",
        "-ac",
        "2",
        "-ar",
        str(target_sr),
        "-f",
        "f32le",
        "pipe:1",
    ]
    proc = subprocess.run(cmd, capture_output=True, check=False)
    if proc.returncode != 0 or not proc.stdout:
        stderr_msg = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg no pudo decodificar {audio_path}: {stderr_msg}")
    raw = np.frombuffer(proc.stdout, dtype=np.float32).copy()
    usable = (len(raw) // 2) * 2
    if usable <= 0:
        raise ValueError(f"Audio vacío tras decodificación ffmpeg: {audio_path}")
    return raw[:usable].reshape(-1, 2), target_sr


def load_audio_multichannel(audio_path: Path) -> tuple[np.ndarray, int]:
    """Carga la pista completa multicanal float32 a su tasa nativa (con fallback a ffmpeg)."""
    try:
        data, sr = sf.read(str(audio_path), dtype="float32", always_2d=True)
        if data.size == 0 or int(sr) <= 0:
            raise ValueError("Sin muestras")
        return np.asarray(data, dtype=np.float32), int(sr)
    except Exception:
        return _load_multichannel_via_ffmpeg(audio_path, target_sr=48000)


def _bs1770_k_weighting_filters(sr: int) -> tuple[tuple[np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray]]:
    """Coeficientes biquad exactos de ponderación K (ITU-R BS.1770-4) para cualquier frecuencia de muestreo."""
    # Etapa 1: High-shelf (+4 dB @ ~1682 Hz)
    db = 3.999843853973347
    f0_shelf = 1681.974450955533
    q_shelf = 0.7071752369554196
    k_shelf = math.tan(math.pi * f0_shelf / float(sr))
    vh = 10.0 ** (db / 20.0)
    vb = vh ** 0.4996667741545416
    a0_shelf = 1.0 + k_shelf / q_shelf + k_shelf * k_shelf
    b1 = np.array(
        [
            (vh + vb * k_shelf / q_shelf + k_shelf * k_shelf) / a0_shelf,
            2.0 * (k_shelf * k_shelf - vh) / a0_shelf,
            (vh - vb * k_shelf / q_shelf + k_shelf * k_shelf) / a0_shelf,
        ],
        dtype=np.float64,
    )
    a1 = np.array(
        [
            1.0,
            2.0 * (k_shelf * k_shelf - 1.0) / a0_shelf,
            (1.0 - k_shelf / q_shelf + k_shelf * k_shelf) / a0_shelf,
        ],
        dtype=np.float64,
    )

    # Etapa 2: Filtro pasa-altos RLB (~38.14 Hz)
    f0_hp = 38.13547087602444
    q_hp = 0.5003270373238773
    k_hp = math.tan(math.pi * f0_hp / float(sr))
    a0_hp = 1.0 + k_hp / q_hp + k_hp * k_hp
    b2 = np.array([1.0, -2.0, 1.0], dtype=np.float64)
    a2 = np.array(
        [
            1.0,
            2.0 * (k_hp * k_hp - 1.0) / a0_hp,
            (1.0 - k_hp / q_hp + k_hp * k_hp) / a0_hp,
        ],
        dtype=np.float64,
    )
    return (b1, a1), (b2, a2)


def _channel_loudness_weights(n_channels: int) -> np.ndarray:
    if n_channels <= 3:
        return np.ones(n_channels, dtype=np.float64)
    if n_channels == 4:
        return np.array([1.0, 1.0, 1.41, 1.41], dtype=np.float64)
    if n_channels == 5:
        return np.array([1.0, 1.0, 1.0, 1.41, 1.41], dtype=np.float64)
    weights = np.ones(n_channels, dtype=np.float64)
    weights[3] = 0.0  # LFE excluido en ITU-R BS.1770-4
    weights[4] = 1.41
    weights[5] = 1.41
    return weights


def _estimate_true_peak_linear(samples_2d: np.ndarray, sr: int) -> float:
    """Aproxima True Peak con sobremuestreo 4x en scipy (optimizado por ventanas para pistas largas)."""
    if samples_2d.size == 0:
        return 0.0
    abs_arr = np.abs(samples_2d)
    sample_peak = float(np.max(abs_arr))
    if sample_peak <= 1e-12:
        return 0.0

    n_samples = samples_2d.shape[0]
    if n_samples <= int(sr * 12):
        oversampled = signal.resample_poly(samples_2d, 4, 1, axis=0)
        return max(sample_peak, float(np.max(np.abs(oversampled))))

    # En pistas largas sobremuestrear solo ventanas alrededor de los máximos locales
    max_per_frame = np.max(abs_arr, axis=1)
    cand_idx = np.flatnonzero(max_per_frame >= (0.70 * sample_peak))
    if cand_idx.size == 0:
        return sample_peak

    pad = 128
    windows: list[tuple[int, int]] = []
    for idx in cand_idx:
        start = max(0, int(idx) - pad)
        end = min(n_samples, int(idx) + pad + 1)
        if windows and start <= windows[-1][1]:
            windows[-1] = (windows[-1][0], max(windows[-1][1], end))
        else:
            windows.append((start, end))

    tp_peak = sample_peak
    for start, end in windows[:64]:
        seg = samples_2d[start:end]
        if seg.shape[0] < 8:
            continue
        over = signal.resample_poly(seg, 4, 1, axis=0)
        tp_peak = max(tp_peak, float(np.max(np.abs(over))))
    return tp_peak


def compute_lufs_gain_db(
    lufs_integrated: float | None,
    peak_db: float | None,
    *,
    target_lufs: float = TARGET_LUFS,
    ceiling_dbfs: float = TRUE_PEAK_CEILING_DBFS,
) -> tuple[float, bool]:
    """Calcula gain_db hacia -18 LUFS aplicando techo anti-clipping (peak_db + gain_db <= -1.0 dBFS)."""
    if lufs_integrated is None or not math.isfinite(float(lufs_integrated)):
        return 0.0, False

    raw_gain = float(target_lufs) - float(lufs_integrated)
    gain_db = max(LOUDNESS_MIN_GAIN_DB, min(LOUDNESS_MAX_GAIN_DB, raw_gain))
    clipping_prevented = False

    if peak_db is not None and math.isfinite(float(peak_db)):
        max_safe_gain = float(ceiling_dbfs) - float(peak_db)
        if gain_db > max_safe_gain:
            gain_db = max(LOUDNESS_MIN_GAIN_DB, max_safe_gain)
            clipping_prevented = True

    return round(gain_db, 4), clipping_prevented


def measure_loudness_bs1770(samples: np.ndarray, sr: int) -> LoudnessAnalysisResult:
    """Mide sonoridad integrada ITU-R BS.1770-4 (K-weighting + gating) y pico máximo."""
    if sr <= 0:
        raise ValueError(f"Frecuencia de muestreo inválida: {sr}")

    arr = np.asarray(samples, dtype=np.float64)
    if arr.ndim == 1:
        arr = arr[:, np.newaxis]
    elif arr.ndim != 2:
        raise ValueError(f"Se esperaba array 1D o 2D, recibido shape={arr.shape}")

    n_samples, n_channels = arr.shape
    if n_samples == 0 or n_channels == 0:
        return LoudnessAnalysisResult(
            lufs_integrated=None,
            peak_db=None,
            peak_linear=None,
            gain_db=0.0,
            clipping_prevented=False,
            method=LOUDNESS_METHOD_LUFS18,
        )

    work_sr = int(sr)
    work_arr = arr
    if work_sr < 22050:
        target_sr = 48000
        g = math.gcd(work_sr, target_sr)
        work_arr = signal.resample_poly(work_arr, target_sr // g, work_sr // g, axis=0)
        work_sr = target_sr

    peak_linear = _estimate_true_peak_linear(work_arr, work_sr)
    peak_db = round(20.0 * math.log10(peak_linear), 4) if peak_linear > 1e-12 else -120.0

    (b1, a1), (b2, a2) = _bs1770_k_weighting_filters(work_sr)
    filtered = signal.lfilter(b1, a1, work_arr, axis=0)
    filtered = signal.lfilter(b2, a2, filtered, axis=0)

    weights = _channel_loudness_weights(n_channels)
    block_len = max(1, int(round(0.400 * work_sr)))
    hop_len = max(1, int(round(0.100 * work_sr)))

    if filtered.shape[0] <= block_len:
        ch_means = np.mean(filtered * filtered, axis=0)
        block_powers = np.array([float(np.sum(ch_means * weights))], dtype=np.float64)
    else:
        sq = filtered * filtered
        cumsum = np.vstack([np.zeros((1, n_channels), dtype=np.float64), np.cumsum(sq, axis=0, dtype=np.float64)])
        starts = np.arange(0, filtered.shape[0] - block_len + 1, hop_len)
        ch_means = (cumsum[starts + block_len] - cumsum[starts]) / float(block_len)
        block_powers = np.sum(ch_means * weights[np.newaxis, :], axis=1)

    positive = block_powers > 1e-20
    if not np.any(positive):
        return LoudnessAnalysisResult(
            lufs_integrated=None,
            peak_db=peak_db,
            peak_linear=round(peak_linear, 6) if peak_linear > 0.0 else None,
            gain_db=0.0,
            clipping_prevented=False,
            method=LOUDNESS_METHOD_LUFS18,
        )

    block_lufs = np.full_like(block_powers, -120.0)
    block_lufs[positive] = -0.691 + 10.0 * np.log10(block_powers[positive])
    abs_mask = block_lufs > -70.0
    if not np.any(abs_mask):
        return LoudnessAnalysisResult(
            lufs_integrated=None,
            peak_db=peak_db,
            peak_linear=round(peak_linear, 6) if peak_linear > 0.0 else None,
            gain_db=0.0,
            clipping_prevented=False,
            method=LOUDNESS_METHOD_LUFS18,
        )

    mean_abs_power = float(np.mean(block_powers[abs_mask]))
    gamma_a = -0.691 + 10.0 * math.log10(max(mean_abs_power, 1e-20))
    rel_mask = abs_mask & (block_lufs > (gamma_a - 10.0))
    if np.any(rel_mask):
        final_power = float(np.mean(block_powers[rel_mask]))
        lufs_integrated = round(-0.691 + 10.0 * math.log10(max(final_power, 1e-20)), 4)
    else:
        lufs_integrated = round(gamma_a, 4)

    gain_db, clipping_prevented = compute_lufs_gain_db(
        lufs_integrated,
        peak_db,
        target_lufs=TARGET_LUFS,
        ceiling_dbfs=TRUE_PEAK_CEILING_DBFS,
    )
    return LoudnessAnalysisResult(
        lufs_integrated=lufs_integrated,
        peak_db=peak_db,
        peak_linear=round(peak_linear, 6) if peak_linear > 0.0 else None,
        gain_db=gain_db,
        clipping_prevented=clipping_prevented,
        method=LOUDNESS_METHOD_LUFS18,
    )


def analyze_audio_loudness_file(audio_path: Path) -> LoudnessAnalysisResult:
    """Calcula sonoridad integrada ITU-R BS.1770-4 y ganancia segura (-18 LUFS) de un archivo."""
    samples, sr = load_audio_multichannel(audio_path)
    return measure_loudness_bs1770(samples, sr)


def _pearson_corr(vec_a: np.ndarray, vec_b: np.ndarray) -> float:
    a = vec_a - np.mean(vec_a)
    b = vec_b - np.mean(vec_b)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom <= 1e-12:
        return 0.0
    return float(np.dot(a, b) / denom)


def compute_chroma_12(y: np.ndarray, sr: int) -> np.ndarray:
    """Calcula un vector chroma promedio de 12 clases tonales (C=0..B=11) usando scipy STFT."""
    if len(y) < 16:
        return np.zeros(12, dtype=np.float64)

    nperseg = min(4096, len(y))
    noverlap = int(nperseg * 0.75)
    freqs, _, Zxx = signal.stft(
        y,
        fs=sr,
        window="hann",
        nperseg=nperseg,
        noverlap=noverlap,
        boundary=None,
        padded=False,
    )
    mag = np.abs(Zxx)
    if mag.size == 0:
        return np.zeros(12, dtype=np.float64)

    band_mask = (freqs >= 65.0) & (freqs <= 4200.0)
    if not np.any(band_mask):
        return np.zeros(12, dtype=np.float64)

    band_freqs = freqs[band_mask]
    band_mag = mag[band_mask, :]

    midi = 69.0 + 12.0 * np.log2(band_freqs / 440.0)
    nearest_midi = np.round(midi)
    pitch_classes = (nearest_midi.astype(np.int64)) % 12
    weights = np.exp(-0.5 * ((midi - nearest_midi) / 0.25) ** 2)

    weighted_mag = band_mag * weights[:, np.newaxis]
    chroma = np.zeros(12, dtype=np.float64)
    for pc in range(12):
        mask_pc = pitch_classes == pc
        if np.any(mask_pc):
            chroma[pc] = float(np.mean(np.sum(weighted_mag[mask_pc, :], axis=0)))

    total = float(np.sum(chroma))
    if total > 1e-12:
        chroma /= total
    return chroma


def detect_camelot_from_chroma(chroma_12: np.ndarray) -> tuple[str, float]:
    """Correlaciona un vector chroma de 12 clases tonales con Krumhansl-Schmuckler."""
    chroma = np.asarray(chroma_12, dtype=np.float64).reshape(-1)
    if chroma.shape[0] != 12:
        raise ValueError(f"Se esperaba vector chroma de longitud 12, recibido {chroma.shape}")

    if float(np.sum(np.abs(chroma))) <= 1e-12:
        return "8B", 0.0

    scores: list[tuple[float, int, str]] = []
    for pitch in range(12):
        rotated = np.roll(chroma, -pitch)
        corr_maj = _pearson_corr(rotated, KRUMHANSL_MAJOR)
        corr_min = _pearson_corr(rotated, KRUMHANSL_MINOR)
        scores.append((corr_maj, pitch, "major"))
        scores.append((corr_min, pitch, "minor"))

    scores.sort(key=lambda item: item[0], reverse=True)
    best_corr, best_pitch, best_mode = scores[0]
    second_corr = scores[1][0] if len(scores) > 1 else 0.0

    margin = max(0.0, best_corr - second_corr)
    raw_conf = max(0.0, best_corr) * 0.75 + min(1.0, margin * 2.5) * 0.25
    key_confidence = round(max(0.0, min(1.0, raw_conf)), 4)

    camelot = PITCH_MODE_TO_CAMELOT[(best_pitch, best_mode)]
    return camelot, key_confidence


def _normalize_bpm_range(bpm: float) -> float:
    if not math.isfinite(bpm) or bpm <= 0.0:
        return 120.0
    while bpm < 55.0:
        bpm *= 2.0
    while bpm > 195.0:
        bpm /= 2.0
    return round(max(30.0, min(300.0, bpm)), 2)


def estimate_bpm(y: np.ndarray, sr: int) -> tuple[float | None, float | None, float]:
    """Estima BPM y confianza mediante flujo espectral logarítmico + autocorrelación comb."""
    if len(y) < sr // 2:
        return None, None, 0.0

    nperseg = 1024
    hop_length = 256
    noverlap = nperseg - hop_length
    _, _, Zxx = signal.stft(
        y,
        fs=sr,
        window="hann",
        nperseg=nperseg,
        noverlap=noverlap,
        boundary=None,
        padded=False,
    )
    if Zxx.shape[1] < 4:
        return None, 0.0, 0.0

    S = np.log1p(10.0 * np.abs(Zxx))
    flux = np.maximum(0.0, np.diff(S, axis=1)).mean(axis=0)
    onset_mean = float(np.mean(flux)) if len(flux) > 0 else 0.0
    if onset_mean <= 1e-6 or float(np.std(flux)) <= 1e-6:
        return None, 0.0, round(onset_mean, 5)

    env = flux - np.mean(flux)
    n = len(env)
    ac_full = signal.correlate(env, env, mode="full")[n - 1 :]
    ac_unbiased = ac_full / np.maximum(1, n - np.arange(n))
    if ac_unbiased[0] <= 1e-12:
        return None, 0.0, round(onset_mean, 5)

    ac_norm = ac_unbiased / ac_unbiased[0]
    fps = sr / float(hop_length)
    min_lag = max(2, int(math.floor((60.0 * fps) / 190.0)))
    max_lag = min(len(ac_norm) - 2, int(math.ceil((60.0 * fps) / 60.0)))
    if max_lag <= min_lag:
        return None, 0.0, round(onset_mean, 5)

    best_score = -1e9
    best_lag = min_lag
    for lag in range(min_lag, max_lag + 1):
        cand_bpm = (60.0 * fps) / float(lag)
        score = 0.70 * float(ac_norm[lag])
        if 2 * lag < len(ac_norm):
            score += 0.20 * float(ac_norm[2 * lag])
        if lag // 2 >= 1:
            score += 0.10 * float(ac_norm[lag // 2])
        prior = math.exp(-0.5 * (math.log2(cand_bpm / 115.0) / 0.75) ** 2)
        weighted = score * prior
        if weighted > best_score:
            best_score = weighted
            best_lag = lag

    # Refinamiento parabólico de 3 puntos alrededor del lag ganador
    refined_lag = float(best_lag)
    if 1 <= best_lag < len(ac_norm) - 1:
        y_m1 = float(ac_norm[best_lag - 1])
        y_0 = float(ac_norm[best_lag])
        y_p1 = float(ac_norm[best_lag + 1])
        denom = y_m1 - 2.0 * y_0 + y_p1
        if abs(denom) > 1e-12:
            delta = 0.5 * (y_m1 - y_p1) / denom
            if abs(delta) < 1.0:
                refined_lag += delta

    raw_bpm = (60.0 * fps) / max(1.0, refined_lag)
    bpm = _normalize_bpm_range(raw_bpm)
    bpm_conf = round(max(0.0, min(1.0, float(ac_norm[best_lag]))), 4)
    return bpm, bpm_conf, round(onset_mean, 5)


def _compute_energy_and_centroid(y: np.ndarray, sr: int) -> tuple[float, float, float | None, float | None]:
    frame_len = min(2048, len(y))
    hop = min(512, max(1, frame_len // 4))
    if len(y) >= frame_len and frame_len > 0:
        frames = np.lib.stride_tricks.sliding_window_view(y, frame_len)[::hop]
        rms_frames = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1))
    else:
        rms_frames = np.array([float(np.sqrt(np.mean(y.astype(np.float64) ** 2)))], dtype=np.float64)

    rms_energy = float(np.mean(rms_frames)) if len(rms_frames) > 0 else 0.0
    rms_db = 20.0 * math.log10(max(rms_energy, 1e-6))
    energy_normalized = round(max(0.0, min(1.0, (rms_db + 45.0) / 39.0)), 4)

    if len(rms_frames) >= 4:
        frame_dbs = 20.0 * np.log10(np.maximum(rms_frames, 1e-6))
        dynamic_range_lu = round(float(np.percentile(frame_dbs, 95) - np.percentile(frame_dbs, 10)), 2)
    else:
        dynamic_range_lu = None

    nperseg = min(2048, len(y))
    if nperseg >= 16:
        freqs, _, Zxx = signal.stft(
            y,
            fs=sr,
            window="hann",
            nperseg=nperseg,
            noverlap=nperseg // 2,
            boundary=None,
            padded=False,
        )
        mag = np.abs(Zxx)
        mag_sum = np.sum(mag, axis=0)
        valid = mag_sum > 1e-12
        if np.any(valid):
            centroids = (freqs[:, np.newaxis] * mag[:, valid]).sum(axis=0) / mag_sum[valid]
            spectral_centroid_hz = round(float(np.mean(centroids)), 2)
        else:
            spectral_centroid_hz = None
    else:
        spectral_centroid_hz = None

    return rms_energy, energy_normalized, dynamic_range_lu, spectral_centroid_hz


def analyze_audio_file(audio_path: Path) -> AudioAnalysisResult:
    """Analiza una pista de audio en CPU (0 MB VRAM) devolviendo BPM, Camelot y energía."""
    y, sr = load_audio_mono(audio_path, target_sr=TARGET_SR, max_duration_s=MAX_ANALYSIS_SECONDS)
    if len(y) == 0:
        raise ValueError(f"Audio vacío sin muestras decodificables: {audio_path}")

    rms_energy, energy_normalized, dynamic_range_lu, spectral_centroid_hz = _compute_energy_and_centroid(y, sr)
    chroma_profile = compute_chroma_12(y, sr)
    camelot_code, key_confidence = detect_camelot_from_chroma(chroma_profile)
    bpm, bpm_confidence, onset_strength_mean = estimate_bpm(y, sr)

    return AudioAnalysisResult(
        bpm=bpm,
        bpm_confidence=bpm_confidence,
        camelot_code=camelot_code,
        key_confidence=key_confidence,
        rms_energy=round(rms_energy, 6),
        energy_normalized=energy_normalized,
        dynamic_range_lu=dynamic_range_lu,
        spectral_centroid_hz=spectral_centroid_hz,
        onset_strength_mean=onset_strength_mean,
    )


def upsert_track_audio_features(
    con: sqlite3.Connection,
    *,
    track_id: int,
    audio_file_id: int | None,
    result: AudioAnalysisResult,
    analyzer_version: str = ANALYZER_VERSION,
) -> None:
    """Inserta o actualiza track_audio_features respetando 3FN y camelot_keys."""
    con.execute(
        """
        INSERT INTO track_audio_features (
            track_id, analyzed_audio_file_id, bpm, bpm_confidence,
            camelot_code, key_confidence, rms_energy, energy_normalized,
            dynamic_range_lu, spectral_centroid_hz, onset_strength_mean,
            analyzer_version, analyzed_at_utc
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        ON CONFLICT(track_id) DO UPDATE SET
            analyzed_audio_file_id = COALESCE(excluded.analyzed_audio_file_id, track_audio_features.analyzed_audio_file_id),
            bpm = COALESCE(excluded.bpm, track_audio_features.bpm),
            bpm_confidence = COALESCE(excluded.bpm_confidence, track_audio_features.bpm_confidence),
            camelot_code = COALESCE(excluded.camelot_code, track_audio_features.camelot_code),
            key_confidence = COALESCE(excluded.key_confidence, track_audio_features.key_confidence),
            rms_energy = COALESCE(excluded.rms_energy, track_audio_features.rms_energy),
            energy_normalized = COALESCE(excluded.energy_normalized, track_audio_features.energy_normalized),
            dynamic_range_lu = COALESCE(excluded.dynamic_range_lu, track_audio_features.dynamic_range_lu),
            spectral_centroid_hz = COALESCE(excluded.spectral_centroid_hz, track_audio_features.spectral_centroid_hz),
            onset_strength_mean = COALESCE(excluded.onset_strength_mean, track_audio_features.onset_strength_mean),
            analyzer_version = excluded.analyzer_version,
            analyzed_at_utc = excluded.analyzed_at_utc;
        """,
        (
            track_id,
            audio_file_id,
            result.bpm,
            result.bpm_confidence,
            result.camelot_code,
            result.key_confidence,
            result.rms_energy,
            result.energy_normalized,
            result.dynamic_range_lu,
            result.spectral_centroid_hz,
            result.onset_strength_mean,
            analyzer_version,
        ),
    )


def analyze_pending_tracks(
    con: sqlite3.Connection,
    media_root: Path,
    *,
    limit: int | None = None,
    force: bool = False,
    track_ids: list[int] | None = None,
) -> AnalyzeBatchResult:
    """Analiza de forma incremental y reanudable pistas disponibles sin rasgos acústicos."""
    where_clauses = ["af.is_available = 1"]
    params: list[Any] = []

    if not force:
        where_clauses.append(
            "(taf.track_id IS NULL OR taf.bpm IS NULL OR taf.camelot_code IS NULL OR taf.analyzer_version != ?)"
        )
        params.append(ANALYZER_VERSION)

    if track_ids is not None:
        if not track_ids:
            return AnalyzeBatchResult(tracks_queued=0, tracks_analyzed=0, tracks_failed=0)
        placeholders = ",".join("?" for _ in track_ids)
        where_clauses.append(f"af.track_id IN ({placeholders})")
        params.extend(track_ids)

    limit_sql = ""
    if limit is not None and limit > 0:
        limit_sql = "LIMIT ?"
        params.append(int(limit))

    query = f"""
        SELECT
            af.track_id,
            af.audio_file_id,
            af.relative_posix_path
        FROM audio_files af
        LEFT JOIN track_audio_features taf ON taf.track_id = af.track_id
        WHERE {' AND '.join(where_clauses)}
          AND af.audio_file_id = (
              SELECT af2.audio_file_id
              FROM audio_files af2
              WHERE af2.track_id = af.track_id AND af2.is_available = 1
              ORDER BY CASE af2.storage_tier WHEN 'flac_archive' THEN 1 ELSE 2 END, af2.audio_file_id ASC
              LIMIT 1
          )
        ORDER BY af.track_id ASC
        {limit_sql};
    """
    rows = con.execute(query, tuple(params)).fetchall()

    resolved_root = media_root.resolve()
    analyzed = 0
    failed = 0

    for row in rows:
        tid = int(row["track_id"])
        af_id = int(row["audio_file_id"])
        rel_posix = str(row["relative_posix_path"])
        audio_path = resolved_root / Path(*rel_posix.split("/"))

        if not audio_path.is_file():
            failed += 1
            continue

        try:
            res = analyze_audio_file(audio_path)
            lufs_res: LoudnessAnalysisResult | None = None
            try:
                lufs_res = analyze_audio_loudness_file(audio_path)
            except Exception:
                lufs_res = None

            with con:
                upsert_track_audio_features(
                    con,
                    track_id=tid,
                    audio_file_id=af_id,
                    result=res,
                    analyzer_version=ANALYZER_VERSION,
                )
                if lufs_res is not None:
                    con.execute(
                        """
                        UPDATE audio_files
                        SET lufs_integrated = ?,
                            peak_db = ?,
                            normalized_gain_db = CASE
                                WHEN normalized_gain_db IS NULL THEN ?
                                ELSE normalized_gain_db
                            END,
                            loudness_method = CASE
                                WHEN normalized_gain_db IS NULL THEN ?
                                ELSE loudness_method
                            END,
                            replaygain_track_peak = COALESCE(replaygain_track_peak, ?)
                        WHERE audio_file_id = ?;
                        """,
                        (
                            lufs_res.lufs_integrated,
                            lufs_res.peak_db,
                            lufs_res.gain_db,
                            lufs_res.method,
                            lufs_res.peak_linear,
                            af_id,
                        ),
                    )
            analyzed += 1
        except Exception:
            failed += 1

    return AnalyzeBatchResult(
        tracks_queued=len(rows),
        tracks_analyzed=analyzed,
        tracks_failed=failed,
    )


def recalculate_lufs_library(
    con: sqlite3.Connection,
    media_root: Path,
    *,
    force: bool = False,
    limit: int | None = None,
    track_ids: list[int] | None = None,
) -> LufsBatchResult:
    """Recalcula sonoridad -18 LUFS (ITU-R BS.1770-4) sobre archivos existentes sin duplicar filas."""
    where_clauses = ["af.is_available = 1"]
    params: list[Any] = []

    if not force:
        where_clauses.append(
            "(af.lufs_integrated IS NULL OR af.peak_db IS NULL OR af.normalized_gain_db IS NULL OR af.loudness_method != ?)"
        )
        params.append(LOUDNESS_METHOD_LUFS18)

    if track_ids is not None:
        if not track_ids:
            return LufsBatchResult(files_queued=0, files_analyzed=0, files_skipped=0, files_failed=0)
        placeholders = ",".join("?" for _ in track_ids)
        where_clauses.append(f"af.track_id IN ({placeholders})")
        params.extend([int(t) for t in track_ids])

    limit_sql = ""
    if limit is not None and limit > 0:
        limit_sql = "LIMIT ?"
        params.append(int(limit))

    rows = con.execute(
        f"""
        SELECT af.audio_file_id, af.track_id, af.relative_posix_path
        FROM audio_files af
        WHERE {' AND '.join(where_clauses)}
        ORDER BY af.track_id ASC, af.audio_file_id ASC
        {limit_sql};
        """,
        tuple(params),
    ).fetchall()

    resolved_root = media_root.resolve()
    analyzed = 0
    skipped = 0
    failed = 0

    for row in rows:
        af_id = int(row["audio_file_id"])
        rel_posix = str(row["relative_posix_path"])
        audio_path = (resolved_root / Path(*rel_posix.split("/"))).resolve()
        try:
            audio_path.relative_to(resolved_root)
        except ValueError:
            skipped += 1
            continue
        if not audio_path.is_file():
            skipped += 1
            continue

        try:
            res = analyze_audio_loudness_file(audio_path)
            with con:
                con.execute(
                    """
                    UPDATE audio_files
                    SET lufs_integrated = ?,
                        peak_db = ?,
                        normalized_gain_db = ?,
                        loudness_method = ?,
                        replaygain_track_peak = COALESCE(replaygain_track_peak, ?)
                    WHERE audio_file_id = ?;
                    """,
                    (
                        res.lufs_integrated,
                        res.peak_db,
                        res.gain_db,
                        res.method,
                        res.peak_linear,
                        af_id,
                    ),
                )
            analyzed += 1
        except Exception:
            failed += 1

    return LufsBatchResult(
        files_queued=len(rows),
        files_analyzed=analyzed,
        files_skipped=skipped,
        files_failed=failed,
    )
