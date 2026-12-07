"""Detector determinista 100 % offline del idioma de pistas musicales (stdlib only)."""

from __future__ import annotations

import re
from typing import Iterable

VALID_LANGUAGES: tuple[str, ...] = ("es", "en", "pt", "ja", "instrumental", "unknown")
VALID_LANGUAGES_SET: frozenset[str] = frozenset(VALID_LANGUAGES)
LANGUAGE_ALIASES: dict[str, str] = {"inst": "instrumental"}
LANGUAGE_BADGE_CODES: dict[str, str] = {
    "es": "ES",
    "en": "EN",
    "pt": "PT",
    "ja": "JA",
    "instrumental": "INST",
}

_LRC_TIMESTAMP_RE = re.compile(r"\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?\]|<\d{1,3}:\d{2}(?:[.:]\d{1,3})?>")
_LRC_META_TAG_RE = re.compile(r"^\s*\[(?:ar|ti|al|au|by|length|offset|re|ve|la):[^\]]*\]\s*$", re.IGNORECASE | re.MULTILINE)
_SECTION_MARKER_RE = re.compile(
    r"\[(?:intro|verse|pre-?chorus|chorus|bridge|outro|hook|refrain|rap|solo|instrumental|estribillo|coro|verso|puente)[^\]]*\]",
    re.IGNORECASE,
)
_INSTRUMENTAL_MARKER_RE = re.compile(
    r"\b(?:instrumental|off\s+vocal|karaoke(?:\s+version)?|solo\s+piano|piano\s+(?:version|cover)|study\s+piano)\b",
    re.IGNORECASE,
)
_PURE_INSTRUMENTAL_LYRICS: frozenset[str] = frozenset({
    "instrumental",
    "musica instrumental",
    "música instrumental",
    "off vocal",
    "karaoke",
    "no lyrics",
    "sin letra",
    "inst",
    "solo piano",
})
_DECORATIVE_CHARS_RE = re.compile(r"[♪♫\[\]\(\)\-\._\*:;,\.!\?\s]+")
_INSTRUMENTAL_GENRE_TOKENS: tuple[str, ...] = (
    "instrumental",
    "piano",
    "classical",
    "neoclassical",
    "modern classical",
    "ambient",
)
_WORD_RE = re.compile(r"[A-Za-záéíóúüñçãõâêôàÁÉÍÓÚÜÑÇÃÕÂÊÔÀ']+")

_ES_STOPWORDS: frozenset[str] = frozenset({
    "el", "la", "los", "las", "un", "una", "unos", "unas", "de", "del", "al",
    "y", "o", "en", "con", "por", "para", "sin", "sobre", "entre", "hacia",
    "que", "qué", "como", "cómo", "cuando", "donde", "quien", "porque",
    "yo", "tú", "tu", "él", "ella", "nosotros", "ellos", "ellas", "me", "te",
    "se", "nos", "le", "les", "lo", "mi", "mis", "su", "sus", "nuestro",
    "es", "son", "soy", "eres", "era", "fue", "ser", "estar", "estoy", "está",
    "están", "hay", "tengo", "tienes", "tiene", "quiero", "quieres", "quiere",
    "no", "sí", "pero", "más", "muy", "ya", "todo", "toda", "todos", "nada",
    "algo", "siempre", "nunca", "aquí", "ahora", "hoy", "noche", "día",
    "amor", "corazón", "vida", "solo", "contigo", "conmigo", "dime", "vamos",
})

_ES_DISTINCTIVE: frozenset[str] = frozenset({
    "el", "los", "las", "del", "y", "con", "por", "para", "yo", "tú", "qué",
    "cómo", "estoy", "está", "están", "tengo", "tienes", "quiero", "pero",
    "muy", "todo", "siempre", "nunca", "aquí", "ahora", "corazón", "vida",
    "contigo", "conmigo", "dime", "vamos", "noche", "día", "hoy", "más",
})

