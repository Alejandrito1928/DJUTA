"""Generador procedural del icono nativo rojo vino (.ico multi-resolución) de DJUTA."""

from __future__ import annotations

import math
import struct
import zlib
from functools import lru_cache
from pathlib import Path

from src.core.config import default_project_root

ICON_SIZES: tuple[int, ...] = (16, 32, 48, 256)
DEFAULT_ICON_REL_PATH = Path("data/assets/djuta.ico")
_ICO_MAGIC = b"\x00\x00\x01\x00"

# Paleta oficial DJUTA (rojo vino + acento rosa marfil + fondo profundo)
_WINE_PRIMARY = (122, 31, 43)   # #7A1F2B
_WINE_DEEP = (92, 22, 32)       # #5C1620
_WINE_DARK = (22, 8, 12)        # #16080C
_ROSE_ACCENT = (212, 106, 126)  # #D46A7E
_IVORY_PLAY = (247, 214, 219)   # #F7D6DB


def _lerp_channel(c0: int, c1: int, t: float) -> int:
    return max(0, min(255, int(round(c0 + (c1 - c0) * t))))


def _blend_rgba(
    bg: tuple[int, int, int, int],
    fg: tuple[int, int, int],
    alpha: float,
) -> tuple[int, int, int, int]:
    if alpha <= 0.0:
        return bg
    if alpha >= 1.0:
        return (fg[0], fg[1], fg[2], 255)
    bg_a = bg[3] / 255.0
    out_a = alpha + bg_a * (1.0 - alpha)
    if out_a <= 1e-6:
        return (0, 0, 0, 0)
    r = int(round((fg[0] * alpha + bg[0] * bg_a * (1.0 - alpha)) / out_a))
    g = int(round((fg[1] * alpha + bg[1] * bg_a * (1.0 - alpha)) / out_a))
    b = int(round((fg[2] * alpha + bg[2] * bg_a * (1.0 - alpha)) / out_a))
    return (
        max(0, min(255, r)),
        max(0, min(255, g)),
        max(0, min(255, b)),
        max(0, min(255, int(round(out_a * 255.0)))),
    )


def _signed_distance_rounded_box(px: float, py: float, half_extent: float, radius: float) -> float:
    qx = abs(px) - (half_extent - radius)
    qy = abs(py) - (half_extent - radius)
    outside = math.hypot(max(qx, 0.0), max(qy, 0.0))
    inside = min(max(qx, qy), 0.0)
    return outside + inside - radius


def _point_to_segment_distance(
    px: float,
    py: float,
    ax: float,
    ay: float,
    bx: float,
    by: float,
) -> float:
    abx = bx - ax
    aby = by - ay
    ab_len_sq = abx * abx + aby * aby
    if ab_len_sq <= 1e-9:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * abx + (py - ay) * aby) / ab_len_sq))
    cx = ax + t * abx
    cy = ay + t * aby
    return math.hypot(px - cx, py - cy)


def _signed_distance_triangle(
    px: float,
    py: float,
    v0: tuple[float, float],
    v1: tuple[float, float],
    v2: tuple[float, float],
) -> float:
    x0, y0 = v0
    x1, y1 = v1
    x2, y2 = v2
    d0 = _point_to_segment_distance(px, py, x0, y0, x1, y1)
    d1 = _point_to_segment_distance(px, py, x1, y1, x2, y2)
    d2 = _point_to_segment_distance(px, py, x2, y2, x0, y0)
    min_dist = d0 if d0 < d1 else d1
    if d2 < min_dist:
        min_dist = d2

    s0 = (px - x0) * (y1 - y0) - (py - y0) * (x1 - x0)
    s1 = (px - x1) * (y2 - y1) - (py - y1) * (x2 - x1)
    s2 = (px - x2) * (y0 - y2) - (py - y2) * (x0 - x2)
    inside = (s0 >= 0.0 and s1 >= 0.0 and s2 >= 0.0) or (
        s0 <= 0.0 and s1 <= 0.0 and s2 <= 0.0
    )
    return -min_dist if inside else min_dist


