"""Tests herméticos de Fase 8: Separación library/ vs histórico, lotes de 50, Piano/Indie e INST."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from src.analytics.genre_lookup import LookupNetworkError, auto_tag_tracks_genres
from src.analytics.genre_normalizer import map_external_tags_to_djuta_genres
from src.analytics.language_detector import detect_track_language, normalize_language_code
from src.analytics.wrapped_engine import compute_wrapped_stats
from src.cli import _build_parser, main as cli_main
from src.core.config import DjutaConfig, default_project_root
from src.core.db import check_db, get_connection, init_db
from src.web.app import create_app
from src.web.repository import (
    detect_library_languages,
    get_library_summary,
    get_local_maintenance_stats,
    list_genres,
    list_pending_local_track_ids,
)

PROJECT_ROOT = default_project_root()


class TestPhase8LocalMaintenanceBatches(unittest.TestCase):
    """Suite hermética para mantenimiento local, lotes de 50, Piano/Indie e idioma INST."""

    def _make_config(self, tmp_dir: Path) -> DjutaConfig:
        media_root = tmp_dir / "library"
        covers_dir = tmp_dir / "data" / "covers"
        media_root.mkdir(parents=True, exist_ok=True)
        covers_dir.mkdir(parents=True, exist_ok=True)
        db_path = tmp_dir / "djuta_phase8.db"
        init_db(db_path)
        return DjutaConfig(
            project_root=PROJECT_ROOT,
            media_root=media_root,
            db_path=db_path,
            covers_dir=covers_dir,
            schema_path=PROJECT_ROOT / "docs" / "schema_3fn.sql",
            local_tz_offset_min=60,
            ollama_host="127.0.0.1:11434",
        )

    def _insert_track(
        self,
        con,
        *,
        title: str,
        artist: str = "Local Artist",
        language: str = "unknown",
        genre_name: str | None = None,
        macro_genre_slug: str | None = None,
        with_local_file: bool = True,
        is_available: int = 1,
        file_idx: int = 1,
        lyrics_text: str | None = None,
    ) -> int:
        ar_row = con.execute(
            "SELECT artist_id FROM artists WHERE canonical_name = ? LIMIT 1;",
            (artist,),
        ).fetchone()
        if ar_row is None:
            ar_id = int(con.execute("INSERT INTO artists (canonical_name) VALUES (?);", (artist,)).lastrowid)
        else:
            ar_id = int(ar_row[0])

        tid = int(
            con.execute(
                """
                INSERT INTO tracks (canonical_title, duration_ms_canonical, language, macro_genre_slug, media_kind)
                VALUES (?, 180000, ?, ?, 'music');
                """,
                (title, language, macro_genre_slug),
            ).lastrowid
        )
        con.execute(
            "INSERT INTO track_artists (track_id, artist_id, artist_role, billing_order) VALUES (?, ?, 'primary', 1);",
            (tid, ar_id),
        )
        if with_local_file:
            con.execute(
                """
                INSERT INTO audio_files (
                    track_id, storage_tier, relative_posix_path, file_xxhash64,
                    file_size_bytes, codec, sample_rate_hz, channels, duration_ms, is_available
                )
                VALUES (?, 'opus_daily', ?, ?, 32768, 'opus', 48000, 2, 180000, ?);
                """,
                (tid, f"opus_daily/file_{file_idx}_{tid}.opus", f"xxh_p8_{file_idx}_{tid}", is_available),
            )
        if genre_name:
            g_row = con.execute(
                "SELECT genre_id FROM genres WHERE lower(genre_name) = lower(?) LIMIT 1;",
                (genre_name,),
            ).fetchone()
            if g_row is not None:
                con.execute(
                    "INSERT OR IGNORE INTO track_genres (track_id, genre_id) VALUES (?, ?);",
                    (tid, int(g_row[0])),
                )
        if lyrics_text is not None:
            con.execute(
                """
                INSERT INTO track_lyrics (track_id, language_code, is_synced_lrc, plain_lyrics, lyrics_source)
                VALUES (?, 'other', 0, ?, 'local_lrc_file');
                """,
                (tid, lyrics_text),
            )
        return tid

    def _insert_play_event(
        self,
        con,
        *,
        track_id: int,
        device_id: int,
        played_at_utc: str,
        ms_played: int,
        source: str,
        sig: str,
    ) -> None:
        con.execute(
            """
            INSERT INTO play_events (
                track_id, device_id, played_at_utc, local_tz_offset_min, ms_played,
                listening_mode, telemetry_source, is_skipped, is_shuffle, is_offline, dedup_signature
            )
            VALUES (?, ?, ?, 60, ?, 'normal', ?, 0, 0, 1, ?);
            """,
            (track_id, device_id, played_at_utc, ms_played, source, sig),
        )

    def test_1_logical_separation_local_vs_historical_keeps_wrapped_intact(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._make_config(Path(tmp))
            con = get_connection(cfg.db_path)
            try:
                with con:
                    dev_id = int(
                        con.execute(
                            """
                            INSERT INTO devices (device_slug, device_name, platform, device_kind)
                            VALUES ('spotify-hist', 'Spotify Legacy', 'spotify_legacy', 'unknown');
                            """
                        ).lastrowid
                    )
                    # 60 pistas puramente históricas (sin archivo local) con reproducciones 2019-2025
                    hist_ids: list[int] = []
                    for i in range(60):
                        htid = self._insert_track(
                            con,
                            title=f"Historical Song {i}",
                            artist="Historical Artist",
                            language="unknown",
                            with_local_file=False,
                            lyrics_text="Yo te quiero decir que esta noche es para ti porque siempre estás en mi corazón contigo",
                        )
                        hist_ids.append(htid)
                        self._insert_play_event(
                            con,
                            track_id=htid,
                            device_id=dev_id,
                            played_at_utc=f"2021-05-{(i % 28) + 1:02d}T18:00:00Z",
                            ms_played=180000,
                            source="spotify_extended",
                            sig=f"hist_sig_{i}",
                        )

                    # 1 pista con audio_files.is_available = 0 (no disponible en library/)
                    unavail_id = self._insert_track(
                        con,
                        title="Unavailable Song",
                        artist="Ghost Artist",
                        language="unknown",
                        with_local_file=True,
                        is_available=0,
                        file_idx=900,
                    )
                    self._insert_play_event(
                        con,
                        track_id=unavail_id,
                        device_id=dev_id,
                        played_at_utc="2023-03-10T12:00:00Z",
                        ms_played=120000,
                        source="spotify_extended",
                        sig="unavail_sig",
                    )

                    # 3 pistas locales activas en library/ (1 ya etiquetada, 2 pendientes)
                    local_tagged = self._insert_track(
                        con,
                        title="Local Tagged",
                        artist="Local Pop",
                        language="es",
                        genre_name="Pop",
                        with_local_file=True,
                        is_available=1,
                        file_idx=1,
                    )
                    local_es = self._insert_track(
                        con,
                        title="Local Spanish Pending",
                        artist="Artista Local",
                        language="unknown",
                        with_local_file=True,
                        is_available=1,
                        file_idx=2,
                        lyrics_text="Yo te quiero decir que esta noche es para ti porque siempre estás en mi corazón contigo",
                    )
                    local_inst = self._insert_track(
                        con,
                        title="Local Piano Pending",
                        artist="Pianist",
                        language="unknown",
                        with_local_file=True,
                        is_available=1,
                        file_idx=3,
                        lyrics_text="[00:00.00] [Instrumental]",
                    )
                    self._insert_play_event(
                        con,
                        track_id=local_tagged,
                        device_id=dev_id,
                        played_at_utc="2026-02-01T20:00:00Z",
                        ms_played=180000,
                        source="djuta_pc",
                        sig="local_sig_1",
                    )

                summary = get_library_summary(con)
                self.assertEqual(summary["tracks_count"], 64)
                self.assertEqual(summary["playable_tracks_count"], 3)
                self.assertEqual(summary["historical_only_tracks_count"], 61)
                self.assertEqual(summary["local_untagged_genres_count"], 2)
                self.assertEqual(summary["local_unknown_language_count"], 2)

                m_stats = get_local_maintenance_stats(con)
                self.assertEqual(m_stats["local_tracks_total"], 3)
                self.assertEqual(m_stats["historical_only_tracks"], 61)
                self.assertEqual(m_stats["missing_genre_count"], 2)
                self.assertEqual(m_stats["missing_language_count"], 2)

                genres_meta = list_genres(con)
                self.assertEqual(genres_meta["untagged_playable_count"], 2)
                self.assertEqual(genres_meta["unknown_language_playable_count"], 2)

                pending_g = list_pending_local_track_ids(con, kind="missing_genre")
                self.assertEqual(set(pending_g["track_ids"]), {local_es, local_inst})
                pending_l = list_pending_local_track_ids(con, kind="missing_language")
                self.assertEqual(set(pending_l["track_ids"]), {local_es, local_inst})

                # Detección de idiomas opera SOLO sobre las 2 locales activas pendientes (nunca sobre las 61 históricas)
                lang_res = detect_library_languages(con, media_root=cfg.media_root)
                self.assertEqual(lang_res["total_local_tracks"], 3)
                self.assertEqual(lang_res["processed"], 2)
                self.assertEqual(lang_res["updated"], 2)
                self.assertEqual(lang_res["instrumental_detected"], 1)
                self.assertEqual(lang_res["remaining_pending"], 0)

                # Las pistas históricas permanecen intactas sin modificación
                hist_langs = {
                    str(r[0])
                    for r in con.execute(
                        f"SELECT language FROM tracks WHERE track_id IN ({','.join('?' for _ in hist_ids)});",
                        hist_ids,
                    ).fetchall()
                }
                self.assertEqual(hist_langs, {"unknown"})

                # Auto-tag opera SOLO sobre las 2 locales activas sin género
                seen_urls: list[str] = []

                def fake_http(url: str, *, headers=None, timeout_s=7.0):
                    seen_urls.append(url)
                    if "Local+Piano+Pending" in url and "musicbrainz.org" in url:
                        return {
                            "recordings": [
                                {
                                    "title": "Local Piano Pending",
                                    "score": 100,
                                    "artist-credit": [{"name": "Pianist"}],
                                    "tags": [{"name": "piano", "count": 5}],
                                }
                            ]
                        }
                    if "Local+Spanish+Pending" in url and "musicbrainz.org" in url:
                        return {
                            "recordings": [
                                {
                                    "title": "Local Spanish Pending",
                                    "score": 100,
                                    "artist-credit": [{"name": "Artista Local"}],
                                    "tags": [{"name": "indie pop", "count": 5}],
                                }
                            ]
                        }
                    return {"recordings": [], "results": []}

                tag_res = auto_tag_tracks_genres(
                    con,
                    http_get_json=fake_http,
                    sleep_fn=lambda _: None,
                    mb_min_interval_s=0.0,
                    itunes_min_interval_s=0.0,
                )
                self.assertEqual(tag_res["total_local_tracks"], 3)
                self.assertEqual(tag_res["processed"], 2)
                self.assertEqual(tag_res["tagged"], 2)
                self.assertEqual(tag_res["remaining_pending"], 0)
                self.assertFalse(any("Historical" in u or "Unavailable" in u for u in seen_urls))

                # Wrapped sigue intacto sumando histórico (60 + 1) + local (1) = 62 plays
                wrapped_all = compute_wrapped_stats(con, year="all", scope="all")
                self.assertEqual(wrapped_all["overview"]["total_plays"], 62)
                wrapped_local = compute_wrapped_stats(con, year="all", scope="local")
                self.assertEqual(wrapped_local["overview"]["total_plays"], 1)
            finally:
                con.close()

            self.assertTrue(check_db(cfg.db_path)["ok"])

    def test_2_non_overwrite_incremental_genres_and_languages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._make_config(Path(tmp))
            con = get_connection(cfg.db_path)
            try:
                with con:
                    tid_keep = self._insert_track(
                        con,
                        title="Already Tagged Track",
                        artist="Pop Star",
                        language="ja",
                        genre_name="Pop",
                        file_idx=1,
                        lyrics_text="Yo te quiero decir que esta noche es para ti porque siempre estás en mi corazón contigo",
                    )
                    tid_need = self._insert_track(
                        con,
                        title="Missing Everything",
                        artist="New Artist",
                        language="unknown",
                        genre_name=None,
                        file_idx=2,
                        lyrics_text="I know that you are waiting for the night with me and we would feel your heart",
                    )

                lang_res = detect_library_languages(con, media_root=cfg.media_root)
                self.assertEqual(lang_res["processed"], 1)
                self.assertEqual(lang_res["updated"], 1)
                self.assertEqual(
                    con.execute("SELECT language FROM tracks WHERE track_id = ?;", (tid_keep,)).fetchone()[0],
                    "ja",
                )
                self.assertEqual(
                    con.execute("SELECT language FROM tracks WHERE track_id = ?;", (tid_need,)).fetchone()[0],
                    "en",
                )

                consulted_urls: list[str] = []

                def fake_http(url: str, *, headers=None, timeout_s=7.0):
                    consulted_urls.append(url)
                    if "Missing+Everything" in url and "musicbrainz.org" in url:
                        return {
                            "recordings": [
                                {
                                    "title": "Missing Everything",
                                    "score": 100,
                                    "artist-credit": [{"name": "New Artist"}],
                                    "tags": [{"name": "bedroom pop", "count": 9}],
                                }
                            ]
                        }
                    return {"recordings": [], "results": []}

                # Incluso pasando ambos track_ids sin force=True, only_missing=True por defecto evita re-consultar tid_keep
                res_default = auto_tag_tracks_genres(
                    con,
                    track_ids=[tid_keep, tid_need],
                    http_get_json=fake_http,
                    sleep_fn=lambda _: None,
                    mb_min_interval_s=0.0,
                    itunes_min_interval_s=0.0,
                )
                self.assertEqual(res_default["processed"], 1)
                self.assertEqual(res_default["tagged"], 1)
                self.assertFalse(any("Already+Tagged" in u for u in consulted_urls))
                keep_genres = [
                    r[0]
                    for r in con.execute(
                        "SELECT g.genre_name FROM track_genres tg JOIN genres g ON g.genre_id = tg.genre_id WHERE tg.track_id = ?;",
                        (tid_keep,),
                    ).fetchall()
                ]
                self.assertEqual(keep_genres, ["Pop"])

                # Con force=True sí se consulta explícitamente
                consulted_urls.clear()
                res_forced = auto_tag_tracks_genres(
                    con,
                    track_ids=[tid_keep],
                    force=True,
                    http_get_json=lambda url, **kw: (
                        consulted_urls.append(url)
                        or {
                            "recordings": [
                                {
                                    "title": "Already Tagged Track",
                                    "score": 100,
                                    "artist-credit": [{"name": "Pop Star"}],
                                    "tags": [{"name": "electronic", "count": 4}],
                                }
                            ]
                        }
                    ),
                    sleep_fn=lambda _: None,
                    mb_min_interval_s=0.0,
                    itunes_min_interval_s=0.0,
                )
                self.assertEqual(res_forced["processed"], 1)
                self.assertTrue(any("Already+Tagged" in u for u in consulted_urls))
            finally:
                con.close()

    def test_3_batches_of_50_and_incremental_persistence_after_network_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._make_config(Path(tmp))
            con = get_connection(cfg.db_path)
            try:
                with con:
                    for i in range(115):
                        self._insert_track(
                            con,
                            title=f"Batch Track {i:03d}",
                            artist="Batch Artist",
                            language="en",
                            file_idx=i + 1,
                        )

                def ok_http(url: str, *, headers=None, timeout_s=7.0):
                    if "musicbrainz.org" in url:
                        return {
                            "recordings": [
                                {
                                    "title": "Batch Track",
                                    "score": 99,
                                    "artist-credit": [{"name": "Batch Artist"}],
                                    "tags": [{"name": "ambient", "count": 6}],
                                }
                            ]
                        }
                    return {"recordings": [], "results": []}

                # Tanda 1: 50 pistas, quedan 65
                b1 = auto_tag_tracks_genres(
                    con,
                    batch_size=50,
                    http_get_json=ok_http,
                    sleep_fn=lambda _: None,
                    mb_min_interval_s=0.0,
                    itunes_min_interval_s=0.0,
                )
                self.assertEqual(b1["processed"], 50)
                self.assertEqual(b1["tagged"], 50)
                self.assertEqual(b1["batches_executed"], 1)
                self.assertEqual(b1["remaining_pending"], 65)
                self.assertTrue(b1["has_more"])

                # Lote 2 con corte de red simulado: el primer lote de 50 ya quedó guardado,
                # ahora en process_all_batches=True simulamos corte a partir de la pista 51 (en el chunk siguiente)
                call_counter = {"n": 0}
                sleep_calls: list[float] = []

                def failing_second_batch_http(url: str, *, headers=None, timeout_s=7.0):
                    call_counter["n"] += 1
                    if call_counter["n"] > 50:
                        raise LookupNetworkError("HTTP 429 simulado en lote 2")
                    return ok_http(url)

                b_all_fail = auto_tag_tracks_genres(
                    con,
                    batch_size=50,
                    process_all_batches=True,
                    batch_pause_s=0.25,
                    http_get_json=failing_second_batch_http,
                    sleep_fn=sleep_calls.append,
                    mb_min_interval_s=0.0,
                    itunes_min_interval_s=0.0,
                    retry_backoff_s=0.01,
                    max_retries=0,
                )
                # 50 del nuevo lote 1 quedaron guardadas; 15 del lote 2 fallaron por red
                self.assertEqual(b_all_fail["processed"], 65)
                self.assertEqual(b_all_fail["tagged"], 50)
                self.assertEqual(b_all_fail["network_errors"], 15)
                self.assertEqual(b_all_fail["remaining_pending"], 15)
                self.assertEqual(b_all_fail["batches_executed"], 2)
                self.assertIn(0.25, sleep_calls)

                # Siguiente ejecución retoma ÚNICAMENTE las 15 pendientes (100 ya persistidas)
                b_resume = auto_tag_tracks_genres(
                    con,
                    batch_size=50,
                    http_get_json=ok_http,
                    sleep_fn=lambda _: None,
                    mb_min_interval_s=0.0,
                    itunes_min_interval_s=0.0,
                )
                self.assertEqual(b_resume["pending_before"], 15)
                self.assertEqual(b_resume["processed"], 15)
                self.assertEqual(b_resume["tagged"], 15)
                self.assertEqual(b_resume["remaining_pending"], 0)
                self.assertFalse(b_resume["has_more"])
            finally:
                con.close()

    def test_4_expanded_genre_mapping_and_inst_language_support(self) -> None:
        # Nuevos mapeos Piano / Instrumental
        for tag in (
            "piano",
            "classical",
            "neoclassical",
            "modern classical",
            "ambient",
            "instrumental",
            "soundtrack",
            "new age",
            "chill",
        ):
            self.assertEqual(
                map_external_tags_to_djuta_genres([tag], language="unknown"),
                ["Instrumental / Piano"],
                msg=f"Falló mapeo para {tag}",
            )

        # Nuevos mapeos Indie / Alternative
        for tag in ("indie pop", "bedroom pop", "alternative r&b", "indie", "alternative", "dream pop"):
            self.assertEqual(
                map_external_tags_to_djuta_genres([tag], language="en"),
                ["Indie / Alternative"],
                msg=f"Falló mapeo para {tag}",
            )

        # Compatibilidad con géneros existentes
        existing = map_external_tags_to_djuta_genres(
            [
                "reggaeton",
                "pop",
                "hip-hop",
                "electronic",
                "contemporary r&b",
                "salsa",
                "oldies",
                "anime",
                "neo-soul",
                "baile funk",
            ],
            language="en",
        )
        self.assertEqual(
            set(existing),
            {
                "Reguetón",
                "Pop",
                "Hip-Hop / Rap",
                "Electrónica",
                "R&B / Soul",
                "Salsa",
                "Clásicos",
                "Anime / OST",
                "Neo-Soul",
                "Funk Brasileño",
            },
        )
        self.assertEqual(map_external_tags_to_djuta_genres(["r&b"], language="es"), ["Latin R&B"])

        # Detección de INST en .lrc y pistas instrumentales
        self.assertEqual(normalize_language_code("INST"), "instrumental")
        self.assertEqual(normalize_language_code("inst"), "instrumental")
        self.assertEqual(
            detect_track_language("[00:00.00] [Instrumental]\n[00:12.00] ♪"),
            "instrumental",
        )
        self.assertEqual(
            detect_track_language("", title="River Flows in You", genres=["Instrumental / Piano"]),
            "instrumental",
        )
        self.assertEqual(
            detect_track_language("", title="Nocturne Op. 9", lrc_lang_meta="INST"),
            "instrumental",
        )
        self.assertEqual(detect_track_language("", title="Sin Letra", genres=["Pop"]), "unknown")

    def test_5_api_endpoints_cli_enrich_library_and_ui_contracts(self) -> None:
        parser = _build_parser()
        enrich_args = parser.parse_args(["enrich-library", "--batch-size", "50", "--all-batches"])
        self.assertEqual(enrich_args.command, "enrich-library")
        self.assertEqual(enrich_args.batch_size, 50)
        self.assertTrue(enrich_args.all_batches)

        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._make_config(Path(tmp))
            con = get_connection(cfg.db_path)
            try:
                with con:
                    tid_hist = self._insert_track(
                        con,
                        title="History Only",
                        artist="Legacy",
                        with_local_file=False,
                    )
                    tid_local_1 = self._insert_track(
                        con,
                        title="Clair de Lune",
                        artist="Debussy",
                        language="unknown",
                        with_local_file=True,
                        file_idx=1,
                        lyrics_text="[00:00.00] [Instrumental]",
                    )
                    tid_local_2 = self._insert_track(
                        con,
                        title="Sunset Bedroom",
                        artist="Indie Kid",
                        language="unknown",
                        with_local_file=True,
                        file_idx=2,
                    )
            finally:
                con.close()

            app = create_app(cfg, init_database=True)
            with TestClient(app) as client:
                r_stats = client.get("/api/library/maintenance-stats")
                self.assertEqual(r_stats.status_code, 200)
                stats = r_stats.json()
                self.assertEqual(stats["local_tracks_total"], 2)
                self.assertEqual(stats["historical_only_tracks"], 1)
                self.assertEqual(stats["missing_genre_count"], 2)
                self.assertEqual(stats["missing_language_count"], 2)

                r_ids_g = client.get("/api/library/filter-ids", params={"kind": "missing_genre"})
                self.assertEqual(r_ids_g.status_code, 200)
                self.assertEqual(set(r_ids_g.json()["track_ids"]), {tid_local_1, tid_local_2})
                self.assertNotIn(tid_hist, r_ids_g.json()["track_ids"])

                r_ids_l = client.get("/api/library/filter-ids", params={"kind": "missing_language"})
                self.assertEqual(r_ids_l.status_code, 200)
                self.assertEqual(set(r_ids_l.json()["track_ids"]), {tid_local_1, tid_local_2})

                # Asignar INST vía alias en API y filtrar por ?language=INST
                r_set_inst = client.post(
                    "/api/library/language",
                    json={"track_ids": [tid_local_2], "language": "INST"},
                )
                self.assertEqual(r_set_inst.status_code, 200, msg=r_set_inst.text)
                self.assertEqual(r_set_inst.json()["language"], "instrumental")
                self.assertEqual(r_set_inst.json()["language_code"], "INST")

                r_filter_inst = client.get("/api/tracks", params={"language": "INST"})
                self.assertEqual(r_filter_inst.status_code, 200)
                self.assertEqual([t["track_id"] for t in r_filter_inst.json()["items"]], [tid_local_2])

            # Probar flujo CLI enrich-library --batch-size 50 con HTTP mockeado
            def fake_cli_http(url: str, *, headers=None, timeout_s=7.0):
                if "musicbrainz.org" in url and "Clair" in url:
                    return {
                        "recordings": [
                            {
                                "title": "Clair de Lune",
                                "score": 100,
                                "artist-credit": [{"name": "Debussy"}],
                                "tags": [{"name": "classical", "count": 10}],
                            }
                        ]
                    }
                if "musicbrainz.org" in url and "Sunset" in url:
                    return {
                        "recordings": [
                            {
                                "title": "Sunset Bedroom",
                                "score": 100,
                                "artist-credit": [{"name": "Indie Kid"}],
                                "tags": [{"name": "dream pop", "count": 8}],
                            }
                        ]
                    }
                return {"recordings": [], "results": []}

            with patch("src.analytics.genre_lookup.default_http_get_json", side_effect=fake_cli_http), patch(
                "src.analytics.genre_lookup.time.sleep", return_value=None
            ):
                rc = cli_main(
                    [
                        "--db",
                        str(cfg.db_path),
                        "enrich-library",
                        "--batch-size",
                        "50",
                        "--all-batches",
                        "--root",
                        str(cfg.media_root),
                    ]
                )
            self.assertEqual(rc, 0)

            con_after = get_connection(cfg.db_path)
            try:
                self.assertEqual(
                    con_after.execute("SELECT language FROM tracks WHERE track_id = ?;", (tid_local_1,)).fetchone()[0],
                    "instrumental",
                )
                g1 = con_after.execute(
                    "SELECT g.genre_name FROM track_genres tg JOIN genres g ON g.genre_id = tg.genre_id WHERE tg.track_id = ?;",
                    (tid_local_1,),
                ).fetchone()[0]
                g2 = con_after.execute(
                    "SELECT g.genre_name FROM track_genres tg JOIN genres g ON g.genre_id = tg.genre_id WHERE tg.track_id = ?;",
                    (tid_local_2,),
                ).fetchone()[0]
                self.assertEqual(g1, "Instrumental / Piano")
                self.assertEqual(g2, "Indie / Alternative")
            finally:
                con_after.close()

        # Verificación de contratos UI y sintaxis JS
        html = (PROJECT_ROOT / "src" / "web" / "static" / "index.html").read_text(encoding="utf-8")
        css = (PROJECT_ROOT / "src" / "web" / "static" / "styles.css").read_text(encoding="utf-8")
        js = (PROJECT_ROOT / "src" / "web" / "static" / "app.js").read_text(encoding="utf-8")

        for req_id in (
            'id="btn-select-missing-genre"',
            'id="btn-select-missing-language"',
            'id="inspector-filter-summary"',
            'id="maintenance-local-counters"',
        ):
            self.assertIn(req_id, html)
        self.assertIn("Instrumental (INST)", html)
        self.assertIn("/api/library/filter-ids", js)
        self.assertNotIn("backdrop-filter", css)
        self.assertNotIn("blur(", css)
        for asset in (html, css, js):
            self.assertNotIn("http://", asset)
            self.assertNotIn("https://", asset)

        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin)
        proc = subprocess.run(
            [node_bin, "--check", str(PROJECT_ROOT / "src" / "web" / "static" / "app.js")],
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr.decode("utf-8", errors="replace"))


if __name__ == "__main__":
    unittest.main()
