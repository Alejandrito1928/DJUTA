"""Extractor de carátulas deduplicadas y generador de paleta HSL segura (WCAG AA/AAA)."""

from __future__ import annotations

import base64
import colorsys
import hashlib
import io
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mutagen.flac import Picture
from PIL import Image

DEFAULT_TEXT_CONTRAST_HEX = "#F5F7FA"
DEFAULT_MAX_THUMB_DIM = 512

FOLDER_COVER_CANDIDATES: tuple[str, ...] = (
    "cover.jpg",
    "cover.jpeg",
    "cover.png",
    "cover.webp",
    "folder.jpg",
    "folder.jpeg",
    "folder.png",
    "folder.webp",
    "front.jpg",
    "front.jpeg",
    "front.png",
    "album.jpg",
    "album.png",
)


@dataclass(frozen=True)
class CoverPalette:
    """Metadatos de miniatura WebP deduplicada y paleta segura para modo oscuro."""

    cover_hash: str
    thumb_rel_path: str
    width_px: int
    height_px: int
    dominant_hex: str
    accent_hex: str
    bg_dark_hex: str
    text_contrast_hex: str


def hex_to_rgb(hex_str: str) -> tuple[int, int, int]:
    """Convierte '#RRGGBB' a tupla RGB (0..255)."""
    cleaned = hex_str.strip().lstrip("#")
    if len(cleaned) != 6:
        raise ValueError(f"Color hex inválido: {hex_str}")
    return int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16)


def rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    """Convierte tupla RGB (0..255) a '#RRGGBB' en mayúsculas."""
    r = max(0, min(255, int(round(rgb[0]))))
    g = max(0, min(255, int(round(rgb[1]))))
    b = max(0, min(255, int(round(rgb[2]))))
    return f"#{r:02X}{g:02X}{b:02X}"


def _linearize_channel(channel_8bit: int) -> float:
    c = channel_8bit / 255.0
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def relative_luminance(rgb: tuple[int, int, int]) -> float:
    """Calcula luminancia relativa sRGB según especificación WCAG 2.1."""
    r, g, b = rgb
    return (
        0.2126 * _linearize_channel(r)
        + 0.7152 * _linearize_channel(g)
        + 0.0722 * _linearize_channel(b)
    )


def contrast_ratio(hex1: str, hex2: str) -> float:
    """Devuelve el ratio de contraste WCAG 2.1 (1.0 a 21.0) entre dos colores hex."""
    l1 = relative_luminance(hex_to_rgb(hex1))
    l2 = relative_luminance(hex_to_rgb(hex2))
    brighter = max(l1, l2)
    darker = min(l1, l2)
    return (brighter + 0.05) / (darker + 0.05)


def _hls_to_hex(h: float, l: float, s: float) -> str:
    r_f, g_f, b_f = colorsys.hls_to_rgb(h % 1.0, max(0.0, min(1.0, l)), max(0.0, min(1.0, s)))
    return rgb_to_hex((int(round(r_f * 255.0)), int(round(g_f * 255.0)), int(round(b_f * 255.0))))


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _circular_hue_distance(h1: float, h2: float) -> float:
    diff = abs(h1 - h2) % 1.0
    return min(diff, 1.0 - diff)


def _flatten_rgba_to_dark(img: Image.Image) -> Image.Image:
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (18, 18, 24, 255))
        return Image.alpha_composite(bg, rgba).convert("RGB")
    return img.convert("RGB")


def _extract_quantized_clusters(img: Image.Image, num_colors: int = 8) -> list[tuple[int, tuple[int, int, int]]]:
    rgb_img = _flatten_rgba_to_dark(img)
    small = rgb_img.resize((64, 64), Image.Resampling.BILINEAR)
    quantized = small.quantize(colors=num_colors, method=Image.Quantize.MEDIANCUT)
    palette_data = quantized.getpalette() or []
    counts = quantized.getcolors(maxcolors=num_colors) or []

    clusters: list[tuple[int, tuple[int, int, int]]] = []
    for count, idx in counts:
        base = idx * 3
        if base + 2 < len(palette_data):
            rgb = (int(palette_data[base]), int(palette_data[base + 1]), int(palette_data[base + 2]))
            clusters.append((int(count), rgb))

    if not clusters:
        clusters.append((4096, (48, 52, 70)))

    clusters.sort(key=lambda item: item[0], reverse=True)
    return clusters


