"""Motor SQL completo y de alto rendimiento para DJUTA Wrapped (2018-2026)."""

from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime, timedelta
from typing import Any

_YEAR_RE = re.compile(r"^\d{4}$")
_WEEKDAY_LABELS: tuple[str, ...] = ("Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom")


def normalize_wrapped_filters(year: str | None = "all", scope: str | None = "all") -> tuple[str, str]:
    """Valida y normaliza los parámetros year ('all' | 'YYYY') y scope ('all' | 'local')."""
    year_norm = str(year or "all").strip().lower()
    if year_norm != "all" and not _YEAR_RE.fullmatch(year_norm):
        raise ValueError("El parámetro 'year' debe ser 'all' o un año de 4 dígitos (ej. 2025).")

    scope_norm = str(scope or "all").strip().lower()
    if scope_norm not in ("all", "local"):
        raise ValueError("El parámetro 'scope' debe ser 'all' o 'local'.")

    return year_norm, scope_norm


def _cover_url(cover_hash: str | None) -> str | None:
    if not cover_hash:
        return None
    return f"/api/covers/{cover_hash}.webp"


def _load_primary_artist_map(con: sqlite3.Connection) -> dict[int, int]:
    rows = con.execute(
        "SELECT track_id, artist_id, billing_order FROM track_artists WHERE artist_role = 'primary';"
    ).fetchall()
    best_score: dict[int, tuple[int, int]] = {}
    mapping: dict[int, int] = {}
    for tid_raw, aid_raw, order_raw in rows:
        tid = int(tid_raw)
        aid = int(aid_raw)
        score = (int(order_raw), aid)
        prev = best_score.get(tid)
        if prev is None or score < prev:
            best_score[tid] = score
            mapping[tid] = aid
    return mapping


def _load_canonical_album_map(con: sqlite3.Connection) -> tuple[dict[int, int], set[int]]:
    """Resuelve track_id -> album_id canónico y el conjunto de álbumes con audio local."""
    mapping: dict[int, int] = {}
    local_album_ids: set[int] = set()

    af_rows = con.execute(
        """
        SELECT af.track_id, af.album_id
        FROM audio_files af
        LEFT JOIN albums al ON al.album_id = af.album_id
        WHERE af.is_available = 1 AND af.album_id IS NOT NULL
        ORDER BY af.track_id ASC,
                 CASE WHEN al.cover_hash IS NOT NULL THEN 0 ELSE 1 END ASC,
                 af.audio_file_id ASC;
        """
    ).fetchall()
    for row in af_rows:
        tid = int(row[0])
        alid = int(row[1])
        local_album_ids.add(alid)
        if tid not in mapping:
            mapping[tid] = alid

    at_rows = con.execute(
        """
        SELECT at.track_id, at.album_id, al.album_type, al.release_year, al.cover_hash
        FROM album_tracks at
        JOIN albums al ON al.album_id = at.album_id;
        """
    ).fetchall()

    candidates: dict[int, tuple[int, int, int, int]] = {}
    type_rank = {"album": 1, "ep": 2, "single": 3}
    for tid_raw, alid_raw, al_type, rel_year, cov_hash in at_rows:
        tid = int(tid_raw)
        if tid in mapping:
            continue
        alid = int(alid_raw)
        score = (
            0 if cov_hash else 1,
            type_rank.get(str(al_type or ""), 4),
            int(rel_year) if rel_year is not None else 9999,
            alid,
        )
        prev = candidates.get(tid)
        if prev is None or score < prev:
            candidates[tid] = score

    for tid, score in candidates.items():
        mapping[tid] = score[3]

    playable_without_album = con.execute(
        """
        SELECT DISTINCT af.track_id
        FROM audio_files af
        WHERE af.is_available = 1
          AND NOT EXISTS (
              SELECT 1 FROM audio_files af2
              WHERE af2.track_id = af.track_id
                AND af2.is_available = 1
                AND af2.album_id IS NOT NULL
          );
        """
    ).fetchall()
    for row in playable_without_album:
        alid = mapping.get(int(row[0]))
        if alid is not None:
            local_album_ids.add(alid)

    return mapping, local_album_ids


def _get_available_years(con: sqlite3.Connection) -> list[int]:
    """Obtiene los años presentes en play_events mediante skip-scan O(años) sobre played_at_utc."""
    rows = con.execute(
        """
        WITH RECURSIVE yr_jump(ts) AS (
            SELECT MIN(played_at_utc) FROM play_events WHERE played_at_utc IS NOT NULL
            UNION ALL
            SELECT (
                SELECT MIN(played_at_utc)
                FROM play_events
                WHERE played_at_utc >= printf('%04d-01-01T00:00:00Z', CAST(substr(ts, 1, 4) AS INTEGER) + 1)
            )
            FROM yr_jump
            WHERE ts IS NOT NULL
        )
        SELECT DISTINCT CAST(substr(ts, 1, 4) AS INTEGER) AS y
        FROM yr_jump
        WHERE ts IS NOT NULL;
        """
    ).fetchall()
    years = {int(r[0]) for r in rows if r[0] is not None}
    if not years:
        return []

    # Ajuste puntual en bordes por offset horario local (primer y último evento)
    boundary_rows = con.execute(
        """
        SELECT CAST(strftime('%Y', datetime(played_at_utc, printf('%+d minutes', local_tz_offset_min))) AS INTEGER)
        FROM play_events
        WHERE played_at_utc = (SELECT MIN(played_at_utc) FROM play_events)
           OR played_at_utc = (SELECT MAX(played_at_utc) FROM play_events);
        """
    ).fetchall()
    for row in boundary_rows:
        if row[0] is not None:
            years.add(int(row[0]))

    return sorted(years, reverse=True)


