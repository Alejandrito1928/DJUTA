"""Gestión de reglas y etiquetas de exclusión del Wrapped (estudio/fondo/sueño)."""

from __future__ import annotations

import fnmatch
import sqlite3


def _matches_operator(candidate: str, pattern: str, operator: str) -> bool:
    cand_l = candidate.strip().lower()
    pat_l = pattern.strip().lower()
    if not pat_l or not cand_l:
        return False
    if operator == "equals_ci":
        return cand_l == pat_l
    if operator == "contains_ci":
        return pat_l in cand_l
    if operator == "starts_with_ci":
        return cand_l.startswith(pat_l)
    if operator == "glob":
        return fnmatch.fnmatchcase(cand_l, pat_l)
    raise ValueError(f"Operador no soportado: {operator}")


def evaluate_listening_mode(
    con: sqlite3.Connection,
    *,
    artist_name: str = "",
    album_title: str = "",
    track_title: str = "",
    playlist_name: str = "",
    folder_prefix: str = "",
) -> str:
    """Evalúa wrapped_exclusion_rules activas y devuelve el listening_mode asignado."""
    rules = con.execute(
        """
        SELECT match_target, match_operator, match_pattern, assign_listening_mode
        FROM wrapped_exclusion_rules
        WHERE is_enabled = 1
        ORDER BY rule_id ASC;
        """
    ).fetchall()

    targets = {
        "artist_name": artist_name,
        "album_title": album_title,
        "track_title": track_title,
        "playlist_name": playlist_name,
        "folder_prefix": folder_prefix,
    }

    for rule in rules:
        target_value = targets.get(str(rule["match_target"]), "")
        if _matches_operator(target_value, str(rule["match_pattern"]), str(rule["match_operator"])):
            return str(rule["assign_listening_mode"])

    return "normal"


def add_exclusion_rule(
    con: sqlite3.Connection,
    *,
    rule_name: str,
    match_target: str,
    match_pattern: str,
    match_operator: str = "contains_ci",
    assign_listening_mode: str = "study_bg",
    apply_retroactively: bool = False,
) -> int:
    """Crea o actualiza una regla declarativa en wrapped_exclusion_rules."""
    con.execute(
        """
        INSERT INTO wrapped_exclusion_rules (
            rule_name, match_target, match_operator, match_pattern, assign_listening_mode, is_enabled
        )
        VALUES (?, ?, ?, ?, ?, 1)
        ON CONFLICT(rule_name) DO UPDATE SET
            match_target = excluded.match_target,
            match_operator = excluded.match_operator,
            match_pattern = excluded.match_pattern,
            assign_listening_mode = excluded.assign_listening_mode,
            is_enabled = 1;
        """,
        (rule_name, match_target, match_operator, match_pattern, assign_listening_mode),
    )

    rule_id = int(
        con.execute(
            "SELECT rule_id FROM wrapped_exclusion_rules WHERE rule_name = ?;",
            (rule_name,),
        ).fetchone()[0]
    )

    if apply_retroactively:
        _apply_rule_retroactively(
            con,
            match_target=match_target,
            match_operator=match_operator,
            match_pattern=match_pattern,
            assign_listening_mode=assign_listening_mode,
        )

    return rule_id


def _apply_rule_retroactively(
    con: sqlite3.Connection,
    *,
    match_target: str,
    match_operator: str,
    match_pattern: str,
    assign_listening_mode: str,
) -> int:
    rows = con.execute(
        """
        SELECT
            pe.event_id,
            t.canonical_title AS track_title,
            ar.canonical_name AS artist_name,
            al.album_title AS album_title,
            pl.playlist_name AS playlist_name
        FROM play_events pe
        JOIN tracks t ON t.track_id = pe.track_id
        LEFT JOIN track_artists ta ON ta.track_id = t.track_id AND ta.artist_role = 'primary'
        LEFT JOIN artists ar ON ar.artist_id = ta.artist_id
        LEFT JOIN album_tracks at ON at.track_id = t.track_id
        LEFT JOIN albums al ON al.album_id = at.album_id
        LEFT JOIN playlists pl ON pl.playlist_id = pe.playlist_id
        WHERE pe.listening_mode = 'normal';
        """
    ).fetchall()

    matched_event_ids: set[int] = set()
    for row in rows:
        candidate = str(row[match_target] or "") if match_target in row.keys() else ""
        if _matches_operator(candidate, match_pattern, match_operator):
            matched_event_ids.add(int(row["event_id"]))

    if not matched_event_ids:
        return 0

    con.executemany(
        "UPDATE play_events SET listening_mode = ? WHERE event_id = ?;",
        [(assign_listening_mode, eid) for eid in sorted(matched_event_ids)],
    )
    return len(matched_event_ids)