def compute_safe_dark_palette(img: Image.Image) -> dict[str, str]:
    """Calcula dominant_hex, accent_hex, bg_dark_hex y text_contrast_hex seguros en HSL."""
    clusters = _extract_quantized_clusters(img, num_colors=8)
    total_pixels = sum(c for c, _ in clusters) or 1

    # Convertir clústeres a (peso, rgb, h, l, s)
    hls_clusters: list[tuple[float, tuple[int, int, int], float, float, float]] = []
    for count, rgb in clusters:
        h, l, s = colorsys.rgb_to_hls(rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0)
        hls_clusters.append((count / total_pixels, rgb, h, l, s))

    # Elegir dominante favoreciendo área y algo de presencia cromática sin perder monocromos
    dom_choice = max(
        hls_clusters,
        key=lambda c: c[0] * (0.65 + 0.70 * c[4]) * (1.0 - 0.25 * abs(c[3] - 0.45)),
    )
    _, _, dom_h, dom_l, dom_s = dom_choice

    # Elegir acento distinto en tono/saturación si existe un candidato suficiente
    accent_candidates = [
        c for c in hls_clusters if c[0] >= 0.03 and _circular_hue_distance(c[2], dom_h) >= 0.08
    ]
    if accent_candidates:
        acc_choice = max(
            accent_candidates,
            key=lambda c: (0.45 + 1.2 * c[4]) * (0.4 + c[0]) * (0.7 + _circular_hue_distance(c[2], dom_h)),
        )
        acc_h, acc_l, acc_s = acc_choice[2], acc_choice[3], acc_choice[4]
    else:
        acc_h = (dom_h + 0.08) % 1.0 if dom_s > 0.10 else dom_h
        acc_l = dom_l
        acc_s = dom_s

    is_monochrome = dom_s < 0.08 and acc_s < 0.10

    if is_monochrome:
        bg_s = _clamp(dom_s, 0.0, 0.08)
        dom_norm_s = _clamp(dom_s, 0.0, 0.10)
        acc_norm_s = _clamp(max(acc_s, 0.14), 0.14, 0.28)
    else:
        bg_s = _clamp(dom_s * 0.55, 0.14, 0.44)
        dom_norm_s = _clamp(dom_s * 0.75, 0.18, 0.62)
        acc_norm_s = _clamp(max(acc_s, 0.52), 0.50, 0.78)

    bg_l = _clamp(0.11 + (dom_l * 0.05), 0.09, 0.17)
    dom_norm_l = _clamp(0.20 + (dom_l * 0.08), 0.18, 0.30)
    acc_norm_l = _clamp(0.58 + (acc_l * 0.12), 0.58, 0.72)

    text_hex = DEFAULT_TEXT_CONTRAST_HEX

    # Garantizar WCAG AAA (>= 7.0) para texto claro sobre bg_dark_hex
    bg_hex = _hls_to_hex(dom_h, bg_l, bg_s)
    while contrast_ratio(text_hex, bg_hex) < 7.0 and bg_l > 0.04:
        bg_l = max(0.04, bg_l - 0.015)
        bg_hex = _hls_to_hex(dom_h, bg_l, bg_s)

    # Garantizar WCAG AA (>= 4.5) para texto claro sobre dominant_hex
    dom_hex = _hls_to_hex(dom_h, dom_norm_l, dom_norm_s)
    while contrast_ratio(text_hex, dom_hex) < 4.5 and dom_norm_l > 0.08:
        dom_norm_l = max(0.08, dom_norm_l - 0.02)
        dom_hex = _hls_to_hex(dom_h, dom_norm_l, dom_norm_s)

    # Garantizar WCAG AA (>= 4.5) para accent_hex sobre bg_dark_hex
    acc_hex = _hls_to_hex(acc_h, acc_norm_l, acc_norm_s)
    while contrast_ratio(acc_hex, bg_hex) < 4.5 and acc_norm_l < 0.88:
        acc_norm_l = min(0.88, acc_norm_l + 0.025)
        acc_hex = _hls_to_hex(acc_h, acc_norm_l, acc_norm_s)

    return {
        "dominant_hex": dom_hex,
        "accent_hex": acc_hex,
        "bg_dark_hex": bg_hex,
        "text_contrast_hex": text_hex,
    }


def extract_embedded_cover_bytes(audio_obj: Any) -> bytes | None:
    """Extrae bytes de carátula incrustada desde FLAC, OggOpus, MP3 (APIC) o MP4 (covr)."""
    if audio_obj is None:
        return None

    # 1. FLAC nativo (.pictures)
    pictures = getattr(audio_obj, "pictures", None)
    if pictures:
        front = [p for p in pictures if getattr(p, "type", None) == 3 and getattr(p, "data", None)]
        chosen = front[0] if front else next((p for p in pictures if getattr(p, "data", None)), None)
        if chosen is not None:
            return bytes(chosen.data)

    tags = getattr(audio_obj, "tags", None)
    if not tags:
        return None

    # 2. OggOpus / Vorbis Comments: metadata_block_picture (base64 de FLAC Picture)
    raw_mbp = None
    if hasattr(tags, "get"):
        raw_mbp = tags.get("metadata_block_picture") or tags.get("METADATA_BLOCK_PICTURE")
    if raw_mbp:
        entries = raw_mbp if isinstance(raw_mbp, list) else [raw_mbp]
        best_data: bytes | None = None
        for b64_item in entries:
            try:
                pic = Picture(base64.b64decode(str(b64_item)))
                if pic.data:
                    if pic.type == 3:
                        return bytes(pic.data)
                    if best_data is None:
                        best_data = bytes(pic.data)
            except Exception:
                continue
        if best_data is not None:
            return best_data

    # 3. ID3 (MP3): frames APIC
    if hasattr(tags, "getall"):
        apics = tags.getall("APIC")
        if apics:
            front = [a for a in apics if getattr(a, "type", None) == 3 and getattr(a, "data", None)]
            chosen = front[0] if front else next((a for a in apics if getattr(a, "data", None)), None)
            if chosen is not None:
                return bytes(chosen.data)

    # 4. MP4 / M4A: átomo 'covr'
    if "covr" in tags:
        covers = tags["covr"]
        if covers:
            return bytes(covers[0])

    return None


