"""Tests herméticos de Fase 6C-1: Fix de portadas/álbumes locales, motor SQL completo de Wrapped y API de exclusiones."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from src.core.config import DjutaConfig, default_project_root
from src.core.db import check_db, get_connection, init_db
from src.importers.exclusions import set_artist_excluded
from src.web.app import create_app

PROJECT_ROOT = default_project_root()


def _seed_cover_artwork(con, covers_dir: Path, seed_tag: str) -> str:
    cover_hash = hashlib.sha256(seed_tag.encode("utf-8")).hexdigest()
    covers_dir.mkdir(parents=True, exist_ok=True)
    # 1x1 WebP válido mínimo para que /api/covers/<hash>.webp pueda servirse si se consulta
    webp_bytes = (
        b"RIFF\x1a\x00\x00\x00WEBPVP8 \x0e\x00\x00\x00"
        b"\x10\x00\x00\x9d\x01\x2a\x01\x00\x01\x00\x02\x00\x34\x25\xa4\x00\x03\x70\x00\xfe\xfb\x94\x00\x00"
    )
    (covers_dir / f"{cover_hash}.webp").write_bytes(webp_bytes)
    con.execute(
        """
        INSERT OR IGNORE INTO cover_artworks (
            cover_hash, thumb_rel_path, width_px, height_px,
            dominant_hex, accent_hex, bg_dark_hex, text_contrast_hex
        )
        VALUES (?, ?, 300, 300, '#224466', '#D46A7E', '#10141A', '#F5F7FA');
        """,
        (cover_hash, f"data/covers/{cover_hash}.webp"),
    )
    return cover_hash


class TestPhase6C1WrappedEngineAndCovers(unittest.TestCase):
    """Suite hermética de Fase 6C-1 sobre SQLite STRICT + FastAPI TestClient."""

    def _build_mixed_env(self, tmp_dir: Path) -> tuple[DjutaConfig, dict[str, int]]:
        db_path = tmp_dir / "djuta_phase6c1.db"
        media_root = tmp_dir / "library"
        covers_dir = tmp_dir / "data" / "covers"
        media_root.mkdir(parents=True, exist_ok=True)
        covers_dir.mkdir(parents=True, exist_ok=True)
        init_db(db_path)

        con = get_connection(db_path)
        ids: dict[str, int] = {}
        try:
            with con:
                cov_local = _seed_cover_artwork(con, covers_dir, "local-deluxe-cover")
                cov_single_only = _seed_cover_artwork(con, covers_dir, "local-single-cover")

                # Artistas: 2 locales + 2 exclusivos de historial Spotify
                ar_local_id = int(
                    con.execute("INSERT INTO artists (canonical_name) VALUES ('Artista Local');").lastrowid
                )
                ar_local2_id = int(
                    con.execute("INSERT INTO artists (canonical_name) VALUES ('Artista Local Dos');").lastrowid
                )
                ar_spot_top_id = int(
                    con.execute("INSERT INTO artists (canonical_name) VALUES ('Artista Spotify Top');").lastrowid
                )
                ar_spot_alt_id = int(
                    con.execute("INSERT INTO artists (canonical_name) VALUES ('Artista Spotify Alt');").lastrowid
                )
                ids["ar_local"] = ar_local_id
                ids["ar_local2"] = ar_local2_id
                ids["ar_spot_top"] = ar_spot_top_id
                ids["ar_spot_alt"] = ar_spot_alt_id

                # Álbum local SIN cover_hash propia, pero su pista local SÍ tiene cover_hash
                al_local_no_cov_id = int(
                    con.execute(
                        "INSERT INTO albums (album_title, primary_artist_id, album_type, release_year, cover_hash) VALUES ('Grand Theft Auto VI: The Album (Deluxe Edition)', ?, 'album', 2025, NULL);",
                        (ar_local_id,),
                    ).lastrowid
                )
                # Álbum fantasma de Spotify (sin suffix / sencillo) enlazado en album_tracks a la misma pista local
                al_spot_ghost_id = int(
                    con.execute(
                        "INSERT INTO albums (album_title, primary_artist_id, album_type, release_year, cover_hash) VALUES ('Grand Theft Auto VI: The Album', ?, 'album', 2025, NULL);",
                        (ar_local_id,),
                    ).lastrowid
                )
                # Segundo álbum local con portada propia
                al_local2_id = int(
                    con.execute(
                        "INSERT INTO albums (album_title, primary_artist_id, album_type, release_year, cover_hash) VALUES ('Disco Local Dos', ?, 'album', 2024, ?);",
                        (ar_local2_id, cov_single_only),
                    ).lastrowid
                )
                # Álbum exclusivo de historial Spotify (sin audio local)
                al_spot_only_id = int(
                    con.execute(
                        "INSERT INTO albums (album_title, primary_artist_id, album_type, release_year, cover_hash) VALUES ('Album Solo Spotify', ?, 'album', 2025, NULL);",
                        (ar_spot_top_id,),
                    ).lastrowid
                )
                ids["al_local_no_cov"] = al_local_no_cov_id
                ids["al_spot_ghost"] = al_spot_ghost_id
                ids["al_local2"] = al_local2_id
                ids["al_spot_only"] = al_spot_only_id

                # Pistas: 2 locales + 2 solo Spotify
                tr_local1_id = int(
                    con.execute(
                        """
                        INSERT INTO tracks (
                            canonical_title, original_release_year, duration_ms_canonical,
                            language, cover_hash, media_kind
                        )
                        VALUES ('Callaita Local', 2025, 210000, 'es', ?, 'music');
                        """,
                        (cov_local,),
                    ).lastrowid
                )
                tr_local2_id = int(
                    con.execute(
                        """
                        INSERT INTO tracks (
                            canonical_title, original_release_year, duration_ms_canonical,
                            language, cover_hash, media_kind
                        )
                        VALUES ('Tema Local Dos', 2024, 190000, 'en', ?, 'music');
                        """,
                        (cov_single_only,),
                    ).lastrowid
                )
                tr_spot1_id = int(
                    con.execute(
                        """
                        INSERT INTO tracks (
                            canonical_title, original_release_year, duration_ms_canonical,
                            language, cover_hash, media_kind
                        )
                        VALUES ('Hit Solo Spotify', 2025, 200000, 'es', NULL, 'music');
                        """
                    ).lastrowid
                )
                tr_spot2_id = int(
                    con.execute(
                        """
                        INSERT INTO tracks (
                            canonical_title, original_release_year, duration_ms_canonical,
                            language, cover_hash, media_kind
                        )
                        VALUES ('Skip Solo Spotify', 2026, 180000, 'ja', NULL, 'music');
                        """
                    ).lastrowid
                )
                ids["tr_local1"] = tr_local1_id
                ids["tr_local2"] = tr_local2_id
                ids["tr_spot1"] = tr_spot1_id
                ids["tr_spot2"] = tr_spot2_id

                # track_artists
                for tid, aid in (
                    (tr_local1_id, ar_local_id),
                    (tr_local2_id, ar_local2_id),
                    (tr_spot1_id, ar_spot_top_id),
                    (tr_spot2_id, ar_spot_alt_id),
                ):
                    con.execute(
                        "INSERT INTO track_artists (track_id, artist_id, artist_role, billing_order) VALUES (?, ?, 'primary', 1);",
                        (tid, aid),
                    )

                # album_tracks (tr_local1 está en ambos álbumes como pasa tras importar Spotify)
                con.execute(
                    "INSERT INTO album_tracks (album_id, track_id, disc_number, track_number) VALUES (?, ?, 1, 1);",
                    (al_local_no_cov_id, tr_local1_id),
                )
                con.execute(
                    "INSERT INTO album_tracks (album_id, track_id, disc_number, track_number) VALUES (?, ?, 1, 1);",
                    (al_spot_ghost_id, tr_local1_id),
                )
                con.execute(
                    "INSERT INTO album_tracks (album_id, track_id, disc_number, track_number) VALUES (?, ?, 1, 1);",
                    (al_local2_id, tr_local2_id),
                )
                con.execute(
                    "INSERT INTO album_tracks (album_id, track_id, disc_number, track_number) VALUES (?, ?, 1, 1);",
                    (al_spot_only_id, tr_spot1_id),
                )

                # audio_files SOLO para tr_local1 (apunta a al_local_no_cov_id) y tr_local2 (apunta a al_local2_id)
                con.execute(
                    """
                    INSERT INTO audio_files (
                        track_id, album_id, storage_tier, relative_posix_path,
                        file_xxhash64, file_size_bytes, codec, bitrate_kbps,
                        sample_rate_hz, channels, duration_ms, is_available
                    )
                    VALUES (?, ?, 'opus_daily', 'opus_daily/local1.opus', 'xxh_6c1_1', 4096, 'opus', 128, 48000, 2, 210000, 1);
                    """,
                    (tr_local1_id, al_local_no_cov_id),
                )
                con.execute(
                    """
                    INSERT INTO audio_files (
                        track_id, album_id, storage_tier, relative_posix_path,
                        file_xxhash64, file_size_bytes, codec, bitrate_kbps,
                        sample_rate_hz, channels, duration_ms, is_available
                    )
                    VALUES (?, ?, 'opus_daily', 'opus_daily/local2.opus', 'xxh_6c1_2', 4096, 'opus', 128, 48000, 2, 190000, 1);
                    """,
                    (tr_local2_id, al_local2_id),
                )

                # Géneros + Favorita
                reg_id = int(con.execute("SELECT genre_id FROM genres WHERE genre_slug = 'regueton';").fetchone()[0])
                pop_id = int(con.execute("SELECT genre_id FROM genres WHERE genre_slug = 'pop';").fetchone()[0])
                con.execute("INSERT INTO track_genres (track_id, genre_id) VALUES (?, ?);", (tr_local1_id, reg_id))
                con.execute("INSERT INTO track_genres (track_id, genre_id) VALUES (?, ?);", (tr_spot1_id, reg_id))
                con.execute("INSERT INTO track_genres (track_id, genre_id) VALUES (?, ?);", (tr_local2_id, pop_id))
                con.execute("INSERT INTO liked_tracks (track_id) VALUES (?);", (tr_local1_id,))

                # Dispositivo + play_events multi-año (2024, 2025, 2026)
                dev_id = int(
                    con.execute(
                        "INSERT INTO devices (device_slug, device_name, platform, device_kind) VALUES ('spot', 'Spotify', 'spotify_legacy', 'unknown');"
                    ).lastrowid
                )

                events = [
                    # tr_spot1: 5 reproducciones (4 en 2025, 1 en 2024) -> #1 en scope=all
                    (tr_spot1_id, "2024-06-15T14:00:00Z", 180000, 0, "trackdone"),
                    (tr_spot1_id, "2025-02-10T18:00:00Z", 180000, 0, "trackdone"),
                    (tr_spot1_id, "2025-02-10T18:10:00Z", 180000, 0, "trackdone"),
                    (tr_spot1_id, "2025-03-05T20:00:00Z", 180000, 0, "trackdone"),
                    (tr_spot1_id, "2025-04-01T21:00:00Z", 180000, 0, "trackdone"),
                    # tr_local1: 3 reproducciones (2 en 2025, 1 en 2026) -> #1 en scope=local
                    (tr_local1_id, "2025-03-12T12:00:00Z", 120000, 0, "trackdone"),
                    (tr_local1_id, "2025-07-20T13:00:00Z", 120000, 0, "trackdone"),
                    (tr_local1_id, "2026-01-15T09:00:00Z", 120000, 0, "trackdone"),
                    # tr_local2: 1 reproducción en 2024
                    (tr_local2_id, "2024-11-01T16:00:00Z", 60000, 0, "trackdone"),
                    # tr_spot2: 2 reproducciones en 2026 con rage skip
                    (tr_spot2_id, "2026-03-01T22:00:00Z", 5000, 1, "fwdbtn"),
                    (tr_spot2_id, "2026-03-01T22:02:00Z", 8000, 1, "fwdbtn"),
                ]
                for idx, (tid, ts, ms, is_sk, rend) in enumerate(events, start=1):
                    con.execute(
                        """
                        INSERT INTO play_events (
                            track_id, device_id, played_at_utc, local_tz_offset_min,
                            ms_played, listening_mode, telemetry_source, reason_end,
                            is_skipped, dedup_signature
                        )
                        VALUES (?, ?, ?, 60, ?, 'normal', 'spotify_extended', ?, ?, ?);
                        """,
                        (tid, dev_id, ts, ms, rend, is_sk, f"sig-6c1-{idx}"),
                    )
        finally:
            con.close()

        cfg = DjutaConfig(
            project_root=PROJECT_ROOT,
            media_root=media_root,
            db_path=db_path,
            covers_dir=covers_dir,
            schema_path=PROJECT_ROOT / "docs" / "schema_3fn.sql",
            local_tz_offset_min=60,
            ollama_host="127.0.0.1:11434",
        )
        return cfg, ids

    def test_1_local_albums_cover_fallback_and_exclude_spotify_only_albums(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, ids = self._build_mixed_env(Path(tmp))
            app = create_app(cfg, init_database=True)

            with TestClient(app) as client:
                for endpoint in ("/api/albums", "/api/library/albums"):
                    res = client.get(endpoint, params={"playable_only": "true"})
                    self.assertEqual(res.status_code, 200)
                    data = res.json()
                    album_ids = {a["album_id"] for a in data["items"]}
                    # Solo deben aparecer los 2 álbumes con audio local real
                    self.assertEqual(album_ids, {ids["al_local_no_cov"], ids["al_local2"]})
                    self.assertNotIn(ids["al_spot_ghost"], album_ids)
                    self.assertNotIn(ids["al_spot_only"], album_ids)

                    by_id = {a["album_id"]: a for a in data["items"]}
                    alb1 = by_id[ids["al_local_no_cov"]]
                    self.assertIsNotNone(alb1["cover_url"])
                    self.assertEqual(alb1["cover_url"], alb1["palette"]["url"])
                    self.assertTrue(alb1["cover_url"].startswith("/api/covers/"))

                    # La portada heredada debe servirse correctamente
                    cov_res = client.get(alb1["cover_url"])
                    self.assertEqual(cov_res.status_code, 200)

                # Facetas tampoco deben incluir álbumes fantasma de Spotify
                fac = client.get("/api/library/facets", params={"playable_only": "true"}).json()
                self.assertEqual(
                    fac["albums"],
                    ["Disco Local Dos", "Grand Theft Auto VI: The Album (Deluxe Edition)"],
                )

                # /api/library debe resolver cover_url y album_id correcto para tr_local1
                lib = client.get("/api/library", params={"album_id": ids["al_local_no_cov"]}).json()
                self.assertEqual(lib["total"], 1)
                self.assertEqual(lib["items"][0]["track_id"], ids["tr_local1"])
                self.assertTrue(lib["items"][0]["cover_url"].startswith("/api/covers/"))

            # Validar fallback defensivo JS, cero blur/backdrop-filter y cero URLs externas
            app_js = (PROJECT_ROOT / "src" / "web" / "static" / "app.js").read_text(encoding="utf-8")
            css = (PROJECT_ROOT / "src" / "web" / "static" / "styles.css").read_text(encoding="utf-8")
            self.assertIn("resolveAlbumCoverUrl", app_js)
            self.assertNotIn("http://", app_js)
            self.assertNotIn("https://", app_js)
            self.assertNotIn("backdrop-filter", css)
            self.assertNotIn("blur(", css)

            node_bin = shutil.which("node")
            self.assertIsNotNone(node_bin)
            proc = subprocess.run(
                [node_bin, "--check", str(PROJECT_ROOT / "src" / "web" / "static" / "app.js")],
                capture_output=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr.decode("utf-8", errors="replace"))

    def test_2_wrapped_engine_mixed_history_year_and_scope_filters(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, ids = self._build_mixed_env(Path(tmp))
            app = create_app(cfg, init_database=True)

            with TestClient(app) as client:
                # 1) Default: year=all, scope=all -> incluye Spotify + local
                r_all = client.get("/api/wrapped")
                self.assertEqual(r_all.status_code, 200)
                w_all = r_all.json()

                self.assertEqual(
                    w_all["filters"],
                    {"year": "all", "scope": "all", "available_years": [2026, 2025, 2024]},
                )

                ov = w_all["overview"]
                self.assertEqual(ov["valid_plays"], 11)
                self.assertEqual(ov["total_plays"], 11)
                self.assertEqual(ov["local_plays"], 4)
                self.assertEqual(ov["external_plays"], 7)
                self.assertEqual(ov["skipped_plays"], 2)
                self.assertEqual(ov["completed_plays"], 9)
                self.assertAlmostEqual(ov["completion_rate_pct"], 81.8, places=1)
                self.assertEqual(ov["unique_artists"], 4)
                self.assertEqual(ov["unique_tracks"], 4)
                self.assertEqual(ov["excluded_plays"], 0)
                self.assertEqual(ov["liked_count"], 1)

                # Top artista y Top canción en scope=all deben ser los de Spotify (5 plays)
                self.assertEqual(w_all["top_artists"][0]["artist_id"], ids["ar_spot_top"])
                self.assertEqual(w_all["top_artists"][0]["name"], "Artista Spotify Top")
                self.assertEqual(w_all["top_artists"][0]["plays"], 5)
                self.assertEqual(w_all["top_artists"][0]["local_track_count"], 0)

                self.assertEqual(w_all["top_tracks"][0]["track_id"], ids["tr_spot1"])
                self.assertFalse(w_all["top_tracks"][0]["is_local"])
                self.assertEqual(w_all["top_tracks"][0]["plays"], 5)
                self.assertEqual(w_all["top_tracks"][1]["track_id"], ids["tr_local1"])
                self.assertTrue(w_all["top_tracks"][1]["is_local"])
                self.assertTrue(str(w_all["top_tracks"][1]["cover_url"]).startswith("/api/covers/"))

                self.assertEqual(w_all["top_albums"][0]["album_id"], ids["al_spot_only"])
                self.assertFalse(w_all["top_albums"][0]["is_local"])
                self.assertEqual(w_all["top_albums"][0]["plays"], 5)

                # Series temporales: 24 horas y 7 días Lun..Dom
                self.assertEqual(len(w_all["hourly_activity"]), 24)
                self.assertEqual([h["hour"] for h in w_all["hourly_activity"]], list(range(24)))
                self.assertEqual(sum(h["plays"] for h in w_all["hourly_activity"]), 11)

                self.assertEqual(len(w_all["weekday_activity"]), 7)
                self.assertEqual(
                    [d["label"] for d in w_all["weekday_activity"]],
                    ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"],
                )
                self.assertEqual(sum(d["plays"] for d in w_all["weekday_activity"]), 11)
                self.assertEqual(sum(m["plays"] for m in w_all["monthly_activity"]), 11)

                # Idiomas, géneros, rage skips y bloques previos
                lang_map = {item["language"]: item for item in w_all["language_distribution"]}
                self.assertEqual(lang_map["es"]["plays"], 8)
                self.assertEqual(lang_map["ja"]["plays"], 2)
                self.assertEqual(lang_map["en"]["plays"], 1)

                genre_map = {g["genre"]: g for g in w_all["genre_distribution"]}
                self.assertEqual(genre_map["Reguetón"]["plays"], 8)
                self.assertEqual(genre_map["Pop"]["plays"], 1)

                self.assertEqual(len(w_all["rage_skips"]), 1)
                self.assertEqual(w_all["rage_skips"][0]["track_id"], ids["tr_spot2"])
                self.assertEqual(w_all["rage_skips"][0]["rage_skips"], 2)
                self.assertIn("lufs_summary", w_all)
                self.assertIn("bpm_distribution", w_all)
                self.assertIn("camelot_distribution", w_all)

                # 2) scope=local -> restringe todo únicamente a pistas con audio local
                r_loc = client.get("/api/wrapped", params={"scope": "local"})
                self.assertEqual(r_loc.status_code, 200)
                w_loc = r_loc.json()
                self.assertEqual(w_loc["overview"]["valid_plays"], 4)
                self.assertEqual(w_loc["overview"]["local_plays"], 4)
                self.assertEqual(w_loc["overview"]["external_plays"], 0)
                self.assertEqual(w_loc["top_artists"][0]["artist_id"], ids["ar_local"])
                self.assertEqual(w_loc["top_artists"][0]["plays"], 3)
                self.assertTrue(all(t["is_local"] for t in w_loc["top_tracks"]))
                self.assertTrue(all(a["is_local"] for a in w_loc["top_albums"]))
                self.assertEqual(w_loc["rage_skips"], [])

                # 3) year=2025 -> filtra correctamente totales, rankings y monthly_activity
                r_2025 = client.get("/api/wrapped", params={"year": "2025", "scope": "all"})
                self.assertEqual(r_2025.status_code, 200)
                w_2025 = r_2025.json()
                self.assertEqual(w_2025["filters"]["year"], "2025")
                self.assertEqual(w_2025["filters"]["available_years"], [2026, 2025, 2024])
                self.assertEqual(w_2025["overview"]["valid_plays"], 6)
                self.assertTrue(all(m["month"].startswith("2025-") for m in w_2025["monthly_activity"]))
                self.assertEqual(sum(m["plays"] for m in w_2025["monthly_activity"]), 6)

                # Validaciones 400
                self.assertEqual(client.get("/api/wrapped", params={"year": "abc"}).status_code, 400)
                self.assertEqual(client.get("/api/wrapped", params={"scope": "cloud"}).status_code, 400)

    def test_3_exclusions_api_lifecycle_and_cli_consistency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, ids = self._build_mixed_env(Path(tmp))
            app = create_app(cfg, init_database=True)

            with TestClient(app) as client:
                baseline = client.get("/api/wrapped").json()
                self.assertEqual(baseline["overview"]["valid_plays"], 11)
                self.assertEqual(baseline["overview"]["excluded_plays"], 0)

                # 1) Excluir artista Spotify Top (5 plays) + pista rage skip (2 plays)
                ex_ar = client.post(
                    "/api/wrapped/exclusions",
                    json={"type": "artist", "id": ids["ar_spot_top"]},
                )
                self.assertEqual(ex_ar.status_code, 200)
                self.assertTrue(ex_ar.json()["excluded"])
                self.assertEqual(ex_ar.json()["excluded_plays"], 5)

                ex_tr = client.post(
                    "/api/wrapped/exclusions",
                    json={"type": "track", "id": ids["tr_spot2"]},
                )
                self.assertEqual(ex_tr.status_code, 200)
                self.assertTrue(ex_tr.json()["excluded"])
                self.assertEqual(ex_tr.json()["excluded_plays"], 2)

                # Verificar listado GET /api/wrapped/exclusions
                ex_list = client.get("/api/wrapped/exclusions").json()
                self.assertEqual(ex_list["total"], 2)
                self.assertEqual([a["id"] for a in ex_list["artists"]], [ids["ar_spot_top"]])
                self.assertEqual([t["id"] for t in ex_list["tracks"]], [ids["tr_spot2"]])

                # Verificar efecto inmediato en GET /api/wrapped
                after_ex = client.get("/api/wrapped").json()
                self.assertEqual(after_ex["overview"]["valid_plays"], 4)
                self.assertEqual(after_ex["overview"]["excluded_plays"], 7)
                self.assertGreater(after_ex["overview"]["excluded_minutes"], 0.0)
                self.assertNotIn(
                    ids["ar_spot_top"],
                    [a["artist_id"] for a in after_ex["top_artists"]],
                )
                self.assertNotIn(
                    ids["tr_spot2"],
                    [t["track_id"] for t in after_ex["top_tracks"]],
                )
                self.assertEqual(after_ex["rage_skips"], [])
                self.assertEqual(sum(m["plays"] for m in after_ex["monthly_activity"]), 4)
                self.assertEqual(sum(h["plays"] for h in after_ex["hourly_activity"]), 4)
                self.assertEqual(sum(d["plays"] for d in after_ex["weekday_activity"]), 4)

                # 2) Restaurar vía DELETE y comprobar vuelta exacta al baseline
                del_ar = client.delete(f"/api/wrapped/exclusions/artist/{ids['ar_spot_top']}")
                self.assertEqual(del_ar.status_code, 200)
                self.assertFalse(del_ar.json()["excluded"])

                del_tr = client.delete(f"/api/wrapped/exclusions/track/{ids['tr_spot2']}")
                self.assertEqual(del_tr.status_code, 200)
                self.assertFalse(del_tr.json()["excluded"])

                ex_empty = client.get("/api/wrapped/exclusions").json()
                self.assertEqual(ex_empty["total"], 0)

                restored = client.get("/api/wrapped").json()
                self.assertEqual(restored["overview"]["valid_plays"], baseline["overview"]["valid_plays"])
                self.assertEqual(restored["overview"]["total_minutes"], baseline["overview"]["total_minutes"])
                self.assertEqual(restored["overview"]["excluded_plays"], 0)
                self.assertEqual(restored["top_artists"][0]["artist_id"], ids["ar_spot_top"])

                # 3) Consistencia con CLI set_artist_excluded
                con = get_connection(cfg.db_path)
                try:
                    with con:
                        set_artist_excluded(con, "Artista Spotify Top", excluded=True)
                finally:
                    con.close()
                via_cli = client.get("/api/wrapped/exclusions").json()
                self.assertEqual([a["id"] for a in via_cli["artists"]], [ids["ar_spot_top"]])

                # Validaciones 400 / 404
                self.assertEqual(
                    client.post("/api/wrapped/exclusions", json={"type": "genre", "id": 1}).status_code,
                    400,
                )
                self.assertEqual(
                    client.post("/api/wrapped/exclusions", json={"type": "artist", "id": 0}).status_code,
                    400,
                )
                self.assertEqual(
                    client.post("/api/wrapped/exclusions", json={"type": "artist", "id": 999999}).status_code,
                    404,
                )
                self.assertEqual(
                    client.delete("/api/wrapped/exclusions/artist/999999").status_code,
                    404,
                )

            report = check_db(cfg.db_path)
            self.assertTrue(report["ok"], msg=report)
            self.assertEqual(report["fk_error_count"], 0)
            self.assertEqual(report["non_strict_tables"], [])


if __name__ == "__main__":
    unittest.main()