def set_artist_excluded(
    con: sqlite3.Connection,
    artist_name: str,
    excluded: bool = True,
) -> int:
    """Marca o desmarca un artista como excluido del Wrapped oficial."""
    flag = 1 if excluded else 0
    cur = con.execute(
        "UPDATE artists SET exclude_from_wrapped = ? WHERE lower(canonical_name) = lower(?);",
        (flag, artist_name.strip()),
    )
    return int(cur.rowcount)


def set_artist_excluded_by_id(
    con: sqlite3.Connection,
    artist_id: int,
    excluded: bool = True,
) -> int:
    """Marca o desmarca un artista por artist_id como excluido del Wrapped oficial."""
    flag = 1 if excluded else 0
    cur = con.execute(
        "UPDATE artists SET exclude_from_wrapped = ? WHERE artist_id = ?;",
        (flag, int(artist_id)),
    )
    return int(cur.rowcount)


def set_track_excluded(
    con: sqlite3.Connection,
    track_id: int,
    excluded: bool = True,
) -> int:
    """Marca o desmarca un track concreto como excluido del Wrapped oficial."""
    flag = 1 if excluded else 0
    cur = con.execute(
        "UPDATE tracks SET exclude_from_wrapped = ? WHERE track_id = ?;",
        (flag, track_id),
    )
    return int(cur.rowcount)


def ensure_tag(
    con: sqlite3.Connection,
    *,
    tag_slug: str,
    tag_name: str,
    tag_category: str = "study_filter",
    exclude_from_wrapped: bool = True,
) -> int:
    """Crea o actualiza una etiqueta en la tabla tags."""
    flag = 1 if exclude_from_wrapped else 0
    con.execute(
        """
        INSERT INTO tags (tag_slug, tag_name, tag_category, exclude_from_wrapped)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(tag_slug) DO UPDATE SET
            tag_name = excluded.tag_name,
            tag_category = excluded.tag_category,
            exclude_from_wrapped = excluded.exclude_from_wrapped;
        """,
        (tag_slug.strip(), tag_name.strip(), tag_category, flag),
    )
    row = con.execute(
        "SELECT tag_id FROM tags WHERE tag_slug = ?;",
        (tag_slug.strip(),),
    ).fetchone()
    return int(row[0])


def tag_tracks_for_exclusion(
    con: sqlite3.Connection,
    *,
    tag_slug: str,
    tag_name: str,
    artist_name: str | None = None,
    track_title_contains: str | None = None,
    track_id: int | None = None,
    tag_category: str = "study_filter",
    exclude_from_wrapped: bool = True,
) -> int:
    """Aplica una etiqueta (por defecto excluyente del Wrapped) a tracks coincidentes."""
    tag_id = ensure_tag(
        con,
        tag_slug=tag_slug,
        tag_name=tag_name,
        tag_category=tag_category,
        exclude_from_wrapped=exclude_from_wrapped,
    )

    target_track_ids: list[int] = []
    if track_id is not None:
        exists = con.execute(
            "SELECT track_id FROM tracks WHERE track_id = ?;", (track_id,)
        ).fetchone()
        if exists:
            target_track_ids.append(int(exists[0]))
    elif artist_name is not None:
        rows = con.execute(
            """
            SELECT DISTINCT ta.track_id
            FROM track_artists ta
            JOIN artists ar ON ar.artist_id = ta.artist_id
            WHERE lower(ar.canonical_name) = lower(?);
            """,
            (artist_name.strip(),),
        ).fetchall()
        target_track_ids.extend(int(r[0]) for r in rows)
    elif track_title_contains is not None:
        rows = con.execute(
            "SELECT track_id FROM tracks WHERE lower(canonical_title) LIKE ?;",
            (f"%{track_title_contains.strip().lower()}%",),
        ).fetchall()
        target_track_ids.extend(int(r[0]) for r in rows)
    else:
        raise ValueError("Debe especificarse artist_name, track_title_contains o track_id.")

    inserted = 0
    for tid in target_track_ids:
        cur = con.execute(
            """
            INSERT OR IGNORE INTO track_tags (track_id, tag_id, intensity)
            VALUES (?, ?, 5);
            """,
            (tid, tag_id),
        )
        inserted += int(cur.rowcount)
    return inserted
