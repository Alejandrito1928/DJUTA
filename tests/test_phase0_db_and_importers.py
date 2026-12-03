"""Tests herméticos de Fase 0: esquema SQLite STRICT, importadores e integridad Wrapped."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from src.core.db import backup_db, check_db, get_connection, init_db
from src.importers.exclusions import (
    add_exclusion_rule,
    set_artist_excluded,
    tag_tracks_for_exclusion,
)
from src.importers.pano_importer import import_pano_file
from src.importers.spotify_importer import import_spotify_extended_file
from src.importers.synthetic_seed import generate_synthetic_dataset

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class TestPhase0DbAndImporters(unittest.TestCase):
    """Pruebas aisladas en TemporaryDirectory sin tocar data/db/djuta.db."""

    def test_schema_init_strict_and_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "djuta_test.db"
            init_db(db_path)

            report = check_db(db_path)
            self.assertTrue(report["ok"])
            self.assertEqual(report["integrity"], "ok")
            self.assertEqual(report["fk_error_count"], 0)
            self.assertEqual(report["non_strict_tables"], [])
            self.assertEqual(report["foreign_keys_on"], 1)
            self.assertEqual(report["journal_mode"], "wal")
            self.assertEqual(report["counts"]["camelot_keys"], 24)
            self.assertGreaterEqual(report["view_count"], 6)

            con = get_connection(db_path)
            try:
                with con:
                    con.execute("INSERT INTO artists (canonical_name) VALUES ('Boards of Canada');")
            finally:
                con.close()

            # Re-inicializar no debe borrar filas existentes ni fallar
            init_db(db_path)
            con = get_connection(db_path)
            try:
                cnt = con.execute(
                    "SELECT COUNT(*) FROM artists WHERE canonical_name = 'Boards of Canada';"
                ).fetchone()[0]
                self.assertEqual(cnt, 1)
            finally:
                con.close()

            # Validar backup atómico
            backup_path = Path(tmp) / "backups" / "djuta_backup.db"
            backup_db(db_path, backup_path)
            self.assertTrue(check_db(backup_path)["ok"])

    def test_spotify_import_canonical_dedup_and_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "djuta.db"
            init_db(db_path)
            paths = generate_synthetic_dataset(tmp_dir / "seed")

            con = get_connection(db_path)
            try:
                res1 = import_spotify_extended_file(con, paths["spotify_json"])
                self.assertFalse(res1.already_imported)
                self.assertEqual(res1.rows_inserted, res1.rows_read)
                self.assertEqual(res1.rows_deduplicated, 0)
                self.assertEqual(res1.rows_skipped_invalid, 0)

                # "Midnight City" con 2 URIs distintos (original + Remastered 2021) -> 1 track canónico
                midnight_tracks = con.execute(
                    "SELECT track_id FROM tracks WHERE canonical_title = 'Midnight City';"
                ).fetchall()
                self.assertEqual(len(midnight_tracks), 1)
                midnight_id = int(midnight_tracks[0][0])

                uris = con.execute(
                    """
                    SELECT external_key FROM track_external_ids
                    WHERE track_id = ? AND provider = 'spotify_uri';
                    """,
                    (midnight_id,),
                ).fetchall()
                self.assertEqual(len(uris), 2)

                total_before = con.execute("SELECT COUNT(*) FROM play_events;").fetchone()[0]

                # Re-importar exactamente el mismo JSON -> 0 duplicados vía import_batches.file_sha256
                res2 = import_spotify_extended_file(con, paths["spotify_json"])
                self.assertTrue(res2.already_imported)
                self.assertEqual(res2.rows_inserted, 0)
                self.assertEqual(
                    con.execute("SELECT COUNT(*) FROM play_events;").fetchone()[0],
                    total_before,
                )

                # Copia con distinto hash + 1 evento nuevo -> solo inserta el nuevo vía dedup_signature
                payload = json.loads(paths["spotify_json"].read_text(encoding="utf-8"))
                payload.append(
                    {
                        "ts": "2026-10-25T19:00:00Z",
                        "platform": "windows",
                        "ms_played": 240000,
                        "conn_country": "ES",
                        "master_metadata_track_name": "Midnight City",
                        "master_metadata_album_artist_name": "M83",
                        "master_metadata_album_album_name": "Hurry Up, We're Dreaming",
                        "spotify_track_uri": "spotify:track:SYNTHM83ORIG0000000001",
                        "episode_name": None,
                        "episode_show_name": None,
                        "spotify_episode_uri": None,
                        "reason_start": "trackdone",
                        "reason_end": "trackdone",
                        "shuffle": False,
                        "skipped": False,
                        "offline": False,
                    }
                )
                extra_json = tmp_dir / "seed" / "Streaming_History_Audio_2026_extra.json"
                extra_json.write_text(json.dumps(payload), encoding="utf-8")

                res3 = import_spotify_extended_file(con, extra_json)
                self.assertFalse(res3.already_imported)
                self.assertEqual(res3.rows_inserted, 1)
                self.assertEqual(res3.rows_deduplicated, total_before)
                self.assertEqual(
                    con.execute("SELECT COUNT(*) FROM play_events;").fetchone()[0],
                    total_before + 1,
                )
            finally:
                con.close()

    def test_pano_import_jsonl_and_csv_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "djuta.db"
            init_db(db_path)
            paths = generate_synthetic_dataset(tmp_dir / "seed")

            con = get_connection(db_path)
            try:
                import_spotify_extended_file(con, paths["spotify_json"])
                midnight_id = con.execute(
                    "SELECT track_id FROM tracks WHERE canonical_title = 'Midnight City';"
                ).fetchone()[0]

                res_jsonl = import_pano_file(con, paths["pano_jsonl"])
                self.assertFalse(res_jsonl.already_imported)
                self.assertEqual(res_jsonl.rows_inserted, 3)

                # El scrobble móvil de M83 debe apuntar al mismo track_id de Spotify
                pano_m83_tracks = con.execute(
                    """
                    SELECT DISTINCT pe.track_id
                    FROM play_events pe
                    JOIN tracks t ON t.track_id = pe.track_id
                    WHERE pe.telemetry_source = 'pano_scrobbler'
                      AND t.canonical_title = 'Midnight City';
                    """
                ).fetchall()
                self.assertEqual([int(r[0]) for r in pano_m83_tracks], [int(midnight_id)])

                # Re-importar JSONL -> ya importado
                res_jsonl_dup = import_pano_file(con, paths["pano_jsonl"])
                self.assertTrue(res_jsonl_dup.already_imported)
                self.assertEqual(res_jsonl_dup.rows_inserted, 0)

                # Importar CSV con eventos equivalentes (distinto sha256) -> dedup_signature frena todo
                res_csv = import_pano_file(con, paths["pano_csv"])
                self.assertFalse(res_csv.already_imported)
                self.assertEqual(res_csv.rows_inserted, 0)
                self.assertEqual(res_csv.rows_deduplicated, 3)
            finally:
                con.close()

    def test_wrapped_excludes_study_piano_by_rule_artist_and_tag(self) -> None:
        for mode in ("rule", "artist", "tag"):
            with self.subTest(exclusion_mode=mode):
                with tempfile.TemporaryDirectory() as tmp:
                    tmp_dir = Path(tmp)
                    db_path = tmp_dir / f"djuta_{mode}.db"
                    init_db(db_path)
                    paths = generate_synthetic_dataset(tmp_dir / "seed")

                    con = get_connection(db_path)
                    try:
                        if mode == "rule":
                            with con:
                                add_exclusion_rule(
                                    con,
                                    rule_name="study_calm_piano",
                                    match_target="artist_name",
                                    match_pattern="calm piano",
                                    match_operator="contains_ci",
                                    assign_listening_mode="study_bg",
                                )

                        import_spotify_extended_file(con, paths["spotify_json"])

                        if mode == "artist":
                            with con:
                                updated = set_artist_excluded(con, "Calm Piano Studio", True)
                                self.assertEqual(updated, 1)
                        elif mode == "tag":
                            with con:
                                tagged = tag_tracks_for_exclusion(
                                    con,
                                    tag_slug="piano_estudio",
                                    tag_name="Piano de Estudio",
                                    artist_name="Calm Piano Studio",
                                    tag_category="study_filter",
                                    exclude_from_wrapped=True,
                                )
                                self.assertEqual(tagged, 2)

                        summary = con.execute(
                            """
                            SELECT * FROM v_wrapped_monthly_summary
                            WHERE local_year_month = '2026-10';
                            """
                        ).fetchone()
                        self.assertIsNotNone(summary)
                        self.assertAlmostEqual(float(summary["excluded_study_sleep_hours"]), 1.0, places=2)
                        self.assertAlmostEqual(float(summary["wrapped_music_minutes"]), 43.5, places=2)
                        self.assertEqual(int(summary["distinct_tracks"]), 4)
                        self.assertEqual(int(summary["distinct_artists"]), 3)
                        self.assertEqual(int(summary["distinct_podcast_episodes"]), 1)
                    finally:
                        con.close()

    def test_rage_skips_leaderboard_exact(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "djuta.db"
            init_db(db_path)
            paths = generate_synthetic_dataset(tmp_dir / "seed")

            con = get_connection(db_path)
            try:
                import_spotify_extended_file(con, paths["spotify_json"])
                rows = con.execute(
                    "SELECT * FROM v_wrapped_rage_skips_leaderboard WHERE local_year = '2026';"
                ).fetchall()
                self.assertGreaterEqual(len(rows), 1)
                top = rows[0]
                self.assertEqual(top["track_title"], "Skip Me Fast")
                self.assertEqual(top["primary_artist_name"], "Noise Poppers")
                self.assertEqual(int(top["total_attempts"]), 6)
                self.assertEqual(int(top["rage_skips"]), 5)
                self.assertEqual(int(top["qualified_plays"]), 1)
                self.assertAlmostEqual(float(top["rage_skip_pct"]), 83.33, places=2)
                for other in rows[1:]:
                    self.assertEqual(int(other["rage_skips"]), 0)
            finally:
                con.close()

    def test_cli_check_command(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_db = Path(tmp) / "cli_check.db"
            proc = subprocess.run(
                [sys.executable, "-m", "src.cli", "check", "--db", str(tmp_db)],
                cwd=str(PROJECT_ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
            self.assertIn("DJUTA DB Check [OK]", proc.stdout)
            self.assertTrue(tmp_db.is_file())


if __name__ == "__main__":
    unittest.main()
