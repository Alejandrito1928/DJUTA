"""Tests herméticos de Fase 4B.1: auto-etiquetado MusicBrainz/iTunes con mocks de red y fix de 'Otro'."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from src.analytics.genre_lookup import (
    LookupNetworkError,
    USER_AGENT,
    auto_tag_tracks_genres,
)
from src.analytics.genre_normalizer import map_external_tags_to_djuta_genres
from src.cli import _build_parser
from src.core.config import DjutaConfig, default_project_root
from src.core.db import check_db, get_connection, init_db
from src.web.app import create_app

PROJECT_ROOT = default_project_root()


class TestPhase4B1AutoGenres(unittest.TestCase):
    """Suite hermética de Fase 4B.1 sin peticiones HTTP reales."""

    def _seed_tracks_env(self, tmp_dir: Path) -> tuple[DjutaConfig, dict[str, int]]:
        db_path = tmp_dir / "djuta_phase4b1.db"
        media_root = tmp_dir / "library"
        covers_dir = tmp_dir / "covers"
        media_root.mkdir(parents=True, exist_ok=True)
        covers_dir.mkdir(parents=True, exist_ok=True)
        init_db(db_path)

        specs = [
            ("baile", "BAILE INoLVIDABLE", "Bad Bunny", "otro"),
            ("sola", "Track iTunes", "Artista Tropical", "otro"),
            ("timeout", "Track Offline", "Artista Red", None),
            ("manual", "Track Manual", "Artista Pop", None),
        ]

        track_ids: dict[str, int] = {}
        con = get_connection(db_path)
        try:
            with con:
                for idx, (key, title, artist, legacy_macro) in enumerate(specs, start=1):
                    cur_ar = con.execute(
                        "INSERT INTO artists (canonical_name) VALUES (?);",
                        (artist,),
                    )
                    ar_id = int(cur_ar.lastrowid)
                    cur_tr = con.execute(
                        """
                        INSERT INTO tracks (canonical_title, duration_ms_canonical, macro_genre_slug, media_kind)
                        VALUES (?, 180000, ?, 'music');
                        """,
                        (title, legacy_macro),
                    )
                    tid = int(cur_tr.lastrowid)
                    track_ids[key] = tid

                    con.execute(
                        "INSERT INTO track_artists (track_id, artist_id, artist_role, billing_order) VALUES (?, ?, 'primary', 1);",
                        (tid, ar_id),
                    )
                    con.execute(
                        """
                        INSERT INTO audio_files (
                            track_id, storage_tier, relative_posix_path, file_xxhash64,
                            file_size_bytes, codec, sample_rate_hz, channels, duration_ms, is_available
                        )
                        VALUES (?, 'flac_archive', ?, ?, 65536, 'flac', 44100, 2, 180000, 1);
                        """,
                        (tid, f"flac_archive/fixture_{idx}.flac", f"xxh_4b1_{idx}"),
                    )

                # Asignar manualmente 'Pop' a track_manual para probar comportamiento no destructivo
                pop_id = int(
                    con.execute("SELECT genre_id FROM genres WHERE genre_slug = 'pop';").fetchone()[0]
                )
                con.execute(
                    "INSERT INTO track_genres (track_id, genre_id) VALUES (?, ?);",
                    (track_ids["manual"], pop_id),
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

    def test_1_external_tag_mapping_musicbrainz_multigenre_and_rate_limit(self) -> None:
        mapped = map_external_tags_to_djuta_genres(
            ["salsa dura", "urbano latino", "contemporary r&b", "baile funk", "j-pop", "synthpop", "bolero", "latin pop", "other"]
        )
        self.assertEqual(
            mapped,
            ["Salsa", "Reguetón", "Latin R&B", "Funk Brasileño", "Anime / OST", "Electrónica", "Clásicos", "Pop"],
        )

        with tempfile.TemporaryDirectory() as tmp:
            cfg, ids = self._seed_tracks_env(Path(tmp))
            sleep_calls: list[float] = []
            seen_headers: list[dict[str, str] | None] = []

            def fake_http(url: str, *, headers=None, timeout_s=7.0):
                seen_headers.append(headers)
                if "musicbrainz.org/ws/2/recording/" in url:
                    if "BAILE" in url:
                        return {
                            "recordings": [
                                {
                                    "title": "BAILE INoLVIDABLE",
                                    "score": 100,
                                    "artist-credit": [{"name": "Bad Bunny"}],
                                    "tags": [
                                        {"name": "salsa", "count": 12},
                                        {"name": "reggaeton", "count": 9},
                                        {"name": "otro", "count": 4},
                                    ],
                                }
                            ]
                        }
                    if "Track+Manual" in url:
                        return {
                            "recordings": [
                                {
                                    "title": "Track Manual",
                                    "score": 98,
                                    "artist-credit": [{"name": "Artista Pop"}],
                                    "tags": [{"name": "electronic", "count": 5}],
                                }
                            ]
                        }
                return {"recordings": [], "results": []}

            con = get_connection(cfg.db_path)
            try:
                res = auto_tag_tracks_genres(
                    con,
                    track_ids=[ids["baile"], ids["manual"]],
                    only_untagged=False,
                    http_get_json=fake_http,
                    sleep_fn=sleep_calls.append,
                )
                self.assertEqual(res["processed"], 2)
                self.assertEqual(res["tagged"], 2)
                self.assertEqual(res["network_errors"], 0)
                # Rate limiter aplicado entre peticiones consecutivas a MusicBrainz
                self.assertGreaterEqual(len(sleep_calls), 1)
                self.assertTrue(all(h and h.get("User-Agent") == USER_AGENT for h in seen_headers))

                by_tid = {item["track_id"]: item for item in res["updated_tracks"]}
                self.assertEqual(by_tid[ids["baile"]]["source"], "musicbrainz")
                self.assertEqual(set(by_tid[ids["baile"]]["genres"]), {"Reguetón", "Salsa"})
                # Pista con 'Pop' manual conserva 'Pop' y añade 'Electrónica' sin borrar nada
                self.assertEqual(set(by_tid[ids["manual"]]["genres"]), {"Pop", "Electrónica"})
            finally:
                con.close()

    def test_2_itunes_fallback_and_network_error_tolerance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg, ids = self._seed_tracks_env(Path(tmp))

            def fake_http(url: str, *, headers=None, timeout_s=7.0):
                if "Track+Offline" in url:
                    raise LookupNetworkError("Timeout simulado")
                if "musicbrainz.org" in url:
                    # MusicBrainz sin etiquetas útiles para forzar fallback a iTunes
                    return {"recordings": [{"title": "Track iTunes", "score": 90, "tags": []}]}
                if "itunes.apple.com/search" in url:
                    return {
                        "results": [
                            {
                                "trackName": "Track iTunes",
                                "artistName": "Artista Tropical",
                                "primaryGenreName": "Música tropical",
                            }
                        ]
                    }
                return {}

            con = get_connection(cfg.db_path)
            try:
                res = auto_tag_tracks_genres(
                    con,
                    track_ids=[ids["timeout"], ids["sola"]],
                    only_untagged=True,
                    http_get_json=fake_http,
                    sleep_fn=lambda _: None,
                )
                self.assertEqual(res["processed"], 2)
                self.assertEqual(res["tagged"], 1)
                self.assertEqual(res["network_errors"], 1)
                self.assertEqual(res["skipped_no_match"], 0)

                upd = res["updated_tracks"][0]
                self.assertEqual(upd["track_id"], ids["sola"])
                self.assertEqual(upd["source"], "itunes")
                self.assertEqual(upd["genres"], ["Salsa"])
            finally:
                con.close()

    def test_3_api_endpoint_cli_and_no_otro_fallback(self) -> None:
        parser = _build_parser()
        cli_args = parser.parse_args(["auto-tag-genres", "--only-untagged", "--limit", "10"])
        self.assertEqual(cli_args.command, "auto-tag-genres")
        self.assertTrue(cli_args.only_untagged)
        self.assertEqual(cli_args.limit, 10)

        with tempfile.TemporaryDirectory() as tmp:
            cfg, ids = self._seed_tracks_env(Path(tmp))

            # Al arrancar create_app(init_database=True), el legado 'otro' en pistas sin género se limpia
            app = create_app(cfg, init_database=True)

            def fake_http(url: str, *, headers=None, timeout_s=7.0):
                if "musicbrainz.org" in url and "BAILE" in url:
                    return {
                        "recordings": [
                            {
                                "title": "BAILE INoLVIDABLE",
                                "score": 100,
                                "artist-credit": [{"name": "Bad Bunny"}],
                                "tags": [
                                    {"name": "salsa", "count": 10},
                                    {"name": "reggaeton", "count": 8},
                                ],
                            }
                        ]
                    }
                if "musicbrainz.org" in url and "Track+Offline" in url:
                    raise LookupNetworkError("Sin conexión simulada")
                if "itunes.apple.com/search" in url and "Track+Offline" in url:
                    raise LookupNetworkError("Sin conexión simulada")
                if "itunes.apple.com/search" in url and "Artista+Tropical" in url:
                    return {
                        "results": [
                            {
                                "trackName": "Track iTunes",
                                "artistName": "Artista Tropical",
                                "primaryGenreName": "Urbano latino",
                            }
                        ]
                    }
                return {"recordings": [], "results": []}

            with TestClient(app) as client:
                # Antes de auto-etiquetar, ninguna pista sin género debe devolver "Otro"
                before_tracks = {t["track_id"]: t for t in client.get("/api/tracks").json()["items"]}
                self.assertIsNone(before_tracks[ids["baile"]]["macro_genre_name"])
                self.assertIsNone(before_tracks[ids["baile"]]["macro_genre_slug"])
                self.assertEqual(before_tracks[ids["baile"]]["genres"], [])

                with patch("src.analytics.genre_lookup.default_http_get_json", side_effect=fake_http), patch(
                    "src.analytics.genre_lookup.time.sleep", return_value=None
                ):
                    resp = client.post(
                        "/api/library/auto-tag-genres",
                        json={"only_untagged": True},
                    )
                self.assertEqual(resp.status_code, 200)
                payload = resp.json()
                self.assertEqual(payload["processed"], 3)  # manual ya tenía 'Pop', no entra en only_untagged
                self.assertEqual(payload["tagged"], 2)
                self.assertEqual(payload["network_errors"], 1)

                baile_after = client.get(f"/api/tracks/{ids['baile']}").json()
                self.assertEqual(set(baile_after["genres"]), {"Reguetón", "Salsa"})
                self.assertNotEqual(baile_after["macro_genre_name"], "Otro")

                sola_after = client.get(f"/api/tracks/{ids['sola']}").json()
                self.assertEqual(sola_after["genres"], ["Reguetón"])

            report = check_db(cfg.db_path)
            self.assertTrue(report["ok"], msg=report)
            self.assertEqual(report["fk_error_count"], 0)
            self.assertEqual(report["non_strict_tables"], [])

    def test_4_frontend_autotag_buttons_and_no_otro_pill(self) -> None:
        html = (PROJECT_ROOT / "src" / "web" / "static" / "index.html").read_text(encoding="utf-8")
        css = (PROJECT_ROOT / "src" / "web" / "static" / "styles.css").read_text(encoding="utf-8")
        js = (PROJECT_ROOT / "src" / "web" / "static" / "app.js").read_text(encoding="utf-8")

        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin)
        proc = subprocess.run(
            [node_bin, "--check", str(PROJECT_ROOT / "src" / "web" / "static" / "app.js")],
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr.decode("utf-8", errors="replace"))

        self.assertIn('id="btn-auto-tag-library"', html)
        self.assertIn('id="btn-auto-tag-settings"', html)
        self.assertIn("/api/library/auto-tag-genres", js)
        self.assertIn("runAutoTagGenres", js)
        self.assertNotIn("backdrop-filter", css)
        self.assertNotIn("blur(", css)
        for asset in (html, css, js):
            self.assertNotIn("http://", asset)
            self.assertNotIn("https://", asset)


if __name__ == "__main__":
    unittest.main()