def _render_icon_rgba(size: int) -> list[tuple[int, int, int, int]]:
    """Renderiza el emblema rojo vino DJUTA con antialiasing en coordenadas normalizadas."""
    if size <= 0:
        raise ValueError(f"Tamaño de icono inválido: {size}")

    aa = 2.0 / float(size)
    # Triángulo de reproducción centrado visualmente (+0.04 en X)
    tri_v0 = (-0.17, -0.24)
    tri_v1 = (-0.17, 0.24)
    tri_v2 = (0.25, 0.0)

    pixels: list[tuple[int, int, int, int]] = []
    for y in range(size):
        ny = ((y + 0.5) / float(size)) * 2.0 - 1.0
        for x in range(size):
            nx = ((x + 0.5) / float(size)) * 2.0 - 1.0

            box_dist = _signed_distance_rounded_box(nx, ny, half_extent=0.92, radius=0.34)
            box_cov = max(0.0, min(1.0, 0.5 - box_dist / aa))
            if box_cov <= 0.0:
                pixels.append((0, 0, 0, 0))
                continue

            # Gradiente diagonal suave rojo vino
            grad_t = max(0.0, min(1.0, (nx + ny + 1.6) / 3.2))
            base_rgb = (
                _lerp_channel(_WINE_PRIMARY[0], _WINE_DEEP[0], grad_t),
                _lerp_channel(_WINE_PRIMARY[1], _WINE_DEEP[1], grad_t),
                _lerp_channel(_WINE_PRIMARY[2], _WINE_DEEP[2], grad_t),
            )
            # Borde exterior sutil oscuro en el último ~6 %
            if box_dist > -0.07:
                edge_t = max(0.0, min(1.0, (box_dist + 0.07) / 0.07))
                base_rgb = (
                    _lerp_channel(base_rgb[0], _WINE_DARK[0], edge_t * 0.65),
                    _lerp_channel(base_rgb[1], _WINE_DARK[1], edge_t * 0.65),
                    _lerp_channel(base_rgb[2], _WINE_DARK[2], edge_t * 0.65),
                )

            px_rgba: tuple[int, int, int, int] = (
                base_rgb[0],
                base_rgb[1],
                base_rgb[2],
                max(0, min(255, int(round(box_cov * 255.0)))),
            )

            radial = math.hypot(nx, ny)
            if radial <= 0.63 + aa:
                # Disco interior de vinilo oscuro
                disc_cov = max(0.0, min(1.0, 0.5 - (radial - 0.58) / aa))
                if disc_cov > 0.0:
                    px_rgba = _blend_rgba(px_rgba, _WINE_DARK, disc_cov * 0.92 * box_cov)

                # Anillo acento rosa vino alrededor del disco
                ring_dist = abs(radial - 0.60) - 0.03
                ring_cov = max(0.0, min(1.0, 0.5 - ring_dist / aa))
                if ring_cov > 0.0:
                    px_rgba = _blend_rgba(px_rgba, _ROSE_ACCENT, ring_cov * 0.85 * box_cov)

            # Triángulo Play en marfil rosado
            if -0.17 - aa <= nx <= 0.25 + aa and -0.24 - aa <= ny <= 0.24 + aa:
                tri_dist = _signed_distance_triangle(nx, ny, tri_v0, tri_v1, tri_v2)
                tri_cov = max(0.0, min(1.0, 0.5 - tri_dist / aa))
                if tri_cov > 0.0:
                    px_rgba = _blend_rgba(px_rgba, _IVORY_PLAY, tri_cov * box_cov)

            pixels.append(px_rgba)

    return pixels


def _encode_dib_bgra(size: int, pixels: list[tuple[int, int, int, int]]) -> bytes:
    """Codifica una imagen RGBA en DIB 32-bit BGRA bottom-up para entradas ICO <= 48 px."""
    rows = bytearray()
    for y in range(size - 1, -1, -1):
        row_start = y * size
        for r, g, b, a in pixels[row_start : row_start + size]:
            rows.extend((b, g, r, a))

    # Máscara AND de 1 bpp alineada a 4 bytes por fila (ceros: canal alfa manda en 32 bpp)
    and_row_bytes = ((size + 31) // 32) * 4
    and_mask = b"\x00" * (and_row_bytes * size)

    bmp_header = struct.pack(
        "<IiiHHIIiiII",
        40,
        size,
        size * 2,
        1,
        32,
        0,
        len(rows) + len(and_mask),
        0,
        0,
        0,
        0,
    )
    return bmp_header + bytes(rows) + and_mask


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _encode_png_rgba(size: int, pixels: list[tuple[int, int, int, int]]) -> bytes:
    """Codifica una imagen RGBA como PNG válido (usado para el frame de 256x256 en .ico)."""
    raw = bytearray()
    for y in range(size):
        raw.append(0)  # Filter type 0 (None)
        row_start = y * size
        for r, g, b, a in pixels[row_start : row_start + size]:
            raw.extend((r, g, b, a))

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=9)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


@lru_cache(maxsize=4)
def build_djuta_ico_bytes(sizes: tuple[int, ...] = ICON_SIZES) -> bytes:
    """Construye un archivo .ico multi-resolución rojo vino de DJUTA en memoria (0 dependencias)."""
    if not sizes:
        raise ValueError("Debe especificarse al menos una resolución para el icono .ico")

    normalized_sizes = tuple(int(s) for s in sizes)
    images: list[tuple[int, bytes]] = []
    for sz in normalized_sizes:
        pixels = _render_icon_rgba(sz)
        payload = _encode_png_rgba(sz, pixels) if sz >= 256 else _encode_dib_bgra(sz, pixels)
        images.append((sz, payload))

    ico_header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = bytearray()
    blobs = bytearray()

    for sz, payload in images:
        dim_byte = 0 if sz >= 256 else sz
        entries.extend(
            struct.pack(
                "<BBBBHHII",
                dim_byte,
                dim_byte,
                0,
                0,
                1,
                32,
                len(payload),
                offset,
            )
        )
        blobs.extend(payload)
        offset += len(payload)

    return ico_header + bytes(entries) + bytes(blobs)


def ensure_djuta_icon(dest_path: Path | None = None, *, force: bool = False) -> Path:
    """Genera y guarda data/assets/djuta.ico si no existe o está corrupto."""
    target = (
        dest_path.resolve()
        if dest_path is not None
        else (default_project_root() / DEFAULT_ICON_REL_PATH).resolve()
    )
    if not force and target.is_file():
        try:
            header = target.read_bytes()[:4]
            if header == _ICO_MAGIC and target.stat().st_size > 22:
                return target
        except OSError:
            pass

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(build_djuta_ico_bytes())
    return target
