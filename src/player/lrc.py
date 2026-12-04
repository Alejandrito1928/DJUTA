"""Parser determinista de archivos de letras sincronizadas (.lrc)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

_LRC_TIMESTAMP_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
_LRC_INLINE_WORD_RE = re.compile(r"<\d{1,3}:\d{2}(?:[.:]\d{1,3})?>")
_LRC_METADATA_RE = re.compile(r"^\[([a-zA-Z]{1,10}):([^\]]*)\]\s*$")
_MULTI_SPACE_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class LrcLine:
    """Línea individual sincronizada de un archivo .lrc."""

    time_ms: int
    time_sec: float
    text: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "time_ms": self.time_ms,
            "time_sec": self.time_sec,
            "text": self.text,
        }


@dataclass(frozen=True)
class ParsedLyrics:
    """Resultado normalizado del parseo de letras (.lrc o texto plano)."""

    has_lrc: bool
    is_synced: bool
    source: str
    metadata: dict[str, str] = field(default_factory=dict)
    lines: list[LrcLine] = field(default_factory=list)
    plain_lyrics: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "has_lrc": self.has_lrc,
            "is_synced": self.is_synced,
            "source": self.source,
            "metadata": dict(self.metadata),
            "lines": [line.to_dict() for line in self.lines],
            "plain_lyrics": self.plain_lyrics,
        }


def _fraction_to_ms(raw_fraction: str | None) -> int:
    if not raw_fraction:
        return 0
    if len(raw_fraction) == 1:
        return int(raw_fraction) * 100
    if len(raw_fraction) == 2:
        return int(raw_fraction) * 10
    return int(raw_fraction[:3])


def has_lrc_timestamps(raw_text: str | None) -> bool:
    """Detecta si un texto contiene marcas de tiempo LRC [mm:ss], [mm:ss.xx] o [mm:ss.xxx]."""
    if not raw_text:
        return False
    return _LRC_TIMESTAMP_RE.search(raw_text) is not None


def strip_lrc_tags(raw_text: str) -> str:
    """Elimina marcas [mm:ss.xx], tags <mm:ss.xx> y cabeceras [ti:...] dejando texto limpio."""
    lines: list[str] = []
    for raw_line in raw_text.splitlines():
        stripped = raw_line.strip()
        if not stripped or _LRC_METADATA_RE.match(stripped):
            continue
        without_ts = _LRC_INLINE_WORD_RE.sub("", _LRC_TIMESTAMP_RE.sub("", stripped)).strip()
        normalized = _MULTI_SPACE_RE.sub(" ", without_ts)
        if normalized:
            lines.append(normalized)
    return "\n".join(lines).strip()


def parse_lrc_text(raw_text: str, *, source: str = "local_lrc_file") -> ParsedLyrics:
    """Parsea texto .lrc (archivo o incrustado) limpiando pausas vacías y timestamps duplicados."""
    cleaned = raw_text.lstrip("\ufeff").strip()
    if not cleaned:
        return ParsedLyrics(
            has_lrc=False,
            is_synced=False,
            source="none",
            metadata={},
            lines=[],
            plain_lyrics=None,
        )

    metadata: dict[str, str] = {}
    offset_ms = 0
    raw_entries: list[tuple[int, int, str]] = []
    plain_fallback_lines: list[str] = []
    saw_timestamps = False
    seq = 0

    for raw_line in cleaned.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        matches = list(_LRC_TIMESTAMP_RE.finditer(line))
        if matches:
            saw_timestamps = True
            lyric_text = _LRC_INLINE_WORD_RE.sub("", _LRC_TIMESTAMP_RE.sub("", line)).strip()
            lyric_text = _MULTI_SPACE_RE.sub(" ", lyric_text)
            # Ignorar líneas con timestamp vacío (pausas/marcas de cierre como "[01:06.85]")
            if not lyric_text:
                continue
            for match in matches:
                minutes = int(match.group(1))
                seconds = int(match.group(2))
                millis = _fraction_to_ms(match.group(3))
                base_ms = (minutes * 60 + seconds) * 1000 + millis
                raw_entries.append((base_ms, seq, lyric_text))
                seq += 1
            plain_fallback_lines.append(lyric_text)
            continue

        meta_match = _LRC_METADATA_RE.match(line)
        if meta_match:
            key = meta_match.group(1).strip().lower()
            val = meta_match.group(2).strip()
            if key == "offset":
                try:
                    offset_ms = int(float(val))
                except ValueError:
                    pass
            elif val:
                metadata[key] = val
            continue

        plain_fallback_lines.append(line)

    if not raw_entries:
        if saw_timestamps and not plain_fallback_lines:
            return ParsedLyrics(
                has_lrc=False,
                is_synced=False,
                source="none",
                metadata=metadata,
                lines=[],
                plain_lyrics=None,
            )
        plain = "\n".join(plain_fallback_lines).strip() or cleaned
        return ParsedLyrics(
            has_lrc=False,
            is_synced=False,
            source=source,
            metadata=metadata,
            lines=[],
            plain_lyrics=plain,
        )

    adjusted_entries: list[tuple[int, int, str]] = []
    for base_ms, order_idx, text in raw_entries:
        adj_ms = max(0, base_ms + offset_ms)
        adjusted_entries.append((adj_ms, order_idx, text))

    adjusted_entries.sort(key=lambda item: (item[0], item[1]))

    lines: list[LrcLine] = []
    for time_ms, _, text in adjusted_entries:
        if lines and lines[-1].time_ms == time_ms and lines[-1].text == text:
            continue
        lines.append(
            LrcLine(
                time_ms=time_ms,
                time_sec=round(time_ms / 1000.0, 3),
                text=text,
            )
        )

    plain_text = "\n".join(line.text for line in lines if line.text).strip() or None

    return ParsedLyrics(
        has_lrc=True,
        is_synced=True,
        source=source,
        metadata=metadata,
        lines=lines,
        plain_lyrics=plain_text,
    )
