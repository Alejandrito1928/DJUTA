# DJUTA — Especificación de Arquitectura y Diseño Técnico

**Versión:** `1.0.0-spec`  
**Estado:** Arquitectura cerrada — Lista para implementación por fases  
**Esquema de Base de Datos asociado:** [`docs/schema_3fn.sql`](./schema_3fn.sql)

---

## 1. Visión y Principios Innegociables

**DJUTA** es una plataforma musical personal **100 % Local-First**, autónoma y limpia de activos propietarios o dependencias en la nube. Unifica cinco capacidades bajo un único catálogo relacional en **Tercera Forma Normal (3FN)**:

1. **Reproducción local de alta fidelidad** (Opus 160–192 kbps diario + FLAC selectivo, compensación exacta ReplayGain/R128 y ecualización paramétrica AutoEQ).
2. **Importación histórica idempotente** (paquetes oficiales de exportación de datos, escaneo de biblioteca local y registros offline desde móvil).
3. **Analítica determinista estilo Wrapped y Matchy** (semanal, mensual, anual y rangos libres en SQL puro, con exclusión nativa de música de estudio/sueño, narrativa opcional en IA local y exportación a historias interactivas HTML5 autocontenidas).
4. **Dominio lírico y mapa emocional** (grado de memorización, hábito de canto, significado personal, etiquetas emocionales/contextuales y exportación ligera a Markdown).
5. **Entrenador de voz y pronunciación en inglés y español** (captura limpia con auriculares, transcripción local en CPU, evaluación determinista palabra por palabra y tutoría fonética opcional en LLM local).

### Restricciones de contorno (Innegociables)
- **Hardware objetivo:** Portátil con AMD Ryzen 7, **16 GB RAM** y **NVIDIA RTX 4050 (6 GB VRAM)** en Windows 11 hoy, con migración transparente a **Linux** y despliegue futuro en **Mini-PC doméstico**; móvil **Samsung Android** (256 GB) para escucha fuera de casa.
- **Consumo en reposo cero:** Base de datos sin demonios residentes (`SQLite 3 STRICT + WAL`) e IA local **apagada por defecto** (`0 MB` de VRAM ocupados mientras no se pulse explícitamente un botón de IA).
- **Privacidad radical y seguridad de cuentas:** Cero telemetría externa, cero envío de historial de escucha a terceros y cero uso de APIs no oficiales o *scrapers* que comprometan cuentas personales.
- **Aislamiento total respecto a Obsidian (`bóveda de notas local`):** Ni la base de datos `.db`, ni la biblioteca musical, ni las grabaciones de voz residen jamás dentro de la bóveda de Obsidian para no degradar el indexador ni saturar Syncthing. El único puente permitido son fichas `.md` de texto puro generadas bajo demanda en `./exports_obsidian/`.

---

## 2. Registro de Decisiones de Arquitectura (ADR)