_EN_STOPWORDS: frozenset[str] = frozenset({
    "the", "a", "an", "and", "or", "but", "in", "on", "at", "to", "for", "of",
    "with", "from", "by", "about", "into", "over", "after", "before", "under",
    "i", "you", "he", "she", "it", "we", "they", "me", "him", "her", "us",
    "them", "my", "your", "his", "our", "their", "this", "that", "these",
    "those", "is", "am", "are", "was", "were", "be", "been", "being", "have",
    "has", "had", "do", "does", "did", "will", "would", "could", "should",
    "can", "can't", "don't", "didn't", "won't", "i'm", "you're", "it's",
    "we're", "they're", "not", "no", "yes", "just", "now", "here", "there",
    "when", "where", "why", "how", "what", "who", "all", "never", "always",
    "love", "heart", "night", "life", "baby", "know", "want", "feel", "need",
})

_EN_DISTINCTIVE: frozenset[str] = frozenset({
    "the", "and", "you", "with", "that", "this", "don't", "i'm", "you're",
    "it's", "can't", "won't", "they", "would", "could", "should", "have",
    "are", "was", "were", "from", "your", "what", "when", "where", "just",
    "know", "feel", "heart", "night",
})

_PT_STOPWORDS: frozenset[str] = frozenset({
    "o", "a", "os", "as", "um", "uma", "uns", "umas", "de", "do", "da", "dos",
    "das", "no", "na", "nos", "nas", "ao", "à", "e", "ou", "em", "com", "por",
    "para", "pra", "sem", "sobre", "entre", "que", "como", "quando", "onde",
    "quem", "porque", "eu", "tu", "você", "ele", "ela", "nós", "eles", "elas",
    "me", "te", "se", "nos", "meu", "minha", "meus", "minhas", "seu", "sua",
    "nosso", "nossa", "é", "são", "sou", "era", "foi", "ser", "estar", "estou",
    "está", "estão", "tem", "tenho", "tens", "quero", "quer", "não", "sim",
    "mas", "mais", "muito", "muita", "já", "tudo", "toda", "todos", "nada",
    "sempre", "nunca", "aqui", "agora", "hoje", "noite", "dia", "amor",
    "coração", "vida", "saudade", "também", "então", "gente", "jeito", "só",
})

_PT_DISTINCTIVE: frozenset[str] = frozenset({
    "você", "não", "pra", "minha", "meus", "minhas", "saudade", "tudo",
    "muito", "também", "então", "gente", "jeito", "coração", "são", "estão",
    "tenho", "foi", "nós", "nosso", "nossa", "mas", "ao", "dos", "das",
    "no", "na", "nos", "nas", "eu", "só", "hoje",
})


def try_normalize_language_code(raw: str | None) -> str | None:
    """Normaliza códigos/alias de idioma ('INST' -> 'instrumental') o devuelve None si es inválido."""
    if raw is None:
        return None
    norm = str(raw).strip().lower()
    if not norm:
        return None
    norm = LANGUAGE_ALIASES.get(norm, norm)
    return norm if norm in VALID_LANGUAGES_SET else None


def normalize_language_code(raw: str | None) -> str:
    """Normaliza código de idioma o lanza ValueError si no está soportado."""
    normalized = try_normalize_language_code(raw)
    if normalized is None:
        raise ValueError(f"Idioma inválido: '{raw}'.")
    return normalized


def _strip_lrc_timestamps_and_meta(text: str) -> str:
    cleaned = _LRC_META_TAG_RE.sub(" ", text)
    cleaned = _LRC_TIMESTAMP_RE.sub(" ", cleaned)
    return cleaned


def _strip_lrc_markup(text: str) -> str:
    cleaned = _strip_lrc_timestamps_and_meta(text)
    cleaned = _SECTION_MARKER_RE.sub(" ", cleaned)
    return cleaned


def _is_pure_instrumental_lyrics(lyrics_no_ts: str) -> bool:
    if not lyrics_no_ts:
        return False
    # Limpiar símbolos decorativos en bordes y colapsar espacios
    collapsed = _DECORATIVE_CHARS_RE.sub(" ", lyrics_no_ts).strip().lower()
    if not collapsed:
        return False
    return collapsed in _PURE_INSTRUMENTAL_LYRICS


def _has_instrumental_genre_hint(genres: Iterable[str] | None) -> bool:
    if not genres:
        return False
    for g in genres:
        low = str(g or "").strip().lower()
        if not low:
            continue
        if any(tok in low for tok in _INSTRUMENTAL_GENRE_TOKENS):
            return True
    return False


