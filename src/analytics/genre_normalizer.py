"""Normalizador extensible de géneros crudos a macro-géneros canónicos de DJUTA."""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from typing import Iterable

MACRO_GENRE_CATALOG: dict[str, tuple[str, int, int]] = {
    "reggaeton_urbano": ("Reggaetón y Urbano", 0, 10),
    "salsa_latina": ("Salsa y Latina", 0, 20),
    "funk_br": ("Funk Brasileño", 0, 30),
    "rnb_soul": ("R&B y Soul", 0, 40),
    "pop_clasico": ("Pop y Clásicos", 0, 50),
    "jpop_citypop": ("J-Pop y City Pop", 0, 60),
    "electronica": ("Electrónica", 0, 70),
    "piano_estudio": ("Piano de Estudio", 1, 80),
    "instrumental_fondo": ("Instrumental y Fondo", 1, 85),
    "otro": ("Otro", 0, 99),
}

# Reglas ordenadas de más específica a más general (texto ya normalizado sin tildes).
MACRO_GENRE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "piano_estudio",
        (
            "solo piano",
            "study piano",
            "classical piano",
            "piano estudio",
            "piano de estudio",
            "soft piano",
            "modern classical",
            "neoclassical",
            "piano",
        ),
    ),
    (
        "instrumental_fondo",
        (
            "lofi",
            "lo-fi",
            "lo fi",
            "chillhop",
            "study beats",
            "white noise",
            "brown noise",
            "pink noise",
            "rain sounds",
            "ambient",
            "sleep",
            "meditation",
            "focus",
            "concentration",
            "instrumental",
            "fondo",
            "estudio",
        ),
    ),
    (
        "reggaeton_urbano",
        (
            "reggaeton",
            "latin urban",
            "urbano",
            "dembow",
            "perreo",
            "latin trap",
            "trap latino",
            "neoperreo",
            "malianteo",
            "moombahton",
            "latin hip hop",
        ),
    ),
    (
        "funk_br",
        (
            "baile funk",
            "funk carioca",
            "funk brasileiro",
            "funk br",
            "brazilian funk",
            "brega funk",
            "funk mandelao",
            "funk ostentacao",
            "phonk brasileiro",
            "mtg",
        ),
    ),
    (
        "jpop_citypop",
        (
            "j-pop",
            "jpop",
            "city pop",
            "citypop",
            "j-rock",
            "jrock",
            "anime",
            "anisong",
            "shibuya-kei",
            "kayokyoku",
            "japanese pop",
            "vocaloid",
            "future funk",
        ),
    ),
    (
        "salsa_latina",
        (
            "salsa",
            "bachata",
            "merengue",
            "cumbia",
            "timba",
            "son cubano",
            "bolero",
            "vallenato",
            "tropical",
            "latin pop",
            "latina",
            "latino",
            "mambo",
            "cha-cha",
            "rumba",
            "latin jazz",
        ),
    ),
    (
        "rnb_soul",
        (
            "r&b",
            "rnb",
            "r'n'b",
            "neo-soul",
            "neo soul",
            "soul",
            "motown",
            "quiet storm",
            "rhythm and blues",
            "gospel",
            "blues",
        ),
    ),
    (
        "electronica",
        (
            "electronic",
            "electronica",
            "edm",
            "house",
            "techno",
            "trance",
            "drum and bass",
            "dnb",
            "dubstep",
            "synthwave",
            "retrowave",
            "chillwave",
            "vaporwave",
            "idm",
            "uk garage",
            "breakbeat",
            "eurodance",
            "electro",
        ),
    ),
    (
        "pop_clasico",
        (
            "synth-pop",
            "synthpop",
            "dance pop",
            "indie pop",
            "pop rock",
            "pop",
            "classic rock",
            "soft rock",
            "indie rock",
            "rock",
            "disco",
            "new wave",
            "oldies",
            "80s",
            "90s",
            "alternative",
            "britpop",
            "ballad",
        ),
    ),
)

_WHITESPACE_RE = re.compile(r"\s+")
_SLUG_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_SPLIT_DELIM_RE = re.compile(r"\s*(?:;|//|/|\||,)\s*")


def normalize_genre_text(raw: str) -> str:
    """Normaliza tildes, mayúsculas y espacios manteniendo símbolos como '&' o '-'."""
    decomposed = unicodedata.normalize("NFKD", raw.strip())
    ascii_folded = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return _WHITESPACE_RE.sub(" ", ascii_folded.lower()).strip()


def split_raw_genres(raw: str | Iterable[str] | None) -> list[str]:
    """Separa cadenas multi-género sin romper etiquetas como 'R&B'."""
    if raw is None:
        return []
    items = [raw] if isinstance(raw, str) else list(raw)
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = str(item or "").strip()
        if not text:
            continue
        for part in _SPLIT_DELIM_RE.split(text):
            cleaned = _WHITESPACE_RE.sub(" ", part.strip())
            if not cleaned:
                continue
            key = cleaned.lower()
            if key not in seen:
                seen.add(key)
                result.append(cleaned)
    return result