| ID | Decisión | Elección Cerrada | Justificación y Mitigación de Riesgos |
| :--- | :--- | :--- | :--- |
| **ADR-01** | Motor relacional | **SQLite 3 (`STRICT` + `WAL` + `FOREIGN KEYS = ON`)** | `0 MB` RAM en reposo, concurrencia de lectura fluida para la UI web con `WAL` y migración Windows → Linux → Mini-PC copiando un único archivo `djuta.db`. El modo `STRICT` impone disciplina de tipos equivalente a un RDBMS de servidor. |
| **ADR-02** | Interfaz y servidor de aplicación | **Web Local Mobile-First / PWA (`FastAPI` + HTML5/CSS/JS limpio)** | Una sola interfaz responsive usable en **Brave** en PC hoy y desde el navegador/PWA del móvil por Wi-Fi local o Tailscale mañana, sin mantener dos clientes distintos ni lidiar con frameworks GUI pesados entre Windows y Linux. |
| **ADR-03** | Motor de audio y DSP en PC | **`libmpv` (`python-mpv`) + filtros `lavfi` de FFmpeg** | Delega decodificación gapless Opus/FLAC, compensación de sonoridad y filtros biquad paramétricos de **AutoEQ** a C nativo multiplataforma, evitando glitches de audio en Python. |
| **ADR-04** | Orquestación de IA en 6 GB VRAM | **`faster-whisper` (`int8`) en CPU + `Ollama (qwen3:8b)` manual bajo demanda** | Evita desbordar los 6 GB de la RTX 4050. `faster-whisper` (`small`/`base`, `int8`, `vad_filter=True`) vuela en el Ryzen 7 sin tocar la GPU; `qwen3:8b` solo se carga en VRAM cuando el usuario lo solicita y se descarga (`keep_alive: 0`) al terminar. |
| **ADR-05** | Sincronización móvil (Hoy vs Futuro) | **Fase actual:** Syncthing + Reproductor Android + Wavelet + Pano Scrobbler.<br>**Futuro:** Mini-PC + Tailscale + PWA/API propia. | Permite escuchar offline hoy mismo sin abrir puertos ni encender el portátil fuera de casa, sin perder ni un minuto del Wrapped, dejando preparada la API HTTP de `FastAPI` para cuando exista un Mini-PC 24/7. |
| **ADR-06** | Enriquecimiento de metadatos faltantes | **100 % Offline por defecto + CLI/acción manual *opt-in* contra MusicBrainz** | Los JSON históricos de Spotify carecen de `release_year` e `ISRC`. Por defecto todo funciona offline; solo si el usuario lanza manualmente el comando de enriquecimiento se consulta `artista + título` en el catálogo público de MusicBrainz y se cachea de por vida en `musicbrainz_lookup_cache`. |
| **ADR-07** | Higiene estadística del Wrapped | **Cascada `exclude_from_wrapped` + `listening_mode` en `play_events`** | Impide que 200 horas de piano de estudio, ruido blanco o sesiones de práctica vocal contaminen el Top 5, la Edad Musical o las eras del año, manteniendo esas horas auditables en una métrica paralela de estudio/concentración. |

---

## 3. Estructura de Carpetas Aislada y Portabilidad POSIX

Toda ruta almacenada en `djuta.db` usa **exclusivamente separadores POSIX (`/`) relativos a `MEDIA_ROOT` o `DATA_ROOT`** definidos en `.env`. Al migrar de Windows 11 (`./DJUTA`) a Linux (`/srv/djuta`), la base de datos no requiere ningún `UPDATE`.

