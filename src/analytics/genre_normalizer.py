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
_NUMERIC_TAG_RE = re.compile(r"^\(?\d+\)?$")

BASE_GENRES: tuple[tuple[str, str, str], ...] = (
    ("salsa", "Salsa", "salsa_latina"),
    ("regueton", "Reguetón", "reggaeton_urbano"),
    ("latin-randb", "Latin R&B", "rnb_soul"),
    ("randb-soul", "R&B / Soul", "rnb_soul"),
    ("hip-hop-rap", "Hip-Hop / Rap", "pop_clasico"),
    ("funk-brasileno", "Funk Brasileño", "funk_br"),
    ("pop", "Pop", "pop_clasico"),
    ("clasicos", "Clásicos", "pop_clasico"),
    ("electronica", "Electrónica", "electronica"),
    ("anime-ost", "Anime / OST", "jpop_citypop"),
    ("instrumental-piano", "Instrumental / Piano", "piano_estudio"),
    ("indie-alternative", "Indie / Alternative", "pop_clasico"),
)

_DIRTY_GENRE_TOKENS: frozenset[str] = frozenset(
    {
        "",
        "-",
        "--",
        "none",
        "null",
        "n/a",
        "na",
        "unknown",
        "unknown genre",
        "desconocido",
        "other",
        "otro",
        "otros",
        "misc",
        "miscellaneous",
        "genre",
        "genero",
        "sin genero",
        "untagged",
        "music",
        "musica",
        "audio",
        "default",
        "various",
        "various artists",
        "mp3",
        "flac",
        "opus",
        "wav",
        "aac",
        "podcast",
        "general",
    }
)

_CANONICAL_GENRE_ALIASES: dict[str, str] = {
    "salsa": "Salsa",
    "regueton": "Reguetón",
    "reggaeton": "Reguetón",
    "reggaeton latino": "Reguetón",
    "latin r&b": "Latin R&B",
    "latin rnb": "Latin R&B",
    "r&b latino": "Latin R&B",
    "rnb latino": "Latin R&B",
    "r&b / soul": "R&B / Soul",
    "r&b/soul": "R&B / Soul",
    "rnb / soul": "R&B / Soul",
    "rnb/soul": "R&B / Soul",
    "neo-soul": "Neo-Soul",
    "neo soul": "Neo-Soul",
    "hip-hop / rap": "Hip-Hop / Rap",
    "hip-hop/rap": "Hip-Hop / Rap",
    "hip hop / rap": "Hip-Hop / Rap",
    "hip hop/rap": "Hip-Hop / Rap",
    "hip-hop": "Hip-Hop / Rap",
    "hip hop": "Hip-Hop / Rap",
    "rap": "Hip-Hop / Rap",
    "funk brasileno": "Funk Brasileño",
    "funk brasileiro": "Funk Brasileño",
    "funk carioca": "Funk Brasileño",
    "baile funk": "Funk Brasileño",
    "funk br": "Funk Brasileño",
    "brazilian funk": "Funk Brasileño",
    "pop": "Pop",
    "clasicos": "Clásicos",
    "oldies": "Clásicos",
    "electronica": "Electrónica",
    "anime": "Anime / OST",
    "ost": "Anime / OST",
    "anime ost": "Anime / OST",
    "anime / ost": "Anime / OST",
    "anime/ost": "Anime / OST",
    "anisong": "Anime / OST",
    "instrumental / piano": "Instrumental / Piano",
    "instrumental/piano": "Instrumental / Piano",
    "indie / alternative": "Indie / Alternative",
    "indie/alternative": "Indie / Alternative",
}


def normalize_genre_text(raw: str) -> str:
    """Normaliza tildes, mayúsculas y espacios manteniendo símbolos como '&' o '-'."""
    decomposed = unicodedata.normalize("NFKD", raw.strip())
    ascii_folded = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return _WHITESPACE_RE.sub(" ", ascii_folded.lower()).strip()


