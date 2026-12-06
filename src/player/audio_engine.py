"""Motor de audio ligero: normalización R128/ReplayGain (-18 LUFS) y perfiles AutoEQ."""

from __future__ import annotations

import math
import re
import sqlite3
from dataclasses import dataclass
from typing import Any, Sequence

from src.importers.local_scanner import compute_normalized_gain_db

TARGET_LUFS = -18.0
OPUS_R128_TO_RG2_OFFSET_DB = 5.0
MIN_GAIN_DB = -24.0
MAX_GAIN_DB = 12.0

FILTER_TO_WEB_AUDIO: dict[str, str] = {
    "PK": "peaking",
    "LSC": "lowshelf",
    "HSC": "highshelf",
    "LPQ": "lowpass",
    "HPQ": "highpass",
}

_PREAMP_RE = re.compile(r"^\s*Preamp:\s*([+-]?\d+(?:\.\d+)?)\s*dB\s*$", re.IGNORECASE)
_FILTER_LINE_RE = re.compile(
    r"^\s*Filter\s+\d+:\s*ON\s+(PK|LSC|HSC|LPQ|HPQ)\s+"
    r"Fc\s+(\d+(?:\.\d+)?)\s*Hz\s+"
    r"Gain\s+([+-]?\d+(?:\.\d+)?)\s*dB\s+"
    r"Q\s+(\d+(?:\.\d+)?)\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class NormalizedGainSpec:
    """Resultado de compensación de sonoridad (-18 LUFS) + preamp AutoEQ + anti-clipping."""

    target_lufs: float
    track_gain_db: float
    eq_preamp_db: float
    applied_gain_db: float
    linear_gain: float
    peak: float | None
    clipping_prevented: bool
    source: str
    lufs_integrated: float | None = None
    peak_db: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "target_lufs": self.target_lufs,
            "track_gain_db": self.track_gain_db,
            "eq_preamp_db": self.eq_preamp_db,
            "applied_gain_db": self.applied_gain_db,
            "gain_db": self.applied_gain_db,
            "linear_gain": self.linear_gain,
            "peak": self.peak,
            "peak_db": self.peak_db,
            "lufs_integrated": self.lufs_integrated,
            "clipping_prevented": self.clipping_prevented,
            "source": self.source,
            "method": self.source,
        }


@dataclass(frozen=True)
class EqBandSpec:
    """Banda biquad paramétrica normalizada (compatible con Web Audio API y lavfi)."""

    band_index: int
    filter_type: str
    web_audio_type: str
    freq_hz: float
    gain_db: float
    q_factor: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "band_index": self.band_index,
            "filter_type": self.filter_type,
            "web_audio_type": self.web_audio_type,
            "freq_hz": self.freq_hz,
            "gain_db": self.gain_db,
            "q_factor": self.q_factor,
        }


@dataclass(frozen=True)
class EqProfileSpec:
    """Perfil de ecualización paramétrica AutoEQ almacenado en SQLite."""

    profile_id: int
    profile_slug: str
    headphone_model: str
    target_curve: str
    preamp_db: float
    is_active_pc: bool
    source_notes: str | None
    bands: tuple[EqBandSpec, ...]
    lavfi_filter: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "profile_slug": self.profile_slug,
            "headphone_model": self.headphone_model,
            "target_curve": self.target_curve,
            "preamp_db": self.preamp_db,
            "is_active_pc": self.is_active_pc,
            "source_notes": self.source_notes,
            "bands": [band.to_dict() for band in self.bands],
            "lavfi_filter": self.lavfi_filter,
        }