def _build_local_time_buckets(
    rows: list[tuple[Any, ...]],
    *,
    target_year: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    monthly_acc: dict[str, list[int]] = {}
    hourly_plays = [0] * 24
    hourly_ms = [0] * 24
    weekday_plays = [0] * 7
    weekday_ms = [0] * 7

    date_cache: dict[str, tuple[int, int, int]] = {}
    _date_fromiso = date.fromisoformat
    _dt_fromiso = datetime.fromisoformat
    _timedelta = timedelta
    target_year_int = int(target_year) if target_year != "all" else None

    for ts_prefix, tz_min, cnt, ms in rows:
        ts_str = str(ts_prefix)
        tz = int(tz_min)
        cnt_i = int(cnt)
        ms_i = int(ms)

        if len(ts_str) <= 13:
            d_str = ts_str[:10]
            h_utc = int(ts_str[11:13])
            total_h = h_utc + (tz // 60)
            if 0 <= total_h < 24:
                cached = date_cache.get(d_str)
                if cached is None:
                    d_obj = _date_fromiso(d_str)
                    cached = (d_obj.year, d_obj.month, d_obj.weekday())
                    date_cache[d_str] = cached
                lyear, lmonth, wd = cached
                hr = total_h
            else:
                day_shift, hr = divmod(total_h, 24)
                d_obj = _date_fromiso(d_str) + _timedelta(days=day_shift)
                lyear, lmonth, wd = d_obj.year, d_obj.month, d_obj.weekday()
        else:
            dt = _dt_fromiso(ts_str) + _timedelta(minutes=tz)
            lyear, lmonth, hr, wd = dt.year, dt.month, dt.hour, dt.weekday()

        if target_year_int is not None and lyear != target_year_int:
            continue

        ym = f"{lyear:04d}-{lmonth:02d}"
        m_entry = monthly_acc.get(ym)
        if m_entry is None:
            monthly_acc[ym] = [cnt_i, ms_i]
        else:
            m_entry[0] += cnt_i
            m_entry[1] += ms_i

        hourly_plays[hr] += cnt_i
        hourly_ms[hr] += ms_i
        weekday_plays[wd] += cnt_i
        weekday_ms[wd] += ms_i

    monthly_activity = [
        {
            "month": ym,
            "plays": vals[0],
            "minutes": round(vals[1] / 60000.0, 1),
        }
        for ym, vals in sorted(monthly_acc.items(), key=lambda kv: kv[0])
    ]
    hourly_activity = [
        {
            "hour": h,
            "plays": hourly_plays[h],
            "minutes": round(hourly_ms[h] / 60000.0, 1),
        }
        for h in range(24)
    ]
    weekday_activity = [
        {
            "weekday": wd,
            "label": _WEEKDAY_LABELS[wd],
            "plays": weekday_plays[wd],
            "minutes": round(weekday_ms[wd] / 60000.0, 1),
        }
        for wd in range(7)
    ]
    return monthly_activity, hourly_activity, weekday_activity


def _resolve_album_covers_map(con: sqlite3.Connection, album_ids: list[int]) -> dict[int, str]:
    """Resuelve album_id -> cover_hash usando portada del álbum o fallback desde sus pistas locales."""
    if not album_ids:
        return {}
    unique_ids = sorted({int(aid) for aid in album_ids if aid is not None})
    placeholders = ",".join("?" for _ in unique_ids)
    rows = con.execute(
        f"""
        SELECT
            al.album_id,
            COALESCE(
                al.cover_hash,
                (
                    SELECT t2.cover_hash
                    FROM audio_files af2
                    JOIN tracks t2 ON t2.track_id = af2.track_id
                    WHERE af2.is_available = 1
                      AND af2.album_id = al.album_id
                      AND t2.cover_hash IS NOT NULL
                    ORDER BY af2.audio_file_id ASC
                    LIMIT 1
                ),
                (
                    SELECT t3.cover_hash
                    FROM album_tracks at3
                    JOIN tracks t3 ON t3.track_id = at3.track_id
                    JOIN audio_files af3 ON af3.track_id = t3.track_id AND af3.is_available = 1
                    WHERE at3.album_id = al.album_id
                      AND t3.cover_hash IS NOT NULL
                    ORDER BY at3.disc_number ASC, at3.track_number ASC, t3.track_id ASC
                    LIMIT 1
                ),
                (
                    SELECT t4.cover_hash
                    FROM album_tracks at4
                    JOIN tracks t4 ON t4.track_id = at4.track_id
                    WHERE at4.album_id = al.album_id
                      AND t4.cover_hash IS NOT NULL
                    ORDER BY at4.disc_number ASC, at4.track_number ASC, t4.track_id ASC
                    LIMIT 1
                )
            ) AS effective_cover_hash
        FROM albums al
        WHERE al.album_id IN ({placeholders});
        """,
        unique_ids,
    ).fetchall()
    return {int(r[0]): str(r[1]) for r in rows if r[1]}


def _resolve_artist_covers_map(con: sqlite3.Connection, artist_ids: list[int]) -> dict[int, str]:
    """Resuelve artist_id -> cover_hash heredado de cualquier pista local del artista."""
    if not artist_ids:
        return {}
    unique_ids = sorted({int(aid) for aid in artist_ids if aid is not None})
    placeholders = ",".join("?" for _ in unique_ids)
    rows = con.execute(
        f"""
        SELECT
            ta.artist_id,
            COALESCE(t.cover_hash, al.cover_hash) AS effective_cover_hash
        FROM track_artists ta
        JOIN audio_files af ON af.track_id = ta.track_id AND af.is_available = 1
        JOIN tracks t ON t.track_id = ta.track_id
        LEFT JOIN albums al ON al.album_id = af.album_id
        WHERE ta.artist_id IN ({placeholders})
          AND COALESCE(t.cover_hash, al.cover_hash) IS NOT NULL
        ORDER BY ta.artist_id ASC,
                 CASE ta.artist_role WHEN 'primary' THEN 0 ELSE 1 END ASC,
                 ta.billing_order ASC,
                 t.track_id ASC;
        """,
        unique_ids,
    ).fetchall()
    mapping: dict[int, str] = {}
    for row in rows:
        aid = int(row[0])
        if aid not in mapping and row[1]:
            mapping[aid] = str(row[1])
    return mapping


def compute_wrapped_stats(
    con: sqlite3.Connection,
    *,
    year: str | None = "all",
    scope: str | None = "all",
) -> dict[str, Any]:
    """Calcula métricas completas de DJUTA Wrapped (historial importado + biblioteca local) con filtros year y scope."""
    year_norm, scope_norm = normalize_wrapped_filters(year, scope)

    prev_factory = con.row_factory
    con.row_factory = None
    try:
        return _compute_wrapped_stats_impl(con, year_norm=year_norm, scope_norm=scope_norm)
    finally:
        con.row_factory = prev_factory


def _compute_wrapped_stats_impl(
    con: sqlite3.Connection,
    *,
    year_norm: str,
    scope_norm: str,
) -> dict[str, Any]:
    # 1. Contadores de biblioteca local (compatibilidad Fase 4B)
    playable_ids = {
        int(r[0])
        for r in con.execute("SELECT DISTINCT track_id FROM audio_files WHERE is_available = 1;").fetchall()
    }
    total_tracks = len(playable_ids)
    total_tracks_catalog = int(con.execute("SELECT COUNT(*) FROM tracks;").fetchone()[0])
    total_audio_files = int(
        con.execute("SELECT COUNT(*) FROM audio_files WHERE is_available = 1;").fetchone()[0]
    )
    lufs_analyzed_tracks = int(
        con.execute(
            """
            SELECT COUNT(DISTINCT track_id)
            FROM audio_files
            WHERE is_available = 1
              AND (loudness_method = 'lufs-18' OR lufs_integrated IS NOT NULL);
            """
        ).fetchone()[0]
    )
    liked_track_ids = {
        int(r[0]) for r in con.execute("SELECT track_id FROM liked_tracks;").fetchall()
    }
    favorites_count = len(liked_track_ids)

    loud_row = con.execute(
        """
        SELECT
            COUNT(*),
            AVG(lufs_integrated),
            AVG(normalized_gain_db),
            SUM(
                CASE
                    WHEN peak_db IS NOT NULL AND normalized_gain_db IS NOT NULL
                         AND (peak_db + normalized_gain_db) <= -0.99
                         AND loudness_method = 'lufs-18'
                         AND (-18.0 - lufs_integrated) > (normalized_gain_db + 0.05)
                    THEN 1 ELSE 0
                END
            )
        FROM audio_files
        WHERE is_available = 1 AND lufs_integrated IS NOT NULL;
        """
    ).fetchone()

    # 2. Años disponibles y conjuntos de exclusión (fuente única de verdad)
    available_years = _get_available_years(con)
    non_music_ids = {
        int(r[0])
        for r in con.execute("SELECT track_id FROM tracks WHERE media_kind != 'music';").fetchall()
    }
    excluded_playlist_ids = {
        int(r[0])
        for r in con.execute("SELECT playlist_id FROM playlists WHERE exclude_from_wrapped = 1;").fetchall()
    }
    excluded_artist_ids = {
        int(r[0])
        for r in con.execute("SELECT artist_id FROM artists WHERE exclude_from_wrapped = 1;").fetchall()
    }
    excluded_album_ids = {
        int(r[0])
        for r in con.execute("SELECT album_id FROM albums WHERE exclude_from_wrapped = 1;").fetchall()
    }
    excluded_tag_track_ids = {
        int(r[0])
        for r in con.execute(
            """
            SELECT DISTINCT tt.track_id
            FROM track_tags tt
            JOIN tags tg ON tg.tag_id = tt.tag_id
            WHERE tg.exclude_from_wrapped = 1;
            """
        ).fetchall()
    }

    primary_artist_map = _load_primary_artist_map(con)
    canonical_album_map, local_album_ids = _load_canonical_album_map(con)

    excluded_track_ids: set[int] = {
        int(r[0])
        for r in con.execute(
            "SELECT track_id FROM tracks WHERE exclude_from_wrapped = 1 OR media_kind = 'ambient_noise';"
        ).fetchall()
    }
    excluded_track_ids.update(excluded_tag_track_ids)
    if excluded_artist_ids:
        for tid, aid in primary_artist_map.items():
            if aid in excluded_artist_ids:
                excluded_track_ids.add(tid)
    if excluded_album_ids:
        for tid, alid in canonical_album_map.items():
            if alid in excluded_album_ids:
                excluded_track_ids.add(tid)

    # 3. Query 1: streaming sobre idx_play_events_wrapped_track (year='all') o range scan (year!='all')
    q1_clauses: list[str] = []
    q1_params: list[Any] = []
    if year_norm != "all":
        y_int = int(year_norm)
        utc_start = f"{y_int - 1:04d}-12-31T00:00:00Z"
        utc_end = f"{y_int + 1:04d}-01-02T00:00:00Z"
        q1_clauses.append(
            """
            played_at_utc >= ?
            AND played_at_utc < ?
            AND (
                (substr(played_at_utc, 1, 4) = ? AND substr(played_at_utc, 6, 5) NOT IN ('01-01', '12-31'))
                OR strftime('%Y', datetime(played_at_utc, printf('%+d minutes', local_tz_offset_min))) = ?
            )
            """
        )
        q1_params.extend([utc_start, utc_end, year_norm, year_norm])

    if scope_norm == "local":
        q1_clauses.append("track_id IN (SELECT DISTINCT track_id FROM audio_files WHERE is_available = 1)")

    q1_where = ("WHERE " + " AND ".join(q1_clauses)) if q1_clauses else ""

    if excluded_playlist_ids:
        pl_ph = ",".join(str(pid) for pid in sorted(excluded_playlist_ids))
        bkt_expr = f"""
        CASE
            WHEN wrapped_override = 1 THEN 2
            WHEN wrapped_override = 0 OR listening_mode != 'normal' OR playlist_id IN ({pl_ph}) THEN 0
            ELSE 1
        END
        """
    else:
        bkt_expr = """
        CASE
            WHEN wrapped_override = 1 THEN 2
            WHEN wrapped_override = 0 OR listening_mode != 'normal' THEN 0
            ELSE 1
        END
        """

    tid_select = "track_id" if (year_norm == "all" or scope_norm == "local") else "+track_id"
    group_tid = "track_id" if (year_norm == "all" or scope_norm == "local") else "+track_id"

    q1_rows = con.execute(
        f"""
        SELECT
            {tid_select} AS tid,
            {bkt_expr} AS bkt,
            COUNT(*),
            COALESCE(SUM(ms_played), 0),
            SUM(ms_played >= 30000),
            SUM(is_skipped = 1 OR (ms_played < 15000 AND reason_end IN ('fwdbtn', 'clickrow'))),
            SUM(ms_played < 15000 AND (is_skipped = 1 OR reason_end IN ('fwdbtn', 'clickrow')))
        FROM play_events
        {q1_where}
        GROUP BY {group_tid}, bkt;
        """,
        q1_params,
    ).fetchall()

    # [plays, ms, qualified_plays, skipped_plays, rage_skips]
    valid_track_stats: dict[int, list[int]] = {}
    excluded_plays = 0
    excluded_ms = 0
    has_force_include = False

    for tid_raw, bkt_raw, plays_raw, ms_raw, qual_raw, sk_raw, rage_raw in q1_rows:
        tid = int(tid_raw)
        bkt = int(bkt_raw)
        plays = int(plays_raw or 0)
        ms = int(ms_raw or 0)
        qual = int(qual_raw or 0)
        skipped = int(sk_raw or 0)
        rage = int(rage_raw or 0)

        if bkt == 2:
            has_force_include = True
            included = True
        elif bkt == 0:
            included = False
        else:
            included = tid not in excluded_track_ids

        if not included:
            excluded_plays += plays
            excluded_ms += ms
        elif tid not in non_music_ids:
            prev = valid_track_stats.get(tid)
            if prev is None:
                valid_track_stats[tid] = [plays, ms, qual, skipped, rage]
            else:
                prev[0] += plays
                prev[1] += ms
                prev[2] += qual
                prev[3] += skipped
                prev[4] += rage

    # 4. Query 2: series temporales usando covering index sin escaneo extra de tz
    ts_expr = (
        "CASE WHEN (local_tz_offset_min % 60) = 0 "
        "THEN substr(played_at_utc, 1, 13) "
        "ELSE substr(played_at_utc, 1, 16) END"
    )

    excl_union_parts = [
        "SELECT track_id FROM tracks WHERE exclude_from_wrapped = 1 OR media_kind != 'music'"
    ]
    if excluded_tag_track_ids:
        excl_union_parts.append(
            "SELECT DISTINCT tt.track_id FROM track_tags tt JOIN tags tg ON tg.tag_id = tt.tag_id WHERE tg.exclude_from_wrapped = 1"
        )
    if excluded_artist_ids:
        excl_ar_ph = ",".join(str(aid) for aid in sorted(excluded_artist_ids))
        excl_union_parts.append(
            f"""
            SELECT ta.track_id
            FROM track_artists ta
            WHERE ta.artist_role = 'primary'
              AND ta.artist_id IN ({excl_ar_ph})
              AND ta.billing_order = (
                  SELECT MIN(ta2.billing_order) FROM track_artists ta2
                  WHERE ta2.track_id = ta.track_id AND ta2.artist_role = 'primary'
              )
            """
        )
    if excluded_album_ids:
        excl_al_ph = ",".join(str(alid) for alid in sorted(excluded_album_ids))
        excl_union_parts.append(
            f"""
            SELECT at1.track_id
            FROM album_tracks at1
            WHERE at1.album_id IN ({excl_al_ph})
              AND at1.album_id = (
                  SELECT at2.album_id FROM album_tracks at2
                  JOIN albums al2 ON al2.album_id = at2.album_id
                  WHERE at2.track_id = at1.track_id
                  ORDER BY CASE al2.album_type WHEN 'album' THEN 1 WHEN 'ep' THEN 2 WHEN 'single' THEN 3 ELSE 4 END ASC,
                           COALESCE(al2.release_year, 9999) ASC, al2.album_id ASC
                  LIMIT 1
              )
            """
        )
    excluded_cte_sql = "\nUNION\n".join(excl_union_parts)

    q2_filters: list[str] = []
    q2_params: list[Any] = []
    if year_norm != "all":
        y_int = int(year_norm)
        q2_filters.append("played_at_utc >= ? AND played_at_utc < ?")
        q2_params.extend([f"{y_int - 1:04d}-12-31T00:00:00Z", f"{y_int + 1:04d}-01-02T00:00:00Z"])
    if scope_norm == "local":
        q2_filters.append("track_id IN (SELECT DISTINCT track_id FROM audio_files WHERE is_available = 1)")

    extra_q2_where = (" AND " + " AND ".join(q2_filters)) if q2_filters else ""
    playlist_filter_sql = (
        f"AND (playlist_id IS NULL OR playlist_id NOT IN ({','.join(str(pid) for pid in sorted(excluded_playlist_ids))}))"
        if excluded_playlist_ids
        else ""
    )

    if has_force_include:
        q2_sql = f"""
        WITH excl_tracks AS (
            {excluded_cte_sql}
        ),
        non_music AS (
            SELECT track_id FROM tracks WHERE media_kind != 'music'
        ),
        buckets AS (
            SELECT {ts_expr} AS ts_p, local_tz_offset_min, COUNT(*) AS cnt, COALESCE(SUM(ms_played), 0) AS ms
            FROM play_events
            WHERE listening_mode = 'normal'
              AND wrapped_override IS NULL
              AND track_id NOT IN (SELECT track_id FROM excl_tracks)
              {playlist_filter_sql}
              {extra_q2_where}
            GROUP BY ts_p, local_tz_offset_min
            UNION ALL
            SELECT {ts_expr} AS ts_p, local_tz_offset_min, COUNT(*) AS cnt, COALESCE(SUM(ms_played), 0) AS ms
            FROM play_events
            WHERE wrapped_override = 1
              AND track_id NOT IN (SELECT track_id FROM non_music)
              {extra_q2_where}
            GROUP BY ts_p, local_tz_offset_min
        )
        SELECT ts_p, local_tz_offset_min, SUM(cnt), SUM(ms)
        FROM buckets
        GROUP BY ts_p, local_tz_offset_min;
        """
        q2_all_params = [*q2_params, *q2_params]
    else:
        q2_sql = f"""
        WITH excl_tracks AS (
            {excluded_cte_sql}
        )
        SELECT {ts_expr} AS ts_p, local_tz_offset_min, COUNT(*) AS cnt, COALESCE(SUM(ms_played), 0) AS ms
        FROM play_events
        WHERE listening_mode = 'normal'
          AND wrapped_override IS NULL
          AND track_id NOT IN (SELECT track_id FROM excl_tracks)
          {playlist_filter_sql}
          {extra_q2_where}
        GROUP BY ts_p, local_tz_offset_min;
        """
        q2_all_params = q2_params

    q2_rows = con.execute(q2_sql, q2_all_params).fetchall()
    monthly_activity, hourly_activity, weekday_activity = _build_local_time_buckets(
        q2_rows,
        target_year=year_norm,
    )

    # 5. Overview metrics
    valid_plays = sum(v[0] for v in valid_track_stats.values())
    total_ms = sum(v[1] for v in valid_track_stats.values())
    qualified_plays = sum(v[2] for v in valid_track_stats.values())
    skipped_plays = sum(v[3] for v in valid_track_stats.values())
    completed_plays = max(0, valid_plays - skipped_plays)
    completion_rate_pct = round((completed_plays * 100.0) / valid_plays, 1) if valid_plays > 0 else 0.0
    local_plays = sum(v[0] for tid, v in valid_track_stats.items() if tid in playable_ids)
    external_plays = max(0, valid_plays - local_plays)

    unique_tracks = len(valid_track_stats)
    unique_artist_ids = {
        primary_artist_map[tid]
        for tid in valid_track_stats
        if tid in primary_artist_map
    }
    unique_artists = len(unique_artist_ids)

    total_minutes = round(total_ms / 60000.0, 1)
    total_hours = round(total_ms / 3600000.0, 2)
    excluded_minutes = round(excluded_ms / 60000.0, 1)

    # 6. Top 10 Artistas
    artist_plays: dict[int, list[int]] = {}
    artist_track_sets: dict[int, set[int]] = {}
    artist_local_sets: dict[int, set[int]] = {}

    for tid in playable_ids:
        if tid in non_music_ids:
            continue
        aid = primary_artist_map.get(tid)
        if aid is None or aid in excluded_artist_ids:
            continue
        artist_local_sets.setdefault(aid, set()).add(tid)

    for tid, stats in valid_track_stats.items():
        aid = primary_artist_map.get(tid)
        if aid is None or aid in excluded_artist_ids:
            continue
        agg = artist_plays.get(aid)
        if agg is None:
            artist_plays[aid] = [stats[0], stats[1]]
        else:
            agg[0] += stats[0]
            agg[1] += stats[1]
        artist_track_sets.setdefault(aid, set()).add(tid)

    candidate_artist_ids: set[int] = set(artist_plays.keys())
    if scope_norm == "local":
        candidate_artist_ids.update(artist_local_sets.keys())

    artist_names_map: dict[int, str] = {}
    if candidate_artist_ids:
        ph_ar = ",".join("?" for _ in candidate_artist_ids)
        for ar_id, ar_name in con.execute(
            f"SELECT artist_id, canonical_name FROM artists WHERE artist_id IN ({ph_ar});",
            sorted(candidate_artist_ids),
        ).fetchall():
            artist_names_map[int(ar_id)] = str(ar_name)

    def _artist_sort_key(aid: int) -> tuple[Any, ...]:
        pl, ms = artist_plays.get(aid, (0, 0))
        if scope_norm == "local":
            tr_cnt = len(artist_local_sets.get(aid, ()))
        else:
            tr_cnt = len(artist_track_sets.get(aid, ()))
        return (-pl, -ms, -tr_cnt, artist_names_map.get(aid, "").lower(), aid)

    top_artist_ids = sorted(candidate_artist_ids, key=_artist_sort_key)[:10]
    artist_covers = _resolve_artist_covers_map(con, top_artist_ids)
    top_artists: list[dict[str, Any]] = []
    for aid in top_artist_ids:
        pl, ms = artist_plays.get(aid, (0, 0))
        local_cnt = len(artist_local_sets.get(aid, ()))
        tr_cnt = local_cnt if scope_norm == "local" else len(artist_track_sets.get(aid, ()))
        mins = round(ms / 60000.0, 1)
        name = artist_names_map.get(aid, "Unknown Artist")
        cov_url = _cover_url(artist_covers.get(aid))
        top_artists.append(
            {
                "artist_id": aid,
                "name": name,
                "artist_name": name,
                "plays": pl,
                "play_count": pl,
                "minutes": mins,
                "listening_minutes": mins,
                "track_count": tr_cnt,
                "local_track_count": local_cnt,
                "cover_url": cov_url,
            }
        )

    # 7. Top 10 Canciones + Top 10 Rage Skips
    all_track_meta_needed: set[int] = set()
    sorted_valid_tids = sorted(
        valid_track_stats.keys(),
        key=lambda tid: (-valid_track_stats[tid][0], -valid_track_stats[tid][1], tid),
    )
    top_track_candidates = sorted_valid_tids[:40]
    rage_candidates = sorted(
        (tid for tid, st in valid_track_stats.items() if st[4] > 0),
        key=lambda tid: (
            -valid_track_stats[tid][4],
            -(valid_track_stats[tid][4] / max(1, valid_track_stats[tid][0])),
            -valid_track_stats[tid][0],
            tid,
        ),
    )[:40]
    all_track_meta_needed.update(top_track_candidates)
    all_track_meta_needed.update(rage_candidates)

    track_info_map: dict[int, tuple[str, str | None]] = {}
    if all_track_meta_needed:
        ph_tr = ",".join("?" for _ in all_track_meta_needed)
        for tid_raw, title_raw, cov_raw in con.execute(
            f"SELECT track_id, canonical_title, cover_hash FROM tracks WHERE track_id IN ({ph_tr});",
            sorted(all_track_meta_needed),
        ).fetchall():
            track_info_map[int(tid_raw)] = (str(title_raw), str(cov_raw) if cov_raw else None)

    needed_artist_ids: set[int] = set()
    needed_album_ids: set[int] = set()
    for tid in all_track_meta_needed:
        aid = primary_artist_map.get(tid)
        if aid is not None:
            needed_artist_ids.add(aid)
        alid = canonical_album_map.get(tid)
        if alid is not None:
            needed_album_ids.add(alid)

    # 8. Top 10 Álbumes
    album_agg: dict[int, list[Any]] = {}
    for tid, st in valid_track_stats.items():
        alid = canonical_album_map.get(tid)
        if alid is None:
            continue
        entry = album_agg.get(alid)
        if entry is None:
            album_agg[alid] = [st[0], st[1], {tid}]
        else:
            entry[0] += st[0]
            entry[1] += st[1]
            entry[2].add(tid)

    top_album_candidates = sorted(
        album_agg.keys(),
        key=lambda alid: (-album_agg[alid][0], -album_agg[alid][1], alid),
    )[:40]
    needed_album_ids.update(top_album_candidates)

    album_meta_map: dict[int, tuple[str, int | None]] = {}
    if needed_album_ids:
        ph_al = ",".join("?" for _ in needed_album_ids)
        for alid_raw, al_title_raw, al_ar_id in con.execute(
            f"SELECT album_id, album_title, primary_artist_id FROM albums WHERE album_id IN ({ph_al});",
            sorted(needed_album_ids),
        ).fetchall():
            al_ar = int(al_ar_id) if al_ar_id is not None else None
            album_meta_map[int(alid_raw)] = (str(al_title_raw), al_ar)
            if al_ar is not None:
                needed_artist_ids.add(al_ar)

    extra_ar_ids_to_fetch = needed_artist_ids - set(artist_names_map.keys())
    if extra_ar_ids_to_fetch:
        ph_ex_ar = ",".join("?" for _ in extra_ar_ids_to_fetch)
        for ar_id, ar_name in con.execute(
            f"SELECT artist_id, canonical_name FROM artists WHERE artist_id IN ({ph_ex_ar});",
            sorted(extra_ar_ids_to_fetch),
        ).fetchall():
            artist_names_map[int(ar_id)] = str(ar_name)

    album_covers_map = _resolve_album_covers_map(con, sorted(needed_album_ids))

    top_track_ids = sorted(
        top_track_candidates,
        key=lambda tid: (
            -valid_track_stats[tid][0],
            -valid_track_stats[tid][1],
            track_info_map.get(tid, ("", None))[0].lower(),
            tid,
        ),
    )[:10]

    top_tracks: list[dict[str, Any]] = []
    for tid in top_track_ids:
        st = valid_track_stats[tid]
        title, t_cov = track_info_map.get(tid, ("", None))
        aid = primary_artist_map.get(tid)
        artist_name = artist_names_map.get(aid, "Unknown Artist") if aid is not None else "Unknown Artist"
        alid = canonical_album_map.get(tid)
        album_title = album_meta_map[alid][0] if alid in album_meta_map else None
        cov_hash = t_cov or (album_covers_map.get(alid) if alid is not None else None)
        mins = round(st[1] / 60000.0, 1)
        top_tracks.append(
            {
                "track_id": tid,
                "title": title,
                "artist": artist_name,
                "artist_name": artist_name,
                "artist_id": aid,
                "album": album_title,
                "album_id": alid,
                "plays": st[0],
                "play_count": st[0],
                "minutes": mins,
                "listening_minutes": mins,
                "is_local": tid in playable_ids,
                "is_favorite": tid in liked_track_ids,
                "cover_url": _cover_url(cov_hash),
            }
        )

    top_album_ids = sorted(
        top_album_candidates,
        key=lambda alid: (
            -album_agg[alid][0],
            -album_agg[alid][1],
            album_meta_map.get(alid, ("", None))[0].lower(),
            alid,
        ),
    )[:10]

    top_albums: list[dict[str, Any]] = []
    for alid in top_album_ids:
        pl, ms, tr_set = album_agg[alid]
        al_title, al_ar_id = album_meta_map.get(alid, ("Unknown Album", None))
        if al_ar_id is None and tr_set:
            sample_tid = next(iter(tr_set))
            al_ar_id = primary_artist_map.get(sample_tid)
        al_artist = artist_names_map.get(al_ar_id, "Unknown Artist") if al_ar_id is not None else "Unknown Artist"
        is_alb_local = (alid in local_album_ids) or any(t in playable_ids for t in tr_set)
        top_albums.append(
            {
                "album_id": alid,
                "title": al_title,
                "album_title": al_title,
                "artist": al_artist,
                "artist_id": al_ar_id,
                "plays": pl,
                "minutes": round(ms / 60000.0, 1),
                "track_count": len(tr_set),
                "is_local": is_alb_local,
                "cover_url": _cover_url(album_covers_map.get(alid)),
            }
        )

    top_rage_ids = sorted(
        rage_candidates,
        key=lambda tid: (
            -valid_track_stats[tid][4],
            -(valid_track_stats[tid][4] / max(1, valid_track_stats[tid][0])),
            track_info_map.get(tid, ("", None))[0].lower(),
            tid,
        ),
    )[:10]

    rage_skips: list[dict[str, Any]] = []
    for tid in top_rage_ids:
        st = valid_track_stats[tid]
        title, t_cov = track_info_map.get(tid, ("", None))
        aid = primary_artist_map.get(tid)
        artist_name = artist_names_map.get(aid, "Unknown Artist") if aid is not None else "Unknown Artist"
        alid = canonical_album_map.get(tid)
        cov_hash = t_cov or (album_covers_map.get(alid) if alid is not None else None)
        rage_skips.append(
            {
                "track_id": tid,
                "title": title,
                "artist": artist_name,
                "artist_id": aid,
                "rage_skips": st[4],
                "skipped_plays": st[3],
                "total_plays": st[0],
                "skip_rate_pct": round((st[4] * 100.0) / st[0], 1) if st[0] > 0 else 0.0,
                "is_local": tid in playable_ids,
                "cover_url": _cover_url(cov_hash),
            }
        )

    # 9. Distribución por género (3FN multi-etiqueta)
    genre_meta = {
        int(r[0]): (str(r[1]), str(r[2]))
        for r in con.execute("SELECT genre_id, genre_slug, genre_name FROM genres;").fetchall()
    }
    tg_rows = con.execute("SELECT track_id, genre_id FROM track_genres;").fetchall()
    genre_tracks: dict[int, set[int]] = {}
    genre_plays: dict[int, int] = {}
    genre_ms: dict[int, int] = {}
    tagged_local_tracks: set[int] = set()
    local_track_genre_counts: dict[int, int] = {}

    for tid_raw, gid_raw in tg_rows:
        tid = int(tid_raw)
        gid = int(gid_raw)
        is_local = tid in playable_ids
        if is_local:
            tagged_local_tracks.add(tid)
            local_track_genre_counts[tid] = local_track_genre_counts.get(tid, 0) + 1

        if scope_norm == "local" and not is_local:
            continue
        st = valid_track_stats.get(tid)
        if not is_local and st is None:
            continue

        genre_tracks.setdefault(gid, set()).add(tid)
        if st is not None:
            genre_plays[gid] = genre_plays.get(gid, 0) + st[0]
            genre_ms[gid] = genre_ms.get(gid, 0) + st[1]

    total_genre_plays = sum(genre_plays.values())
    genre_distribution: list[dict[str, Any]] = []
    for gid, tr_set in genre_tracks.items():
        g_slug, g_name = genre_meta.get(gid, ("unknown", "Unknown"))
        g_plays = genre_plays.get(gid, 0)
        g_mins = round(genre_ms.get(gid, 0) / 60000.0, 1)
        g_tcnt = len(tr_set)
        pct_lib = round((g_tcnt * 100.0) / total_tracks, 1) if total_tracks > 0 else 0.0
        share_pct = round((g_plays * 100.0) / total_genre_plays, 1) if total_genre_plays > 0 else pct_lib
        genre_distribution.append(
            {
                "genre_id": gid,
                "genre_slug": g_slug,
                "genre_name": g_name,
                "genre": g_name,
                "track_count": g_tcnt,
                "plays": g_plays,
                "play_count": g_plays,
                "minutes": g_mins,
                "listening_minutes": g_mins,
                "pct_of_library": pct_lib,
                "share_pct": share_pct,
            }
        )

    if valid_plays > 0 and scope_norm == "all":
        genre_distribution.sort(key=lambda g: (-g["plays"], -g["track_count"], g["genre_name"].lower()))
    else:
        genre_distribution.sort(key=lambda g: (-g["track_count"], -g["plays"], g["genre_name"].lower()))

    untagged_tracks_count = len(playable_ids - tagged_local_tracks)
    multi_genre_tracks_count = sum(1 for c in local_track_genre_counts.values() if c >= 2)

    # 10. Distribución por idioma (fast-path cuando el subconjunto de pistas es pequeño)
    target_lang_ids = (
        playable_ids
        if (scope_norm == "local" and not valid_track_stats)
        else (set(valid_track_stats.keys()) if 0 < len(valid_track_stats) < 2000 else None)
    )
    if target_lang_ids is not None:
        if target_lang_ids:
            ph_lg = ",".join("?" for _ in target_lang_ids)
            track_lang_map = {
                int(r[0]): str(r[1] or "unknown")
                for r in con.execute(
                    f"SELECT track_id, COALESCE(language, 'unknown') FROM tracks WHERE track_id IN ({ph_lg});",
                    sorted(target_lang_ids),
                ).fetchall()
            }
        else:
            track_lang_map = {}
    else:
        track_lang_map = {
            int(r[0]): str(r[1] or "unknown")
            for r in con.execute("SELECT track_id, COALESCE(language, 'unknown') FROM tracks;").fetchall()
        }

    lang_agg: dict[str, list[Any]] = {}
    if valid_track_stats:
        for tid, st in valid_track_stats.items():
            lg = track_lang_map.get(tid, "unknown")
            entry = lang_agg.get(lg)
            if entry is None:
                lang_agg[lg] = [st[0], st[1], 1]
            else:
                entry[0] += st[0]
                entry[1] += st[1]
                entry[2] += 1
        lang_denom = max(1, valid_plays)
        language_distribution = [
            {
                "language": lg,
                "plays": vals[0],
                "minutes": round(vals[1] / 60000.0, 1),
                "track_count": vals[2],
                "share_pct": round((vals[0] * 100.0) / lang_denom, 1),
            }
            for lg, vals in sorted(lang_agg.items(), key=lambda kv: (-kv[1][0], -kv[1][2], kv[0]))
        ]
    elif scope_norm == "local" and playable_ids:
        for tid in playable_ids:
            if tid in non_music_ids or tid in excluded_track_ids:
                continue
            lg = track_lang_map.get(tid, "unknown")
            entry = lang_agg.get(lg)
            if entry is None:
                lang_agg[lg] = [0, 0, 1]
            else:
                entry[2] += 1
        lang_denom = max(1, sum(v[2] for v in lang_agg.values()))
        language_distribution = [
            {
                "language": lg,
                "plays": 0,
                "minutes": 0.0,
                "track_count": vals[2],
                "share_pct": round((vals[2] * 100.0) / lang_denom, 1),
            }
            for lg, vals in sorted(lang_agg.items(), key=lambda kv: (-kv[1][2], kv[0]))
        ]
    else:
        language_distribution = []

    classified_entries = [item for item in language_distribution if item.get("language") != "unknown"]
    unknown_entry = next((item for item in language_distribution if item.get("language") == "unknown"), None)

    total_lang_plays = sum(int(item.get("plays") or 0) for item in language_distribution)
    unknown_lang_plays = int(unknown_entry.get("plays") or 0) if unknown_entry else 0
    classified_lang_plays = max(0, total_lang_plays - unknown_lang_plays)

    total_lang_tracks = sum(int(item.get("track_count") or 0) for item in language_distribution)
    unknown_lang_tracks = int(unknown_entry.get("track_count") or 0) if unknown_entry else 0
    classified_lang_tracks = max(0, total_lang_tracks - unknown_lang_tracks)

    use_plays_denom = total_lang_plays > 0
    classified_denom = max(1, classified_lang_plays if use_plays_denom else classified_lang_tracks)
    language_distribution_classified = [
        {
            **item,
            "share_pct": round(
                (((int(item.get("plays") or 0) if use_plays_denom else int(item.get("track_count") or 0)) * 100.0) / classified_denom),
                1,
            ),
        }
        for item in classified_entries
    ]
    coverage_pct = round((classified_lang_plays * 100.0) / total_lang_plays, 1) if total_lang_plays > 0 else 0.0
    track_coverage_pct = round((classified_lang_tracks * 100.0) / total_lang_tracks, 1) if total_lang_tracks > 0 else 0.0
    language_coverage = {
        "total_plays": total_lang_plays,
        "classified_plays": classified_lang_plays,
        "unclassified_plays": unknown_lang_plays,
        "coverage_pct": coverage_pct,
        "total_tracks": total_lang_tracks,
        "classified_tracks": classified_lang_tracks,
        "unclassified_tracks": unknown_lang_tracks,
        "track_coverage_pct": track_coverage_pct,
    }

    # 11. BPM y Camelot (conservado para Fase 4B y mix analysis)
    bpm_summary_row = con.execute(
        """
        SELECT
            COUNT(*),
            AVG(taf.bpm),
            MIN(taf.bpm),
            MAX(taf.bpm),
            SUM(CASE WHEN taf.bpm < 90.0 THEN 1 ELSE 0 END),
            SUM(CASE WHEN taf.bpm >= 90.0 AND taf.bpm < 105.0 THEN 1 ELSE 0 END),
            SUM(CASE WHEN taf.bpm >= 105.0 AND taf.bpm < 120.0 THEN 1 ELSE 0 END),
            SUM(CASE WHEN taf.bpm >= 120.0 AND taf.bpm < 135.0 THEN 1 ELSE 0 END),
            SUM(CASE WHEN taf.bpm >= 135.0 AND taf.bpm < 150.0 THEN 1 ELSE 0 END),
            SUM(CASE WHEN taf.bpm >= 150.0 THEN 1 ELSE 0 END)
        FROM track_audio_features taf
        WHERE taf.bpm IS NOT NULL
          AND EXISTS (
              SELECT 1 FROM audio_files af
              WHERE af.track_id = taf.track_id AND af.is_available = 1
          );
        """
    ).fetchone()

    camelot_rows = con.execute(
        """
        SELECT
            ck.camelot_code,
            ck.musical_key_name,
            COUNT(DISTINCT taf.track_id)
        FROM track_audio_features taf
        JOIN camelot_keys ck ON ck.camelot_code = taf.camelot_code
        WHERE EXISTS (
            SELECT 1 FROM audio_files af
            WHERE af.track_id = taf.track_id AND af.is_available = 1
        )
        GROUP BY ck.camelot_code
        ORDER BY 3 DESC, ck.wheel_number ASC, ck.wheel_letter ASC;
        """
    ).fetchall()

    lufs_cov = round((lufs_analyzed_tracks * 100.0) / total_tracks, 1) if total_tracks > 0 else 0.0
    bpm_analyzed = int(bpm_summary_row[0] or 0) if bpm_summary_row is not None else 0

    bpm_buckets = [
        {"label": "< 90", "min_bpm": 0, "max_bpm": 89, "track_count": int(bpm_summary_row[4] or 0)},
        {"label": "90–104", "min_bpm": 90, "max_bpm": 104, "track_count": int(bpm_summary_row[5] or 0)},
        {"label": "105–119", "min_bpm": 105, "max_bpm": 119, "track_count": int(bpm_summary_row[6] or 0)},
        {"label": "120–134", "min_bpm": 120, "max_bpm": 134, "track_count": int(bpm_summary_row[7] or 0)},
        {"label": "135–149", "min_bpm": 135, "max_bpm": 149, "track_count": int(bpm_summary_row[8] or 0)},
        {"label": "150+", "min_bpm": 150, "max_bpm": 300, "track_count": int(bpm_summary_row[9] or 0)},
    ]

    loudness_summary = {
        "target_lufs": -18.0,
        "analyzed_files": int(loud_row[0] or 0) if loud_row is not None else 0,
        "avg_lufs_integrated": round(float(loud_row[1]), 2)
        if (loud_row is not None and loud_row[1] is not None)
        else None,
        "avg_gain_db": round(float(loud_row[2]), 2)
        if (loud_row is not None and loud_row[2] is not None)
        else None,
        "clipping_protected_count": int(loud_row[3] or 0)
        if loud_row is not None
        else 0,
    }

    return {
        "filters": {
            "year": year_norm,
            "scope": scope_norm,
            "available_years": available_years,
        },
        "overview": {
            "valid_plays": valid_plays,
            "total_minutes": total_minutes,
            "total_hours": total_hours,
            "unique_artists": unique_artists,
            "unique_tracks": unique_tracks,
            "skipped_plays": skipped_plays,
            "completed_plays": completed_plays,
            "completion_rate_pct": completion_rate_pct,
            "local_plays": local_plays,
            "external_plays": external_plays,
            "excluded_plays": excluded_plays,
            "excluded_minutes": excluded_minutes,
            "liked_count": favorites_count,
            "total_tracks": total_tracks,
            "total_tracks_catalog": total_tracks_catalog,
            "total_audio_files": total_audio_files,
            "lufs_analyzed_tracks": lufs_analyzed_tracks,
            "lufs_coverage_pct": lufs_cov,
            "favorites_count": favorites_count,
            "total_plays": valid_plays,
            "qualified_plays": qualified_plays,
            "total_listening_seconds": round(total_ms / 1000.0, 1),
            "total_listening_minutes": total_minutes,
            "total_listening_hours": total_hours,
            "excluded_study_minutes": excluded_minutes,
        },
        "loudness_summary": loudness_summary,
        "lufs_summary": loudness_summary,
        "top_artists": top_artists,
        "top_tracks": top_tracks,
        "top_albums": top_albums,
        "monthly_activity": monthly_activity,
        "hourly_activity": hourly_activity,
        "weekday_activity": weekday_activity,
        "genre_distribution": genre_distribution,
        "language_distribution": language_distribution,
        "language_distribution_classified": language_distribution_classified,
        "language_coverage": language_coverage,
        "rage_skips": rage_skips,
        "untagged_tracks_count": untagged_tracks_count,
        "multi_genre_tracks_count": multi_genre_tracks_count,
        "bpm_distribution": {
            "analyzed_count": bpm_analyzed,
            "avg_bpm": round(float(bpm_summary_row[1]), 1)
            if (bpm_summary_row is not None and bpm_summary_row[1] is not None)
            else None,
            "min_bpm": round(float(bpm_summary_row[2]), 1)
            if (bpm_summary_row is not None and bpm_summary_row[2] is not None)
            else None,
            "max_bpm": round(float(bpm_summary_row[3]), 1)
            if (bpm_summary_row is not None and bpm_summary_row[3] is not None)
            else None,
            "buckets": bpm_buckets,
        },
        "camelot_distribution": [
            {
                "camelot_code": str(r[0]),
                "musical_key_name": str(r[1]),
                "track_count": int(r[2]),
            }
            for r in camelot_rows
        ],
    }