def split_raw_genres(raw: str | Iterable[str] | None) -> list[str]:
    """Separa cadenas multi-género sin romper etiquetas como 'R&B' o 'Anime / OST'."""
    if raw is None:
        return []
    items = [raw] if isinstance(raw, str) else list(raw)
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = str(item or "").strip()
        if not text:
            continue
        if normalize_genre_text(text) in _CANONICAL_GENRE_ALIASES:
            canonical = _CANONICAL_GENRE_ALIASES[normalize_genre_text(text)]
            key = canonical.lower()
            if key not in seen:
                seen.add(key)
                result.append(canonical)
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


def clean_raw_genres(raw_genres: Iterable[str] | None) -> list[str]:
    """Filtra basura ('Otro', 'Unknown', códigos numéricos) y normaliza etiquetas válidas."""
    if raw_genres is None:
        return []
    cleaned_list: list[str] = []
    seen_slugs: set[str] = set()

    for item in raw_genres:
        raw_txt = _WHITESPACE_RE.sub(" ", str(item or "").strip())
        if not raw_txt:
            continue
        if len(raw_txt) < 2 or len(raw_txt) > 48:
            continue
        if "http://" in raw_txt.lower() or "https://" in raw_txt.lower():
            continue
        if _NUMERIC_TAG_RE.match(raw_txt):
            continue

        norm = normalize_genre_text(raw_txt)
        if norm in _DIRTY_GENRE_TOKENS:
            continue

        canonical = _CANONICAL_GENRE_ALIASES.get(norm, raw_txt)
        slug = slugify_genre(canonical)
        if slug in ("unknown", "") or slug in seen_slugs:
            continue
        seen_slugs.add(slug)
        cleaned_list.append(canonical)

    return cleaned_list


def sanitize_manual_genre_name(raw: str) -> str:
    """Valida un nombre de género creado manualmente preservando su texto literal limpio."""
    raw_txt = _WHITESPACE_RE.sub(" ", str(raw or "").strip())
    if not raw_txt or len(raw_txt) < 2 or len(raw_txt) > 48:
        raise ValueError("Nombre de género inválido o vacío (ej. evita 'Otro' o etiquetas vacías).")
    if "http://" in raw_txt.lower() or "https://" in raw_txt.lower():
        raise ValueError("Nombre de género inválido o vacío (ej. evita 'Otro' o etiquetas vacías).")
    if _NUMERIC_TAG_RE.match(raw_txt):
        raise ValueError("Nombre de género inválido o vacío (ej. evita 'Otro' o etiquetas vacías).")

    norm = normalize_genre_text(raw_txt)
    if norm in _DIRTY_GENRE_TOKENS or slugify_genre(raw_txt) in ("unknown", ""):
        raise ValueError("Nombre de género inválido o vacío (ej. evita 'Otro' o etiquetas vacías).")
    return raw_txt


def find_genre_synonym_target(raw: str) -> str | None:
    """Devuelve el género canónico sugerido si el texto coincide con un alias conocido (ej. 'Baile Funk' -> 'Funk Brasileño')."""
    norm = normalize_genre_text(raw)
    if not norm:
        return None
    target = _CANONICAL_GENRE_ALIASES.get(norm)
    if target is None:
        return None
    if normalize_genre_text(target) == norm:
        return None
    return target


def ensure_base_genres_seeded(con: sqlite3.Connection) -> None:
    """Garantiza que los géneros base útiles de DJUTA existan en la tabla genres."""
    con.executemany(
        """
        INSERT OR IGNORE INTO genres (genre_slug, genre_name, macro_genre_slug)
        VALUES (?, ?, ?);
        """,
        BASE_GENRES,
    )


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