```text
DJUTA/                                  # Raíz del repositorio (aislada de Obsidian "bóveda de notas local")
├── .env.example                        # Plantilla de variables (MEDIA_ROOT, DATA_ROOT, OLLAMA_HOST)
├── docs/
│   ├── SPEC_MUSICA.md                  # Este documento maestro
│   └── schema_3fn.sql                  # DDL SQLite 3 STRICT + Índices + Vistas analíticas
├── profiles_autoeq/                    # Perfiles paramétricos (.txt / .json) por auricular
├── src/                                # (Se implementará a partir de Fase 0)
│   ├── core/                           # Conexión SQLite WAL, rutas POSIX, configuración
│   ├── importers/                      # Sintético, Spotify Extended/Account, Pano Scrobbler, escáner local
│   ├── catalog/                        # Deduplicación canónica, tags mutagen, cliente opt-in MusicBrainz
│   ├── player/                         # Servicio python-mpv, AutoEQ lavfi, telemetría play_events
│   ├── analytics/                      # Consultas Wrapped/Matchy, librosa (BPM/Camelot), puente Ollama
│   ├── wrapped_builder/                # Generador de bundles HTML5 Stories + recorte clips 15s (ffmpeg)
│   ├── vocal_coach/                    # Captura sounddevice, faster-whisper CPU, jiwer/difflib, tutor IA
│   ├── exporters/                      # Exportador unidireccional de fichas .md a ./exports_obsidian/
│   └── web/                            # FastAPI + PWA ligera (Brave PC / Android LAN / futuro Tailscale)
├── tests/
│   └── fixtures_synthetic/             # Semillas sintéticas con formato idéntico a Spotify y Pano
├── data/                               # [IGNORADO EN GIT] Datos vivos de la plataforma
│   ├── db/
│   │   ├── djuta.db                    # Archivo único SQLite STRICT + WAL
│   │   └── backups/                    # Copias atómicas (.db.zst) generadas con sqlite3 .backup
│   ├── inbox_imports/
│   │   ├── spotify_extended/           # Streaming_History_Audio_*.json
│   │   ├── spotify_account/            # Playlist1.json, YourLibrary.json, Wrapped*.json
│   │   └── mobile_scrobbles/           # Carpeta sincronizada por Syncthing con CSV/JSONL de Pano Scrobbler
│   ├── voice_takes/
│   │   ├── tmp_wav/                    # Buffer efímero de grabación (se purga automáticamente tras evaluar)
│   │   └── saved_opus/                 # Tomas vocales que el usuario decida conservar (Opus 64 kbps mono)
│   └── wrapped_builds/                 # Salidas HTML5 autocontenidas (ej. 2026/, 2026-12/)
├── library/                            # [IGNORADO EN GIT] Raíz MEDIA_ROOT
│   ├── opus_daily/                     # Estándar 160-192 kbps -> sincronizado por Syncthing al Samsung
│   ├── flac_archive/                   # Álbumes favoritos lossless verificados (solo PC / LAN)
│   └── covers/                         # Carátulas deduplicadas por hash (.webp / .jpg)
└── exports_obsidian/                   # Fichas .md limpias (<5 KB) listas para copiar/enlazar en "bóveda de notas local"
```

---

## 4. Arquitectura del Sistema y Flujo Móvil (Hoy vs Futuro Mini-PC)

```mermaid
flowchart TB
    subgraph PC["Portátil Hoy (Win11 -> Linux) / Futuro Mini-PC"]
        DB[("SQLite 3 STRICT + WAL\ndjuta.db")]
        API["FastAPI Backend + UI PWA"]
        MPV["Motor Audio PC\npython-mpv + AutoEQ + R128"]
        IMP["Importadores Idempotentes\nSpotify / Local / Pano / Sintético"]
        DSP_AN["Analizador Offline CPU\nlibrosa BPM + Clave Camelot"]
        WHISPER["faster-whisper int8 (CPU)\nvad_filter=True"]
        OLLAMA["Ollama: qwen3:8b (GPU 6GB)\nEncendido manual / 0 MB idle"]
        WRAP["Compilador Wrapped HTML5\nStories + Clips 15s FFmpeg"]
        OBS["Exportador Markdown\n./exports_obsidian/*.md"]

        API <--> DB
        MPV <--> API
        MPV -->|"play_events exactos"| DB
        IMP --> DB
        DSP_AN --> DB
        API --> WHISPER
        WHISPER -->|"WER determinista (jiwer)"| DB
        API -.->|"Solo bajo petición manual"| OLLAMA
        DB --> WRAP
        OLLAMA -.->|"Narrativa acotada al JSON"| WRAP
        DB --> OBS
    end

    subgraph ANDROID["Móvil Samsung Android (256 GB)"]
        SYNC_M["Syncthing Android"]
        OPUS_M["Espejo Local\nopus_daily/ (5-15 GB)"]
        PLAYER_M["Reproductor Offline\n(Musicolet / Symfonium)"]
        WAVELET["Wavelet\n(AutoEQ en Android)"]
        PANO["Pano Scrobbler\n(Log local offline CSV/JSONL)"]
        PWA_M["Brave Android / PWA\n(Wi-Fi LAN hoy / Tailscale futuro)"]

        SYNC_M --> OPUS_M
        OPUS_M --> PLAYER_M
        PLAYER_M --> WAVELET
        PLAYER_M --> PANO
    end

    OPUS_PC["library/opus_daily/"] <-->|"Syncthing Unidireccional\nPC -> Móvil"| SYNC_M
    PANO -->|"Syncthing Retorno\nmobile_scrobbles/"| IMP
    PWA_M <-->|"HTTP Local / Tailscale VPN"| API
```

