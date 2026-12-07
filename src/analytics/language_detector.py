"""Detector determinista 100 % offline del idioma de pistas musicales (stdlib only)."""

from __future__ import annotations

import re
from typing import Iterable

VALID_LANGUAGES: tuple[str, ...] = ("es", "en", "pt", "ja", "it", "fr", "multi", "instrumental", "unknown")
VALID_LANGUAGES_SET: frozenset[str] = frozenset(VALID_LANGUAGES)
LANGUAGE_ALIASES: dict[str, str] = {
    "inst": "instrumental",
    "italiano": "it",
    "italian": "it",
    "frances": "fr",
    "francés": "fr",
    "french": "fr",
    "japones": "ja",
    "japonés": "ja",
    "japanese": "ja",
    "multilingue": "multi",
    "multilingüe": "multi",
    "multilingual": "multi",
}
LANGUAGE_BADGE_CODES: dict[str, str] = {
    "es": "ES",
    "en": "EN",
    "pt": "PT",
    "ja": "JA",
    "it": "IT",
    "fr": "FR",
    "multi": "MULTI",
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
_WORD_RE = re.compile(
    r"[A-Za-záéíóúüñçãõâêôàèìòùîûëïœæÁÉÍÓÚÜÑÇÃÕÂÊÔÀÈÌÒÙÎÛËÏŒÆ']+"
)
_EDITION_SUFFIX_RE = re.compile(
    r"\s*[\(\[]\s*(?:feat\.?|ft\.?|featuring|with|remaster(?:ed)?|live|radio\s+edit|original\s+mix|deluxe|version|ver\.|bonus\s+track|acoustic|remix|edit|mono|stereo)\b[^\)\]]*[\)\]]",
    re.IGNORECASE,
)
_FEAT_TAIL_STRIP_RE = re.compile(r"\s+(?:feat\.?|ft\.?|featuring)\s+.*$", re.IGNORECASE)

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

_IT_STOPWORDS: frozenset[str] = frozenset({
    "il", "lo", "la", "i", "gli", "le", "un", "una", "uno", "di", "del",
    "della", "delle", "dei", "degli", "nel", "nella", "nelle", "nei", "negli",
    "sul", "sulla", "con", "per", "tra", "fra", "che", "chi", "come", "quando",
    "dove", "perché", "io", "tu", "lui", "lei", "noi", "voi", "loro", "mi",
    "ti", "ci", "vi", "mio", "mia", "tuo", "tua", "suo", "sua", "nostro",
    "nostra", "è", "sono", "sei", "siamo", "era", "sarà", "ho", "hai", "ha",
    "abbiamo", "non", "ma", "più", "tutto", "tutta", "tutti", "sempre", "mai",
    "adesso", "ora", "oggi", "notte", "giorno", "amore", "cuore", "vita",
    "senza", "questo", "questa", "quello", "quella", "anche", "ancora", "cosa",
})

_IT_DISTINCTIVE: frozenset[str] = frozenset({
    "il", "gli", "della", "delle", "degli", "nel", "nella", "nelle", "perché",
    "noi", "voi", "loro", "mio", "mia", "nostro", "nostra", "sono", "sei",
    "siamo", "abbiamo", "più", "tutto", "tutti", "sempre", "cuore", "notte",
    "questo", "questa", "quello", "quella", "anche", "ancora", "senza",
})

_FR_STOPWORDS: frozenset[str] = frozenset({
    "le", "la", "les", "un", "une", "des", "du", "de", "et", "ou", "mais",
    "donc", "dans", "sur", "sous", "avec", "sans", "pour", "par", "chez",
    "que", "qui", "quoi", "quand", "où", "pourquoi", "comment", "je", "tu",
    "il", "elle", "nous", "vous", "ils", "elles", "on", "mon", "ma", "mes",
    "ton", "ta", "tes", "son", "sa", "ses", "notre", "votre", "leur",
    "est", "suis", "es", "sommes", "êtes", "sont", "ai", "as", "a", "avons",
    "avez", "ont", "ne", "pas", "plus", "jamais", "toujours", "tout", "toute",
    "tous", "rien", "ici", "maintenant", "aujourd'hui", "nuit", "jour",
    "amour", "cœur", "coeur", "vie", "c'est", "j'ai", "l'amour", "d'un",
    "d'une", "n'est", "qu'il", "qu'on", "très", "bien", "aussi", "être",
})

_FR_DISTINCTIVE: frozenset[str] = frozenset({
    "les", "des", "dans", "avec", "pour", "chez", "je", "nous", "vous",
    "ils", "elles", "mon", "mes", "notre", "votre", "leur", "suis",
    "sommes", "sont", "avons", "pas", "jamais", "toujours", "c'est", "j'ai",
    "l'amour", "n'est", "qu'on", "cœur", "coeur", "très", "aussi", "aujourd'hui",
})

# Conjuntos estrictamente disjuntos para heurística conservadora de título (sin falsos positivos)
_TITLE_LANG_FUNC_WORDS: dict[str, frozenset[str]] = {
    "es": frozenset({
        "qué", "cómo", "cuándo", "dónde", "quién", "porqué", "porque",
        "estoy", "estás", "están", "tengo", "tienes", "quiero", "quieres",
        "contigo", "conmigo", "siempre", "nunca", "corazón", "mañana",
        "después", "mientras", "cuando", "quien", "aquel", "aquella",
        "nosotros", "ustedes", "ellos", "ellas", "nuestra", "nuestro",
        "nuestros", "nuestras", "hacia", "desde", "sobre", "entre",
        "también", "además", "todavía", "todavia", "pero", "muy",
    }),
    "en": frozenset({
        "the", "and", "with", "from", "without", "about", "through", "between",
        "you", "your", "they", "their", "them", "we're", "you're", "i'm",
        "it's", "don't", "didn't", "can't", "won't", "would", "could",
        "should", "what", "when", "where", "why", "who", "which", "never",
        "always", "because", "before", "after", "into", "until", "while",
        "every", "nothing", "everything", "something", "someone", "tonight",
        "forever", "heart", "night", "love",
    }),
    "pt": frozenset({
        "você", "voce", "vocês", "voces", "não", "nao", "saudade", "saudades",
        "minha", "meus", "minhas", "nosso", "nossa", "também", "tambem",
        "então", "entao", "coração", "coracao", "ainda", "agora",
        "aqui", "gente", "jeito", "tudo", "muito", "muita", "muitos",
        "muitas", "tenho", "quero", "estão", "estao", "são", "sao", "pra",
        "comigo", "ninguém", "ninguem", "alguém", "alguem",
    }),
    "fr": frozenset({
        "c'est", "j'ai", "n'est", "l'amour", "d'un", "d'une", "qu'il",
        "qu'on", "avec", "dans", "pour", "chez", "sous", "après", "avant",
        "jamais", "toujours", "aujourd'hui", "maintenant", "pourquoi",
        "comment", "nous", "vous", "ils", "elles", "leur", "leurs",
        "notre", "votre", "suis", "sommes", "êtes", "sont", "avons",
        "cœur", "coeur", "très", "tres", "aussi", "rien", "tout", "tous",
        "quelque", "encore", "monde", "petit", "petite",
    }),
    "it": frozenset({
        "perché", "perche", "della", "delle", "degli", "nella", "nelle",
        "negli", "sulla", "sulle", "questo", "questa", "questi", "queste",
        "quello", "quella", "ancora", "adesso", "oggi", "cuore",
        "notte", "giorno", "senza", "abbiamo", "siamo", "sono", "nostro",
        "nostra", "vostro", "vostra", "loro", "anche", "tutto", "tutti",
        "tutte", "niente", "nulla", "cosa", "quando", "dove", "come",
    }),
}

_TITLE_HIGH_CONF_SINGLE: dict[str, frozenset[str]] = {
    "es": frozenset({"qué", "cómo", "corazón", "contigo", "conmigo", "mañana", "después"}),
    "en": frozenset({"the", "don't", "didn't", "can't", "won't", "i'm", "you're", "we're", "it's", "tonight", "forever"}),
    "pt": frozenset({"você", "vocês", "não", "saudade", "saudades", "coração", "ninguém", "alguém"}),
    "fr": frozenset({"c'est", "j'ai", "n'est", "l'amour", "aujourd'hui", "pourquoi", "toujours", "jamais"}),
    "it": frozenset({"perché", "della", "nella", "questo", "questa", "cuore", "abbiamo", "adesso"}),
}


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
    scores: dict[str, float] = {"es": 0.0, "en": 0.0, "pt": 0.0, "it": 0.0, "fr": 0.0}
    hits: dict[str, int] = {"es": 0, "en": 0, "pt": 0, "it": 0, "fr": 0}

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
        if tok in _IT_STOPWORDS:
            hits["it"] += 1
            scores["it"] += 2.5 if tok in _IT_DISTINCTIVE else 1.0
        if tok in _FR_STOPWORDS:
            hits["fr"] += 1
            scores["fr"] += 2.5 if tok in _FR_DISTINCTIVE else 1.0

    # Pistas ortográficas fuertes propias de cada idioma
    if any(ch in raw_text for ch in ("ñ", "Ñ", "¿", "¡")):
        scores["es"] += 4.0
        hits["es"] += 1
    if any(ch in raw_text for ch in ("ã", "õ", "Ã", "Õ")):
        scores["pt"] += 4.0
        hits["pt"] += 1
    elif any(ch in raw_text for ch in ("ç", "Ç")):
        if scores["fr"] > scores["pt"]:
            scores["fr"] += 2.5
            hits["fr"] += 1
        else:
            scores["pt"] += 3.5
            hits["pt"] += 1
    if any(ch in raw_text for ch in ("œ", "Œ", "û", "Û", "ê", "Ê", "à", "À")) and scores["fr"] >= scores["pt"]:
        scores["fr"] += 2.0
    if any(ch in raw_text for ch in ("ì", "Ì", "ò", "Ò")) and scores["it"] > 0:
        scores["it"] += 2.0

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
    """Detecta idioma determinista offline ('es','en','pt','ja','it','fr','instrumental','unknown')."""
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


def detect_language_from_title_conservative(title: str | None) -> str:
    """Heurística conservadora 100 % offline sobre el título de pista (para backfill histórico)."""
    raw = str(title or "").strip()
    if not raw:
        return "unknown"

    kana, kanji, _ = _count_japanese_chars(raw)
    if kana >= 1 or kanji >= 2:
        return "ja"

    if _INSTRUMENTAL_MARKER_RE.search(raw):
        return "instrumental"

    cleaned = _EDITION_SUFFIX_RE.sub(" ", raw)
    cleaned = _FEAT_TAIL_STRIP_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip() or raw

    has_es_chars = any(ch in cleaned for ch in ("ñ", "Ñ", "¿", "¡"))
    has_pt_chars = any(ch in cleaned for ch in ("ã", "õ", "Ã", "Õ"))
    has_cedilla = any(ch in cleaned for ch in ("ç", "Ç"))

    if has_es_chars and not has_pt_chars:
        return "es"
    if has_pt_chars and not has_es_chars:
        return "pt"

    tokens = [m.group(0).lower() for m in _WORD_RE.finditer(cleaned)]
    if has_cedilla and not has_es_chars:
        fr_clues = {"c'est", "j'ai", "avec", "dans", "pour", "les", "des", "une", "mon", "je", "vous", "nous"}
        if any(tok in fr_clues or tok.startswith(("l'", "d'", "n'", "qu'")) for tok in tokens):
            return "fr"
        return "pt"

    if len(tokens) < 2:
        return "unknown"

    matched_langs: dict[str, list[str]] = {}
    for lang, vocab in _TITLE_LANG_FUNC_WORDS.items():
        hits = [tok for tok in tokens if tok in vocab]
        if hits:
            matched_langs[lang] = hits

    if len(matched_langs) != 1:
        return "unknown"

    only_lang, lang_hits = next(iter(matched_langs.items()))
    if len(lang_hits) >= 2:
        return only_lang

    high_conf = _TITLE_HIGH_CONF_SINGLE.get(only_lang, frozenset())
    if lang_hits[0] in high_conf and len(tokens) >= 2:
        return only_lang

    return "unknown"