_EXTERNAL_EXACT_TO_DJUTA: dict[str, str] = {
    "reggaeton": "Reguetón",
    "regueton": "Reguetón",
    "urbano latino": "Reguetón",
    "latin urban": "Reguetón",
    "perreo": "Reguetón",
    "dembow": "Reguetón",
    "neoperreo": "Reguetón",
    "latin trap": "Reguetón",
    "trap latino": "Reguetón",
    "latin hip hop": "Reguetón",
    "latin hip-hop": "Reguetón",
    "malianteo": "Reguetón",
    "moombahton": "Reguetón",
    "musica urbana": "Reguetón",
    "salsa": "Salsa",
    "salsa romantica": "Salsa",
    "salsa dura": "Salsa",
    "timba": "Salsa",
    "son cubano": "Salsa",
    "mambo": "Salsa",
    "cumbia": "Salsa",
    "bachata": "Salsa",
    "merengue": "Salsa",
    "tropical": "Salsa",
    "musica tropical": "Salsa",
    "salsa y tropical": "Salsa",
    "latin r&b": "Latin R&B",
    "latin rnb": "Latin R&B",
    "r&b latino": "Latin R&B",
    "rnb latino": "Latin R&B",
    "neo-soul": "Neo-Soul",
    "neo soul": "Neo-Soul",
    "r&b": "R&B / Soul",
    "rnb": "R&B / Soul",
    "r&b/soul": "R&B / Soul",
    "r&b / soul": "R&B / Soul",
    "rnb/soul": "R&B / Soul",
    "rnb / soul": "R&B / Soul",
    "contemporary r&b": "R&B / Soul",
    "soul": "R&B / Soul",
    "rhythm and blues": "R&B / Soul",
    "urban contemporary": "R&B / Soul",
    "quiet storm": "R&B / Soul",
    "motown": "R&B / Soul",
    "hip-hop/rap": "Hip-Hop / Rap",
    "hip-hop / rap": "Hip-Hop / Rap",
    "hip hop/rap": "Hip-Hop / Rap",
    "hip hop / rap": "Hip-Hop / Rap",
    "hip-hop": "Hip-Hop / Rap",
    "hip hop": "Hip-Hop / Rap",
    "hiphop": "Hip-Hop / Rap",
    "rap": "Hip-Hop / Rap",
    "alternative hip hop": "Hip-Hop / Rap",
    "conscious hip hop": "Hip-Hop / Rap",
    "west coast hip hop": "Hip-Hop / Rap",
    "east coast hip hop": "Hip-Hop / Rap",
    "jazz rap": "Hip-Hop / Rap",
    "boom bap": "Hip-Hop / Rap",
    "cloud rap": "Hip-Hop / Rap",
    "pop rap": "Hip-Hop / Rap",
    "melodic rap": "Hip-Hop / Rap",
    "gangsta rap": "Hip-Hop / Rap",
    "trap": "Hip-Hop / Rap",
    "funk carioca": "Funk Brasileño",
    "brazilian funk": "Funk Brasileño",
    "baile funk": "Funk Brasileño",
    "funk brasileiro": "Funk Brasileño",
    "funk brasileno": "Funk Brasileño",
    "funk br": "Funk Brasileño",
    "brega funk": "Funk Brasileño",
    "funk mandelao": "Funk Brasileño",
    "funk ostentacao": "Funk Brasileño",
    "phonk brasileiro": "Funk Brasileño",
    "funk paulista": "Funk Brasileño",
    "anime": "Anime / OST",
    "ost": "Anime / OST",
    "j-pop": "Anime / OST",
    "jpop": "Anime / OST",
    "j-rock": "Anime / OST",
    "jrock": "Anime / OST",
    "anisong": "Anime / OST",
    "city pop": "Anime / OST",
    "citypop": "Anime / OST",
    "original soundtrack": "Anime / OST",
    "film score": "Anime / OST",
    "video game": "Anime / OST",
    "vocaloid": "Anime / OST",
    "kayokyoku": "Anime / OST",
    "instrumental / piano": "Instrumental / Piano",
    "instrumental/piano": "Instrumental / Piano",
    "piano": "Instrumental / Piano",
    "solo piano": "Instrumental / Piano",
    "classical piano": "Instrumental / Piano",
    "piano solo": "Instrumental / Piano",
    "acoustic piano": "Instrumental / Piano",
    "classical": "Instrumental / Piano",
    "neoclassical": "Instrumental / Piano",
    "modern classical": "Instrumental / Piano",
    "contemporary classical": "Instrumental / Piano",
    "ambient": "Instrumental / Piano",
    "instrumental": "Instrumental / Piano",
    "soundtrack": "Instrumental / Piano",
    "new age": "Instrumental / Piano",
    "chill": "Instrumental / Piano",
    "chillout": "Instrumental / Piano",
    "chill-out": "Instrumental / Piano",
    "easy listening": "Instrumental / Piano",
    "minimalism": "Instrumental / Piano",
    "indie / alternative": "Indie / Alternative",
    "indie/alternative": "Indie / Alternative",
    "indie pop": "Indie / Alternative",
    "bedroom pop": "Indie / Alternative",
    "alternative r&b": "Indie / Alternative",
    "alternative rnb": "Indie / Alternative",
    "indie": "Indie / Alternative",
    "alternative": "Indie / Alternative",
    "dream pop": "Indie / Alternative",
    "indie rock": "Indie / Alternative",
    "alternative rock": "Indie / Alternative",
    "alt-pop": "Indie / Alternative",
    "alt pop": "Indie / Alternative",
    "shoegaze": "Indie / Alternative",
    "electronic": "Electrónica",
    "electronica": "Electrónica",
    "edm": "Electrónica",
    "house": "Electrónica",
    "techno": "Electrónica",
    "synthpop": "Electrónica",
    "synth-pop": "Electrónica",
    "synthwave": "Electrónica",
    "trance": "Electrónica",
    "dubstep": "Electrónica",
    "drum and bass": "Electrónica",
    "dnb": "Electrónica",
    "electro": "Electrónica",
    "dance": "Electrónica",
    "club": "Electrónica",
    "deep house": "Electrónica",
    "tech house": "Electrónica",
    "eurodance": "Electrónica",
    "electropop": "Electrónica",
    "classic": "Clásicos",
    "classics": "Clásicos",
    "clasicos": "Clásicos",
    "oldies": "Clásicos",
    "bolero": "Clásicos",
    "balada": "Clásicos",
    "balada romantica": "Clásicos",
    "ballad": "Clásicos",
    "classic rock": "Clásicos",
    "soft rock": "Clásicos",
    "retro": "Clásicos",
    "80s": "Clásicos",
    "90s": "Clásicos",
    "70s": "Clásicos",
    "disco": "Clásicos",
    "trova": "Clásicos",
    "pop": "Pop",
    "latin pop": "Pop",
    "pop latino": "Pop",
    "dance pop": "Pop",
    "teen pop": "Pop",
    "pop rock": "Pop",
    "pop en espanol": "Pop",
    "mainstream pop": "Pop",
}