### Evolución sin reescritura: del Portátil al Mini-PC
1. **Día 1 (Portátil + Samsung fuera de casa):**
   - `library/opus_daily/` se sincroniza en modo *Send Only* desde el PC hacia el Samsung por Wi-Fi local mediante **Syncthing** (~1,2 MB/min a 160 kbps: 5.000 canciones ocupan ~18 GB, cabiendo holgadamente en los 256 GB del móvil).
   - En la calle escuchas con el PC apagado usando reproductor local Android + **Wavelet** (mismo perfil AutoEQ que en PC).
   - **Pano Scrobbler** intercepta las notificaciones multimedia de Android en local (sin cuenta en la nube) y guarda los registros en una carpeta que Syncthing devuelve a `data/inbox_imports/mobile_scrobbles/`. Al abrir DJUTA en el PC, el importador absorbe y deduplica esas escuchas en `play_events`.
2. **En casa con Wi-Fi local (Portátil encendido):**
   - Puedes abrir la PWA de DJUTA desde Brave en el móvil (`http://<ip-lan>:8420`) para consultar tu Wrapped, anotar qué emoción o recuerdo te sugiere una canción, revisar letras o cambiar el `listening_mode` a `study_bg`.
3. **Futuro Mini-PC + Tailscale:**
   - Copias la carpeta `DJUTA/` al Mini-PC Linux, levantas `FastAPI` como unidad `systemd` escuchando únicamente en la interfaz privada `tailscale0` y el móvil puede reproducir directamente por streaming Opus/FLAC desde la PWA (registrando `telemetry_source = 'djuta_pwa'` en tiempo real) **y** mantener el flujo offline de Syncthing para viajes sin cobertura. Cero líneas de lógica de negocio reescritas.

---

## 5. Diseño Técnico de los 5 Pilares

### Pilar 1: Calidad de Audio, ReplayGain/R128 y AutoEQ
- **Regla de oro anti-degradación (enforced en importador y BD):**
  - Un archivo de `opus_daily` solo puede generarse desde una fuente `is_true_lossless_source = 1` (FLAC/WAV real verificado por códec y análisis espectral básico/bit-depth), dejando trazabilidad en `audio_files.derived_from_file_id`.
  - Si el archivo original del usuario ya viene en formato *lossy* (`.mp3`, `.aac`, `.ogg`, `.opus`), **jamás se re-codifica**: se indexa tal cual en `opus_daily/` para no introducir artefactos de doble compresión.
- **Unificación de sonoridad entre Opus y FLAC (detalle crítico RFC 7845):**
  - Los archivos `.opus` almacenan ganancia según EBU R128 en la cabecera `R128_TRACK_GAIN` referenciada a **−23 LUFS**, mientras que ReplayGain 2.0 en `.flac` referencia a **−18 LUFS**.
  - El wrapper de `python-mpv` aplicará un objetivo unificado de **−18 LUFS** (sumando el offset estándar de `+5.0 dB` a pistas Opus con tag R128 o leyendo ambos valores normalizados en `audio_files`) con prevención de *clipping* mediante `replaygain-clip=no`. Sin compresores dinámicos agresivos: el rango dinámico de la masterización original permanece intacto.
- **AutoEQ Paramétrico:**
  - Las tablas `eq_profiles` y `eq_profile_bands` almacenan el `preamp_db` negativo (para evitar saturación en realces) y las bandas biquad (`PK`, `LSC`, `HSC`) importadas directamente del formato estándar de AutoEQ (`ParametricEQ.txt`), traduciéndolas en caliente a una cadena `af=lavfi=[anequalizer=...]` en `libmpv`.

