# Fase 6A — Correcciones visuales de Mix Studio + Vista Biblioteca en 3 Columnas + Accesos Rápidos

## 1. Resumen de la Fase 6A

Se completó la **Fase 6A** sobre `DJUTA.FM` respetando la arquitectura **100 % Local-First**, **0 MB VRAM**, sin dependencias externas, sin modificar el backend Python ni el esquema SQLite, y manteniendo prohibidos `backdrop-filter` y `blur(` en todo el CSS.

### Bloque 1 — Correcciones puntuales en `Mix Studio`
- **Contención del panel inferior (`src/web/static/styles.css`):**
  - Se ajustó `.mix-bottom-panel` con `flex: 1 0 380px`, `min-height: 380px`, `max-height: clamp(380px, 56vh, 620px)` y `overflow: hidden`.
  - `.mix-panel-body` y las listas `.mix-catalog-list`, `.mix-transitions-list` y `.mix-setlist-list` usan `flex: 1 1 0`, `min-height: 0` y `overflow-y: auto` con `flex-shrink: 0` en cada fila e ítem de barra superior, evitando que las pistas, transiciones o setlists se desborden fuera del contenedor oscuro o queden recortadas abajo.
- **Pastillas sólidas para marcadores `OUT` e `IN` (`src/web/static/mix_studio.js`):**
  - En `drawDeckWaveform()`, los marcadores `OUT` (Deck A) e `IN` (Deck B) ahora se renderizan sobre una pastilla sólida oscura (`#140E16`) con borde de alto contraste (`#FBBF24` / `#4ADE80`), texto centrado verticalmente (`textBaseline = "middle"`) y márgenes internos/externos seguros (`marginTop = 5`, `marginSide = 6`, `padX = 6`), evitando recortes superiores o laterales y separándolos visualmente de las barras de onda.

### Bloque 2 — Vista `Biblioteca` estilo Spotify (Pantalla completa en 3 columnas)
- **Columna izquierda (`Tu Biblioteca`):**
  - Botón **`Todas las pistas`** (`#btn-lib-all-tracks`) y filtros rápidos (`Álbumes`, `Artistas`, `Setlists`, `Favoritas`).
  - Lista vertical (`#lib-sidebar-list`) con carátula/icono y conteo de pistas; al seleccionar un álbum, artista, setlist o favoritas se carga su vista detallada en la columna central.
- **Columna central (Contenido principal):**
  - **Modo `Álbum` / `Artista` / `Favoritas`:** cabecera hero (`#lib-entity-hero`) con carátula, título, conteo de pistas y botón **`▶ Reproducir`**, seguida de la lista completa con orden, título, artista, chips de género, badge de idioma (`ES`/`EN`/`PT`/`JA`/`INST`), `BPM · Camelot`, duración `m:ss`, botón favorito y reproducción con un clic.
  - **Modo `Setlist`:** consulta `GET /api/mix/sets` y `GET /api/mix/sets/{set_id}`, muestra las pistas en orden e incluye el botón **`Abrir en Mix Studio`** (`#btn-lib-open-mix-studio`), que abre `Mix Studio` directamente en la pestaña `Setlist & Auto-Mix` con ese setlist seleccionado.
  - **Modo `Todas las pistas`:** conserva intactos el buscador, los 5 selectores (`Artista`, `Álbum`, `Camelot`, `Idioma`, `Orden`), los chips de género, `Seleccionar visibles`, `Auto-etiquetar géneros`, el etiquetado en lote de géneros y `Aplicar idioma`.
- **Columna derecha (`Sonando ahora`):**
  - Muestra carátula activa, título, artista, botón favorito, `BPM · Camelot`, vista previa sincronizada en vivo de la letra en curso (`#lib-np-lyrics-preview`) y la tarjeta **`A continuación`** (`#lib-np-next-card`).
  - Se oculta automáticamente en pantallas estrechas (`<= 1180px`) y permite ocultarse o reabrirse manualmente.

### Bloque 3 — Barra inferior fija, `⛶ Vista grande` y `☰ Lista rápida`
- **Barra inferior fija + `⛶ Vista grande`:**
  - `#zone-controls` permanece fija y visible tanto en `Biblioteca` como en `Reproductor` (ocultándose únicamente dentro de `Mix Studio`).
  - Se añadió **`⛶ Vista grande`** (`#btn-expand-player`) en la esquina inferior derecha de la barra para alternar al instante entre `Biblioteca` y la vista ampliada de `Reproductor`.
- **Panel lateral `☰ Lista rápida` en `Reproductor`:**
  - Se añadió **`☰ Lista rápida`** (`#btn-quick-queue`) en la zona izquierda de `Reproductor`, desplegando un panel deslizable (`#quick-queue-panel`) con filtro instantáneo y las canciones de la vista/cola actual para cambiar de pista sin abandonar la pantalla grande.

---