_EXTERNAL_KEYWORD_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "Funk Brasileño",
        (
            "funk carioca",
            "brazilian funk",
            "baile funk",
            "funk brasileiro",
            "funk brasileno",
            "funk br",
            "brega funk",
            "funk mandelao",
            "funk ostentacao",
            "phonk brasileiro",
            "funk paulista",
        ),
    ),
    (
        "Reguetón",
        (
            "reggaeton",
            "regueton",
            "urbano latino",
            "latin urban",
            "perreo",
            "dembow",
            "neoperreo",
            "latin trap",
            "trap latino",
            "latin hip hop",
            "latin hip-hop",
            "malianteo",
            "moombahton",
            "musica urbana",
        ),
    ),
    (
        "Salsa",
        (
            "salsa romantica",
            "salsa dura",
            "salsa y tropical",
            "salsa",
            "timba",
            "son cubano",
            "mambo",
            "cumbia",
            "bachata",
            "merengue",
            "musica tropical",
            "tropical",
        ),
    ),
    (
        "Latin R&B",
        (
            "latin r&b",
            "latin rnb",
            "r&b latino",
            "rnb latino",
        ),
    ),
    (
        "Neo-Soul",
        (
            "neo-soul",
            "neo soul",
        ),
    ),
    (
        "Hip-Hop / Rap",
        (
            "hip-hop/rap",
            "hip-hop / rap",
            "hip hop/rap",
            "hip hop / rap",
            "alternative hip hop",
            "conscious hip hop",
            "west coast hip hop",
            "east coast hip hop",
            "jazz rap",
            "boom bap",
            "cloud rap",
            "pop rap",
            "melodic rap",
            "gangsta rap",
            "hip-hop",
            "hip hop",
            "hiphop",
            "rap",
            "trap",
        ),
    ),
    (
        "Instrumental / Piano",
        (
            "modern classical",
            "contemporary classical",
            "classical piano",
            "solo piano",
            "piano solo",
            "acoustic piano",
            "neoclassical",
            "easy listening",
            "new age",
            "instrumental",
            "soundtrack",
            "classical",
            "ambient",
            "piano",
            "chillout",
            "chill-out",
            "chill",
            "minimalism",
        ),
    ),
    (
        "Indie / Alternative",
        (
            "alternative r&b",
            "alternative rnb",
            "alternative rock",
            "indie pop",
            "bedroom pop",
            "dream pop",
            "indie rock",
            "alt-pop",
            "alt pop",
            "shoegaze",
            "alternative",
            "indie",
        ),
    ),
    (
        "R&B / Soul",
        (
            "contemporary r&b",
            "r&b/soul",
            "r&b / soul",
            "rnb/soul",
            "rnb / soul",
            "rhythm and blues",
            "urban contemporary",
            "quiet storm",
            "motown",
            "r&b",
            "rnb",
            "soul",
        ),
    ),
    (
        "Anime / OST",
        (
            "original soundtrack",
            "anime",
            "anisong",
            "ost",
            "j-pop",
            "jpop",
            "j-rock",
            "jrock",
            "city pop",
            "citypop",
            "film score",
            "video game",
            "vocaloid",
            "kayokyoku",
        ),
    ),
    (
        "Electrónica",
        (
            "drum and bass",
            "deep house",
            "tech house",
            "synth-pop",
            "synthpop",
            "synthwave",
            "electropop",
            "electronica",
            "electronic",
            "eurodance",
            "edm",
            "house",
            "techno",
            "trance",
            "dubstep",
            "dnb",
            "electro",
            "dance",
            "club",
        ),
    ),
    (
        "Clásicos",
        (
            "balada romantica",
            "classic rock",
            "soft rock",
            "clasicos",
            "classics",
            "classic",
            "oldies",
            "bolero",
            "balada",
            "ballad",
            "retro",
            "disco",
            "trova",
            "80s",
            "90s",
            "70s",
        ),
    ),
    (
        "Pop",
        (
            "latin pop",
            "pop latino",
            "pop en espanol",
            "dance pop",
            "teen pop",
            "mainstream pop",
            "pop rock",
            "pop",
        ),
    ),
)