### Pilar 2: Identidad Canónica, Importador de Spotify y Fase 0 Sintética
- **Resolución de identidad en 3 niveles (`docs/schema_3fn.sql`):**
  1. `tracks`: representa la **obra/grabación canónica** (una canción real cuenta como una sola entidad en tu Wrapped aunque en Spotify escucharas el single en enero y la versión *Deluxe* en octubre).
  2. `track_external_ids`: asocia múltiples `spotify_uri`, `isrc`, `musicbrainz_recording` y firmas normalizadas `pano_signature` (`lower(trim(artist)) || '::' || lower(trim(title))`) al mismo `track_id`.
  3. `play_events.dedup_signature`: hash SHA-256 determinista calculado sobre `(played_at_utc, track_id, ms_played, telemetry_source)`. Puedes re-ejecutar la importación de un ZIP completo 10 veces: insertará `0` duplicados.
- **Clasificación automática de música de fondo al importar:**
  - Al ingerir JSONs históricos o scrobbles, el importador evalúa `wrapped_exclusion_rules` (ej. artista contiene `"lofi girl"`, título contiene `"white noise"`, `"rain sounds"` o playlist de estudio) y asigna automáticamente `listening_mode = 'study_bg'` o `'sleep'` sin borrar el evento original.

### Pilar 3: Ingeniería Inversa del Wrapped + Métricas Estilo Matchy
Todo cálculo numérico nace **exclusivamente de SQLite** (vistas `v_play_events_enriched`, `v_wrapped_monthly_summary`, `v_wrapped_hourly_heatmap`, `v_wrapped_rage_skips_leaderboard` y `v_wrapped_camelot_transitions` en [`docs/schema_3fn.sql`](./schema_3fn.sql)):

| Métrica | Regla Matemática Determinista (SQL) |
| :--- | :--- |
| **Filtro base Wrapped** | `include_in_wrapped = 1` (`listening_mode = 'normal'` y ningún `exclude_from_wrapped = 1` en track, artista primario, álbum canónico, playlist ni tag, salvo `wrapped_override = 1`). |
| **Minutos reales vs Estudio** | Suma exacta de `ms_played / 60000.0` (incluye escuchas parciales reales); las horas con `include_in_wrapped = 0` se reportan aparte como *Horas de Estudio / Fondo*. |
| **Reproducción cualificada** | `ms_played >= 30000` (mínimo 30 s reales escuchados para sumar +1 play en rankings Top canciones/artistas/álbumes). |
| **Rage Skips (estilo Matchy)** | Eventos con `ms_played < 15000` y salto activo (`is_skipped = 1` o `reason_end IN ('fwdbtn', 'clickrow')`). |
| **Edad Musical** | Media de `COALESCE(tracks.original_release_year, albums.release_year)` **ponderada por `ms_played`** sobre pistas con año conocido, comparada con el año en curso. |
| **Rincón Musical (Heatmap)** | Matriz `7 días × 24 horas` calculada sobre `played_at_local` (aplicando `local_tz_offset_min` de cada evento). |
| **Eras del Año y Evolución** | Agrupación mensual de géneros (`artist_genres` / `track_genres`), etiquetas emocionales (`track_tags`) y energía media (`track_audio_features.energy_normalized`). |
| **Fluidez DJ / Camelot** | Función ventana `LEAD()` sobre sesiones continuas (hueco entre pistas `<= 10 min` en un mismo dispositivo), clasificando cada transición en `exact_match`, `adjacent_fifth` (±1 en rueda circular `1..12`), `relative_mode` (`A ↔ B`) o `harmonic_clash`. |

- **Compilador HTML5 Stories + Clips de 15 s:**
  - Python serializa las vistas SQL en `sql_metrics_json`.
  - **Opcionalmente** (si el usuario activa IA), envía ese JSON (~2–4 KB) a `qwen3:8b` con temperatura baja (`0.3`) y *schema JSON estricto* prohibiendo alterar o inventar cifras: el LLM solo redacta títulos de "eras", el arquetipo de oyente y comentarios breves.
  - Si las canciones del Top 5 tienen archivo local en `audio_files`, `ffmpeg` extrae un clip de 15 s centrado en el segmento de mayor energía (`librosa` RMS peak) a `opus 128k` dentro de `data/wrapped_builds/<periodo>/clips/` y genera un `index.html` vertical/responsivo estilo Stories (avance por toque/teclado, barras de progreso superiores, gráficos Canvas/SVG offline, cero CDN externos) listo para abrir en Brave.

