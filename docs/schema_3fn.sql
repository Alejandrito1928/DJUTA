-- ============================================================================
-- PROYECTO: DJUTA — Plataforma Musical Personal Local-First
-- ARCHIVO:  docs/schema_3fn.sql
-- MOTOR:    SQLite >= 3.37 (Modo STRICT + WAL + Foreign Keys)
-- DISEÑO:   Tercera Forma Normal (3FN) estricta + Vistas analíticas Wrapped
-- ============================================================================
-- Reglas de portabilidad y 3FN aplicadas:
--   1. Tablas STRICT: solo tipos explícitos INTEGER, REAL, TEXT, BLOB.
--   2. Cero rutas absolutas de SO: toda ruta es POSIX relativa a MEDIA_ROOT.
--   3. Separación Obra Canónica (tracks) vs Ediciones (albums/album_tracks)
--      vs Identificadores Externos (track_external_ids) vs Archivos (audio_files).
--   4. Sin grupos repetitivos ni listas CSV: relaciones N:M explícitas.
--   5. Sin dependencias transitivas: métricas derivadas (WER vocal, porcentaje
--      escuchado, compatibilidad Camelot, elegibilidad Wrapped) se calculan en
--      vistas SQL deterministas sobre datos atómicos.
-- ============================================================================

PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA temp_store = MEMORY;

-- ============================================================================
-- 1. CATÁLOGO DE REFERENCIA ARMÓNICA (SISTEMA CAMELOT)
-- ============================================================================

CREATE TABLE IF NOT EXISTS camelot_keys (
    camelot_code        TEXT PRIMARY KEY,               -- '1A'..'12A', '1B'..'12B'
    wheel_number        INTEGER NOT NULL CHECK (wheel_number BETWEEN 1 AND 12),
    wheel_letter        TEXT NOT NULL CHECK (wheel_letter IN ('A', 'B')),
    musical_key_name    TEXT NOT NULL UNIQUE,           -- Ej: 'A minor', 'C major'
    pitch_class         INTEGER NOT NULL CHECK (pitch_class BETWEEN 0 AND 11),
    tonality_mode       TEXT NOT NULL CHECK (tonality_mode IN ('minor', 'major'))
) STRICT;

-- Semilla estática de las 24 claves de la rueda Camelot
INSERT OR IGNORE INTO camelot_keys (camelot_code, wheel_number, wheel_letter, musical_key_name, pitch_class, tonality_mode) VALUES
    ('1A',  1,  'A', 'G# minor', 8,  'minor'), ('1B',  1,  'B', 'B major',  11, 'major'),
    ('2A',  2,  'A', 'D# minor', 3,  'minor'), ('2B',  2,  'B', 'F# major', 6,  'major'),
    ('3A',  3,  'A', 'A# minor', 10, 'minor'), ('3B',  3,  'B', 'C# major', 1,  'major'),
    ('4A',  4,  'A', 'F minor',  5,  'minor'), ('4B',  4,  'B', 'G# major', 8,  'major'),
    ('5A',  5,  'A', 'C minor',  0,  'minor'), ('5B',  5,  'B', 'D# major', 3,  'major'),
    ('6A',  6,  'A', 'G minor',  7,  'minor'), ('6B',  6,  'B', 'A# major', 10, 'major'),
    ('7A',  7,  'A', 'D minor',  2,  'minor'), ('7B',  7,  'B', 'F major',  5,  'major'),
    ('8A',  8,  'A', 'A minor',  9,  'minor'), ('8B',  8,  'B', 'C major',  0,  'major'),
    ('9A',  9,  'A', 'E minor',  4,  'minor'), ('9B',  9,  'B', 'G major',  7,  'major'),
    ('10A', 10, 'A', 'B minor',  11, 'minor'), ('10B', 10, 'B', 'D major',  2,  'major'),
    ('11A', 11, 'A', 'F# minor', 6,  'minor'), ('11B', 11, 'B', 'A major',  9,  'major'),
    ('12A', 12, 'A', 'C# minor', 1,  'minor'), ('12B', 12, 'B', 'E major',  4,  'major');

-- ============================================================================
-- 2. NÚCLEO DEL CATÁLOGO MUSICAL CANÓNICO (3FN)
-- ============================================================================

