"""Conector bajo demanda (opt-in) de géneros con MusicBrainz API v2 e iTunes Search API."""

from __future__ import annotations

import json
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Sequence

from src.analytics.genre_normalizer import (
    classify_macro_genre,
    ensure_base_genres_seeded,
    ensure_macro_genres_seeded,
    map_external_tags_to_djuta_genres,
    normalize_genre_text,
    slugify_genre,
)
from src.core.db import active_local_track_sql
from src.importers.catalog_resolver import canonicalize_title

USER_AGENT = "DJUTA/1.0 (local-first)"
DEFAULT_TIMEOUT_S = 7.0
DEFAULT_BATCH_SIZE = 50
DEFAULT_BATCH_PAUSE_S = 2.0
MUSICBRAINZ_MIN_INTERVAL_S = 1.15
ITUNES_MIN_INTERVAL_S = 0.85
TRANSIENT_RETRY_BACKOFF_S = 1.25
MUSICBRAINZ_RECORDING_URL = "https://musicbrainz.org/ws/2/recording/"
MUSICBRAINZ_ARTIST_URL = "https://musicbrainz.org/ws/2/artist/"
ITUNES_SEARCH_URL = "https://itunes.apple.com/search"

_TRANSIENT_ERROR_TOKENS: tuple[str, ...] = (
    "429",
    "503",
    "502",
    "504",
    "timeout",
    "timed out",
    "rate limit",
    "temporarily",
    "connection reset",
)

_FEAT_PARENS_RE = re.compile(
    r"\s*[\(\[]\s*(?:feat\.?|ft\.?|featuring|with|prod\.?|official.*|audio|lyric.*|video)\b[^\)\]]*[\)\]]",
    re.IGNORECASE,
)
_FEAT_TAIL_RE = re.compile(r"\s+(?:feat\.?|ft\.?|featuring)\s+.*$", re.IGNORECASE)
_WHITESPACE_RE = re.compile(r"\s+")

HttpGetJsonFn = Callable[..., dict[str, Any]]


class LookupNetworkError(RuntimeError):
    """Error controlado ante fallo HTTP, timeout o ausencia de conexión."""


@dataclass(frozen=True)
class GenreLookupOutcome:
    """Resultado normalizado de la búsqueda de géneros para una pista."""

    genres: tuple[str, ...]
    source: str | None
    raw_tags: tuple[str, ...]
    network_error: str | None = None