### Pilar 4: Dominio de Letras, Mapa Emocional y Puente a Obsidian
- Cada canción dispone de una ficha en `track_personal_mastery` (`0 / 25 / 50 / 75 / 100 %` aprendido, hábito de canto desde `none` hasta `full`, `theme_summary` y `personal_meaning`) más etiquetas N:M ponderadas (`intensity 1..5`) en `track_tags` separadas por categoría (`emotion`, `functional_use`, `memory`, `person`, `era`, `study_filter`).
- **Puente limpio a Obsidian (`./exports_obsidian/<slug>.md`):**
  - Al pulsar *"Exportar ficha a Markdown"*, DJUTA escribe una nota `.md` estática (<5 KB) con YAML frontmatter (`title`, `artist`, `release_year`, `camelot`, `bpm`, `lyrics_known_pct`, `tags`), tu interpretación personal, vocabulario clave aprendido en inglés y estadísticas resumidas. **Jamás incluye rutas binarias pesadas ni incrusta audios.**

### Pilar 5: Entrenador Vocal y de Pronunciación (EN / ES)
1. **Captura aislada:** El usuario escucha la pista de referencia o metrónomo por **auriculares** mientras `sounddevice` graba únicamente la entrada mono del micrófono (`16 kHz PCM16`) sobre un segmento `.lrc` de 15–30 s (`lyric_segments`) en `data/voice_takes/tmp_wav/`.
2. **Transcripción determinista de baja huella:** `faster-whisper` (`small` o `base`, `compute_type="int8"`, `device="cpu"`, `vad_filter=True`, `language="en"` o `"es"`, `condition_on_previous_text=False` para evitar bucles/alucinaciones al cantar) devuelve el texto exacto reconocido por el modelo acústico.
3. **Comparación objetiva sin IA generativa:** Normalización léxica (minúsculas, expansión consistente de contracciones inglesas `wanna/gonna/ain't` configurable, eliminación de signos de puntuación) seguida de alineamiento a nivel palabra con `jiwer` / `difflib`:
   - Guarda en `vocal_takes` los contadores atómicos `ref_word_count`, `substitutions_count`, `deletions_count` e `insertions_count`.
   - Guarda en `vocal_take_word_errors` cada palabra fallada (`expected_token` vs `heard_token`).
4. **Separación honesta de modos:**
   - `recited_rhythmic`: hablado en ritmo sobre la letra; métrica principal de pronunciación en inglés (alta fiabilidad de Whisper).
   - `sung_guided`: cantado melódico; etiquetado en UI como *orientativo* (melismas y notas largas alteran fonemas en ASR conversacional).
5. **Tutor fonético bajo demanda (`qwen3:8b`) e higiene de disco:**
   - Solo si el usuario pulsa *"Explicar mis fallos con IA"*, se levanta `qwen3:8b` recibiendo únicamente la lista compacta de pares `(expected_token, heard_token, frase)` para devolver consejos articulatorios concretos (ej. diferencia `/ɪ/` vs `/iː/`, *flap T* o enlace consonante-vocal).
   - Al cerrar la toma, el `.wav` temporal se elimina por defecto; si el usuario marca *"Guardar toma para comparar evolución"*, se comprime con `ffmpeg` a **Opus 64 kbps mono** en `data/voice_takes/saved_opus/`.

---

## 6. Política Estricta de Memoria y VRAM (RTX 4050 — 6 GB)

