# DJUTA — Reproductor Local-First y Mix Studio

Aplicación de escritorio y web **100 % Local-First** construida con Python, SQLite (3NF), Vanilla JS/CSS y Web Audio API (0 MB VRAM). Permite reproducir una biblioteca musical local (FLAC/MP3), preparar mezclas entre pistas y consultar estadísticas personales de escucha sin depender de servicios externos.

## Aviso legal y de derechos de autor

> **Este repositorio contiene únicamente el código fuente de la aplicación.**
> - **No incluye archivos de audio** (`.flac`, `.mp3`, `.wav`, etc.), letras (`.lrc`), portadas ni historiales de escucha.
> - Cada usuario aporta y gestiona su propia música en su carpeta local `library/`.

---

## Capturas de pantalla

*(Guarda tus imágenes en `docs/screenshots/` y ajusta los nombres si usas otros)*

| Inicio / Biblioteca | Reproductor |
| :---: | :---: |
| ![Inicio y Biblioteca](docs/screenshots/inicio.png) | ![Reproductor](docs/screenshots/reproductor.png) |

| Mix Studio | Wrapped |
| :---: | :---: |
| ![Mix Studio](docs/screenshots/mix-studio.png) | ![Wrapped](docs/screenshots/wrapped.png) |

---

## Qué incluye DJUTA

- **Cinco vistas principales:** `Inicio`, `Reproductor`, `Mix Studio`, `Biblioteca` y `Wrapped`.
- **Reproducción local con Web Audio API:** soporte de pistas locales, normalización de ganancia a `-18 LUFS`, letras sincronizadas (`.lrc`) y doble deck.
- **Mix Studio:** configuración de puntos de entrada/salida, curvas de transición, `Bass Swap`, `Sync BPM` y prevención de duplicados exactos al guardar.
- **Wrapped:** resumen de escucha con KPIs, podio Top 3, Top 10, gráficos SVG, filtros por año y exclusión/restauración reversible.
- **Modo escritorio (`pywebview`):** ventana nativa en Windows con lanzador sin consola (`DJUTA.pyw`) y acceso directo con icono propio.

---

## Requisitos

- **Python 3.11 o superior** (en Windows se recomienda tener instalado Microsoft Edge WebView2 Runtime para el modo escritorio).
- **Git** para clonar el repositorio.

---

## Instalación y primer uso (para quien clona o descarga el repo)

1. **Clona el repositorio y entra en la carpeta del proyecto:**
   ```bash
   git clone [https://github.com/Alejandrito1928/DJUTA.git](https://github.com/Alejandrito1928/DJUTA.git)
   cd DJUTA