DEFAULT_EQ_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "profile_slug": "flat",
        "headphone_model": "Plano (Referencia)",
        "target_curve": "Flat Reference",
        "preamp_db": 0.0,
        "is_active_pc": 1,
        "source_notes": "Sin ecualización adicional; conserva solo compensación -18 LUFS.",
        "bands": (),
    },
    {
        "profile_slug": "harman_ie",
        "headphone_model": "Harman IE 2019 (Base)",
        "target_curve": "Harman IE 2019 v2",
        "preamp_db": -3.2,
        "is_active_pc": 0,
        "source_notes": "Realce ligero subgraves y presencia en medios-agudos estilo Harman.",
        "bands": (
            (1, "LSC", 105.0, 2.8, 0.71),
            (2, "PK", 240.0, -1.6, 1.10),
            (3, "PK", 3000.0, 2.6, 1.40),
            (4, "HSC", 10000.0, 1.2, 0.71),
        ),
    },
    {
        "profile_slug": "warm_night",
        "headphone_model": "Nocturno / Cálido",
        "target_curve": "DJUTA Warm Night",
        "preamp_db": -2.5,
        "is_active_pc": 0,
        "source_notes": "Suaviza brillo fatigante para escucha nocturna a volumen moderado.",
        "bands": (
            (1, "LSC", 120.0, 2.2, 0.71),
            (2, "PK", 3500.0, -1.8, 1.20),
            (3, "HSC", 9000.0, -2.5, 0.71),
        ),
    },
    {
        "profile_slug": "vocal_clarity",
        "headphone_model": "Claridad Vocal",
        "target_curve": "DJUTA Vocal Focus",
        "preamp_db": -3.0,
        "is_active_pc": 0,
        "source_notes": "Destaca inteligibilidad vocal entre 1.5 kHz y 4 kHz.",
        "bands": (
            (1, "PK", 180.0, -1.5, 1.00),
            (2, "PK", 2200.0, 2.8, 1.30),
            (3, "PK", 4200.0, 1.6, 1.60),
        ),
    },
)


def _clamp_gain_db(value: float) -> float:
    return max(MIN_GAIN_DB, min(MAX_GAIN_DB, value))


def compute_effective_gain(
    *,
    codec: str,
    r128_track_gain_db: float | None = None,
    replaygain_track_gain_db: float | None = None,
    normalized_gain_db: float | None = None,
    replaygain_track_peak: float | None = None,
    lufs_integrated: float | None = None,
    peak_db: float | None = None,
    loudness_method: str | None = None,
    ceiling_dbfs: float = -1.0,
    eq_preamp_db: float = 0.0,
    prevent_clipping: bool = True,
) -> NormalizedGainSpec:
    """Calcula la ganancia efectiva unificada a -18 LUFS combinada con preamp EQ y anti-clipping."""
    norm_codec = (codec or "").strip().lower()
    explicit_method = (loudness_method or "").strip().lower()

    if normalized_gain_db is not None:
        track_gain = float(normalized_gain_db)
        if explicit_method == "lufs-18":
            source = "lufs-18"
        elif norm_codec == "opus" and r128_track_gain_db is not None:
            source = "r128_opus_plus_5db"
        elif replaygain_track_gain_db is not None:
            source = "replaygain_track"
        elif lufs_integrated is not None:
            source = "lufs-18"
        else:
            source = "normalized_db"
    else:
        computed = compute_normalized_gain_db(
            codec=norm_codec,
            r128_track_gain_db=r128_track_gain_db,
            replaygain_track_gain_db=replaygain_track_gain_db,
        )
        if computed is not None:
            track_gain = float(computed)
            if norm_codec == "opus" and r128_track_gain_db is not None:
                source = "r128_opus_plus_5db"
            elif replaygain_track_gain_db is not None:
                source = "replaygain_track"
            else:
                source = "r128_opus_plus_5db"
        else:
            track_gain = 0.0
            source = "none"

    preamp = float(eq_preamp_db or 0.0)
    total_db = _clamp_gain_db(track_gain + preamp)
    linear_gain = 10.0 ** (total_db / 20.0)

    valid_peak = (
        float(replaygain_track_peak)
        if (replaygain_track_peak is not None and float(replaygain_track_peak) > 0.0)
        else None
    )
    valid_peak_db = float(peak_db) if (peak_db is not None and math.isfinite(float(peak_db))) else None
    if valid_peak_db is None and valid_peak is not None:
        valid_peak_db = round(20.0 * math.log10(valid_peak), 4)

    clipping_prevented = False
    if prevent_clipping:
        if source == "lufs-18" and valid_peak_db is not None:
            max_safe_db = float(ceiling_dbfs) - valid_peak_db
            if total_db > max_safe_db:
                total_db = _clamp_gain_db(max_safe_db)
                linear_gain = 10.0 ** (total_db / 20.0)
                clipping_prevented = True
        elif valid_peak is not None and (linear_gain * valid_peak) > 1.0:
            linear_gain = 1.0 / valid_peak
            total_db = 20.0 * math.log10(linear_gain)
            clipping_prevented = True

    return NormalizedGainSpec(
        target_lufs=TARGET_LUFS,
        track_gain_db=round(track_gain, 4),
        eq_preamp_db=round(preamp, 4),
        applied_gain_db=round(total_db, 4),
        linear_gain=round(linear_gain, 6),
        peak=round(valid_peak, 6) if valid_peak is not None else None,
        clipping_prevented=clipping_prevented,
        source=source,
        lufs_integrated=round(float(lufs_integrated), 4) if lufs_integrated is not None else None,
        peak_db=round(valid_peak_db, 4) if valid_peak_db is not None else None,
    )