_EXTERNAL_VAGUE_TOKENS: frozenset[str] = _DIRTY_GENRE_TOKENS | frozenset(
    {
        "latin",
        "latino",
        "latina",
        "spanish",
        "espanol",
        "en espanol",
        "musica",
        "songs",
        "song",
    }
)


def _apply_rnb_language_policy(canonical: str, *, norm_tag: str, is_latin: bool) -> str:
    if canonical == "Neo-Soul":
        return "Latin R&B" if is_latin else "Neo-Soul"
    if canonical == "R&B / Soul":
        return "Latin R&B" if is_latin else "R&B / Soul"
    if canonical == "Latin R&B":
        if not is_latin and norm_tag not in ("latin r&b", "latin rnb", "r&b latino", "rnb latino"):
            return "R&B / Soul"
    return canonical


def _match_external_tag(norm_tag: str, *, is_latin: bool = False) -> str | None:
    if not norm_tag or norm_tag in _EXTERNAL_VAGUE_TOKENS:
        return None
    direct = _EXTERNAL_EXACT_TO_DJUTA.get(norm_tag)
    if direct is not None:
        return _apply_rnb_language_policy(direct, norm_tag=norm_tag, is_latin=is_latin)
    for canonical_name, keywords in _EXTERNAL_KEYWORD_RULES:
        for kw in keywords:
            if re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", norm_tag):
                return _apply_rnb_language_policy(canonical_name, norm_tag=norm_tag, is_latin=is_latin)
    return None