def _count_japanese_chars(text: str) -> tuple[int, int, int]:
    kana = 0
    kanji = 0
    latin_alpha = 0
    for ch in text:
        code = ord(ch)
        if (0x3040 <= code <= 0x309F) or (0x30A0 <= code <= 0x30FF):
            kana += 1
        elif 0x4E00 <= code <= 0x9FFF:
            kanji += 1
        elif ch.isalpha():
            latin_alpha += 1
    return kana, kanji, latin_alpha


def _score_latin_language(tokens: list[str], raw_text: str) -> tuple[str, float, int]:
    scores: dict[str, float] = {"es": 0.0, "en": 0.0, "pt": 0.0}
    hits: dict[str, int] = {"es": 0, "en": 0, "pt": 0}

    for tok in tokens:
        if tok in _ES_STOPWORDS:
            hits["es"] += 1
            scores["es"] += 2.5 if tok in _ES_DISTINCTIVE else 1.0
        if tok in _EN_STOPWORDS:
            hits["en"] += 1
            scores["en"] += 2.5 if tok in _EN_DISTINCTIVE else 1.0
        if tok in _PT_STOPWORDS:
            hits["pt"] += 1
            scores["pt"] += 2.5 if tok in _PT_DISTINCTIVE else 1.0

    # Pistas ortográficas fuertes propias de cada idioma
    if any(ch in raw_text for ch in ("ñ", "Ñ", "¿", "¡")):
        scores["es"] += 4.0
        hits["es"] += 1
    if any(ch in raw_text for ch in ("ã", "õ", "ç", "Ã", "Õ", "Ç")):
        scores["pt"] += 4.0
        hits["pt"] += 1

    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], -hits[kv[0]], kv[0]))
    best_lang, best_score = ranked[0]
    second_score = ranked[1][1]
    best_hits = hits[best_lang]

    total_tokens = len(tokens)
    if total_tokens <= 0:
        return "unknown", 0.0, 0
    if best_score < 4.0:
        return "unknown", best_score, best_hits
    if (best_hits / total_tokens) < 0.14:
        return "unknown", best_score, best_hits
    if best_score < (second_score * 1.35) or (best_score - second_score) < 2.0:
        return "unknown", best_score, best_hits
    return best_lang, best_score, best_hits


def detect_track_language(
    lyrics_text: str | None,
    title: str = "",
    artist: str = "",
    *,
    is_instrumental_hint: bool = False,
    genres: Iterable[str] | None = None,
    lrc_lang_meta: str | None = None,
) -> str:
    """Detecta idioma determinista offline ('es','en','pt','ja','instrumental','unknown')."""
    _ = artist  # Reservado sin inventar idioma por nombre de artista
    lyrics_no_ts = _strip_lrc_timestamps_and_meta(lyrics_text or "").strip()

    if _is_pure_instrumental_lyrics(lyrics_no_ts):
        return "instrumental"

    if try_normalize_language_code(lrc_lang_meta) == "instrumental":
        return "instrumental"

    cleaned_lyrics = _SECTION_MARKER_RE.sub(" ", lyrics_no_ts).strip()

    if cleaned_lyrics:
        if _is_pure_instrumental_lyrics(cleaned_lyrics):
            return "instrumental"

        kana, kanji, latin_alpha = _count_japanese_chars(cleaned_lyrics)
        cjk_total = kana + kanji
        alpha_total = cjk_total + latin_alpha
        if alpha_total > 0:
            cjk_ratio = cjk_total / alpha_total
            if kana >= 3 or (kana >= 1 and cjk_total >= 6 and cjk_ratio >= 0.15) or (cjk_total >= 12 and cjk_ratio >= 0.30):
                return "ja"

        tokens = [m.group(0).lower() for m in _WORD_RE.finditer(cleaned_lyrics)]
        if len(tokens) >= 15:
            lang, _, _ = _score_latin_language(tokens, cleaned_lyrics)
            if lang != "unknown":
                return lang
            return "unknown"

    # Sin letras útiles (<15 palabras): análisis conservador sobre el título y pistas instrumentales
    title_clean = str(title or "").strip()
    if title_clean:
        t_kana, t_kanji, _ = _count_japanese_chars(title_clean)
        if t_kana >= 2 or (t_kana >= 1 and (t_kana + t_kanji) >= 3):
            return "ja"
        if _INSTRUMENTAL_MARKER_RE.search(title_clean):
            return "instrumental"

    if is_instrumental_hint or _has_instrumental_genre_hint(genres):
        return "instrumental"

    return "unknown"