def build_lavfi_eq_filter(preamp_db: float, bands: Sequence[EqBandSpec]) -> str:
    """Construye cadena de filtros FFmpeg/libmpv lavfi equivalente para PC."""
    parts: list[str] = []
    if abs(preamp_db) > 1e-6:
        parts.append(f"volume={preamp_db:.2f}dB")

    eq_clauses: list[str] = []
    for band in bands:
        if abs(band.gain_db) <= 1e-6 and band.filter_type in ("PK", "LSC", "HSC"):
            continue
        if band.filter_type == "PK":
            eq_clauses.append(
                f"f={band.freq_hz:.1f}:t=q:w={band.q_factor:.3f}:g={band.gain_db:.2f}"
            )
        elif band.filter_type == "LSC":
            parts.append(
                f"lowshelf=f={band.freq_hz:.1f}:t=q:w={band.q_factor:.3f}:g={band.gain_db:.2f}"
            )
        elif band.filter_type == "HSC":
            parts.append(
                f"highshelf=f={band.freq_hz:.1f}:t=q:w={band.q_factor:.3f}:g={band.gain_db:.2f}"
            )
        elif band.filter_type == "LPQ":
            parts.append(f"lowpass=f={band.freq_hz:.1f}:t=q:w={band.q_factor:.3f}")
        elif band.filter_type == "HPQ":
            parts.append(f"highpass=f={band.freq_hz:.1f}:t=q:w={band.q_factor:.3f}")

    if eq_clauses:
        parts.append("anequalizer=" + "|".join(eq_clauses))
    return ",".join(parts)


def parse_autoeq_parametric_txt(text: str) -> tuple[float, list[EqBandSpec]]:
    """Parsea un archivo ParametricEQ.txt estándar de AutoEQ en preamp y bandas biquad."""
    preamp_db = 0.0
    bands: list[EqBandSpec] = []
    next_index = 1

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        pre_match = _PREAMP_RE.match(line)
        if pre_match:
            preamp_db = max(-24.0, min(12.0, float(pre_match.group(1))))
            continue

        flt_match = _FILTER_LINE_RE.match(line)
        if flt_match:
            ftype = flt_match.group(1).upper()
            freq_hz = max(10.0, min(24000.0, float(flt_match.group(2))))
            gain_db = max(-24.0, min(24.0, float(flt_match.group(3))))
            q_factor = max(0.06, min(30.0, float(flt_match.group(4))))
            bands.append(
                EqBandSpec(
                    band_index=next_index,
                    filter_type=ftype,
                    web_audio_type=FILTER_TO_WEB_AUDIO[ftype],
                    freq_hz=freq_hz,
                    gain_db=gain_db,
                    q_factor=q_factor,
                )
            )
            next_index += 1
            if next_index > 32:
                break

    return round(preamp_db, 4), bands


def ensure_default_eq_profiles(con: sqlite3.Connection) -> None:
    """Siembra de forma idempotente los perfiles AutoEQ base en SQLite."""
    with con:
        for preset in DEFAULT_EQ_PRESETS:
            con.execute(
                """
                INSERT OR IGNORE INTO eq_profiles (
                    profile_slug, headphone_model, target_curve, preamp_db,
                    is_active_pc, source_notes
                )
                VALUES (?, ?, ?, ?, 0, ?);
                """,
                (
                    preset["profile_slug"],
                    preset["headphone_model"],
                    preset["target_curve"],
                    float(preset["preamp_db"]),
                    preset["source_notes"],
                ),
            )
            prof_row = con.execute(
                "SELECT profile_id FROM eq_profiles WHERE profile_slug = ?;",
                (preset["profile_slug"],),
            ).fetchone()
            if prof_row is None:
                continue
            profile_id = int(prof_row[0])
            for band_idx, ftype, freq_hz, gain_db, q_factor in preset["bands"]:
                con.execute(
                    """
                    INSERT OR IGNORE INTO eq_profile_bands (
                        profile_id, band_index, filter_type, freq_hz, gain_db, q_factor
                    )
                    VALUES (?, ?, ?, ?, ?, ?);
                    """,
                    (profile_id, band_idx, ftype, freq_hz, gain_db, q_factor),
                )

        active_row = con.execute(
            "SELECT profile_id FROM eq_profiles WHERE is_active_pc = 1 LIMIT 1;"
        ).fetchone()
        if active_row is None:
            con.execute("UPDATE eq_profiles SET is_active_pc = 1 WHERE profile_slug = 'flat';")