def slugify_genre(raw: str) -> str:
    """Genera un slug único ASCII limpio para la tabla genres."""
    norm = normalize_genre_text(raw).replace("&", "and").replace("'", "")
    slug = _SLUG_NON_ALNUM_RE.sub("-", norm).strip("-")
    return slug or "unknown"


def _match_text_to_macro_genre(norm_text: str) -> str | None:
    if not norm_text:
        return None
    for macro_slug, keywords in MACRO_GENRE_RULES:
        for kw in keywords:
            if kw in norm_text:
                return macro_slug
    return None


def ensure_macro_genres_seeded(con: sqlite3.Connection) -> None:
    """Garantiza que los macro-géneros por defecto existan en la tabla macro_genres."""
    con.executemany(
        """
        INSERT OR IGNORE INTO macro_genres (
            macro_genre_slug, display_name, is_study_background, sort_order
        )
        VALUES (?, ?, ?, ?);
        """,
        [
            (slug, display_name, is_bg, sort_order)
            for slug, (display_name, is_bg, sort_order) in MACRO_GENRE_CATALOG.items()
        ],
    )


def classify_macro_genre(
    raw_genres: list[str],
    *,
    relative_posix_path: str = "",
    artist_name: str = "",
    track_title: str = "",
    con: sqlite3.Connection | None = None,
) -> str:
    """Clasifica una pista en un macro-género limpio respetando ediciones en BD."""
    if con is not None:
        for raw_g in raw_genres:
            slug = slugify_genre(raw_g)
            row = con.execute(
                """
                SELECT macro_genre_slug FROM genres
                WHERE genre_slug = ? AND macro_genre_slug IS NOT NULL
                LIMIT 1;
                """,
                (slug,),
            ).fetchone()
            if row is not None and row[0]:
                return str(row[0])

    for raw_g in raw_genres:
        matched = _match_text_to_macro_genre(normalize_genre_text(raw_g))
        if matched is not None:
            return matched

    path_hint = normalize_genre_text(relative_posix_path.replace("/", " ").replace("_", " ").replace("-", " "))
    matched_path = _match_text_to_macro_genre(path_hint)
    if matched_path is not None:
        return matched_path

    meta_hint = normalize_genre_text(f"{artist_name} {track_title}")
    matched_meta = _match_text_to_macro_genre(meta_hint)
    if matched_meta is not None:
        return matched_meta

    return "otro"


def assign_track_genres(
    con: sqlite3.Connection,
    track_id: int,
    raw_genres: list[str],
    *,
    relative_posix_path: str = "",
    artist_name: str = "",
    track_title: str = "",
) -> str:
    """Guarda géneros crudos en genres/track_genres, asigna macro_genre_slug y etiqueta estudio."""
    ensure_macro_genres_seeded(con)

    for raw_g in raw_genres:
        g_name = _WHITESPACE_RE.sub(" ", raw_g.strip())
        if not g_name:
            continue
        g_slug = slugify_genre(g_name)
        inferred_macro = _match_text_to_macro_genre(normalize_genre_text(g_name)) or "otro"
        con.execute(
            """
            INSERT OR IGNORE INTO genres (genre_slug, genre_name, macro_genre_slug)
            VALUES (?, ?, ?);
            """,
            (g_slug, g_name, inferred_macro),
        )
        genre_row = con.execute(
            "SELECT genre_id FROM genres WHERE genre_slug = ? LIMIT 1;",
            (g_slug,),
        ).fetchone()
        if genre_row is not None:
            con.execute(
                """
                INSERT OR IGNORE INTO track_genres (track_id, genre_id)
                VALUES (?, ?);
                """,
                (track_id, int(genre_row[0])),
            )

    macro_slug = classify_macro_genre(
        raw_genres,
        relative_posix_path=relative_posix_path,
        artist_name=artist_name,
        track_title=track_title,
        con=con,
    )

    con.execute(
        """
        UPDATE tracks
        SET macro_genre_slug = ?
        WHERE track_id = ?;
        """,
        (macro_slug, track_id),
    )

    mg_row = con.execute(
        """
        SELECT display_name, is_study_background
        FROM macro_genres
        WHERE macro_genre_slug = ?
        LIMIT 1;
        """,
        (macro_slug,),
    ).fetchone()

    if mg_row is not None and int(mg_row["is_study_background"]) == 1:
        con.execute(
            """
            INSERT OR IGNORE INTO tags (tag_slug, tag_name, tag_category, exclude_from_wrapped)
            VALUES (?, ?, 'study_filter', 1);
            """,
            (macro_slug, str(mg_row["display_name"])),
        )
        tag_row = con.execute(
            "SELECT tag_id FROM tags WHERE tag_slug = ? LIMIT 1;",
            (macro_slug,),
        ).fetchone()
        if tag_row is not None:
            con.execute(
                """
                INSERT OR IGNORE INTO track_tags (track_id, tag_id, intensity, context_note)
                VALUES (?, ?, 4, 'auto:macro_genre');
                """,
                (track_id, int(tag_row[0])),
            )

    return macro_slug
