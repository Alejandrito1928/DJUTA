<div align="center">

# DJUTA

**Reproductor de escritorio, gestor de biblioteca musical, estudio de mezclas y analítica histórica que corre en tu PC sin depender de la nube ni de una GPU.**

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?style=flat-square&logo=python&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-3NF%20STRICT-003B57?style=flat-square&logo=sqlite&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Local%20Backend-009688?style=flat-square&logo=fastapi&logoColor=white)
![Web Audio](https://img.shields.io/badge/Web%20Audio%20API-0%20MB%20VRAM-8B1E3F?style=flat-square)
![Architecture](https://img.shields.io/badge/Runs%20Locally-Offline--First-1F2937?style=flat-square)

</div>

---

## Capturas de la aplicación

| Inicio y Biblioteca | Mix Studio (Dual Deck) | Wrapped (Analítica) |
| :---: | :---: | :---: |
| ![Inicio](docs/screenshots/inicio.png) | ![Mix Studio](docs/screenshots/mix-studio.png) | ![Wrapped](docs/screenshots/wrapped.png) |

---

## ¿Qué hace diferente a DJUTA?

- **Todo en tu equipo, sin consumo pesado:** La reproducción, la ecualización y las mezclas funcionan en el momento con **Web Audio API** y **SQLite**, sin usar VRAM ni requerir servicios pesados en la nube.
- **Reproductor con calidad de estudio:** Reproducción fluida desde tus carpetas locales con soporte HTTP Range (`206 Partial Content`), letras sincronizadas `.lrc`, volumen equilibrado a `-18 LUFS` e historial continuo.
- **Mix Studio (Dual Deck):** Sincronización por **BPM** y clave armónica **Camelot**, *Bass Swap* automático y editor visual de curvas de transición para probar cambios entre canciones.
- **Inspector de Géneros e Idioma en lote:** Filtros rápidos (`Sin género`, `Sin idioma`), edición masiva, **Deshacer** en sesión, detección sin conexión de idiomas (`ES`, `EN`, `PT`, `IT`, `FR`, `JA`, `MULTI`, `INST`) y consulta por lotes de 50 en MusicBrainz e iTunes.
- **Wrapped Histórico:** Resumen de tus hábitos de escucha, horas activas y distribución por idiomas uniendo tu historial previo con las reproducciones locales sin mezclar el mantenimiento de archivos.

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
git clone https://github.com/Alejandrito1928/DJUTA.git
cd DJUTA
pip install -r requirements.txt
```

### 2. Preparar tu biblioteca local
Coloca tus archivos de audio (`.flac`, `.mp3`, `.wav`, `.m4a`) dentro de la carpeta `library/` y ejecuta:
```bash
python organize_library.py
python -m src.cli scan-library
```

### 3. Enriquecer géneros e idiomas (opcional, en lotes de 50)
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
├── organize_library.py        # Organizador de carpetas locales
├── requirements.txt           # Dependencias mínimas del proyecto
├── docs/
│   ├── APRENDIZAJE.md         # Notas de diseño, SQLite y consultas externas
│   ├── schema_3fn.sql         # Esquema de base de datos en SQLite (3FN)
│   └── screenshots/           # Capturas de muestra de la interfaz
├── src/
│   ├── analytics/             # Idiomas, géneros y Wrapped
│   ├── core/                  # Base de datos, migraciones y filtros activos
│   ├── desktop/               # Ventana de escritorio y servidor local
│   └── web/                   # Rutas, consultas SQL e interfaz web
└── tests/                     # Pruebas unitarias
```

Para ver los detalles de diseño de la base de datos y cómo se gestionan los límites de consulta en APIs externas, revisa **[docs/APRENDIZAJE.md](docs/APRENDIZAJE.md)** (asegúrate de tener ese archivo creado y subido al repositorio para que el enlace abra sin error).

---

## Aviso legal, propiedad intelectual y responsabilidad

- **Derechos de autor y uso de música:** Este repositorio incluye **únicamente código fuente y documentación**. No contiene archivos de audio, letras sincronizadas, carátulas ni historiales personales (`library/` y `data/` están ignorados en Git). El autor gestiona su colección musical personal de forma legal, y cada usuario es responsable de contar con los derechos o permisos correspondientes sobre los archivos que use en su equipo.
- **Carátulas y metadatos en capturas:** Las portadas y nombres de artistas visibles en las capturas de muestra pertenecen a sus respectivos titulares de derechos de autor y marcas registradas, y se muestran solo para ilustrar el funcionamiento de la interfaz.
- **Aviso sobre el nombre del proyecto (`DJUTA`):** El nombre **DJUTA** es un homenaje personal y creativo inspirado en el personaje **Uta** de *One Piece*. Es un proyecto independiente, educativo y sin fines de lucro; no tiene afiliación, patrocinio ni respaldo oficial de Eiichiro Oda, Shueisha, Toei Animation ni de ninguna plataforma o servicio musical.