def _hydrate_eq_profiles(con: sqlite3.Connection) -> list[EqProfileSpec]:
    prof_rows = con.execute(
        """
        SELECT profile_id, profile_slug, headphone_model, target_curve,
               preamp_db, is_active_pc, source_notes
        FROM eq_profiles
        ORDER BY CASE WHEN profile_slug = 'flat' THEN 0 ELSE 1 END, profile_id ASC;
        """
    ).fetchall()

    band_rows = con.execute(
        """
        SELECT profile_id, band_index, filter_type, freq_hz, gain_db, q_factor
        FROM eq_profile_bands
        ORDER BY profile_id ASC, band_index ASC;
        """
    ).fetchall()

    bands_by_profile: dict[int, list[EqBandSpec]] = {}
    for row in band_rows:
        pid = int(row["profile_id"])
        ftype = str(row["filter_type"])
        bands_by_profile.setdefault(pid, []).append(
            EqBandSpec(
                band_index=int(row["band_index"]),
                filter_type=ftype,
                web_audio_type=FILTER_TO_WEB_AUDIO.get(ftype, "peaking"),
                freq_hz=float(row["freq_hz"]),
                gain_db=float(row["gain_db"]),
                q_factor=float(row["q_factor"]),
            )
        )

    profiles: list[EqProfileSpec] = []
    for row in prof_rows:
        pid = int(row["profile_id"])
        preamp_db = float(row["preamp_db"])
        bands = tuple(bands_by_profile.get(pid, ()))
        profiles.append(
            EqProfileSpec(
                profile_id=pid,
                profile_slug=str(row["profile_slug"]),
                headphone_model=str(row["headphone_model"]),
                target_curve=str(row["target_curve"]),
                preamp_db=preamp_db,
                is_active_pc=bool(int(row["is_active_pc"])),
                source_notes=str(row["source_notes"]) if row["source_notes"] is not None else None,
                bands=bands,
                lavfi_filter=build_lavfi_eq_filter(preamp_db, bands),
            )
        )
    return profiles


_DEFAULT_EQ_SLUGS: frozenset[str] = frozenset(p["profile_slug"] for p in DEFAULT_EQ_PRESETS)


def list_eq_profiles(con: sqlite3.Connection) -> list[EqProfileSpec]:
    """Devuelve todos los perfiles EQ evitando transacciones de escritura en lecturas habituales."""
    profiles = _hydrate_eq_profiles(con)
    existing_slugs = {p.profile_slug for p in profiles}
    if not _DEFAULT_EQ_SLUGS.issubset(existing_slugs) or not any(p.is_active_pc for p in profiles):
        ensure_default_eq_profiles(con)
        profiles = _hydrate_eq_profiles(con)
    return profiles


def get_eq_profile_by_slug(con: sqlite3.Connection, profile_slug: str) -> EqProfileSpec | None:
    """Obtiene un perfil EQ concreto por slug, o None si no existe."""
    profiles = list_eq_profiles(con)
    target = profile_slug.strip()
    for profile in profiles:
        if profile.profile_slug == target:
            return profile
    return None


def get_active_eq_profile(con: sqlite3.Connection) -> EqProfileSpec:
    """Devuelve el perfil EQ activo en PC (con fallback a 'flat')."""
    profiles = list_eq_profiles(con)
    for profile in profiles:
        if profile.is_active_pc:
            return profile
    return profiles[0]


def set_active_eq_profile(con: sqlite3.Connection, profile_slug: str) -> EqProfileSpec:
    """Activa exactamente un perfil EQ por slug de forma atómica."""
    ensure_default_eq_profiles(con)
    clean_slug = profile_slug.strip()
    row = con.execute(
        "SELECT profile_id FROM eq_profiles WHERE profile_slug = ? LIMIT 1;",
        (clean_slug,),
    ).fetchone()
    if row is None:
        raise LookupError(f"Perfil EQ no encontrado: {clean_slug}")

    with con:
        con.execute("UPDATE eq_profiles SET is_active_pc = 0 WHERE is_active_pc != 0;")
        con.execute(
            "UPDATE eq_profiles SET is_active_pc = 1 WHERE profile_slug = ?;",
            (clean_slug,),
        )

    active = get_eq_profile_by_slug(con, clean_slug)
    if active is None:
        raise LookupError(f"Perfil EQ no encontrado tras activación: {clean_slug}")
    return active