## 2. Archivos modificados y creados

| Archivo | Acción | Descripción |
| :--- | :--- | :--- |
| `src/web/static/index.html` | Modificado | Estructura de 3 columnas para `Biblioteca`, botón `⛶ Vista grande` en `#zone-controls`, botón `☰ Lista rápida` y panel `#quick-queue-panel` en `Reproductor`. |
| `src/web/static/styles.css` | Modificado | Fix de contención y scroll en `.mix-bottom-panel`, grid de 3 columnas `.library-view`, estilos de `Sonando ahora`, `⛶ Vista grande` y panel deslizable `.quick-queue-panel` (0 ocurrencias de `backdrop-filter` y `blur(`). |
| `src/web/static/app.js` | Modificado | Lógica de `Tu Biblioteca` (álbumes, artistas, setlists, favoritas y todas las pistas), columna `Sonando ahora` con letra en vivo y `A continuación`, alternancia `⛶ Vista grande` y `☰ Lista rápida`. |
| `src/web/static/mix_studio.js` | Modificado | Renderizado de pastillas sólidas con márgenes seguros para `OUT` e `IN` sobre los canvas de onda y soporte de apertura directa en un setlist concreto. |
| `src/web/static/mix_setlist.js` | Modificado | Exposición de `onStudioOpen(targetSetId)` y `selectSet(setId)` para abrir setlists directamente desde `Biblioteca`. |
| `tests/test_phase6a_spotify_library_and_fixes.py` | Creado | Suite de verificación de Fase 6A (estructura HTML de 3 columnas, controles rápidos, preservación de filtros/auto-tag, prohibición de blur, sintaxis JS y endpoints reutilizados). |
| `Fase 6A.md` | Creado | Documentación técnica y guía de pruebas manuales de la Fase 6A. |

---

## 3. Verificación y Tests

- **Validación de sintaxis JS (`node --check`):**
  - `node --check src/web/static/app.js` — **OK**
  - `node --check src/web/static/mix_studio.js` — **OK**
  - `node --check src/web/static/mix_visual_editor.js` — **OK**
  - `node --check src/web/static/mix_setlist.js` — **OK**
- **Suite completa de tests (`python -m unittest discover -s tests -v`):**
  - **60 / 60 tests en verde (`0` fallos)**: los `56` tests previos más los `4` nuevos tests de `tests/test_phase6a_spotify_library_and_fixes.py`.

---

## 4. Cómo probar los cambios en el navegador

1. Arranca el servidor local de DJUTA:
   ```powershell
   python -m src.cli serve --port 8420
   ```
2. Abre `http://127.0.0.1:8420` en tu navegador (pulsa `Ctrl + F5` para refrescar la caché estática).
3. **Probar `Mix Studio` (Bloque 1):**
   - Entra en la pestaña **`Mix Studio`**.
   - Observa las formas de onda de **Deck A** y **Deck B**: las etiquetas **`OUT`** e **`IN`** aparecen dentro de pastillas sólidas oscuras con borde de color y margen limpio sin pisar los bordes ni confundirse con la onda.
   - En el panel inferior, alterna entre **`Catálogo & Compatibilidad`**, **`Transiciones guardadas`** y **`Setlist & Auto-Mix`** y haz scroll: los ítems quedan contenidos dentro del panel oscuro sin desbordarse ni cortarse abajo.
4. **Probar `Biblioteca` en 3 columnas (Bloque 2):**
   - Pulsa **`Biblioteca`** en la barra superior.
   - En la columna izquierda (**`Tu Biblioteca`**), alterna entre **`Álbumes`**, **`Artistas`**, **`Setlists`** y **`Favoritas`**:
     - Haz clic en un **Álbum** o **Artista** para ver su cabecera con carátula, conteo, botón **`▶ Reproducir`** y listado completo con duración, `BPM · Camelot`, géneros e idioma.
     - Haz clic en un **Setlist** y pulsa **`Abrir en Mix Studio`** para saltar directamente al setlist en `Mix Studio`.
     - Pulsa **`Todas las pistas`** para volver al buscador completo, filtros, `Auto-etiquetar géneros` y acciones en lote.
   - Comprueba en la columna derecha (**`Sonando ahora`**) la carátula activa, la vista previa de letra sincronizada avanzando en tiempo real y la tarjeta **`A continuación`**.
5. **Probar `⛶ Vista grande` y `☰ Lista rápida` (Bloque 3):**
   - Verifica que la barra inferior de reproducción permanece fija tanto en `Biblioteca` como en `Reproductor`.
   - Pulsa **`⛶ Vista grande`** (esquina inferior derecha) para alternar entre `Biblioteca` y `Reproductor`.
   - En `Reproductor`, pulsa **`☰ Lista rápida`** (arriba a la izquierda) para desplegar la cola deslizable, filtrar canciones y cambiar de pista sin salir de la vista grande.