class _RateLimiter:
    """Limita la cadencia de peticiones a MusicBrainz (~1 req/s)."""

    def __init__(
        self,
        min_interval_s: float = MUSICBRAINZ_MIN_INTERVAL_S,
        *,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self._min_interval_s = max(0.0, float(min_interval_s))
        self._sleep_fn = sleep_fn
        self._clock_fn = clock_fn
        self._last_call_ts: float | None = None

    def wait(self) -> None:
        if self._last_call_ts is not None and self._min_interval_s > 0.0:
            elapsed = self._clock_fn() - self._last_call_ts
            remaining = self._min_interval_s - elapsed
            if remaining > 0.0:
                self._sleep_fn(remaining)
        self._last_call_ts = self._clock_fn()


def _is_transient_network_error(message: str) -> bool:
    low = str(message or "").lower()
    return any(tok in low for tok in _TRANSIENT_ERROR_TOKENS)


def _fetch_json_with_retry(
    url: str,
    *,
    http_get_json: HttpGetJsonFn,
    rate_limiter: _RateLimiter | None,
    sleep_fn: Callable[[float], None],
    timeout_s: float,
    max_retries: int = 1,
    retry_backoff_s: float = TRANSIENT_RETRY_BACKOFF_S,
) -> dict[str, Any]:
    attempts = 1 + max(0, int(max_retries))
    for attempt in range(attempts):
        if rate_limiter is not None:
            rate_limiter.wait()
        try:
            return http_get_json(url, headers={"User-Agent": USER_AGENT}, timeout_s=timeout_s)
        except LookupNetworkError as exc:
            is_last = attempt >= attempts - 1
            if is_last or not _is_transient_network_error(str(exc)):
                raise
            wait_s = float(retry_backoff_s) * (attempt + 1)
            if wait_s > 0.0:
                sleep_fn(wait_s)
            if rate_limiter is not None:
                rate_limiter._last_call_ts = rate_limiter._clock_fn()
    raise LookupNetworkError("Error de red inesperado tras reintentos")


def default_http_get_json(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> dict[str, Any]:
    """Ejecuta GET JSON usando exclusivamente urllib de la biblioteca estándar."""
    req_headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
    }
    if headers:
        req_headers.update(headers)

    req = urllib.request.Request(url, headers=req_headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=float(timeout_s)) as resp:
            status = getattr(resp, "status", 200)
            if status >= 400:
                raise LookupNetworkError(f"HTTP {status} al consultar {url}")
            raw_bytes = resp.read()
    except urllib.error.HTTPError as exc:
        raise LookupNetworkError(f"HTTP {exc.code}: {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise LookupNetworkError(f"Error de red: {exc.reason}") from exc
    except (TimeoutError, OSError) as exc:
        raise LookupNetworkError(f"Timeout/OS error: {exc}") from exc

    try:
        decoded = json.loads(raw_bytes.decode("utf-8", errors="replace"))
    except (ValueError, TypeError) as exc:
        raise LookupNetworkError(f"Respuesta JSON inválida: {exc}") from exc

    if not isinstance(decoded, dict):
        raise LookupNetworkError("Respuesta JSON inesperada (se esperaba objeto)")
    return decoded


def _clean_query_title(title: str) -> str:
    cleaned = canonicalize_title(str(title or ""))
    cleaned = _FEAT_PARENS_RE.sub("", cleaned)
    cleaned = _FEAT_TAIL_RE.sub("", cleaned)
    return _WHITESPACE_RE.sub(" ", cleaned).strip() or str(title or "").strip()


def _clean_query_artist(artist: str) -> str:
    cleaned = _FEAT_TAIL_RE.sub("", str(artist or ""))
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def _escape_lucene(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').strip()


def _token_similarity(a: str, b: str) -> float:
    na = normalize_genre_text(a)
    nb = normalize_genre_text(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if na in nb or nb in na:
        return 0.85
    ta = set(na.split())
    tb = set(nb.split())
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / float(len(ta | tb))


def _sort_mb_tags(tags: Any) -> list[str]:
    if not isinstance(tags, list):
        return []
    scored: list[tuple[int, str]] = []
    for item in tags:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        raw_count = item.get("count")
        count = int(raw_count) if raw_count is not None else 1
        if raw_count is not None and count <= 0:
            continue
        scored.append((count, name))
    scored.sort(key=lambda pair: (-pair[0], pair[1].lower()))
    return [name for _, name in scored]


def _extract_mb_artist_credits(rec: dict[str, Any]) -> tuple[str, list[str], list[str]]:
    credits = rec.get("artist-credit")
    if not isinstance(credits, list):
        return "", [], []
    names: list[str] = []
    artist_ids: list[str] = []
    embedded_tags: list[str] = []
    for entry in credits:
        if not isinstance(entry, dict):
            continue
        if entry.get("name"):
            names.append(str(entry["name"]))
        artist_obj = entry.get("artist")
        if isinstance(artist_obj, dict):
            if artist_obj.get("name") and not entry.get("name"):
                names.append(str(artist_obj["name"]))
            if artist_obj.get("id"):
                artist_ids.append(str(artist_obj["id"]))
            embedded_tags.extend(_sort_mb_tags(artist_obj.get("tags")))
    return " ".join(names).strip(), artist_ids, embedded_tags


def lookup_musicbrainz_genres(
    title: str,
    artist: str,
    *,
    language: str | None = None,
    http_get_json: HttpGetJsonFn = default_http_get_json,
    rate_limiter: _RateLimiter | None = None,
    sleep_fn: Callable[[float], None] | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    max_retries: int = 1,
    retry_backoff_s: float = TRANSIENT_RETRY_BACKOFF_S,
) -> tuple[list[str], list[str], str | None]:
    """Consulta MusicBrainz API v2 (recording + apoyo artist) respetando ~1 req/s."""
    effective_sleep = sleep_fn if sleep_fn is not None else time.sleep
    clean_title = _clean_query_title(title)
    clean_artist = _clean_query_artist(artist)
    if not clean_title:
        return [], [], None

    if clean_artist and clean_artist.lower() != "unknown artist":
        lucene_query = f'recording:"{_escape_lucene(clean_title)}" AND artist:"{_escape_lucene(clean_artist)}"'
    else:
        lucene_query = f'recording:"{_escape_lucene(clean_title)}"'

    params = urllib.parse.urlencode({"query": lucene_query, "fmt": "json", "limit": "5"})
    url = f"{MUSICBRAINZ_RECORDING_URL}?{params}"

    try:
        payload = _fetch_json_with_retry(
            url,
            http_get_json=http_get_json,
            rate_limiter=rate_limiter,
            sleep_fn=effective_sleep,
            timeout_s=timeout_s,
            max_retries=max_retries,
            retry_backoff_s=retry_backoff_s,
        )
    except LookupNetworkError as exc:
        return [], [], str(exc)
    except Exception as exc:
        return [], [], f"Error MusicBrainz: {exc}"

    recordings = payload.get("recordings")
    if not isinstance(recordings, list) or not recordings:
        return [], [], None

    ranked: list[tuple[float, dict[str, Any]]] = []
    for rec in recordings:
        if not isinstance(rec, dict):
            continue
        rec_title = str(rec.get("title") or "")
        rec_artist, _, _ = _extract_mb_artist_credits(rec)
        t_sim = _token_similarity(clean_title, rec_title)
        a_sim = _token_similarity(clean_artist, rec_artist) if clean_artist else 0.5
        mb_score = float(rec.get("score") or 0) / 100.0
        has_tags_bonus = 0.15 if rec.get("tags") else 0.0
        composite = (0.45 * t_sim) + (0.35 * a_sim) + (0.20 * mb_score) + has_tags_bonus
        ranked.append((composite, rec))

    if not ranked:
        return [], [], None
    ranked.sort(key=lambda item: item[0], reverse=True)

    raw_collected: list[str] = []
    for _, rec in ranked[:3]:
        rec_tags = _sort_mb_tags(rec.get("tags"))
        raw_collected.extend(rec_tags)
        mapped = map_external_tags_to_djuta_genres(rec_tags, language=language)
        if mapped:
            return mapped, raw_collected, None

    # Apoyo: tags del artista embebidos o consulta por MBID del mejor recording
    _, artist_ids, embedded_artist_tags = _extract_mb_artist_credits(ranked[0][1])
    if embedded_artist_tags:
        raw_collected.extend(embedded_artist_tags)
        mapped_emb = map_external_tags_to_djuta_genres(embedded_artist_tags, language=language)
        if mapped_emb:
            return mapped_emb, raw_collected, None

    if artist_ids:
        artist_url = f"{MUSICBRAINZ_ARTIST_URL}{urllib.parse.quote(artist_ids[0])}?inc=tags&fmt=json"
        try:
            art_payload = _fetch_json_with_retry(
                artist_url,
                http_get_json=http_get_json,
                rate_limiter=rate_limiter,
                sleep_fn=effective_sleep,
                timeout_s=timeout_s,
                max_retries=max_retries,
                retry_backoff_s=retry_backoff_s,
            )
            art_tags = _sort_mb_tags(art_payload.get("tags"))
            raw_collected.extend(art_tags)
            mapped_art = map_external_tags_to_djuta_genres(art_tags, language=language)
            if mapped_art:
                return mapped_art, raw_collected, None
        except LookupNetworkError as exc:
            return [], raw_collected, str(exc)
        except Exception as exc:
            return [], raw_collected, f"Error MusicBrainz artist: {exc}"

    return [], raw_collected, None


def lookup_itunes_genres(
    title: str,
    artist: str,
    *,
    language: str | None = None,
    http_get_json: HttpGetJsonFn = default_http_get_json,
    rate_limiter: _RateLimiter | None = None,
    sleep_fn: Callable[[float], None] | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    max_retries: int = 1,
    retry_backoff_s: float = TRANSIENT_RETRY_BACKOFF_S,
) -> tuple[list[str], list[str], str | None]:
    """Respaldo abierto con iTunes Search API (sin API key) leyendo primaryGenreName."""
    effective_sleep = sleep_fn if sleep_fn is not None else time.sleep
    clean_title = _clean_query_title(title)
    clean_artist = _clean_query_artist(artist)
    term_parts = [p for p in (clean_artist, clean_title) if p and p.lower() != "unknown artist"]
    if not term_parts:
        return [], [], None

    params = urllib.parse.urlencode(
        {"term": " ".join(term_parts), "entity": "song", "limit": "5"}
    )
    url = f"{ITUNES_SEARCH_URL}?{params}"

    try:
        payload = _fetch_json_with_retry(
            url,
            http_get_json=http_get_json,
            rate_limiter=rate_limiter,
            sleep_fn=effective_sleep,
            timeout_s=timeout_s,
            max_retries=max_retries,
            retry_backoff_s=retry_backoff_s,
        )
    except LookupNetworkError as exc:
        return [], [], str(exc)
    except Exception as exc:
        return [], [], f"Error iTunes Search: {exc}"

    results = payload.get("results")
    if not isinstance(results, list) or not results:
        return [], [], None

    ranked: list[tuple[float, dict[str, Any]]] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        it_title = str(item.get("trackName") or item.get("collectionName") or "")
        it_artist = str(item.get("artistName") or "")
        t_sim = _token_similarity(clean_title, it_title)
        a_sim = _token_similarity(clean_artist, it_artist) if clean_artist else 0.5
        ranked.append((0.55 * t_sim + 0.45 * a_sim, item))

    if not ranked:
        return [], [], None
    ranked.sort(key=lambda pair: pair[0], reverse=True)

    raw_genres: list[str] = []
    for score, item in ranked[:3]:
        if score < 0.20:
            continue
        pg = str(item.get("primaryGenreName") or "").strip()
        if pg:
            raw_genres.append(pg)
    if not raw_genres and ranked[0][1].get("primaryGenreName"):
        raw_genres.append(str(ranked[0][1]["primaryGenreName"]).strip())

    mapped = map_external_tags_to_djuta_genres(raw_genres, language=language)
    return mapped, raw_genres, None


def lookup_genres_for_track(
    title: str,
    artist: str,
    *,
    language: str | None = None,
    http_get_json: HttpGetJsonFn | None = None,
    rate_limiter: _RateLimiter | None = None,
    itunes_rate_limiter: _RateLimiter | None = None,
    sleep_fn: Callable[[float], None] | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    max_retries: int = 1,
    retry_backoff_s: float = TRANSIENT_RETRY_BACKOFF_S,
) -> GenreLookupOutcome:
    """Busca géneros en MusicBrainz y hace fallback a iTunes Search sin lanzar errores de red."""
    effective_sleep = sleep_fn if sleep_fn is not None else time.sleep
    fetcher = http_get_json or default_http_get_json
    limiter = rate_limiter or _RateLimiter(MUSICBRAINZ_MIN_INTERVAL_S, sleep_fn=effective_sleep)
    it_limiter = itunes_rate_limiter or _RateLimiter(ITUNES_MIN_INTERVAL_S, sleep_fn=effective_sleep)

    mb_genres, mb_raw, mb_err = lookup_musicbrainz_genres(
        title,
        artist,
        language=language,
        http_get_json=fetcher,
        rate_limiter=limiter,
        sleep_fn=effective_sleep,
        timeout_s=timeout_s,
        max_retries=max_retries,
        retry_backoff_s=retry_backoff_s,
    )
    if mb_genres:
        return GenreLookupOutcome(
            genres=tuple(mb_genres),
            source="musicbrainz",
            raw_tags=tuple(mb_raw),
            network_error=None,
        )

    it_genres, it_raw, it_err = lookup_itunes_genres(
        title,
        artist,
        language=language,
        http_get_json=fetcher,
        rate_limiter=it_limiter,
        sleep_fn=effective_sleep,
        timeout_s=timeout_s,
        max_retries=max_retries,
        retry_backoff_s=retry_backoff_s,
    )
    combined_raw = tuple(dict.fromkeys([*mb_raw, *it_raw]))
    if it_genres:
        return GenreLookupOutcome(
            genres=tuple(it_genres),
            source="itunes",
            raw_tags=combined_raw,
            network_error=None,
        )

    final_err = it_err or mb_err
    return GenreLookupOutcome(
        genres=(),
        source=None,
        raw_tags=combined_raw,
        network_error=final_err,
    )


def resolve_local_artist_majority_genres(
    con: sqlite3.Connection,
    *,
    artist_id: int | None = None,
    artist_name: str | None = None,
    exclude_track_id: int | None = None,
) -> tuple[str, ...]:
    """Devuelve el género mayoritario de otras pistas locales del mismo artista primario."""
    local_sql = active_local_track_sql("t")
    clauses: list[str] = [
        local_sql,
        "ta.artist_role = 'primary'",
        "lower(g.genre_name) != 'otro'",
    ]
    params: list[Any] = []

    if exclude_track_id is not None and int(exclude_track_id) > 0:
        clauses.append("t.track_id != ?")
        params.append(int(exclude_track_id))

    if artist_id is not None and int(artist_id) > 0:
        clauses.append("ta.artist_id = ?")
        params.append(int(artist_id))
    else:
        clean_name = str(artist_name or "").strip()
        if not clean_name or clean_name.lower() == "unknown artist":
            return ()
        clauses.append("lower(ar.canonical_name) = lower(?)")
        params.append(clean_name)

    where_sql = " AND ".join(clauses)
    row = con.execute(
        f"""
        SELECT g.genre_name, COUNT(DISTINCT t.track_id) AS cnt
        FROM track_artists ta
        JOIN artists ar ON ar.artist_id = ta.artist_id
        JOIN tracks t ON t.track_id = ta.track_id
        JOIN track_genres tg ON tg.track_id = t.track_id
        JOIN genres g ON g.genre_id = tg.genre_id
        WHERE {where_sql}
        GROUP BY g.genre_id
        ORDER BY cnt DESC, lower(g.genre_name) ASC, g.genre_id ASC
        LIMIT 1;
        """,
        tuple(params),
    ).fetchone()
    if row is None or not row[0]:
        return ()
    return (str(row[0]),)


def auto_tag_tracks_genres(
    con: sqlite3.Connection,
    *,
    track_ids: Sequence[int] | None = None,
    only_untagged: bool | None = None,
    only_missing: bool | None = None,
    force: bool = False,
    batch_size: int = DEFAULT_BATCH_SIZE,
    limit: int | None = None,
    offset: int = 0,
    process_all_batches: bool = False,
    batch_pause_s: float = DEFAULT_BATCH_PAUSE_S,
    http_get_json: HttpGetJsonFn | None = None,
    sleep_fn: Callable[[float], None] | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    mb_min_interval_s: float = MUSICBRAINZ_MIN_INTERVAL_S,
    itunes_min_interval_s: float = ITUNES_MIN_INTERVAL_S,
    retry_backoff_s: float = TRANSIENT_RETRY_BACKOFF_S,
    max_retries: int = 1,
) -> dict[str, Any]:
    """Auto-etiqueta pistas locales activas en lotes de 50 vía MusicBrainz + iTunes sin sobrescribir."""
    with con:
        ensure_macro_genres_seeded(con)
        ensure_base_genres_seeded(con)

    effective_sleep = sleep_fn if sleep_fn is not None else time.sleep
    explicit_ids = sorted({int(tid) for tid in track_ids if int(tid) > 0}) if track_ids else []
    if force or only_missing is False or only_untagged is False:
        use_only_missing = False
    else:
        use_only_missing = True

    local_sql = active_local_track_sql("t")
    where_clauses: list[str] = [local_sql]
    params: list[Any] = []

    if explicit_ids:
        placeholders = ",".join("?" for _ in explicit_ids)
        where_clauses.append(f"t.track_id IN ({placeholders})")
        params.extend(explicit_ids)

    if use_only_missing:
        where_clauses.append(
            "NOT EXISTS (SELECT 1 FROM track_genres tg WHERE tg.track_id = t.track_id)"
        )

    where_sql = " AND ".join(where_clauses)
    total_local_tracks = int(
        con.execute(f"SELECT COUNT(*) FROM tracks t WHERE {local_sql};").fetchone()[0]
    )
    pending_before = int(
        con.execute(f"SELECT COUNT(*) FROM tracks t WHERE {where_sql};", tuple(params)).fetchone()[0]
    )

    effective_batch_size = max(1, int(batch_size))
    safe_offset = max(0, int(offset))
    query_params: list[Any] = list(params)

    if not process_all_batches:
        fetch_limit = (
            min(int(limit), effective_batch_size)
            if (limit is not None and int(limit) > 0)
            else effective_batch_size
        )
        limit_sql = "LIMIT ? OFFSET ?"
        query_params.extend([fetch_limit, safe_offset])
    else:
        if limit is not None and int(limit) > 0:
            limit_sql = "LIMIT ? OFFSET ?"
            query_params.extend([int(limit), safe_offset])
        elif safe_offset > 0:
            limit_sql = "LIMIT -1 OFFSET ?"
            query_params.append(safe_offset)
        else:
            limit_sql = ""

    rows = con.execute(
        f"""
        SELECT
            t.track_id,
            t.canonical_title,
            COALESCE(t.language, 'unknown') AS language,
            (
                SELECT ar.artist_id
                FROM track_artists ta
                JOIN artists ar ON ar.artist_id = ta.artist_id
                WHERE ta.track_id = t.track_id AND ta.artist_role = 'primary'
                ORDER BY ta.billing_order ASC, ar.artist_id ASC
                LIMIT 1
            ) AS primary_artist_id,
            COALESCE((
                SELECT ar.canonical_name
                FROM track_artists ta
                JOIN artists ar ON ar.artist_id = ta.artist_id
                WHERE ta.track_id = t.track_id AND ta.artist_role = 'primary'
                ORDER BY ta.billing_order ASC, ar.artist_id ASC
                LIMIT 1
            ), '') AS primary_artist
        FROM tracks t
        WHERE {where_sql}
        ORDER BY t.track_id ASC
        {limit_sql};
        """,
        tuple(query_params),
    ).fetchall()

    chunks: list[list[sqlite3.Row]]
    if not rows:
        chunks = []
    elif not process_all_batches:
        chunks = [list(rows)]
    else:
        chunks = [
            list(rows[i : i + effective_batch_size])
            for i in range(0, len(rows), effective_batch_size)
        ]

    mb_limiter = _RateLimiter(mb_min_interval_s, sleep_fn=effective_sleep)
    itunes_limiter = _RateLimiter(itunes_min_interval_s, sleep_fn=effective_sleep)
    fetcher = http_get_json or default_http_get_json

    processed = 0
    tagged = 0
    artist_fallback_tagged = 0
    skipped_no_match = 0
    network_errors = 0
    updated_tracks: list[dict[str, Any]] = []
    batch_summaries: list[dict[str, int]] = []

    for chunk_idx, chunk in enumerate(chunks):
        chunk_processed = 0
        chunk_tagged = 0
        chunk_no_match = 0
        chunk_net_err = 0

        for row in chunk:
            processed += 1
            chunk_processed += 1
            tid = int(row["track_id"])
            title = str(row["canonical_title"] or "")
            artist_id_raw = row["primary_artist_id"]
            artist_id = int(artist_id_raw) if artist_id_raw is not None else None
            artist = str(row["primary_artist"] or "")
            track_lang = str(row["language"] or "unknown")

            outcome = lookup_genres_for_track(
                title,
                artist,
                language=track_lang,
                http_get_json=fetcher,
                rate_limiter=mb_limiter,
                itunes_rate_limiter=itunes_limiter,
                sleep_fn=effective_sleep,
                timeout_s=timeout_s,
                max_retries=max_retries,
                retry_backoff_s=retry_backoff_s,
            )

            if not outcome.genres and not outcome.network_error:
                has_existing = con.execute(
                    "SELECT 1 FROM track_genres WHERE track_id = ? LIMIT 1;",
                    (tid,),
                ).fetchone()
                if has_existing is None:
                    fallback_genres = resolve_local_artist_majority_genres(
                        con,
                        artist_id=artist_id,
                        artist_name=artist,
                        exclude_track_id=tid,
                    )
                    if fallback_genres:
                        outcome = GenreLookupOutcome(
                            genres=fallback_genres,
                            source="local_artist_fallback",
                            raw_tags=(),
                            network_error=None,
                        )

            if not outcome.genres:
                if outcome.network_error:
                    network_errors += 1
                    chunk_net_err += 1
                else:
                    skipped_no_match += 1
                    chunk_no_match += 1
                continue

            added_genres: list[str] = []
            with con:
                for g_name in outcome.genres:
                    g_slug = slugify_genre(g_name)
                    g_row = con.execute(
                        "SELECT genre_id FROM genres WHERE genre_slug = ? OR lower(genre_name) = lower(?) LIMIT 1;",
                        (g_slug, g_name),
                    ).fetchone()
                    if g_row is None:
                        cur_g = con.execute(
                            "INSERT INTO genres (genre_slug, genre_name, macro_genre_slug) VALUES (?, ?, NULL);",
                            (g_slug, g_name),
                        )
                        gid = int(cur_g.lastrowid)
                    else:
                        gid = int(g_row[0])

                    cur_link = con.execute(
                        "INSERT OR IGNORE INTO track_genres (track_id, genre_id) VALUES (?, ?);",
                        (tid, gid),
                    )
                    if cur_link.rowcount == 1:
                        added_genres.append(g_name)

                genre_rows = con.execute(
                    """
                    SELECT g.genre_id, g.genre_slug, g.genre_name
                    FROM track_genres tg
                    JOIN genres g ON g.genre_id = tg.genre_id
                    WHERE tg.track_id = ?
                    ORDER BY lower(g.genre_name) ASC, g.genre_id ASC;
                    """,
                    (tid,),
                ).fetchall()
                all_names = [str(gr["genre_name"]) for gr in genre_rows]
                macro = classify_macro_genre(all_names, con=con) if all_names else "otro"
                con.execute(
                    "UPDATE tracks SET macro_genre_slug = ? WHERE track_id = ?;",
                    (macro if macro != "otro" else None, tid),
                )

            tagged += 1
            if outcome.source == "local_artist_fallback":
                artist_fallback_tagged += 1
            chunk_tagged += 1
            updated_tracks.append(
                {
                    "track_id": tid,
                    "title": title,
                    "artist": artist,
                    "source": outcome.source,
                    "added_genres": added_genres,
                    "genres": all_names,
                    "genre_items": [
                        {
                            "genre_id": int(gr["genre_id"]),
                            "genre_slug": str(gr["genre_slug"]),
                            "genre_name": str(gr["genre_name"]),
                        }
                        for gr in genre_rows
                    ],
                }
            )

        batch_summaries.append(
            {
                "batch_index": chunk_idx + 1,
                "processed": chunk_processed,
                "tagged": chunk_tagged,
                "skipped_no_match": chunk_no_match,
                "network_errors": chunk_net_err,
            }
        )

        if chunk_idx < len(chunks) - 1 and float(batch_pause_s) > 0.0:
            effective_sleep(float(batch_pause_s))

    remaining_pending = int(
        con.execute(f"SELECT COUNT(*) FROM tracks t WHERE {where_sql};", tuple(params)).fetchone()[0]
    )
    unprocessed_remaining = max(0, pending_before - safe_offset - processed)
    next_offset = (safe_offset + (processed - tagged)) if unprocessed_remaining > 0 else 0

    return {
        "status": "ok",
        "processed": processed,
        "tagged": tagged,
        "artist_fallback_tagged": artist_fallback_tagged,
        "skipped_no_match": skipped_no_match,
        "network_errors": network_errors,
        "updated_tracks": updated_tracks,
        "batch_size": effective_batch_size,
        "batches_executed": len(batch_summaries),
        "total_local_tracks": total_local_tracks,
        "pending_before": pending_before,
        "remaining_pending": remaining_pending,
        "unprocessed_remaining": unprocessed_remaining,
        "has_more": remaining_pending > 0,
        "next_offset": next_offset,
        "batch_summaries": batch_summaries,
    }