| Componente | Dispositivo | Consumo RAM / VRAM | Ciclo de Vida |
| :--- | :--- | :--- | :--- |
| `SQLite 3 (WAL)` + `FastAPI` | CPU / RAM | ~55–80 MB RAM / **0 MB VRAM** | Activo solo mientras la app DJUTA está abierta. |
| `python-mpv` + AutoEQ `lavfi` | CPU / RAM | ~25–40 MB RAM / **0 MB VRAM** | En reproducción activa en PC. |
| `librosa` (BPM + Camelot) | CPU Ryzen 7 | ~250 MB RAM pico / **0 MB VRAM** | Job batch de una sola ejecución al indexar audios nuevos (`1` worker o `2` hilos máx.). |
| `faster-whisper` (`small int8`) | CPU Ryzen 7 | ~450 MB RAM / **0 MB VRAM** | Se instancia al entrar al Entrenador Vocal y se libera al salir del módulo. |
| `Ollama (qwen3:8b Q4_K_M)` | **GPU RTX 4050** | ~5,3 GB VRAM | **Apagado al arrancar (`0 MB`).** Encendido manual desde UI; petición con `keep_alive: "2m"` durante sesión activa y botón explícito *"Liberar VRAM ahora"* (`keep_alive: 0`). |

---

## 7. Hoja de Ruta por Fases Realistas

### Fase 0 — Cimientos, Base de Datos 3FN y Semilla Sintética (Mientras llega Spotify)
- **Objetivo:** Validar toda la tubería de datos y analíticas hoy mismo sin esperar los hasta 30 días del paquete de Spotify.
- **Alcance:**
  - Inicializador de `data/db/djuta.db` ejecutando [`docs/schema_3fn.sql`](./schema_3fn.sql) + comando de backup seguro (`sqlite3 .backup`).
  - Generador de **datos sintéticos realistas** (`Streaming_History_Audio_Synthetic_0.json`, `YourLibrary_Synthetic.json` y CSV de `Pano Scrobbler`) con exactamente las mismas claves JSON oficiales de Spotify (incluyendo canciones normales, *rage skips* <15 s, reediciones con distinto `spotify_track_uri` y sesiones de `"Study Piano"` / `"Rain Sounds"`).
  - Importador idempotente de Spotify (*Account Data* + *Extended History*) + escáner de una carpeta local de prueba con archivos `.opus` y `.flac` reales (`mutagen` + `xxhash64`).
- **Criterio de cierre (DoD):** Re-importar dos veces el lote sintético produce `0` filas duplicadas y las 6 vistas SQL devuelven métricas exactas en `<50 ms`.

### Fase 1 — Motor Wrapped Determinista + Stories HTML5 Interactivas
- **Objetivo:** Tener tu propio Wrapped anual, mensual y semanal funcionando desde el Día 1 (primero sobre datos sintéticos y listo para tragar tu ZIP real en cuanto llegue).
- **Alcance:**
  - Motor de consultas SQL parametrizadas por rango de fechas y conmutador `include_study_bg`, incluyendo reglas `wrapped_exclusion_rules` y métricas estilo Matchy (*rage skips*, Edad Musical ponderada, mapa de calor horario, rachas y eras).
  - Conector opcional y desconectable a `Ollama (qwen3:8b)` con validación estricta anti-alucinación + control de carga/descarga de VRAM.
  - Generador de bundles HTML5/CSS/JS autocontenidos estilo Stories + extractor automático de clips locales de 15 s (`ffmpeg`) para visualizar en Brave en PC o móvil.
- **Criterio de cierre (DoD):** Exportación completa de un Wrapped anual HTML5 funcional offline en Brave con `0` llamadas de red externas y con cifras 100 % idénticas a la consulta SQL directa.

