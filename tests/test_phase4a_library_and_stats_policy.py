"""Tests de Fase 4A: paginación/filtros de biblioteca, facetas, exclusión de stats y UI limpia."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from fastapi.testclient import TestClient

from src.core.config import DjutaConfig, default_project_root
from src.core.db import check_db, get_connection, init_db
from src.web.app import create_app

PROJECT_ROOT = default_project_root()


class TestPhase4ALibraryAndStatsPolicy(unittest.TestCase):
    """Suite hermética de Fase 4A sobre SQLite STRICT + FastAPI TestClient."""

    def _build_fixture_env(self, tmp_dir: Path) -> tuple[DjutaConfig, dict[str, int]]:
        db_path = tmp_dir / "djuta_phase4a.db"
        media_root = tmp_dir / "library"
        covers_dir = tmp_dir / "data" / "covers"
        media_root.mkdir(parents=True, exist_ok=True)
        covers_dir.mkdir(parents=True, exist_ok=True)

        init_db(db_path)

        seed_specs = [
            {
                "key": "alpha",
                "title": "Alpha Pulse",
                "artist": "Daft Punk",
                "album": "Discovery",
                "year": 2001,
                "macro": "electronica",
                "bpm": 122.0,
                "camelot": "8A",
                "exclude": 0,
                "created": "2026-12-01T10:00:00Z",
            },
            {
                "key": "bravo",
                "title": "Bravo Lights",
                "artist": "M83",
                "album": "Hurry Up",
                "year": 2011,
                "macro": "electronica",
                "bpm": 128.0,
                "camelot": "8B",
                "exclude": 0,
                "created": "2026-12-02T10:00:00Z",
            },
            {
                "key": "charlie",
                "title": "Charlie Night",
                "artist": "Bad Bunny",
                "album": "Un Verano Sin Ti",
                "year": 2022,
                "macro": "reggaeton_urbano",
                "bpm": 95.0,
                "camelot": "5A",
                "exclude": 0,
                "created": "2026-12-03T10:00:00Z",
            },
            {
                "key": "delta",
                "title": "Delta Drive",
                "artist": "Daft Punk",
                "album": "Homework",
                "year": 1997,
                "macro": "electronica",
                "bpm": 136.0,
                "camelot": "8A",
                "exclude": 0,
                "created": "2026-12-04T10:00:00Z",
            },
            {
                "key": "echo",
                "title": "Echo Nocturne",
                "artist": "Yiruma",
                "album": "First Love",
                "year": 2001,
                "macro": "piano_estudio",
                "bpm": 78.0,
                "camelot": "4A",
                "exclude": 1,
                "created": "2026-12-05T10:00:00Z",
            },
            {
                "key": "foxtrot",
                "title": "Foxtrot Groove",
                "artist": "Nujabes",
                "album": "Modal Soul",
                "year": 2005,
                "macro": "rnb_soul",
                "bpm": 92.0,
                "camelot": "9B",
                "exclude": 0,
                "created": "2026-12-06T10:00:00Z",
            },
        ]

        track_ids: dict[str, int] = {}
        con = get_connection(db_path)
        try:
            with con:
                artist_cache: dict[str, int] = {}
                album_cache: dict[tuple[str, str], int] = {}

                for idx, spec in enumerate(seed_specs, start=1):
                    artist_name = str(spec["artist"])
                    if artist_name not in artist_cache:
                        cur_ar = con.execute(
                            "INSERT INTO artists (canonical_name) VALUES (?);",
                            (artist_name,),
                        )
                        artist_cache[artist_name] = int(cur_ar.lastrowid)
                    artist_id = artist_cache[artist_name]

                    album_key = (str(spec["album"]), artist_name)
                    if album_key not in album_cache:
                        cur_al = con.execute(
                            """
                            INSERT INTO albums (album_title, primary_artist_id, album_type, release_year)
                            VALUES (?, ?, 'album', ?);
                            """,
                            (str(spec["album"]), artist_id, int(spec["year"])),
                        )
                        album_cache[album_key] = int(cur_al.lastrowid)
                    album_id = album_cache[album_key]

                    cur_tr = con.execute(
                        """
                        INSERT INTO tracks (
                            canonical_title, original_release_year, duration_ms_canonical,
                            macro_genre_slug, media_kind, exclude_from_wrapped, created_at_utc
                        )
                        VALUES (?, ?, 180000, ?, 'music', ?, ?);
                        """,
                        (
                            str(spec["title"]),
                            int(spec["year"]),
                            str(spec["macro"]),
                            int(spec["exclude"]),
                            str(spec["created"]),
                        ),
                    )
                    tid = int(cur_tr.lastrowid)
                    track_ids[str(spec["key"])] = tid

                    con.execute(
                        """
                        INSERT INTO track_artists (track_id, artist_id, artist_role, billing_order)
                        VALUES (?, ?, 'primary', 1);
                        """,
                        (tid, artist_id),
                    )
                    con.execute(
                        """
                        INSERT INTO album_tracks (album_id, track_id, disc_number, track_number)
                        VALUES (?, ?, 1, ?);
                        """,
                        (album_id, tid, idx),
                    )
                    con.execute(
                        """
                        INSERT INTO track_audio_features (
                            track_id, bpm, bpm_confidence, camelot_code, key_confidence, energy_normalized
                        )
                        VALUES (?, ?, 0.95, ?, 0.90, 0.70);
                        """,
                        (tid, float(spec["bpm"]), str(spec["camelot"])),
                    )
                    con.execute(
                        """
                        INSERT INTO audio_files (
                            track_id, album_id, storage_tier, relative_posix_path,
                            file_xxhash64, file_size_bytes, codec, bitrate_kbps,
                            sample_rate_hz, channels, duration_ms, is_available
                        )
                        VALUES (?, ?, 'opus_daily', ?, ?, 102400, 'opus', 128, 48000, 2, 180000, 1);
                        """,
                        (
                            tid,
                            album_id,
                            f"opus_daily/fixture/{spec['key']}.opus",
                            f"xxh64_{spec['key']}",
                        ),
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
        return cfg, track_ids

    def test_1_tracks_pagination_filters_sorting_and_facets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, _ = self._build_fixture_env(Path(tmp))
            app = create_app(cfg, init_database=True)

            with TestClient(app) as client:
                # Paginación real con limit/offset/total/has_more
                p1 = client.get("/api/tracks", params={"limit": 2, "offset": 0})
                p2 = client.get("/api/tracks", params={"limit": 2, "offset": 2})
                p3 = client.get("/api/tracks", params={"limit": 2, "offset": 4})

                self.assertEqual(p1.status_code, 200)
                self.assertEqual(p2.status_code, 200)
                self.assertEqual(p3.status_code, 200)

                d1, d2, d3 = p1.json(), p2.json(), p3.json()
                self.assertEqual(d1["total"], 6)
                self.assertEqual(d1["limit"], 2)
                self.assertEqual(d1["offset"], 0)
                self.assertTrue(d1["has_more"])
                self.assertTrue(d2["has_more"])
                self.assertFalse(d3["has_more"])

                all_titles = [t["title"] for d in (d1, d2, d3) for t in d["items"]]
                self.assertEqual(len(all_titles), 6)
                self.assertEqual(len(set(all_titles)), 6)

                # Filtro q case-insensitive por artista y álbum
                q_res = client.get("/api/tracks", params={"q": "homework"})
                self.assertEqual(q_res.status_code, 200)
                self.assertEqual([t["title"] for t in q_res.json()["items"]], ["Delta Drive"])

                # Filtro artist + camelot + rango BPM
                art_res = client.get("/api/tracks", params={"artist": "daft punk"})
                self.assertEqual(art_res.status_code, 200)
                self.assertEqual(
                    [t["title"] for t in art_res.json()["items"]],
                    ["Alpha Pulse", "Delta Drive"],
                )

                alb_res = client.get("/api/tracks", params={"album": "discovery"})
                self.assertEqual(alb_res.status_code, 200)
                self.assertEqual([t["title"] for t in alb_res.json()["items"]], ["Alpha Pulse"])

                cam_res = client.get("/api/tracks", params={"camelot": "8a"})
                self.assertEqual(cam_res.status_code, 200)
                self.assertEqual(
                    [t["title"] for t in cam_res.json()["items"]],
                    ["Alpha Pulse", "Delta Drive"],
                )

                bpm_res = client.get(
                    "/api/tracks",
                    params={"bpm_min": 90, "bpm_max": 125, "sort": "bpm_asc"},
                )
                self.assertEqual(bpm_res.status_code, 200)
                self.assertEqual(
                    [t["title"] for t in bpm_res.json()["items"]],
                    ["Foxtrot Groove", "Charlie Night", "Alpha Pulse"],
                )

                # Excluir estudio/piano del listado si se pide exclude_study=true
                no_study = client.get("/api/tracks", params={"exclude_study": "true"})
                self.assertEqual(no_study.status_code, 200)
                self.assertEqual(no_study.json()["total"], 5)
                self.assertNotIn("Echo Nocturne", [t["title"] for t in no_study.json()["items"]])

                # Ordenación por recientes
                rec_res = client.get("/api/tracks", params={"sort": "recent", "limit": 2})
                self.assertEqual(rec_res.status_code, 200)
                self.assertEqual(
                    [t["title"] for t in rec_res.json()["items"]],
                    ["Foxtrot Groove", "Echo Nocturne"],
                )

                # Facetas ordenadas desde SQLite
                fac_res = client.get("/api/library/facets")
                self.assertEqual(fac_res.status_code, 200)
                facets = fac_res.json()
                self.assertEqual(
                    facets["artists"],
                    ["Bad Bunny", "Daft Punk", "M83", "Nujabes", "Yiruma"],
                )
                self.assertEqual(
                    facets["albums"],
                    ["Discovery", "First Love", "Homework", "Hurry Up", "Modal Soul", "Un Verano Sin Ti"],
                )
                self.assertEqual(facets["camelot_keys"], ["4A", "5A", "8A", "8B", "9B"])
                self.assertEqual(facets["bpm_range"], {"min": 78.0, "max": 136.0})

    def test_2_play_events_study_mode_and_track_stats_policy_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, ids = self._build_fixture_env(Path(tmp))
            app = create_app(cfg, init_database=True)

            with TestClient(app) as client:
                # 1) Escucha normal de pista normal -> cuenta en estadísticas
                ev_norm = client.post(
                    "/api/play-events",
                    json={
                        "track_id": ids["alpha"],
                        "ms_played": 95000,
                        "played_at_utc": "2026-12-05T10:00:00Z",
                        "listening_mode": "normal",
                    },
                )
                self.assertEqual(ev_norm.status_code, 201)
                self.assertEqual(ev_norm.json()["listening_mode"], "normal")
                self.assertTrue(ev_norm.json()["include_in_wrapped"])
                self.assertFalse(ev_norm.json()["excluded_from_stats"])

                # 2) Escucha en modo Estudio/Piano (study_bg) -> excluida de estadísticas
                ev_study = client.post(
                    "/api/play-events",
                    json={
                        "track_id": ids["alpha"],
                        "ms_played": 120000,
                        "played_at_utc": "2026-12-05T10:05:00Z",
                        "listening_mode": "study_bg",
                    },
                )
                self.assertEqual(ev_study.status_code, 201)
                self.assertEqual(ev_study.json()["listening_mode"], "study_bg")
                self.assertFalse(ev_study.json()["include_in_wrapped"])
                self.assertTrue(ev_study.json()["excluded_from_stats"])

                # 3) Interruptor explícito exclude_from_stats en modo normal
                ev_override = client.post(
                    "/api/play-events",
                    json={
                        "track_id": ids["bravo"],
                        "ms_played": 80000,
                        "played_at_utc": "2026-12-05T10:10:00Z",
                        "listening_mode": "normal",
                        "exclude_from_stats": True,
                    },
                )
                self.assertEqual(ev_override.status_code, 201)
                self.assertEqual(ev_override.json()["wrapped_override"], 0)
                self.assertFalse(ev_override.json()["include_in_wrapped"])
                self.assertTrue(ev_override.json()["excluded_from_stats"])

                # 4) Exclusión persistente por pista vía PATCH /api/tracks/{track_id}/stats-policy
                patch_on = client.patch(
                    f"/api/tracks/{ids['charlie']}/stats-policy",
                    json={"exclude_from_stats": True},
                )
                self.assertEqual(patch_on.status_code, 200)
                self.assertTrue(patch_on.json()["exclude_from_wrapped"])
                self.assertTrue(patch_on.json()["exclude_from_stats"])

                # Escuchar esa pista en modo normal NO debe contar en estadísticas
                ev_charlie = client.post(
                    "/api/play-events",
                    json={
                        "track_id": ids["charlie"],
                        "ms_played": 110000,
                        "played_at_utc": "2026-12-05T10:15:00Z",
                        "listening_mode": "normal",
                    },
                )
                self.assertEqual(ev_charlie.status_code, 201)
                self.assertFalse(ev_charlie.json()["include_in_wrapped"])
                self.assertTrue(ev_charlie.json()["excluded_from_stats"])

                # Verificar que GET /api/tracks/{id} y v_play_events_enriched reflejan el estado mientras está excluida
                detail = client.get(f"/api/tracks/{ids['charlie']}").json()
                self.assertTrue(detail["exclude_from_wrapped"])
                self.assertTrue(detail["exclude_from_stats"])

                con = get_connection(cfg.db_path)
                try:
                    rows = con.execute(
                        "SELECT event_id, listening_mode, include_in_wrapped FROM v_play_events_enriched ORDER BY event_id ASC;"
                    ).fetchall()
                    self.assertEqual([(int(r["include_in_wrapped"]), str(r["listening_mode"])) for r in rows], [
                        (1, "normal"),
                        (0, "study_bg"),
                        (0, "normal"),
                        (0, "normal"),
                    ])
                finally:
                    con.close()

                # Reactivar y comprobar validaciones de error
                patch_off = client.patch(
                    f"/api/tracks/{ids['charlie']}/stats-policy",
                    json={"exclude_from_stats": False},
                )
                self.assertEqual(patch_off.status_code, 200)
                self.assertFalse(patch_off.json()["exclude_from_wrapped"])

                bad_empty = client.patch(f"/api/tracks/{ids['charlie']}/stats-policy", json={})
                self.assertEqual(bad_empty.status_code, 400)

                missing = client.patch("/api/tracks/999999/stats-policy", json={"exclude_from_stats": True})
                self.assertEqual(missing.status_code, 404)

            report = check_db(cfg.db_path)
            self.assertTrue(report["ok"], msg=report)
            self.assertEqual(report["non_strict_tables"], [])
            self.assertEqual(report["fk_error_count"], 0)

    def test_3_concurrent_tracks_and_facets_no_sqlite_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, _ = self._build_fixture_env(Path(tmp))
            app = create_app(cfg, init_database=True)

            with TestClient(app, raise_server_exceptions=False) as client:
                jobs: list[tuple[str, dict[str, object]]] = [
                    ("/api/tracks", {"limit": 2, "offset": 0, "q": "a"}),
                    ("/api/tracks", {"limit": 3, "offset": 1, "artist": "Daft Punk"}),
                    ("/api/tracks", {"camelot": "8A", "sort": "bpm_desc"}),
                    ("/api/tracks", {"exclude_study": "true", "sort": "artist_album"}),
                    ("/api/library/facets", {"playable_only": "true"}),
                    ("/api/library/facets", {"playable_only": "false"}),
                ] * 3

                with ThreadPoolExecutor(max_workers=12) as pool:
                    futures = [pool.submit(client.get, url, params=params) for url, params in jobs]
                    for fut in as_completed(futures):
                        resp = fut.result()
                        self.assertEqual(resp.status_code, 200, msg=resp.text)

    def test_4_frontend_clean_topbar_settings_popover_and_js_syntax(self) -> None:
        html_path = PROJECT_ROOT / "src" / "web" / "static" / "index.html"
        css_path = PROJECT_ROOT / "src" / "web" / "static" / "styles.css"
        js_path = PROJECT_ROOT / "src" / "web" / "static" / "app.js"

        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "node debe estar disponible para validar sintaxis JS")
        proc = subprocess.run([node_bin, "--check", str(js_path)], capture_output=True, check=False)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr.decode("utf-8", errors="replace"))

        html = html_path.read_text(encoding="utf-8")
        css = css_path.read_text(encoding="utf-8")
        js = js_path.read_text(encoding="utf-8")

        header_match = re.search(r"<header\b[^>]*>.*?</header>", html, flags=re.DOTALL)
        self.assertIsNotNone(header_match)
        header_html = header_match.group(0)

        # Barra superior despejada: sin EQ, Xfade ni -18 LUFS visibles en el header
        for forbidden in ("select-eq", "select-crossfade", "lufs-pill", "Xfade", "-18 LUFS", "EQ:"):
            self.assertNotIn(forbidden, header_html)
        self.assertIn("btn-settings", header_html)
        self.assertIn("btn-library", header_html)
        self.assertIn("select-mode", header_html)
        self.assertIn("btn-fullscreen", header_html)

        # Popover de ajustes fuera del header con EQ, Crossfade, -18 LUFS, río de color y exclusión
        popover_match = re.search(r'<div class="settings-popover\b.*?</div>\s*</div>', html, flags=re.DOTALL)
        self.assertIsNotNone(popover_match)
        self.assertIn('id="settings-popover"', html)
        for required_id in (
            'id="select-eq"',
            'id="select-crossfade"',
            'id="lufs-pill"',
            'id="select-river-mode"',
            'id="btn-toggle-track-stats"',
        ):
            self.assertIn(required_id, html)
        self.assertIn("-18 LUFS", html)

        # Biblioteca avanzada con facetas y paginación
        for lib_id in (
            'id="filter-artist"',
            'id="filter-album"',
            'id="filter-camelot"',
            'id="filter-sort"',
            'id="btn-load-more"',
            'id="library-counter"',
        ):
            self.assertIn(lib_id, html)

        # Río de color sin blur/backdrop-filter y con modo Siempre activo
        self.assertNotIn("backdrop-filter", css)
        self.assertNotIn("blur(", css)
        self.assertIn("river-force-on", css)
        self.assertIn("river-paused", css)

        # Persistencia localStorage, facetas y stats-policy en app.js; cero CDNs externos
        self.assertIn("localStorage", js)
        self.assertIn("/api/library/facets", js)
        self.assertIn("/stats-policy", js)
        for asset_text in (html, css, js):
            self.assertNotIn("https://", asset_text)
            self.assertNotIn("http://", asset_text)


if __name__ == "__main__":
    unittest.main()
