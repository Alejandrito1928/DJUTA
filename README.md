<div align="center">

# DJUTA — Studio Local-First

**Reproductor de escritorio, gestor de biblioteca musical, estudio de mezclas y analítica histórica sin GPU.**

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?style=flat-square&logo=python&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-3NF%20STRICT-003B57?style=flat-square&logo=sqlite&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Local%20Backend-009688?style=flat-square&logo=fastapi&logoColor=white)
![Web Audio](https://img.shields.io/badge/Web%20Audio%20API-0%20MB%20VRAM-8B1E3F?style=flat-square)
![Architecture](https://img.shields.io/badge/Architecture-Local--First-1F2937?style=flat-square)

</div>

---

## Capturas de la aplicación

| Inicio y Biblioteca | Mix Studio (Dual Deck) | Wrapped (Analítica) |
| :---: | :---: | :---: |
| ![Inicio](docs/screenshots/inicio.png) | ![Mix Studio](docs/screenshots/mix-studio.png) | ![Wrapped](docs/screenshots/wrapped.png) |

---

## ¿Qué hace diferente a DJUTA?

- **Arquitectura Local-First (0 MB VRAM):** Toda la reproducción, ecualización de 3 bandas y motor de mezclas corre en tiempo real mediante **Web Audio API** y **SQLite**, sin modelos pesados ni dependencia de la nube.
- **Reproductor con calidad de estudio:** Streaming local desde disco con peticiones HTTP Range (`206 Partial Content`), letras sincronizadas `.lrc`, normalización de volumen a `-18 LUFS` y navegación continua con historial.
- **Mix Studio (Dual Deck):** Sincronización por **BPM** y rueda armónica **Camelot**, *Bass Swap* automático y editor visual de curvas de transición para probar mezclas entre dos pistas.
- **Inspector de Géneros e Idioma en lote:** Filtrado instantáneo (`Sin género`, `Sin idioma`), edición masiva unificada, historial de **Deshacer** en sesión, detección offline de idiomas (`ES`, `EN`, `PT`, `IT`, `FR`, `JA`, `MULTI`, `INST`) y enriquecimiento incremental en tandas de 50 vía MusicBrainz e iTunes.
- **Wrapped Histórico:** Visualización de hábitos de escucha, horas activas y distribución por idiomas unificando el historial previo con las reproducciones locales sin contaminar los contadores de mantenimiento.

---

## Flujo de arquitectura

```text
  [ library/ ] ──► organize_library.py ──► scan-library ──► [ SQLite STRICT (3NF) ]
   (Audio + .lrc)    (Artista - Álbum)      (Metadatos/LUFS)            │
                                                                        ▼
  [ Ventana Nativa (PyWebView) ] ◄── Web Audio API ◄── [ FastAPI / Uvicorn Local ]
        └── Inicio · Reproductor · Mix Studio · Biblioteca · Wrapped
```

---

## Instalación y puesta en marcha

### 1. Clonar e instalar dependencias mínimas
```bash
git clone [https://github.com/Alejandrito1928/DJUTA.git](https://github.com/Alejandrito1928/DJUTA.git)
cd DJUTA
pip install -r requirements.txt
```

### 2. Preparar tu biblioteca local
Coloca tus archivos de audio (`.flac`, `.mp3`, `.wav`, `.m4a`) dentro de la carpeta `library/` y ejecuta:
```bash
python organize_library.py
python -m src.cli scan-library
```

### 3. Enriquecer géneros e idiomas (opcional, incremental en lotes de 50)
```bash
python -m src.cli enrich-library --batch-size 50 --all-batches
```

### 4. Abrir la aplicación de escritorio
```bash
python -m src.cli desktop
```
*(En Windows también puedes iniciarla directamente con doble clic sobre `DJUTA.pyw`.)*

### 5. Ejecutar la suite de pruebas
```bash
python -m unittest discover -s tests -v
```

---

## Estructura del proyecto

```text
DJUTA/
├── DJUTA.pyw                  # Lanzador gráfico nativo para Windows
├── organize_library.py        # Normalizador y organizador de carpetas locales
├── requirements.txt           # Dependencias ligeras del proyecto
├── docs/
│   ├── APRENDIZAJE.md         # Documentación técnica de arquitectura, SQLite y APIs
│   ├── schema_3fn.sql         # Esquema relacional STRICT en SQLite (3FN)
│   └── screenshots/           # Capturas de muestra de la interfaz
├── src/
│   ├── analytics/             # Detección de idioma, normalización de géneros y Wrapped
│   ├── core/                  # Gestión de conexión SQLite, migraciones y filtros activos
│   ├── desktop/               # Ventana nativa (PyWebView) y ciclo de vida del servidor
│   └── web/                   # Endpoints REST (routes.py), repositorio SQL y UI Vanilla JS/CSS
└── tests/                     # Batería de pruebas unitarias herméticas
```

Para profundizar en las decisiones de ingeniería, manejo de límites de API (`HTTP 429`) y diseño de base de datos, consulta **[docs/APRENDIZAJE.md](docs/APRENDIZAJE.md)**.

---

## Aviso legal, propiedad intelectual y responsabilidad

- **Derechos de autor y uso de música:** Este repositorio distribuye **exclusivamente código fuente y documentación**. No incluye ni aloja archivos de audio, letras sincronizadas, carátulas ni bases de datos personales (`library/` y `data/` están excluidos mediante `.gitignore`). El autor gestiona su colección musical personal de forma legal, y cada usuario que clone o utilice este software es el único responsable de contar con los derechos y licencias correspondientes sobre los archivos que incorpore en su entorno local.
- **Aviso sobre el nombre del proyecto (`DJUTA`):** El nombre **DJUTA** es un homenaje personal y creativo inspirado en el personaje **Uta** de la obra *One Piece*. Este es un proyecto de software independiente, educativo y sin fines de lucro; no está afiliado, patrocinado, autorizado ni respaldado por Eiichiro Oda, Shueisha, Toei Animation ni por ninguna plataforma o servicio musical de terceros.