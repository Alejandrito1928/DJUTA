# Notas de Arquitectura e Ingeniería — DJUTA

## 1. Modelo de datos en SQLite (`STRICT` + 3FN)
- **Separación entre archivo físico y obra canónica:** `tracks` representa la canción lógica mientras `audio_files` almacena las rutas físicas locales y su huella de integridad, evitando duplicar estadísticas cuando se reorganizan carpetas o cambian formatos.
- **Integridad estricta:** Todas las tablas utilizan `STRICT` y claves foráneas activas (`PRAGMA foreign_keys = ON`) junto con modo `WAL` para lecturas concurrentes sin bloqueos mientras suena audio.

## 2. Streaming local y motor Web Audio (0 MB VRAM)
- **HTTP Range (`206 Partial Content`):** El servidor local sirve fragmentos bajo demanda desde disco para permitir saltos instantáneos en archivos `.flac` sin cargar pistas enteras en memoria.
- **Procesamiento DSP en tiempo real:** La ecualización de 3 bandas, la normalización a `-18 LUFS` y el aislamiento vocal *Mid/Side* (`ChannelSplitter` / `ChannelMerger` sobre banda media `300 Hz – 3.5 kHz`) corren en el grafo nativo de Web Audio API sin modelos de IA pesados.

## 3. Enriquecimiento incremental y resiliencia de red
- **Procesamiento en lotes de 50:** Las consultas externas a MusicBrainz e iTunes se ejecutan de forma incremental con caché persistente en SQLite y manejo explícito de límites de tasa (`HTTP 429`), garantizando que la aplicación opere al 100 % sin conexión una vez catalogada la biblioteca.