def map_external_tags_to_djuta_genres(
    raw_tags: Iterable[str] | None,
    *,
    language: str | None = None,
) -> list[str]:
    """Mapea etiquetas externas (MusicBrainz/iTunes, EN/ES) a categorías limpias de DJUTA."""
    if raw_tags is None:
        return []
    norm_parts: list[str] = []
    for raw in raw_tags:
        for part in split_raw_genres(str(raw or "")):
            norm = normalize_genre_text(part)
            if norm:
                norm_parts.append(norm)

    norm_lang = str(language or "").strip().lower()
    has_latin_tag = any("latin" in p for p in norm_parts)
    is_latin = (norm_lang in ("es", "pt")) or (
        has_latin_tag and norm_lang not in ("en", "ja", "instrumental")
    )

    mapped: list[str] = []
    seen: set[str] = set()
    for norm in norm_parts:
        matched = _match_external_tag(norm, is_latin=is_latin)
        if matched and matched not in seen:
            seen.add(matched)
            mapped.append(matched)
    return mapped


def assign_track_genres(
    con: sqlite3.Connection,
    track_id: int,
    raw_genres: list[str],
    *,
    relative_posix_path: str = "",
    artist_name: str = "",
    track_title: str = "",
) -> str | None:
    """Guarda géneros válidos limpios en genres/track_genres y asigna macro_genre_slug sin forzar basura."""
    ensure_macro_genres_seeded(con)
    ensure_base_genres_seeded(con)

    valid_genres = clean_raw_genres(raw_genres)
    for g_name in valid_genres:
        g_slug = slugify_genre(g_name)
        inferred_macro = _match_text_to_macro_genre(normalize_genre_text(g_name)) or "otro"
        genre_row = con.execute(
            "SELECT genre_id FROM genres WHERE genre_slug = ? OR lower(genre_name) = lower(?) LIMIT 1;",
            (g_slug, g_name),
        ).fetchone()
        if genre_row is None:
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
        valid_genres,
        relative_posix_path=relative_posix_path,
        artist_name=artist_name,
        track_title=track_title,
        con=con,
    )

    persisted_macro: str | None = macro_slug
    if macro_slug == "otro" and not valid_genres:
        persisted_macro = None

    con.execute(
        """
        UPDATE tracks
        SET macro_genre_slug = ?
        WHERE track_id = ?;
        """,
        (persisted_macro, track_id),
    )

    if persisted_macro is None:
        return None

    mg_row = con.execute(
        """
        SELECT display_name, is_study_background
        FROM macro_genres
        WHERE macro_genre_slug = ?
        LIMIT 1;
        """,
        (persisted_macro,),
    ).fetchone()

    if mg_row is not None and int(mg_row["is_study_background"]) == 1:
        con.execute(
            """
            INSERT OR IGNORE INTO tags (tag_slug, tag_name, tag_category, exclude_from_wrapped)
            VALUES (?, ?, 'study_filter', 1);
            """,
            (persisted_macro, str(mg_row["display_name"])),
        )
        tag_row = con.execute(
            "SELECT tag_id FROM tags WHERE tag_slug = ? LIMIT 1;",
            (persisted_macro,),
        ).fetchone()
        if tag_row is not None:
            con.execute(
                """
                INSERT OR IGNORE INTO track_tags (track_id, tag_id, intensity, context_note)
                VALUES (?, ?, 4, 'auto:macro_genre');
                """,
                (track_id, int(tag_row[0])),
            )

    return persisted_macro
