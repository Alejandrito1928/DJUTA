# DjUTA

Plataforma musical **100 % Local-First** diseñada para Windows y Linux sobre **SQLite 3 (`STRICT` + `WAL`)**, enfocada en soberanía de datos, analíticas deterministas tipo Wrapped (sin alucinaciones de LLM), exclusión de música de fondo/estudio y arquitectura preparada para sincronización móvil con Syncthing.

## Estado actual — Fase 0 (Núcleo de datos e importadores)

Implementado y verificado con **0 dependencias externas** (librería estándar de Python + SQLite 3):

- **Esquema relacional 3FN (`docs/schema_3fn.sql`):** 30 tablas `STRICT`, 24 claves de la rueda armónica Camelot (`1A`–`12B`), rutas POSIX relativas a `MEDIA_ROOT` y 6 vistas SQL analíticas.
- **Resolución canónica e idempotencia (`src/importers/`):** Unificación de pistas con múltiples URIs de Spotify e ingesta doblemente idempotente (`file_sha256` + `dedup_signature`) para *Spotify Extended Streaming History* y *Pano Scrobbler* (`.jsonl` y `.csv`).
- **Exclusiones del Wrapped (`src/importers/exclusions.py`):** Filtrado automático de música de estudio/piano o sueño por regla, artista o etiqueta, manteniendo sus horas contabilizadas por separado.
- **Semilla sintética y CLI (`src/cli.py`):** Generador de datos de prueba idénticos al formato oficial de Spotify y comandos de verificación.

## Uso rápido

```bash
# Inicializar base de datos local (idempotente)
python -m src.cli init

# Verificar integridad, tablas STRICT y conteos
python -m src.cli check

# Ejecutar suite de pruebas herméticas
python -m unittest discover -s tests -v