-- Carátulas deduplicadas por SHA-256 con paleta HSL segura (WCAG AA/AAA) para UI oscura
CREATE TABLE IF NOT EXISTS cover_artworks (
    cover_hash              TEXT PRIMARY KEY,
    thumb_rel_path          TEXT NOT NULL UNIQUE,       -- Ej: 'data/covers/<sha256>.webp' (POSIX)
    width_px                INTEGER NOT NULL CHECK (width_px > 0),
    height_px               INTEGER NOT NULL CHECK (height_px > 0),
    dominant_hex            TEXT NOT NULL CHECK (length(dominant_hex) = 7 AND substr(dominant_hex, 1, 1) = '#'),
    accent_hex              TEXT NOT NULL CHECK (length(accent_hex) = 7 AND substr(accent_hex, 1, 1) = '#'),
    bg_dark_hex             TEXT NOT NULL CHECK (length(bg_dark_hex) = 7 AND substr(bg_dark_hex, 1, 1) = '#'),
    text_contrast_hex       TEXT NOT NULL CHECK (length(text_contrast_hex) = 7 AND substr(text_contrast_hex, 1, 1) = '#'),
    created_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

-- Catálogo normalizado y editable de macro-géneros (sin destruir el género crudo)
CREATE TABLE IF NOT EXISTS macro_genres (
    macro_genre_slug        TEXT PRIMARY KEY,
    display_name            TEXT NOT NULL UNIQUE,
    is_study_background     INTEGER NOT NULL DEFAULT 0 CHECK (is_study_background IN (0, 1)),
    sort_order              INTEGER NOT NULL DEFAULT 100,
    created_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

INSERT OR IGNORE INTO macro_genres (macro_genre_slug, display_name, is_study_background, sort_order) VALUES
    ('reggaeton_urbano',   'Reggaetón y Urbano',   0, 10),
    ('salsa_latina',       'Salsa y Latina',       0, 20),
    ('funk_br',            'Funk Brasileño',       0, 30),
    ('rnb_soul',           'R&B y Soul',           0, 40),
    ('pop_clasico',        'Pop y Clásicos',       0, 50),
    ('jpop_citypop',       'J-Pop y City Pop',     0, 60),
    ('electronica',        'Electrónica',          0, 70),
    ('piano_estudio',      'Piano de Estudio',     1, 80),
    ('instrumental_fondo', 'Instrumental y Fondo', 1, 85),
    ('otro',               'Otro',                 0, 99);

CREATE TABLE IF NOT EXISTS artists (
    artist_id               INTEGER PRIMARY KEY,
    canonical_name          TEXT NOT NULL,
    sort_name               TEXT,
    country_code            TEXT CHECK (country_code IS NULL OR length(country_code) = 2),
    is_podcast_show         INTEGER NOT NULL DEFAULT 0 CHECK (is_podcast_show IN (0, 1)),
    exclude_from_wrapped    INTEGER NOT NULL DEFAULT 0 CHECK (exclude_from_wrapped IN (0, 1)),
    created_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

CREATE TABLE IF NOT EXISTS albums (
    album_id                INTEGER PRIMARY KEY,
    album_title             TEXT NOT NULL,
    primary_artist_id       INTEGER REFERENCES artists(artist_id) ON DELETE SET NULL,
    album_type              TEXT NOT NULL DEFAULT 'album'
                            CHECK (album_type IN ('album', 'single', 'ep', 'compilation', 'soundtrack', 'podcast_series', 'unknown')),
    release_year            INTEGER CHECK (release_year IS NULL OR (release_year BETWEEN 1500 AND 2100)),
    release_date_iso        TEXT,                       -- 'YYYY-MM-DD' si está disponible
    cover_rel_path          TEXT,                       -- Ruta POSIX relativa de miniatura (legado/cache)
    cover_hash              TEXT REFERENCES cover_artworks(cover_hash) ON DELETE SET NULL,
    exclude_from_wrapped    INTEGER NOT NULL DEFAULT 0 CHECK (exclude_from_wrapped IN (0, 1)),
    created_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

-- Obra / grabación canónica: unifica reediciones, singles y archivos locales
CREATE TABLE IF NOT EXISTS tracks (
    track_id                INTEGER PRIMARY KEY,
    canonical_title         TEXT NOT NULL,
    original_release_year   INTEGER CHECK (original_release_year IS NULL OR (original_release_year BETWEEN 1500 AND 2100)),
    duration_ms_canonical   INTEGER CHECK (duration_ms_canonical IS NULL OR duration_ms_canonical > 0),
    language_code           TEXT,                       -- ISO 639-1 ('en', 'es', 'ja', 'inst'...)
    language                TEXT NOT NULL DEFAULT 'unknown'
                            CHECK (language IN ('es', 'en', 'pt', 'ja', 'it', 'fr', 'multi', 'instrumental', 'unknown')),
    cover_hash              TEXT REFERENCES cover_artworks(cover_hash) ON DELETE SET NULL,
    macro_genre_slug        TEXT REFERENCES macro_genres(macro_genre_slug) ON DELETE SET NULL,
    is_instrumental         INTEGER NOT NULL DEFAULT 0 CHECK (is_instrumental IN (0, 1)),
    is_explicit             INTEGER NOT NULL DEFAULT 0 CHECK (is_explicit IN (0, 1)),
    media_kind              TEXT NOT NULL DEFAULT 'music'
                            CHECK (media_kind IN ('music', 'podcast_episode', 'audiobook', 'ambient_noise')),
    exclude_from_wrapped    INTEGER NOT NULL DEFAULT 0 CHECK (exclude_from_wrapped IN (0, 1)),
    created_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

-- Relación N:M entre tracks y artistas (soporta duetos, feat., productores, compositores)
CREATE TABLE IF NOT EXISTS track_artists (
    track_id                INTEGER NOT NULL REFERENCES tracks(track_id) ON DELETE CASCADE,
    artist_id               INTEGER NOT NULL REFERENCES artists(artist_id) ON DELETE CASCADE,
    artist_role             TEXT NOT NULL DEFAULT 'primary'
                            CHECK (artist_role IN ('primary', 'featured', 'remixer', 'composer', 'producer', 'host')),
    billing_order           INTEGER NOT NULL DEFAULT 1 CHECK (billing_order >= 1),
    PRIMARY KEY (track_id, artist_id, artist_role)
) STRICT;

-- Relación N:M entre álbumes y tracks canónicos (single + álbum + deluxe apuntan al mismo track_id)
CREATE TABLE IF NOT EXISTS album_tracks (
    album_id                INTEGER NOT NULL REFERENCES albums(album_id) ON DELETE CASCADE,
    track_id                INTEGER NOT NULL REFERENCES tracks(track_id) ON DELETE CASCADE,
    disc_number             INTEGER NOT NULL DEFAULT 1 CHECK (disc_number >= 1),
    track_number            INTEGER NOT NULL DEFAULT 1 CHECK (track_number >= 1),
    PRIMARY KEY (album_id, disc_number, track_number)
) STRICT;

-- Identificadores externos mapeados al track canónico (múltiples URIs de Spotify -> 1 track_id)
CREATE TABLE IF NOT EXISTS track_external_ids (
    provider                TEXT NOT NULL
                            CHECK (provider IN ('spotify_uri', 'isrc', 'musicbrainz_recording', 'acoustid', 'pano_signature')),
    external_key            TEXT NOT NULL,
    track_id                INTEGER NOT NULL REFERENCES tracks(track_id) ON DELETE CASCADE,
    linked_at_utc           TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    PRIMARY KEY (provider, external_key)
) STRICT;

-- Géneros normalizados (evita texto duplicado y permite evolución de géneros en Wrapped)
CREATE TABLE IF NOT EXISTS genres (
    genre_id                INTEGER PRIMARY KEY,
    genre_slug              TEXT NOT NULL UNIQUE,       -- Ej: 'synthwave', 'indie-rock', 'classical-piano'
    genre_name              TEXT NOT NULL UNIQUE,
    parent_genre_id         INTEGER REFERENCES genres(genre_id) ON DELETE SET NULL,
    macro_genre_slug        TEXT REFERENCES macro_genres(macro_genre_slug) ON DELETE SET NULL
) STRICT;

INSERT OR IGNORE INTO genres (genre_slug, genre_name, macro_genre_slug) VALUES
    ('salsa',              'Salsa',                'salsa_latina'),
    ('regueton',           'Reguetón',             'reggaeton_urbano'),
    ('latin-randb',        'Latin R&B',            'rnb_soul'),
    ('randb-soul',         'R&B / Soul',           'rnb_soul'),
    ('hip-hop-rap',        'Hip-Hop / Rap',        'pop_clasico'),
    ('funk-brasileno',     'Funk Brasileño',       'funk_br'),
    ('pop',                'Pop',                  'pop_clasico'),
    ('clasicos',           'Clásicos',             'pop_clasico'),
    ('electronica',        'Electrónica',          'electronica'),
    ('anime-ost',          'Anime / OST',          'jpop_citypop'),
    ('instrumental-piano', 'Instrumental / Piano', 'piano_estudio'),
    ('indie-alternative',  'Indie / Alternative',  'pop_clasico');

CREATE TABLE IF NOT EXISTS liked_tracks (
    track_id                INTEGER PRIMARY KEY REFERENCES tracks(track_id) ON DELETE CASCADE,
    liked_at_utc            TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

CREATE TABLE IF NOT EXISTS artist_genres (
    artist_id               INTEGER NOT NULL REFERENCES artists(artist_id) ON DELETE CASCADE,
    genre_id                INTEGER NOT NULL REFERENCES genres(genre_id) ON DELETE CASCADE,
    weight                  REAL NOT NULL DEFAULT 1.0 CHECK (weight > 0.0 AND weight <= 1.0),
    PRIMARY KEY (artist_id, genre_id)
) STRICT;

CREATE TABLE IF NOT EXISTS track_genres (
    track_id                INTEGER NOT NULL REFERENCES tracks(track_id) ON DELETE CASCADE,
    genre_id                INTEGER NOT NULL REFERENCES genres(genre_id) ON DELETE CASCADE,
    PRIMARY KEY (track_id, genre_id)
) STRICT;

-- Caché local de consultas manuales opt-in a MusicBrainz (evita repetir peticiones de red)
CREATE TABLE IF NOT EXISTS musicbrainz_lookup_cache (
    query_hash              TEXT PRIMARY KEY,           -- SHA-256 de lower(artist) || '|' || lower(title)
    artist_query            TEXT NOT NULL,
    title_query             TEXT NOT NULL,
    mb_recording_id         TEXT,
    resolved_isrc           TEXT,
    resolved_release_year   INTEGER,
    raw_response_json       TEXT,
    queried_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

-- ============================================================================
-- 3. ARCHIVOS DE AUDIO LOCALES, CALIDAD, REPLAYGAIN/R128 Y AUTOEQ
-- ============================================================================

CREATE TABLE IF NOT EXISTS audio_files (
    audio_file_id           INTEGER PRIMARY KEY,
    track_id                INTEGER NOT NULL REFERENCES tracks(track_id) ON DELETE CASCADE,
    album_id                INTEGER REFERENCES albums(album_id) ON DELETE SET NULL,
    storage_tier            TEXT NOT NULL
                            CHECK (storage_tier IN ('opus_daily', 'flac_archive')),
    relative_posix_path     TEXT NOT NULL UNIQUE,       -- Ej: 'opus_daily/daft_punk/discovery/01_one_more_time.opus'
    file_xxhash64           TEXT NOT NULL,              -- Detecta renombres/movimientos sin perder vínculos
    file_size_bytes         INTEGER NOT NULL CHECK (file_size_bytes > 0),
    codec                   TEXT NOT NULL CHECK (codec IN ('opus', 'flac', 'mp3', 'aac', 'vorbis', 'wav')),
    bitrate_kbps            INTEGER CHECK (bitrate_kbps IS NULL OR bitrate_kbps > 0),
    sample_rate_hz          INTEGER NOT NULL CHECK (sample_rate_hz > 0),
    bit_depth               INTEGER CHECK (bit_depth IS NULL OR bit_depth IN (16, 24, 32)),
    channels                INTEGER NOT NULL DEFAULT 2 CHECK (channels >= 1),
    duration_ms             INTEGER NOT NULL CHECK (duration_ms > 0),
    is_true_lossless_source INTEGER NOT NULL DEFAULT 0 CHECK (is_true_lossless_source IN (0, 1)),
    derived_from_file_id    INTEGER REFERENCES audio_files(audio_file_id) ON DELETE SET NULL, -- Solo permitido si el padre es lossless
    r128_track_gain_db      REAL,                       -- RFC 7845 Opus (-23 LUFS ref); libmpv compensa +5 dB vs RG2
    replaygain_track_gain_db REAL,                      -- ReplayGain 2.0 (-18 LUFS ref) en FLAC/MP3/Vorbis
    replaygain_track_peak   REAL CHECK (replaygain_track_peak IS NULL OR replaygain_track_peak > 0.0),
    normalized_gain_db      REAL,                       -- Ganancia unificada a -18 LUFS (R128 + 5.0 dB en Opus; RG2 directo en FLAC/MP3)
    lufs_integrated         REAL,                       -- Sonoridad integrada ITU-R BS.1770-4 (LUFS)
    peak_db                 REAL,                       -- Pico máximo aproximado (dBFS)
    loudness_method         TEXT,                       -- Ej: 'lufs-18', 'r128_opus_plus_5db', 'replaygain_track'
    lrc_rel_posix_path      TEXT,                       -- Ruta POSIX relativa a MEDIA_ROOT del .lrc hermano si existe
    file_mtime_ns           INTEGER,                    -- Marca de tiempo en nanosegundos para escaneo incremental rápido
    is_available            INTEGER NOT NULL DEFAULT 1 CHECK (is_available IN (0, 1)),
    indexed_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

-- Perfiles de Ecualización Paramétrica (AutoEQ) por auricular
CREATE TABLE IF NOT EXISTS eq_profiles (
    profile_id              INTEGER PRIMARY KEY,
    profile_slug            TEXT NOT NULL UNIQUE,
    headphone_model         TEXT NOT NULL,              -- Ej: 'Samsung Galaxy Buds2 Pro', 'Sennheiser HD 560S'
    target_curve            TEXT NOT NULL DEFAULT 'Harman IE 2019 v2',
    preamp_db               REAL NOT NULL DEFAULT 0.0 CHECK (preamp_db BETWEEN -24.0 AND 12.0),
    is_active_pc            INTEGER NOT NULL DEFAULT 0 CHECK (is_active_pc IN (0, 1)),
    source_notes            TEXT,
    created_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

-- Bandas biquad normalizadas de cada perfil AutoEQ (3FN: sin arrays en texto)
CREATE TABLE IF NOT EXISTS eq_profile_bands (
    band_id                 INTEGER PRIMARY KEY,
    profile_id              INTEGER NOT NULL REFERENCES eq_profiles(profile_id) ON DELETE CASCADE,
    band_index              INTEGER NOT NULL CHECK (band_index BETWEEN 1 AND 32),
    filter_type             TEXT NOT NULL CHECK (filter_type IN ('PK', 'LSC', 'HSC', 'LPQ', 'HPQ')),
    freq_hz                 REAL NOT NULL CHECK (freq_hz >= 10.0 AND freq_hz <= 24000.0),
    gain_db                 REAL NOT NULL CHECK (gain_db BETWEEN -24.0 AND 24.0),
    q_factor                REAL NOT NULL CHECK (q_factor > 0.05 AND q_factor <= 30.0),
    UNIQUE (profile_id, band_index)
) STRICT;

-- ============================================================================
-- 4. ANÁLISIS MUSICAL LOCAL EN CPU (LIBROSA + CAMELOT)
-- ============================================================================

CREATE TABLE IF NOT EXISTS track_audio_features (
    track_id                INTEGER PRIMARY KEY REFERENCES tracks(track_id) ON DELETE CASCADE,
    analyzed_audio_file_id  INTEGER REFERENCES audio_files(audio_file_id) ON DELETE SET NULL,
    bpm                     REAL CHECK (bpm IS NULL OR (bpm BETWEEN 30.0 AND 300.0)),
    bpm_confidence          REAL CHECK (bpm_confidence IS NULL OR (bpm_confidence BETWEEN 0.0 AND 1.0)),
    camelot_code            TEXT REFERENCES camelot_keys(camelot_code) ON DELETE SET NULL,
    key_confidence          REAL CHECK (key_confidence IS NULL OR (key_confidence BETWEEN 0.0 AND 1.0)),
    rms_energy              REAL CHECK (rms_energy IS NULL OR rms_energy >= 0.0),
    energy_normalized       REAL CHECK (energy_normalized IS NULL OR (energy_normalized BETWEEN 0.0 AND 1.0)),
    dynamic_range_lu        REAL,
    spectral_centroid_hz    REAL,
    onset_strength_mean     REAL,
    analyzer_version        TEXT NOT NULL DEFAULT 'librosa-ks-v1',
    analyzed_at_utc         TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

-- ============================================================================
-- 5. DOMINIO DE LETRAS, SIGNIFICADO PERSONAL Y MAPA EMOCIONAL
-- ============================================================================

CREATE TABLE IF NOT EXISTS track_personal_mastery (
    track_id                    INTEGER PRIMARY KEY REFERENCES tracks(track_id) ON DELETE CASCADE,
    lyrics_known_pct            INTEGER NOT NULL DEFAULT 0
                                CHECK (lyrics_known_pct IN (0, 25, 50, 75, 100)),
    singing_habit               TEXT NOT NULL DEFAULT 'none'
                                CHECK (singing_habit IN ('none', 'hum_only', 'chorus_only', 'fragments', 'almost_all', 'full')),
    theme_summary               TEXT,                   -- De qué trata objetivamente la canción
    personal_meaning            TEXT,                   -- Historia/interpretación propia
    obsidian_export_slug        TEXT UNIQUE,            -- Nombre limpio de ficha en ./exports_obsidian/
    obsidian_last_exported_utc  TEXT,
    updated_at_utc              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

-- Etiquetas personales estructuradas (emociones, personas, recuerdos, contextos funcionales)
CREATE TABLE IF NOT EXISTS tags (
    tag_id                  INTEGER PRIMARY KEY,
    tag_slug                TEXT NOT NULL UNIQUE,
    tag_name                TEXT NOT NULL,
    tag_category            TEXT NOT NULL
                            CHECK (tag_category IN ('emotion', 'functional_use', 'memory', 'person', 'era', 'study_filter')),
    exclude_from_wrapped    INTEGER NOT NULL DEFAULT 0 CHECK (exclude_from_wrapped IN (0, 1)),
    color_hex               TEXT CHECK (color_hex IS NULL OR length(color_hex) = 7)
) STRICT;

CREATE TABLE IF NOT EXISTS track_tags (
    track_id                INTEGER NOT NULL REFERENCES tracks(track_id) ON DELETE CASCADE,
    tag_id                  INTEGER NOT NULL REFERENCES tags(tag_id) ON DELETE CASCADE,
    intensity               INTEGER NOT NULL DEFAULT 3 CHECK (intensity BETWEEN 1 AND 5),
    context_note            TEXT,
    created_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    PRIMARY KEY (track_id, tag_id)
) STRICT;

-- Letras completas y bloques sincronizados (.lrc) para karaoke y entrenador vocal
CREATE TABLE IF NOT EXISTS track_lyrics (
    lyrics_id               INTEGER PRIMARY KEY,
    track_id                INTEGER NOT NULL REFERENCES tracks(track_id) ON DELETE CASCADE,
    language_code           TEXT NOT NULL CHECK (language_code IN ('en', 'es', 'other')),
    is_synced_lrc           INTEGER NOT NULL DEFAULT 0 CHECK (is_synced_lrc IN (0, 1)),
    plain_lyrics            TEXT NOT NULL,
    raw_lrc_text            TEXT,
    lyrics_source           TEXT NOT NULL DEFAULT 'local_tag'
                            CHECK (lyrics_source IN ('local_tag', 'local_lrc_file', 'manual_entry')),
    updated_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    UNIQUE (track_id, language_code)
) STRICT;

-- Segmentos/estrofas de 10-30 s para entrenar pronunciación sin desalinear jiwer
CREATE TABLE IF NOT EXISTS lyric_segments (
    segment_id              INTEGER PRIMARY KEY,
    lyrics_id               INTEGER NOT NULL REFERENCES track_lyrics(lyrics_id) ON DELETE CASCADE,
    segment_index           INTEGER NOT NULL CHECK (segment_index >= 1),
    section_kind            TEXT NOT NULL DEFAULT 'verse'
                            CHECK (section_kind IN ('intro', 'verse', 'pre_chorus', 'chorus', 'bridge', 'rap_verse', 'outro', 'custom')),
    start_ms                INTEGER CHECK (start_ms IS NULL OR start_ms >= 0),
    end_ms                  INTEGER CHECK (end_ms IS NULL OR end_ms > start_ms),
    reference_text          TEXT NOT NULL,
    UNIQUE (lyrics_id, segment_index)
) STRICT;

-- ============================================================================
-- 6. DISPOSITIVOS, LOTES DE IMPORTACIÓN, PLAYLISTS Y EXCLUSIONES WRAPPED
-- ============================================================================

CREATE TABLE IF NOT EXISTS devices (
    device_id               INTEGER PRIMARY KEY,
    device_slug             TEXT NOT NULL UNIQUE,       -- Ej: 'laptop-ryzen7-win11', 'samsung-galaxy', 'minipc-linux'
    device_name             TEXT NOT NULL,
    platform                TEXT NOT NULL CHECK (platform IN ('windows', 'linux', 'android', 'web_pwa', 'spotify_legacy', 'other')),
    device_kind             TEXT NOT NULL CHECK (device_kind IN ('laptop', 'desktop_minipc', 'mobile', 'tablet', 'unknown')),
    created_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

CREATE TABLE IF NOT EXISTS import_batches (
    batch_id                INTEGER PRIMARY KEY,
    source_kind             TEXT NOT NULL
                            CHECK (source_kind IN ('spotify_extended_history', 'spotify_account_data', 'pano_scrobbler', 'synthetic_seed', 'local_scan')),
    source_filename         TEXT NOT NULL,
    file_sha256             TEXT NOT NULL UNIQUE,       -- Impide importar el mismo archivo dos veces
    rows_read               INTEGER NOT NULL DEFAULT 0 CHECK (rows_read >= 0),
    rows_inserted           INTEGER NOT NULL DEFAULT 0 CHECK (rows_inserted >= 0),
    rows_deduplicated       INTEGER NOT NULL DEFAULT 0 CHECK (rows_deduplicated >= 0),
    imported_at_utc         TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

CREATE TABLE IF NOT EXISTS playlists (
    playlist_id             INTEGER PRIMARY KEY,
    playlist_name           TEXT NOT NULL,
    description             TEXT,
    origin_kind             TEXT NOT NULL DEFAULT 'djuta'
                            CHECK (origin_kind IN ('djuta', 'spotify_imported', 'smart_rule', 'mobile_m3u8')),
    default_listening_mode  TEXT NOT NULL DEFAULT 'normal'
                            CHECK (default_listening_mode IN ('normal', 'study_bg', 'sleep', 'vocal_practice')),
    exclude_from_wrapped    INTEGER NOT NULL DEFAULT 0 CHECK (exclude_from_wrapped IN (0, 1)),
    created_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

CREATE TABLE IF NOT EXISTS playlist_tracks (
    playlist_id             INTEGER NOT NULL REFERENCES playlists(playlist_id) ON DELETE CASCADE,
    position_index          INTEGER NOT NULL CHECK (position_index >= 1),
    track_id                INTEGER NOT NULL REFERENCES tracks(track_id) ON DELETE CASCADE,
    added_at_utc            TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    PRIMARY KEY (playlist_id, position_index)
) STRICT;

-- Reglas declarativas para clasificar automáticamente ruido blanco / piano de estudio al importar
CREATE TABLE IF NOT EXISTS wrapped_exclusion_rules (
    rule_id                 INTEGER PRIMARY KEY,
    rule_name               TEXT NOT NULL UNIQUE,
    match_target            TEXT NOT NULL
                            CHECK (match_target IN ('artist_name', 'album_title', 'track_title', 'playlist_name', 'folder_prefix')),
    match_operator          TEXT NOT NULL DEFAULT 'contains_ci'
                            CHECK (match_operator IN ('equals_ci', 'contains_ci', 'starts_with_ci', 'glob')),
    match_pattern           TEXT NOT NULL,              -- Ej: 'lofi girl', 'white noise', 'study piano'
    assign_listening_mode   TEXT NOT NULL DEFAULT 'study_bg'
                            CHECK (assign_listening_mode IN ('study_bg', 'sleep')),
    is_enabled              INTEGER NOT NULL DEFAULT 1 CHECK (is_enabled IN (0, 1)),
    created_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

-- ============================================================================
-- 7. HISTORIAL MAESTRO DE REPRODUCCIÓN (PLAY_EVENTS)
-- ============================================================================

CREATE TABLE IF NOT EXISTS play_events (
    event_id                    INTEGER PRIMARY KEY,
    track_id                    INTEGER NOT NULL REFERENCES tracks(track_id) ON DELETE RESTRICT,
    audio_file_id               INTEGER REFERENCES audio_files(audio_file_id) ON DELETE SET NULL,
    device_id                   INTEGER NOT NULL REFERENCES devices(device_id) ON DELETE RESTRICT,
    playlist_id                 INTEGER REFERENCES playlists(playlist_id) ON DELETE SET NULL,
    import_batch_id             INTEGER REFERENCES import_batches(batch_id) ON DELETE SET NULL,
    played_at_utc               TEXT NOT NULL,          -- ISO-8601 UTC: '2026-11-15T21:34:12Z'
    local_tz_offset_min         INTEGER NOT NULL DEFAULT 60
                                CHECK (local_tz_offset_min BETWEEN -720 AND 840),
    ms_played                   INTEGER NOT NULL CHECK (ms_played >= 0),
    track_duration_ms_snapshot  INTEGER CHECK (track_duration_ms_snapshot IS NULL OR track_duration_ms_snapshot > 0),
    listening_mode              TEXT NOT NULL DEFAULT 'normal'
                                CHECK (listening_mode IN ('normal', 'study_bg', 'sleep', 'vocal_practice')),
    telemetry_source            TEXT NOT NULL
                                CHECK (telemetry_source IN ('djuta_pc', 'djuta_pwa', 'spotify_extended', 'spotify_account', 'pano_scrobbler')),
    reason_start                TEXT,                   -- Ej: 'trackdone', 'clickrow', 'fwdbtn', 'appload'
    reason_end                  TEXT,                   -- Ej: 'trackdone', 'fwdbtn', 'backbtn', 'endplay', 'logout'
    is_skipped                  INTEGER NOT NULL DEFAULT 0 CHECK (is_skipped IN (0, 1)),
    is_shuffle                  INTEGER NOT NULL DEFAULT 0 CHECK (is_shuffle IN (0, 1)),
    is_offline                  INTEGER NOT NULL DEFAULT 1 CHECK (is_offline IN (0, 1)),
    wrapped_override            INTEGER CHECK (wrapped_override IS NULL OR wrapped_override IN (0, 1)), -- NULL=auto, 1=forzar incluir, 0=forzar excluir
    dedup_signature             TEXT NOT NULL UNIQUE    -- Hash determinista (played_at_utc + track_id + ms_played + source)
) STRICT;

-- Perfiles históricos oficiales exportados por Spotify Account Data (referencia/auditoría)
CREATE TABLE IF NOT EXISTS spotify_legacy_snapshots (
    legacy_id               INTEGER PRIMARY KEY,
    batch_id                INTEGER REFERENCES import_batches(batch_id) ON DELETE SET NULL,
    snapshot_kind           TEXT NOT NULL CHECK (snapshot_kind IN ('wrapped_official', 'taste_profile', 'marquee', 'library_state')),
    reference_year          INTEGER,
    raw_payload_json        TEXT NOT NULL,
    imported_at_utc         TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

-- ============================================================================
-- 8. ENTRENADOR VOCAL Y PRONUNCIACIÓN (FASTER-WHISPER + JIWER + QWEN3:8B)
-- ============================================================================

-- En 3FN: guardamos los contadores atómicos de edición Lévenshtein a nivel palabra;
-- WER y Accuracy se calculan sin redundancia en v_vocal_progress_summary.
CREATE TABLE IF NOT EXISTS vocal_takes (
    take_id                 INTEGER PRIMARY KEY,
    track_id                INTEGER NOT NULL REFERENCES tracks(track_id) ON DELETE CASCADE,
    segment_id              INTEGER REFERENCES lyric_segments(segment_id) ON DELETE SET NULL,
    recorded_at_utc         TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    practice_mode           TEXT NOT NULL
                            CHECK (practice_mode IN ('recited_rhythmic', 'sung_guided')),
    language_code           TEXT NOT NULL CHECK (language_code IN ('en', 'es')),
    whisper_model_tag       TEXT NOT NULL DEFAULT 'small-int8-cpu',
    take_duration_ms        INTEGER NOT NULL CHECK (take_duration_ms > 0),
    saved_opus_rel_path     TEXT,                       -- NULL si se borró el .wav temporal tras evaluar
    reference_text_used     TEXT NOT NULL,
    transcribed_text        TEXT NOT NULL,
    ref_word_count          INTEGER NOT NULL CHECK (ref_word_count > 0),
    substitutions_count     INTEGER NOT NULL DEFAULT 0 CHECK (substitutions_count >= 0),
    deletions_count         INTEGER NOT NULL DEFAULT 0 CHECK (deletions_count >= 0),
    insertions_count        INTEGER NOT NULL DEFAULT 0 CHECK (insertions_count >= 0),
    llm_model_tag           TEXT,                       -- Ej: 'qwen3:8b' (NULL si no se pidió consejo IA)
    llm_coaching_feedback   TEXT
) STRICT;

CREATE TABLE IF NOT EXISTS vocal_take_word_errors (
    word_error_id           INTEGER PRIMARY KEY,
    take_id                 INTEGER NOT NULL REFERENCES vocal_takes(take_id) ON DELETE CASCADE,
    word_index              INTEGER NOT NULL CHECK (word_index >= 0),
    error_kind              TEXT NOT NULL CHECK (error_kind IN ('substitution', 'deletion', 'insertion')),
    expected_token          TEXT,                       -- NULL cuando error_kind = 'insertion'
    heard_token             TEXT,                       -- NULL cuando error_kind = 'deletion'
    phonetic_tip            TEXT
) STRICT;

-- ============================================================================
-- 9. INSTANTÁNEAS EXPORTADAS DEL WRAPPED (HTML5 + NARRATIVA IA)
-- ============================================================================

CREATE TABLE IF NOT EXISTS wrapped_builds (
    build_id                INTEGER PRIMARY KEY,
    period_granularity      TEXT NOT NULL CHECK (period_granularity IN ('weekly', 'monthly', 'yearly', 'custom_range')),
    period_label            TEXT NOT NULL,              -- Ej: '2026', '2026-12', '2026-W49'
    range_start_utc         TEXT NOT NULL,
    range_end_utc           TEXT NOT NULL,
    included_study_bg       INTEGER NOT NULL DEFAULT 0 CHECK (included_study_bg IN (0, 1)),
    sql_metrics_json        TEXT NOT NULL,              -- Verdad matemática inmutable enviada al renderizador
    llm_model_tag           TEXT,                       -- NULL si se generó sin narrativa IA
    llm_narrative_json      TEXT,                       -- Textos/arquetipos redactados por qwen3:8b
    bundle_rel_path         TEXT NOT NULL,              -- Ej: 'wrapped_builds/2026/index.html'
    created_at_utc          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

-- ============================================================================
-- 9B. MIX STUDIO CORE (TRANSICIONES Y CACHÉ DE FORMAS DE ONDA)
-- ============================================================================

CREATE TABLE IF NOT EXISTS mix_transitions (
    id                      INTEGER PRIMARY KEY,
    from_track_id           INTEGER NOT NULL REFERENCES tracks(track_id) ON DELETE CASCADE,
    to_track_id             INTEGER NOT NULL REFERENCES tracks(track_id) ON DELETE CASCADE,
    out_point_sec           REAL NOT NULL DEFAULT 0.0 CHECK (out_point_sec >= 0.0),
    in_point_sec            REAL NOT NULL DEFAULT 0.0 CHECK (in_point_sec >= 0.0),
    crossfade_sec           REAL NOT NULL DEFAULT 8.0 CHECK (crossfade_sec >= 0.0 AND crossfade_sec <= 60.0),
    curve_type              TEXT NOT NULL DEFAULT 'equal_power'
                            CHECK (curve_type IN ('equal_power', 'linear', 'fast_cut')),
    overlap_bars            INTEGER NOT NULL DEFAULT 4 CHECK (overlap_bars IN (0, 2, 4, 8)),
    transition_preset       TEXT NOT NULL DEFAULT 'equal_power'
                            CHECK (transition_preset IN ('late_vocal_cut', 'equal_power', 'drop_swap', 'smooth_in', 'custom')),
    deck_a_curve_json       TEXT,
    deck_b_curve_json       TEXT,
    vocal_curve_a_json      TEXT,
    vocal_curve_b_json      TEXT,
    bass_swap               INTEGER NOT NULL DEFAULT 0 CHECK (bass_swap IN (0, 1)),
    bpm_sync                INTEGER NOT NULL DEFAULT 0 CHECK (bpm_sync IN (0, 1)),
    compatibility_score     REAL CHECK (compatibility_score IS NULL OR (compatibility_score >= 0.0 AND compatibility_score <= 100.0)),
    notes                   TEXT,
    created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

CREATE TABLE IF NOT EXISTS track_waveforms (
    track_id                INTEGER PRIMARY KEY REFERENCES tracks(track_id) ON DELETE CASCADE,
    peaks_json              TEXT NOT NULL,
    bins                    INTEGER NOT NULL CHECK (bins > 0),
    updated_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

CREATE TABLE IF NOT EXISTS mix_sets (
    set_id                  INTEGER PRIMARY KEY,
    name                    TEXT NOT NULL,
    notes                   TEXT,
    default_overlap_bars    INTEGER NOT NULL DEFAULT 4 CHECK (default_overlap_bars IN (0, 2, 4, 8)),
    default_preset          TEXT NOT NULL DEFAULT 'equal_power'
                            CHECK (default_preset IN ('late_vocal_cut', 'equal_power', 'drop_swap', 'smooth_in', 'custom')),
    default_bass_swap       INTEGER NOT NULL DEFAULT 0 CHECK (default_bass_swap IN (0, 1)),
    created_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

CREATE TABLE IF NOT EXISTS mix_set_items (
    item_id                 INTEGER PRIMARY KEY,
    set_id                  INTEGER NOT NULL REFERENCES mix_sets(set_id) ON DELETE CASCADE,
    position                INTEGER NOT NULL CHECK (position >= 1),
    track_id                INTEGER NOT NULL REFERENCES tracks(track_id) ON DELETE CASCADE,
    transition_id           INTEGER REFERENCES mix_transitions(id) ON DELETE SET NULL,
    out_point_sec           REAL CHECK (out_point_sec IS NULL OR out_point_sec >= 0.0),
    in_point_sec            REAL CHECK (in_point_sec IS NULL OR in_point_sec >= 0.0),
    crossfade_sec           REAL CHECK (crossfade_sec IS NULL OR (crossfade_sec >= 0.0 AND crossfade_sec <= 60.0)),
    overlap_bars            INTEGER CHECK (overlap_bars IS NULL OR overlap_bars IN (0, 2, 4, 8)),
    transition_preset       TEXT CHECK (transition_preset IS NULL OR transition_preset IN ('late_vocal_cut', 'equal_power', 'drop_swap', 'smooth_in', 'custom')),
    deck_a_curve_json       TEXT,
    deck_b_curve_json       TEXT,
    bass_swap               INTEGER CHECK (bass_swap IS NULL OR bass_swap IN (0, 1)),
    bpm_sync                INTEGER CHECK (bpm_sync IS NULL OR bpm_sync IN (0, 1)),
    UNIQUE (set_id, position)
) STRICT;

CREATE TABLE IF NOT EXISTS saved_transitions (
    transition_id           INTEGER PRIMARY KEY,
    from_track_id           INTEGER NOT NULL UNIQUE REFERENCES tracks(track_id) ON DELETE CASCADE,
    to_track_id             INTEGER NOT NULL REFERENCES tracks(track_id) ON DELETE CASCADE,
    out_sec                 REAL NOT NULL DEFAULT 0.0 CHECK (out_sec >= 0.0),
    in_sec                  REAL NOT NULL DEFAULT 0.0 CHECK (in_sec >= 0.0),
    bars                    INTEGER NOT NULL DEFAULT 4 CHECK (bars IN (0, 2, 4, 8)),
    volume_curve_a_json     TEXT,
    volume_curve_b_json     TEXT,
    vocal_curve_a_json      TEXT,
    vocal_curve_b_json      TEXT,
    bass_swap               INTEGER NOT NULL DEFAULT 0 CHECK (bass_swap IN (0, 1)),
    updated_at              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

-- ============================================================================
-- 10. ÍNDICES ESTRATÉGICOS PARA CONSULTAS ANALÍTICAS INSTANTÁNEAS (<50 ms)
-- ============================================================================

-- Índices compuestos para Wrapped y filtrado temporal/modo
CREATE INDEX IF NOT EXISTS idx_play_events_played_utc
    ON play_events (played_at_utc);

CREATE INDEX IF NOT EXISTS idx_play_events_mode_played_track
    ON play_events (listening_mode, played_at_utc, track_id);

CREATE INDEX IF NOT EXISTS idx_play_events_track_played
    ON play_events (track_id, played_at_utc);

CREATE INDEX IF NOT EXISTS idx_play_events_device_played
    ON play_events (device_id, played_at_utc);

-- Índices para joins del catálogo canónico
CREATE INDEX IF NOT EXISTS idx_track_artists_artist
    ON track_artists (artist_id, artist_role, track_id);

CREATE INDEX IF NOT EXISTS idx_album_tracks_track
    ON album_tracks (track_id, album_id);

CREATE INDEX IF NOT EXISTS idx_track_external_ids_track
    ON track_external_ids (track_id, provider);

CREATE INDEX IF NOT EXISTS idx_audio_files_track_tier
    ON audio_files (track_id, storage_tier);

CREATE INDEX IF NOT EXISTS idx_audio_files_available
    ON audio_files (is_available, storage_tier);

CREATE INDEX IF NOT EXISTS idx_audio_files_xxhash
    ON audio_files (file_xxhash64);

CREATE INDEX IF NOT EXISTS idx_tracks_macro_genre
    ON tracks (macro_genre_slug);

CREATE INDEX IF NOT EXISTS idx_tracks_language
    ON tracks (language);

CREATE INDEX IF NOT EXISTS idx_genres_macro_genre
    ON genres (macro_genre_slug);

CREATE INDEX IF NOT EXISTS idx_track_genres_genre
    ON track_genres (genre_id, track_id);

CREATE INDEX IF NOT EXISTS idx_liked_tracks_liked_at
    ON liked_tracks (liked_at_utc DESC);

CREATE INDEX IF NOT EXISTS idx_track_tags_tag
    ON track_tags (tag_id, track_id);

CREATE INDEX IF NOT EXISTS idx_vocal_takes_track_date
    ON vocal_takes (track_id, language_code, practice_mode, recorded_at_utc);

CREATE INDEX IF NOT EXISTS idx_mix_transitions_from_to
    ON mix_transitions (from_track_id, to_track_id);

CREATE INDEX IF NOT EXISTS idx_mix_transitions_updated
    ON mix_transitions (updated_at DESC, id DESC);

CREATE INDEX IF NOT EXISTS idx_mix_set_items_set_pos
    ON mix_set_items (set_id, position);

CREATE INDEX IF NOT EXISTS idx_mix_sets_updated
    ON mix_sets (updated_at DESC, set_id DESC);

CREATE INDEX IF NOT EXISTS idx_saved_transitions_updated
    ON saved_transitions (updated_at DESC, transition_id DESC);

CREATE INDEX IF NOT EXISTS idx_play_events_wrapped_cover
    ON play_events (
        listening_mode,
        played_at_utc,
        track_id,
        ms_played,
        is_skipped,
        reason_end,
        wrapped_override,
        playlist_id,
        local_tz_offset_min
    );

CREATE INDEX IF NOT EXISTS idx_play_events_wrapped_track
    ON play_events (
        track_id,
        listening_mode,
        wrapped_override,
        ms_played,
        is_skipped,
        reason_end,
        playlist_id
    );

CREATE INDEX IF NOT EXISTS idx_artists_exclude_wrapped
    ON artists (exclude_from_wrapped);

CREATE INDEX IF NOT EXISTS idx_tracks_exclude_wrapped
    ON tracks (exclude_from_wrapped, media_kind);

CREATE INDEX IF NOT EXISTS idx_audio_files_available_album
    ON audio_files (is_available, album_id, track_id);

-- ============================================================================
-- 11. VISTAS SQL DETERMINISTAS (WRAPPED + MÉTRICAS ESTILO MATCHY + VOCAL)
-- ============================================================================

-- ----------------------------------------------------------------------------
-- VISTA 1: v_play_events_enriched
-- Resuelve hora local real, año efectivo de lanzamiento, artista/álbum primario,
-- detección de "rage skip" (<15 s con salto manual) y elegibilidad en Wrapped
-- aplicando la cascada completa de exclusiones (override > modo > track > artista > álbum > playlist > tag).
-- ----------------------------------------------------------------------------
CREATE VIEW IF NOT EXISTS v_play_events_enriched AS
WITH primary_artist_per_track AS (
    SELECT
        ta.track_id,
        ta.artist_id,
        ar.canonical_name AS primary_artist_name,
        ar.exclude_from_wrapped AS artist_excluded
    FROM track_artists ta
    JOIN artists ar ON ar.artist_id = ta.artist_id
    WHERE ta.artist_role = 'primary'
      AND ta.billing_order = (
          SELECT MIN(ta2.billing_order)
          FROM track_artists ta2
          WHERE ta2.track_id = ta.track_id
            AND ta2.artist_role = 'primary'
      )
),
canonical_album_per_track AS (
    SELECT
        at1.track_id,
        al.album_id,
        al.album_title,
        al.release_year AS album_release_year,
        al.exclude_from_wrapped AS album_excluded
    FROM album_tracks at1
    JOIN albums al ON al.album_id = at1.album_id
    WHERE al.album_id = (
        SELECT at2.album_id
        FROM album_tracks at2
        JOIN albums al2 ON al2.album_id = at2.album_id
        WHERE at2.track_id = at1.track_id
        ORDER BY
            CASE al2.album_type
                WHEN 'album' THEN 1
                WHEN 'ep' THEN 2
                WHEN 'single' THEN 3
                ELSE 4
            END,
            COALESCE(al2.release_year, 9999) ASC,
            al2.album_id ASC
        LIMIT 1
    )
)
SELECT
    pe.event_id,
    pe.track_id,
    t.canonical_title AS track_title,
    t.media_kind,
    pa.artist_id AS primary_artist_id,
    COALESCE(pa.primary_artist_name, 'Unknown Artist') AS primary_artist_name,
    ca.album_id AS canonical_album_id,
    ca.album_title AS canonical_album_title,
    COALESCE(t.original_release_year, ca.album_release_year) AS effective_release_year,
    pe.device_id,
    pe.playlist_id,
    pe.played_at_utc,
    datetime(pe.played_at_utc, printf('%+d minutes', pe.local_tz_offset_min)) AS played_at_local,
    strftime('%Y', datetime(pe.played_at_utc, printf('%+d minutes', pe.local_tz_offset_min))) AS local_year,
    strftime('%Y-%m', datetime(pe.played_at_utc, printf('%+d minutes', pe.local_tz_offset_min))) AS local_year_month,
    CAST(strftime('%w', datetime(pe.played_at_utc, printf('%+d minutes', pe.local_tz_offset_min))) AS INTEGER) AS local_weekday_0sun,
    CAST(strftime('%H', datetime(pe.played_at_utc, printf('%+d minutes', pe.local_tz_offset_min))) AS INTEGER) AS local_hour_24,
    pe.ms_played,
    ROUND(pe.ms_played / 60000.0, 4) AS minutes_played,
    COALESCE(pe.track_duration_ms_snapshot, t.duration_ms_canonical) AS effective_duration_ms,
    CASE
        WHEN COALESCE(pe.track_duration_ms_snapshot, t.duration_ms_canonical) > 0
        THEN ROUND((pe.ms_played * 100.0) / COALESCE(pe.track_duration_ms_snapshot, t.duration_ms_canonical), 2)
        ELSE NULL
    END AS completion_pct,
    pe.listening_mode,
    pe.telemetry_source,
    pe.is_skipped,
    -- Escucha cualificada estándar (>= 30 segundos reales)
    CASE WHEN pe.ms_played >= 30000 THEN 1 ELSE 0 END AS is_qualified_play,
    -- Rage skip estilo Matchy: salto antes de 15 segundos
    CASE
        WHEN pe.ms_played < 15000
         AND (pe.is_skipped = 1 OR pe.reason_end IN ('fwdbtn', 'clickrow'))
        THEN 1
        ELSE 0
    END AS is_rage_skip,
    -- Elegibilidad final para Wrapped oficial (1 = entra en Wrapped, 0 = estudio/sueño/excluido)
    CASE
        WHEN pe.wrapped_override IS NOT NULL THEN pe.wrapped_override
        WHEN pe.listening_mode != 'normal' THEN 0
        WHEN t.media_kind = 'ambient_noise' THEN 0
        WHEN t.exclude_from_wrapped = 1 THEN 0
        WHEN COALESCE(pa.artist_excluded, 0) = 1 THEN 0
        WHEN COALESCE(ca.album_excluded, 0) = 1 THEN 0
        WHEN EXISTS (
            SELECT 1 FROM playlists pl
            WHERE pl.playlist_id = pe.playlist_id
              AND pl.exclude_from_wrapped = 1
        ) THEN 0
        WHEN EXISTS (
            SELECT 1 FROM track_tags tt
            JOIN tags tg ON tg.tag_id = tt.tag_id
            WHERE tt.track_id = pe.track_id
              AND tg.exclude_from_wrapped = 1
        ) THEN 0
        ELSE 1
    END AS include_in_wrapped
FROM play_events pe
JOIN tracks t ON t.track_id = pe.track_id
LEFT JOIN primary_artist_per_track pa ON pa.track_id = pe.track_id
LEFT JOIN canonical_album_per_track ca ON ca.track_id = pe.track_id;

-- ----------------------------------------------------------------------------
-- VISTA 2: v_wrapped_monthly_summary
-- Resumen mensual determinista: separa horas reales del Wrapped vs horas de
-- estudio/sueño, pistas/artistas/álbumes/pódcasts únicos, Edad Musical ponderada
-- por tiempo real de escucha y tasa de rage skips.
-- ----------------------------------------------------------------------------
CREATE VIEW IF NOT EXISTS v_wrapped_monthly_summary AS
SELECT
    e.local_year,
    e.local_year_month,
    -- Tiempo limpio Wrapped (normal + no excluido)
    ROUND(SUM(CASE WHEN e.include_in_wrapped = 1 AND e.media_kind = 'music' THEN e.ms_played ELSE 0 END) / 60000.0, 2) AS wrapped_music_minutes,
    ROUND(SUM(CASE WHEN e.include_in_wrapped = 1 AND e.media_kind = 'music' THEN e.ms_played ELSE 0 END) / 3600000.0, 2) AS wrapped_music_hours,
    -- Tiempo paralelo de estudio / sueño / música excluida (auditable aparte)
    ROUND(SUM(CASE WHEN e.include_in_wrapped = 0 THEN e.ms_played ELSE 0 END) / 3600000.0, 2) AS excluded_study_sleep_hours,
    -- Contadores cualificados (>= 30s, música incluida en Wrapped)
    SUM(CASE WHEN e.include_in_wrapped = 1 AND e.media_kind = 'music' AND e.is_qualified_play = 1 THEN 1 ELSE 0 END) AS qualified_music_plays,
    COUNT(DISTINCT CASE WHEN e.include_in_wrapped = 1 AND e.media_kind = 'music' AND e.is_qualified_play = 1 THEN e.track_id END) AS distinct_tracks,
    COUNT(DISTINCT CASE WHEN e.include_in_wrapped = 1 AND e.media_kind = 'music' AND e.is_qualified_play = 1 THEN e.primary_artist_id END) AS distinct_artists,
    COUNT(DISTINCT CASE WHEN e.include_in_wrapped = 1 AND e.media_kind = 'music' AND e.is_qualified_play = 1 THEN e.canonical_album_id END) AS distinct_albums,
    COUNT(DISTINCT CASE WHEN e.media_kind = 'podcast_episode' AND e.is_qualified_play = 1 THEN e.track_id END) AS distinct_podcast_episodes,
    -- Comportamiento de salto (Matchy metrics)
    SUM(CASE WHEN e.include_in_wrapped = 1 AND e.media_kind = 'music' THEN e.is_rage_skip ELSE 0 END) AS rage_skips_count,
    ROUND(
        100.0 * SUM(CASE WHEN e.include_in_wrapped = 1 AND e.media_kind = 'music' THEN e.is_rage_skip ELSE 0 END)
        / NULLIF(SUM(CASE WHEN e.include_in_wrapped = 1 AND e.media_kind = 'music' THEN 1 ELSE 0 END), 0),
        2
    ) AS rage_skip_rate_pct,
    -- Año medio ponderado de lanzamiento (base para Edad Musical = Año Actual - weighted_release_year)
    ROUND(
        SUM(CASE WHEN e.include_in_wrapped = 1 AND e.media_kind = 'music' AND e.effective_release_year IS NOT NULL
                 THEN e.effective_release_year * e.ms_played ELSE 0 END) * 1.0
        / NULLIF(SUM(CASE WHEN e.include_in_wrapped = 1 AND e.media_kind = 'music' AND e.effective_release_year IS NOT NULL
                          THEN e.ms_played ELSE 0 END), 0),
        1
    ) AS weighted_release_year
FROM v_play_events_enriched e
GROUP BY e.local_year, e.local_year_month;

-- ----------------------------------------------------------------------------
-- VISTA 3: v_wrapped_hourly_heatmap
-- Rincón musical: matriz (año, mes, día_semana 0..6, franja 0..23) para mapa de calor.
-- ----------------------------------------------------------------------------
CREATE VIEW IF NOT EXISTS v_wrapped_hourly_heatmap AS
SELECT
    e.local_year,
    e.local_year_month,
    e.local_weekday_0sun,
    e.local_hour_24,
    COUNT(*) AS events_count,
    ROUND(SUM(e.ms_played) / 60000.0, 2) AS minutes_played
FROM v_play_events_enriched e
WHERE e.include_in_wrapped = 1
  AND e.media_kind = 'music'
  AND e.ms_played >= 30000
GROUP BY e.local_year, e.local_year_month, e.local_weekday_0sun, e.local_hour_24;

-- ----------------------------------------------------------------------------
-- VISTA 4: v_wrapped_rage_skips_leaderboard
-- Canciones que más saltas antes de 15 s (mínimo 5 intentos totales para evitar ruido).
-- ----------------------------------------------------------------------------
CREATE VIEW IF NOT EXISTS v_wrapped_rage_skips_leaderboard AS
SELECT
    e.local_year,
    e.track_id,
    e.track_title,
    e.primary_artist_name,
    COUNT(*) AS total_attempts,
    SUM(e.is_rage_skip) AS rage_skips,
    SUM(e.is_qualified_play) AS qualified_plays,
    ROUND(100.0 * SUM(e.is_rage_skip) / COUNT(*), 2) AS rage_skip_pct
FROM v_play_events_enriched e
WHERE e.include_in_wrapped = 1
  AND e.media_kind = 'music'
GROUP BY e.local_year, e.track_id, e.track_title, e.primary_artist_name
HAVING COUNT(*) >= 5
ORDER BY rage_skip_pct DESC, rage_skips DESC;

-- ----------------------------------------------------------------------------
-- VISTA 5: v_wrapped_camelot_transitions
-- Evalúa transiciones reales entre pistas consecutivas de una misma sesión
-- (hueco <= 10 min en el mismo dispositivo) usando aritmética circular Camelot:
--   - exact_match: misma clave (ej. 8A -> 8A)
--   - adjacent_fifth: +-1 en la rueda misma letra (ej. 8A -> 7A o 9A, y 12A <-> 1A)
--   - relative_mode: mismo número distinta letra (ej. 8A <-> 8B)
--   - harmonic_clash: resto de saltos
-- ----------------------------------------------------------------------------
CREATE VIEW IF NOT EXISTS v_wrapped_camelot_transitions AS
WITH ordered_session_plays AS (
    SELECT
        e.event_id,
        e.local_year,
        e.device_id,
        e.played_at_utc,
        e.track_id,
        e.track_title,
        af.bpm AS from_bpm,
        ck.camelot_code AS from_camelot,
        ck.wheel_number AS from_num,
        ck.wheel_letter AS from_let,
        LEAD(e.track_id) OVER (PARTITION BY e.device_id ORDER BY e.played_at_utc) AS to_track_id,
        LEAD(e.track_title) OVER (PARTITION BY e.device_id ORDER BY e.played_at_utc) AS to_track_title,
        LEAD(e.played_at_utc) OVER (PARTITION BY e.device_id ORDER BY e.played_at_utc) AS next_played_at_utc,
        e.ms_played
    FROM v_play_events_enriched e
    JOIN track_audio_features af ON af.track_id = e.track_id
    JOIN camelot_keys ck ON ck.camelot_code = af.camelot_code
    WHERE e.include_in_wrapped = 1
      AND e.media_kind = 'music'
      AND e.is_qualified_play = 1
)
SELECT
    osp.event_id,
    osp.local_year,
    osp.track_id AS from_track_id,
    osp.track_title AS from_track_title,
    osp.from_camelot,
    osp.from_bpm,
    osp.to_track_id,
    osp.to_track_title,
    ck2.camelot_code AS to_camelot,
    af2.bpm AS to_bpm,
    ROUND(ABS(COALESCE(af2.bpm, osp.from_bpm) - COALESCE(osp.from_bpm, af2.bpm)), 1) AS bpm_delta,
    CASE
        WHEN osp.from_camelot = ck2.camelot_code THEN 'exact_match'
        WHEN osp.from_num = ck2.wheel_number AND osp.from_let != ck2.wheel_letter THEN 'relative_mode'
        WHEN osp.from_let = ck2.wheel_letter
         AND (
             ABS(osp.from_num - ck2.wheel_number) = 1
             OR ABS(osp.from_num - ck2.wheel_number) = 11
         ) THEN 'adjacent_fifth'
        ELSE 'harmonic_clash'
    END AS transition_harmony
FROM ordered_session_plays osp
JOIN track_audio_features af2 ON af2.track_id = osp.to_track_id
JOIN camelot_keys ck2 ON ck2.camelot_code = af2.camelot_code
WHERE osp.next_played_at_utc IS NOT NULL
  AND (
      (julianday(osp.next_played_at_utc) - julianday(osp.played_at_utc)) * 86400000.0 - osp.ms_played
  ) BETWEEN -5000.0 AND 600000.0;

-- ----------------------------------------------------------------------------
-- VISTA 6: v_vocal_progress_summary
-- Calcula WER y porcentaje de precisión determinista sobre contadores 3FN
-- distinguiendo explícitamente modo recitado/rítmico vs cantado orientativo.
-- ----------------------------------------------------------------------------
CREATE VIEW IF NOT EXISTS v_vocal_progress_summary AS
SELECT
    vt.take_id,
    vt.track_id,
    t.canonical_title AS track_title,
    vt.segment_id,
    vt.recorded_at_utc,
    vt.practice_mode,
    vt.language_code,
    vt.ref_word_count,
    (vt.substitutions_count + vt.deletions_count + vt.insertions_count) AS total_word_edits,
    ROUND(
        100.0 * (vt.substitutions_count + vt.deletions_count + vt.insertions_count) / vt.ref_word_count,
        2
    ) AS wer_pct,
    ROUND(
        MAX(0.0, 100.0 * (1.0 - (1.0 * (vt.substitutions_count + vt.deletions_count + vt.insertions_count) / vt.ref_word_count))),
        2
    ) AS pronunciation_accuracy_pct
FROM vocal_takes vt
JOIN tracks t ON t.track_id = vt.track_id;