def find_folder_cover_bytes(audio_path: Path) -> bytes | None:
    """Busca cover.jpg/folder.jpg/cover.png (case-insensitive) en la carpeta del álbum."""
    parent = audio_path.parent
    if not parent.is_dir():
        return None

    by_lower: dict[str, Path] = {}
    for entry in parent.iterdir():
        if entry.is_file():
            by_lower[entry.name.lower()] = entry

    for candidate in FOLDER_COVER_CANDIDATES:
        match = by_lower.get(candidate)
        if match is not None:
            try:
                return match.read_bytes()
            except OSError:
                return None
    return None


def process_and_store_cover(
    con: sqlite3.Connection,
    raw_bytes: bytes,
    covers_dir: Path,
    *,
    rel_prefix: str = "data/covers",
    max_dim: int = DEFAULT_MAX_THUMB_DIM,
) -> CoverPalette | None:
    """Deduplica portada por SHA-256, genera miniatura WebP <= 512px y persiste paleta HSL."""
    if not raw_bytes:
        return None

    cover_hash = hashlib.sha256(raw_bytes).hexdigest()
    thumb_filename = f"{cover_hash}.webp"
    thumb_rel_path = f"{rel_prefix.rstrip('/')}/{thumb_filename}"
    thumb_abs_path = covers_dir / thumb_filename

    existing = con.execute(
        """
        SELECT cover_hash, thumb_rel_path, width_px, height_px,
               dominant_hex, accent_hex, bg_dark_hex, text_contrast_hex
        FROM cover_artworks
        WHERE cover_hash = ?
        LIMIT 1;
        """,
        (cover_hash,),
    ).fetchone()
    if existing is not None and thumb_abs_path.is_file():
        return CoverPalette(
            cover_hash=str(existing["cover_hash"]),
            thumb_rel_path=str(existing["thumb_rel_path"]),
            width_px=int(existing["width_px"]),
            height_px=int(existing["height_px"]),
            dominant_hex=str(existing["dominant_hex"]),
            accent_hex=str(existing["accent_hex"]),
            bg_dark_hex=str(existing["bg_dark_hex"]),
            text_contrast_hex=str(existing["text_contrast_hex"]),
        )

    try:
        with Image.open(io.BytesIO(raw_bytes)) as src_img:
            rgb_img = _flatten_rgba_to_dark(src_img)
            rgb_img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            width_px, height_px = rgb_img.size
            palette = compute_safe_dark_palette(rgb_img)

            covers_dir.mkdir(parents=True, exist_ok=True)
            rgb_img.save(thumb_abs_path, format="WEBP", quality=82, method=4)
    except Exception:
        return None

    con.execute(
        """
        INSERT INTO cover_artworks (
            cover_hash, thumb_rel_path, width_px, height_px,
            dominant_hex, accent_hex, bg_dark_hex, text_contrast_hex
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(cover_hash) DO UPDATE SET
            thumb_rel_path = excluded.thumb_rel_path,
            width_px = excluded.width_px,
            height_px = excluded.height_px,
            dominant_hex = excluded.dominant_hex,
            accent_hex = excluded.accent_hex,
            bg_dark_hex = excluded.bg_dark_hex,
            text_contrast_hex = excluded.text_contrast_hex;
        """,
        (
            cover_hash,
            thumb_rel_path,
            width_px,
            height_px,
            palette["dominant_hex"],
            palette["accent_hex"],
            palette["bg_dark_hex"],
            palette["text_contrast_hex"],
        ),
    )

    return CoverPalette(
        cover_hash=cover_hash,
        thumb_rel_path=thumb_rel_path,
        width_px=width_px,
        height_px=height_px,
        dominant_hex=palette["dominant_hex"],
        accent_hex=palette["accent_hex"],
        bg_dark_hex=palette["bg_dark_hex"],
        text_contrast_hex=palette["text_contrast_hex"],
    )