### Fase 2 — Reproductor Local Audiófilo (`FastAPI` + PWA + `libmpv` + Mapa Emocional)
- **Objetivo:** Sustituir el reproductor diario en PC y gestionar dominio lírico/emocional desde una UI web limpia.
- **Alcance:**
  - Backend `FastAPI` + reproductor `python-mpv` con compensación ReplayGain/R128 unificada (−18 LUFS) y selector de perfiles paramétricos **AutoEQ** (`eq_profiles` / `eq_profile_bands`).
  - Registro exacto de `play_events` en tiempo real (milisegundos efectivos reproducidos, detección de skip, selector rápido de modo `normal` / `study_bg` / `sleep`).
  - Ficha de canción con `track_personal_mastery` (`0..100 %`, hábito de canto, `theme_summary`, `personal_meaning`), etiquetas emocionales/contextuales (`tags` / `track_tags`), exportador a `./exports_obsidian/` y comando CLI manual *opt-in* para `MusicBrainz`.
- **Criterio de cierre (DoD):** Reproducción gapless Opus/FLAC cambiando perfiles AutoEQ sin cortes, registro milimétrico en `play_events` y exportación limpia de ficha `.md`.

### Fase 3 — Análisis Acústico (`librosa` Camelot) y Sincronización Móvil Android
- **Objetivo:** Cerrar el circuito PC ↔ Samsung Android y activar analíticas armónicas.
- **Alcance:**
  - Analizador batch en CPU con `librosa` + perfiles Krumhansl-Schmuckler para poblar `track_audio_features` (BPM, energía RMS y clave `1A–12B` enlazada a `camelot_keys`), habilitando la vista `v_wrapped_camelot_transitions`.
  - Guardián de biblioteca: verificador de fuentes lossless reales + generador controlado FLAC → Opus 160–192 kbps hacia `library/opus_daily/` (bloqueando cualquier re-compresión *lossy→lossy*).
  - Importador automático de archivos CSV/JSONL de **Pano Scrobbler** depositados por **Syncthing** en `data/inbox_imports/mobile_scrobbles/` + guía operativa de configuración `Syncthing + Musicolet/Symfonium + Wavelet`.
- **Criterio de cierre (DoD):** Escuchar 5 canciones en modo avión en el Samsung, reconectar al Wi-Fi local y ver los minutos integrados y deduplicados en `djuta.db`.

### Fase 4 — Entrenador de Voz y Pronunciación (Inglés y Español)
- **Objetivo:** Entrenar pronunciación y dominio de letras con feedback objetivo y cero saturación de VRAM.
- **Alcance:**
  - Visor/editor de letras `.lrc` y troceador en `lyric_segments` (bloques de 15–30 s).
  - Grabadora web/local con `sounddevice` (monitorización por auriculares), transcripción en CPU con `faster-whisper` (`int8`, `vad_filter=True`, idioma forzado `en`/`es`) y alineador determinista `jiwer`/`difflib` guardando errores por palabra en `vocal_take_word_errors`.
  - Selector explícito de modo `recited_rhythmic` vs `sung_guided`, botón opcional de tutoría fonética con `qwen3:8b` sobre palabras falladas y compresión opcional de tomas guardadas a Opus 64 kbps mono.
- **Criterio de cierre (DoD):** Completar una sesión de práctica en inglés y español obteniendo desglose exacto de sustituciones/omisiones en `<3 s` de CPU, con `0 MB` de VRAM hasta solicitar explícitamente el consejo de `qwen3:8b`.

### Fase 5 — Empaquetado Multiplataforma (Linux + Modo Servidor Privado Mini-PC)
- **Objetivo:** Dejar DJUTA listo para tu migración de Windows 11 a Linux y su futuro despliegue siempre activo en Mini-PC con Tailscale.
- **Alcance:**
  - Scripts de arranque unificados Windows/Linux, unidad `systemd` opcional, endpoint de streaming HTTP Range ligero en la PWA para escuchar desde el móvil vía Tailscale y suite de verificación de integridad (`PRAGMA foreign_key_check`, `PRAGMA integrity_check` y auditoría de hashes `xxhash64` en `audio_files`).
- **Criterio de cierre (DoD):** Copiar `djuta.db` y `library/` a un entorno Linux y levantar toda la plataforma sin modificar una sola fila de la base de datos.
