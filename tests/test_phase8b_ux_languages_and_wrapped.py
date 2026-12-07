"""Tests herméticos de Fase 8B: Undo, IT/FR/JA/MULTI, fallback por artista, backfill histórico y Wrapped."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from src.analytics.genre_lookup import LookupNetworkError, auto_tag_tracks_genres
from src.analytics.language_detector import (
    detect_language_from_title_conservative,
    detect_track_language,
    normalize_language_code,
)
from src.analytics.wrapped_engine import compute_wrapped_stats
from src.cli import _build_parser, main as cli_main
from src.core.config import DjutaConfig, default_project_root
from src.core.db import check_db, get_connection, init_db
from src.web.app import create_app
from src.web.repository import backfill_history_languages, get_local_maintenance_stats

PROJECT_ROOT = default_project_root()


class TestPhase8BUxLanguagesAndWrapped(unittest.TestCase):
    """Suite hermética para los 4 bloques de la Fase 8B."""

    def _make_config(self, tmp_dir: Path) -> DjutaConfig:
        media_root = tmp_dir / "library"
        covers_dir = tmp_dir / "data" / "covers"
        media_root.mkdir(parents=True, exist_ok=True)
        covers_dir.mkdir(parents=True, exist_ok=True)
        db_path = tmp_dir / "djuta_phase8b.db"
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
        artist: str = "Test Artist",
        language: str = "unknown",
        genre_name: str | None = None,
        macro_genre_slug: str | None = None,
        with_local_file: bool = True,
        is_available: int = 1,
        file_idx: int = 1,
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
                (tid, f"opus_daily/p8b_{file_idx}_{tid}.opus", f"xxh_p8b_{file_idx}_{tid}", is_available),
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

    def test_1_undo_restore_for_genres_and_language(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._make_config(Path(tmp))
            con = get_connection(cfg.db_path)
            try:
                with con:
                    tid1 = self._insert_track(
                        con,
                        title="Undo One",
                        artist="Artist Undo",
                        language="es",
                        genre_name="Pop",
                        macro_genre_slug="pop_clasico",
                        file_idx=1,
                    )
                    tid2 = self._insert_track(
                        con,
                        title="Undo Two",
                        artist="Artist Undo",
                        language="unknown",
                        genre_name=None,
                        macro_genre_slug=None,
                        file_idx=2,
                    )
                    pop_id = int(
                        con.execute("SELECT genre_id FROM genres WHERE genre_slug = 'pop';").fetchone()[0]
                    )
                    salsa_id = int(
                        con.execute("SELECT genre_id FROM genres WHERE genre_slug = 'salsa';").fetchone()[0]
                    )
            finally:
                con.close()

            app = create_app(cfg, init_database=True)
            with TestClient(app) as client:
                # 1. Cambio en lote de géneros -> debe devolver previous_state y permitir restaurar
                r_add = client.post(
                    "/api/tracks/batch-genres",
                    json={"track_ids": [tid1, tid2], "add_genre_ids": [salsa_id]},
                )
                self.assertEqual(r_add.status_code, 200, msg=r_add.text)
                add_data = r_add.json()
                self.assertEqual(
                    add_data["previous_state"],
                    [
                        {"track_id": tid1, "genre_ids": [pop_id]},
                        {"track_id": tid2, "genre_ids": []},
                    ],
                )

                r_undo_g = client.post(
                    "/api/library/batch-restore",
                    json={"items": add_data["previous_state"]},
                )
                self.assertEqual(r_undo_g.status_code, 200, msg=r_undo_g.text)
                self.assertEqual(r_undo_g.json()["tracks_restored"], 2)

                t1_after = client.get(f"/api/tracks/{tid1}").json()
                t2_after = client.get(f"/api/tracks/{tid2}").json()
                self.assertEqual(t1_after["genres"], ["Pop"])
                self.assertEqual(t1_after["macro_genre_slug"], "pop_clasico")
                self.assertEqual(t2_after["genres"], [])
                self.assertIsNone(t2_after["macro_genre_slug"])

                # 2. Cambio en lote de idioma -> debe devolver previous_state y restaurar idioma previo exacto
                r_lang = client.post(
                    "/api/library/language",
                    json={"track_ids": [tid1, tid2], "language": "fr"},
                )
                self.assertEqual(r_lang.status_code, 200, msg=r_lang.text)
                lang_data = r_lang.json()
                self.assertEqual(
                    lang_data["previous_state"],
                    [
                        {"track_id": tid1, "language": "es"},
                        {"track_id": tid2, "language": "unknown"},
                    ],
                )

                r_undo_l = client.post(
                    "/api/library/batch-restore",
                    json={"items": lang_data["previous_state"]},
                )
                self.assertEqual(r_undo_l.status_code, 200, msg=r_undo_l.text)
                self.assertEqual(client.get(f"/api/tracks/{tid1}").json()["language"], "es")
                self.assertEqual(client.get(f"/api/tracks/{tid2}").json()["language"], "unknown")

                # 3. Restauración combinada (géneros + idioma en un solo batch-restore estilo Aplicar cambios)
                r_c_genres = client.post(
                    "/api/tracks/batch-genres",
                    json={"track_ids": [tid2], "add_genre_ids": [salsa_id]},
                )
                r_c_lang = client.post(
                    "/api/library/language",
                    json={"track_ids": [tid2], "language": "ja"},
                )
                self.assertEqual(r_c_genres.status_code, 200)
                self.assertEqual(r_c_lang.status_code, 200)
                combined_snapshot = [
                    {
                        "track_id": tid2,
                        "genre_ids": r_c_genres.json()["previous_state"][0]["genre_ids"],
                        "language": r_c_lang.json()["previous_state"][0]["language"],
                    }
                ]
                r_undo_comb = client.post("/api/library/batch-restore", json={"items": combined_snapshot})
                self.assertEqual(r_undo_comb.status_code, 200, msg=r_undo_comb.text)
                t2_restored = client.get(f"/api/tracks/{tid2}").json()
                self.assertEqual(t2_restored["genres"], [])
                self.assertEqual(t2_restored["language"], "unknown")

            self.assertTrue(check_db(cfg.db_path)["ok"])

    def test_2_new_languages_migration_and_local_artist_genre_fallback(self) -> None:
        # 2A. Verificar normalización y detección offline para IT/FR/JA/MULTI
        self.assertEqual(normalize_language_code("IT"), "it")
        self.assertEqual(normalize_language_code("fr"), "fr")
        self.assertEqual(normalize_language_code("JA"), "ja")
        self.assertEqual(normalize_language_code("MULTI"), "multi")
        self.assertEqual(normalize_language_code("Multilingüe"), "multi")

        it_lyrics = (
            "Perché quando arriva la notte nel mio cuore tutto questo amore "
            "resta sempre con noi senza nessuna paura adesso"
        )
        fr_lyrics = (
            "C'est toujours dans la nuit avec nous que je suis sans jamais oublier "
            "pourquoi mon cœur reste encore ici aujourd'hui"
        )
        self.assertEqual(detect_track_language(it_lyrics, title="Notte"), "it")
        self.assertEqual(detect_track_language(fr_lyrics, title="Nuit"), "fr")

        # 2B. Simular BD pre-8B con CHECK antiguo en tracks.language y verificar migración idempotente
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            legacy_db = tmp_dir / "legacy_pre8b.db"
            init_db(legacy_db)
            con = get_connection(legacy_db)
            try:
                con.execute("PRAGMA foreign_keys = OFF;")
                con.execute("PRAGMA legacy_alter_table = ON;")
                con.execute("BEGIN IMMEDIATE;")
                con.execute(
                    """
                    CREATE TABLE tracks_old (
                        track_id                INTEGER PRIMARY KEY,
                        canonical_title         TEXT NOT NULL,
                        original_release_year   INTEGER,
                        duration_ms_canonical   INTEGER,
                        language_code           TEXT,
                        language                TEXT NOT NULL DEFAULT 'unknown'
                                                CHECK (language IN ('es', 'en', 'pt', 'ja', 'instrumental', 'unknown')),
                        cover_hash              TEXT,
                        macro_genre_slug        TEXT,
                        is_instrumental         INTEGER NOT NULL DEFAULT 0,
                        is_explicit             INTEGER NOT NULL DEFAULT 0,
                        media_kind              TEXT NOT NULL DEFAULT 'music',
                        exclude_from_wrapped    INTEGER NOT NULL DEFAULT 0,
                        created_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
                    ) STRICT;
                    """
                )
                con.execute(
                    "INSERT INTO tracks_old (track_id, canonical_title, language) VALUES (1, 'Legacy Track', 'es');"
                )
                con.execute("DROP TABLE tracks;")
                con.execute("ALTER TABLE tracks_old RENAME TO tracks;")
                con.commit()
            finally:
                con.execute("PRAGMA legacy_alter_table = OFF;")
                con.execute("PRAGMA foreign_keys = ON;")
                con.close()

            init_db(legacy_db)
            init_db(legacy_db)
            self.assertTrue(check_db(legacy_db)["ok"])

            con2 = get_connection(legacy_db)
            try:
                with con2:
                    con2.execute("INSERT INTO tracks (canonical_title, language) VALUES ('Ciao Italia', 'it');")
                    con2.execute("INSERT INTO tracks (canonical_title, language) VALUES ('Bonjour Paris', 'fr');")
                    con2.execute("INSERT INTO tracks (canonical_title, language) VALUES ('Bilingual Hit', 'multi');")
                langs = {
                    r[0]
                    for r in con2.execute("SELECT language FROM tracks;").fetchall()
                }
                self.assertEqual(langs, {"es", "it", "fr", "multi"})
            finally:
                con2.close()

        # 2C. Fallback por género mayoritario de artista local (sin sobrescribir nunca existentes)
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._make_config(Path(tmp))
            con = get_connection(cfg.db_path)
            try:
                with con:
                    # 2 pistas locales de Bad Bunny ya en Reguetón, 1 en Pop -> mayoría = Reguetón
                    self._insert_track(con, title="Hit 1", artist="Artista X", genre_name="Reguetón", file_idx=1)
                    self._insert_track(con, title="Hit 2", artist="Artista X", genre_name="Reguetón", file_idx=2)
                    self._insert_track(con, title="Hit 3", artist="Artista X", genre_name="Pop", file_idx=3)
                    tid_pending = self._insert_track(con, title="B-Side Inédita", artist="Artista X", genre_name=None, file_idx=4)
                    tid_keep = self._insert_track(con, title="Ya Etiquetada", artist="Artista X", genre_name="Salsa", file_idx=5)
                    tid_net_err = self._insert_track(con, title="Fallo Red", artist="Artista X", genre_name=None, file_idx=6)

                def fake_http(url: str, *, headers=None, timeout_s=7.0):
                    if "Fallo+Red" in url:
                        raise LookupNetworkError("HTTP 503 simulado")
                    return {"recordings": [], "results": []}

                res = auto_tag_tracks_genres(
                    con,
                    track_ids=[tid_pending, tid_keep],
                    http_get_json=fake_http,
                    sleep_fn=lambda _: None,
                    mb_min_interval_s=0.0,
                    itunes_min_interval_s=0.0,
                )
                self.assertEqual(res["processed"], 1)
                self.assertEqual(res["tagged"], 1)
                self.assertEqual(res["artist_fallback_tagged"], 1)
                self.assertEqual(res["updated_tracks"][0]["source"], "local_artist_fallback")
                self.assertEqual(res["updated_tracks"][0]["genres"], ["Reguetón"])

                # Nunca sobrescribe tid_keep ("Salsa")
                keep_genres = [
                    r[0]
                    for r in con.execute(
                        "SELECT g.genre_name FROM track_genres tg JOIN genres g ON g.genre_id = tg.genre_id WHERE tg.track_id = ?;",
                        (tid_keep,),
                    ).fetchall()
                ]
                self.assertEqual(keep_genres, ["Salsa"])

                # Ante error de red no enmascara con fallback
                res_err = auto_tag_tracks_genres(
                    con,
                    track_ids=[tid_net_err],
                    http_get_json=fake_http,
                    sleep_fn=lambda _: None,
                    mb_min_interval_s=0.0,
                    itunes_min_interval_s=0.0,
                    max_retries=0,
                )
                self.assertEqual(res_err["network_errors"], 1)
                self.assertEqual(res_err["tagged"], 0)
            finally:
                con.close()

    def test_3_backfill_history_languages_cli_and_local_isolation(self) -> None:
        parser = _build_parser()
        parsed = parser.parse_args(["backfill-history-languages", "--dry-run"])
        self.assertEqual(parsed.command, "backfill-history-languages")
        self.assertTrue(parsed.dry_run)

        self.assertEqual(detect_language_from_title_conservative("夜に駆ける"), "ja")
        self.assertEqual(detect_language_from_title_conservative("¿Por Qué Te Vas?"), "es")
        self.assertEqual(detect_language_from_title_conservative("Coração Partido"), "pt")
        self.assertEqual(detect_language_from_title_conservative("Track 01"), "unknown")

        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._make_config(Path(tmp))
            con = get_connection(cfg.db_path)
            try:
                with con:
                    # Pista local etiquetada + pista local SIN idioma (esta NO debe tocarse)
                    self._insert_track(
                        con,
                        title="Local Ref ES",
                        artist="Artista Mixto",
                        language="es",
                        with_local_file=True,
                        file_idx=1,
                    )
                    tid_local_unknown = self._insert_track(
                        con,
                        title="¿Local Sin Idioma?",
                        artist="Artista Mixto",
                        language="unknown",
                        with_local_file=True,
                        file_idx=2,
                    )

                    # Históricas: 2 del mismo artista con mayoría local 'es' (aunque tenga 2 hist 'en', local prioriza 'es')
                    self._insert_track(con, title="Hist A1", artist="Artista Mixto", language="en", with_local_file=False)
                    self._insert_track(con, title="Hist A2", artist="Artista Mixto", language="en", with_local_file=False)
                    tid_hist_prop = self._insert_track(
                        con,
                        title="Hist Sin Pistas",
                        artist="Artista Mixto",
                        language="unknown",
                        with_local_file=False,
                    )
                    tid_hist_ja = self._insert_track(
                        con,
                        title="群青",
                        artist="Artista Nuevo",
                        language="unknown",
                        with_local_file=False,
                    )
                    tid_hist_es = self._insert_track(
                        con,
                        title="¿Dónde Estás Corazón?",
                        artist="Artista Nuevo 2",
                        language="unknown",
                        with_local_file=False,
                    )
                    tid_hist_pt = self._insert_track(
                        con,
                        title="Não Quero Mais",
                        artist="Artista Nuevo 3",
                        language="unknown",
                        with_local_file=False,
                    )
                    tid_hist_locked = self._insert_track(
                        con,
                        title="Locked French Song",
                        artist="Artista Mixto",
                        language="fr",
                        with_local_file=False,
                    )
                    tid_hist_ambig = self._insert_track(
                        con,
                        title="Blue",
                        artist="Artista Ambiguo",
                        language="unknown",
                        with_local_file=False,
                    )

                before_local_stats = get_local_maintenance_stats(con)
                dry_res = backfill_history_languages(con, dry_run=True)
                self.assertEqual(dry_res["updated"], 4)
                self.assertEqual(
                    con.execute("SELECT language FROM tracks WHERE track_id = ?;", (tid_hist_prop,)).fetchone()[0],
                    "unknown",
                )
            finally:
                con.close()

            rc = cli_main(["--db", str(cfg.db_path), "backfill-history-languages"])
            self.assertEqual(rc, 0)

            con_after = get_connection(cfg.db_path)
            try:
                after_local_stats = get_local_maintenance_stats(con_after)
                self.assertEqual(after_local_stats, before_local_stats)

                self.assertEqual(
                    con_after.execute("SELECT language FROM tracks WHERE track_id = ?;", (tid_local_unknown,)).fetchone()[0],
                    "unknown",
                )
                self.assertEqual(
                    con_after.execute("SELECT language FROM tracks WHERE track_id = ?;", (tid_hist_prop,)).fetchone()[0],
                    "es",
                )
                self.assertEqual(
                    con_after.execute("SELECT language FROM tracks WHERE track_id = ?;", (tid_hist_ja,)).fetchone()[0],
                    "ja",
                )
                self.assertEqual(
                    con_after.execute("SELECT language FROM tracks WHERE track_id = ?;", (tid_hist_es,)).fetchone()[0],
                    "es",
                )
                self.assertEqual(
                    con_after.execute("SELECT language FROM tracks WHERE track_id = ?;", (tid_hist_pt,)).fetchone()[0],
                    "pt",
                )
                self.assertEqual(
                    con_after.execute("SELECT language FROM tracks WHERE track_id = ?;", (tid_hist_locked,)).fetchone()[0],
                    "fr",
                )
                self.assertEqual(
                    con_after.execute("SELECT language FROM tracks WHERE track_id = ?;", (tid_hist_ambig,)).fetchone()[0],
                    "unknown",
                )
            finally:
                con_after.close()

    def test_4_wrapped_classified_language_view_and_frontend_contracts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = self._make_config(Path(tmp))
            con = get_connection(cfg.db_path)
            try:
                with con:
                    dev_id = int(
                        con.execute(
                            """
                            INSERT INTO devices (device_slug, device_name, platform, device_kind)
                            VALUES ('dev-w', 'Wrapped Dev', 'spotify_legacy', 'unknown');
                            """
                        ).lastrowid
                    )
                    tid_es = self._insert_track(con, title="Track ES", artist="A", language="es", with_local_file=False)
                    tid_it = self._insert_track(con, title="Track IT", artist="B", language="it", with_local_file=False)
                    tid_unk = self._insert_track(con, title="Track UNK", artist="C", language="unknown", with_local_file=False)

                    # 3 es + 1 it + 6 unknown = 10 plays (cobertura 40%, 6 sin clasificar)
                    for i in range(3):
                        self._insert_play_event(
                            con,
                            track_id=tid_es,
                            device_id=dev_id,
                            played_at_utc=f"2025-01-0{i + 1}T12:00:00Z",
                            ms_played=180000,
                            source="spotify_extended",
                            sig=f"w_es_{i}",
                        )
                    self._insert_play_event(
                        con,
                        track_id=tid_it,
                        device_id=dev_id,
                        played_at_utc="2025-01-05T12:00:00Z",
                        ms_played=180000,
                        source="spotify_extended",
                        sig="w_it_0",
                    )
                    for i in range(6):
                        self._insert_play_event(
                            con,
                            track_id=tid_unk,
                            device_id=dev_id,
                            played_at_utc=f"2025-02-0{i + 1}T12:00:00Z",
                            ms_played=180000,
                            source="spotify_extended",
                            sig=f"w_unk_{i}",
                        )

                stats = compute_wrapped_stats(con, year="all", scope="all")
                cov = stats["language_coverage"]
                self.assertEqual(cov["total_plays"], 10)
                self.assertEqual(cov["classified_plays"], 4)
                self.assertEqual(cov["unclassified_plays"], 6)
                self.assertEqual(cov["coverage_pct"], 40.0)

                raw_map = {item["language"]: item["share_pct"] for item in stats["language_distribution"]}
                self.assertEqual(raw_map, {"unknown": 60.0, "es": 30.0, "it": 10.0})

                cls_map = {item["language"]: item["share_pct"] for item in stats["language_distribution_classified"]}
                self.assertEqual(cls_map, {"es": 75.0, "it": 25.0})
                self.assertNotIn("unknown", cls_map)
            finally:
                con.close()

        static_dir = PROJECT_ROOT / "src" / "web" / "static"
        html = (static_dir / "index.html").read_text(encoding="utf-8")
        css = (static_dir / "styles.css").read_text(encoding="utf-8")
        app_js = (static_dir / "app.js").read_text(encoding="utf-8")
        wrapped_js = (static_dir / "wrapped.js").read_text(encoding="utf-8")
        mix_js = (static_dir / "mix_studio.js").read_text(encoding="utf-8")
        mix_set_js = (static_dir / "mix_setlist.js").read_text(encoding="utf-8")

        for req_id in (
            'id="btn-inspector-undo"',
            'id="btn-refresh-library"',
            'id="btn-batch-apply-changes"',
            'id="btn-clear-search"',
            'id="btn-wrapped-hide-unknown-lang"',
            'id="wrapped-lang-coverage"',
            'id="btn-backfill-history-languages"',
        ):
            self.assertIn(req_id, html)

        self.assertIn('<option value="" selected>— No cambiar idioma —</option>', html)
        self.assertIn('class="lib-search-clear-btn hidden" id="btn-clear-search"', html)
        self.assertNotIn('id="btn-close-library"', html)

        for label in ("Italiano (IT)", "Francés (FR)", "Japonés (JA)", "Multilingüe (MULTI)"):
            self.assertIn(label, html)

        self.assertIn("/api/library/batch-restore", app_js)
        self.assertIn("const hasGenrePicked", app_js)
        self.assertIn("scrollTop = 0", app_js)
        self.assertIn("applyBatchChanges", app_js)
        self.assertIn("syncSearchClearButton", app_js)
        self.assertIn("playbackHistory", app_js)
        self.assertIn("playQueue", app_js)
        self.assertIn("is-recently-edited", app_js)
        self.assertIn("hideUnknownLanguage: true", wrapped_js)
        self.assertIn("language_distribution_classified", wrapped_js)

        self.assertNotIn("backdrop-filter", css)
        self.assertNotIn("blur(", css)
        for asset in (html, css, app_js, wrapped_js, mix_js, mix_set_js):
            self.assertNotIn("http://", asset)
            self.assertNotIn("https://", asset)

        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin)
        for js_file in (
            static_dir / "app.js",
            static_dir / "wrapped.js",
            static_dir / "mix_studio.js",
            static_dir / "mix_setlist.js",
        ):
            proc = subprocess.run([node_bin, "--check", str(js_file)], capture_output=True, check=False)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr.decode("utf-8", errors="replace"))


if __name__ == "__main__":
    unittest.main()
