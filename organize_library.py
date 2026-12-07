import argparse
import os
import re
import shutil
import unicodedata
from pathlib import Path

AUDIO_EXTS = {".flac", ".mp3", ".m4a", ".ogg", ".wav", ".opus"}
INVALID_WIN_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
WIN_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
UNKNOWN_ALBUM_KEYS = {"", "unknown", "unknownalbum", "sinalbum", "desconocido", "none", "na"}


def norm_key(value: str | None) -> str:
    """Normaliza texto eliminando diacríticos y caracteres no alfanuméricos."""
    decomposed = unicodedata.normalize("NFKD", value or "")
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "", stripped.lower())


def sanitize_name(value: str | None, default: str = "Desconocido") -> str:
    """Limpia caracteres inválidos de Windows y evita nombres reservados."""
    cleaned = INVALID_WIN_CHARS.sub("", (value or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if cleaned.upper() in WIN_RESERVED_NAMES:
        cleaned = f"{cleaned}_"
    return cleaned or default


def clean_artist(value: str | None) -> str | None:
    """Extrae el artista principal (antes de ';') y limpia caracteres inválidos."""
    if not value:
        return None
    primary = next((part.strip() for part in value.split(";") if part.strip()), "")
    if not primary:
        return None
    cleaned = sanitize_name(primary, default="")
    return cleaned or None


def clean_album(value: str | None) -> str | None:
    """Limpia el nombre de álbum o devuelve None si representa álbum desconocido."""
    if not value:
        return None
    cleaned = sanitize_name(value, default="")
    if not cleaned or norm_key(cleaned) in UNKNOWN_ALBUM_KEYS:
        return None
    return cleaned


def read_tags(file_path: Path) -> tuple[str | None, str | None]:
    """Lee (artista, álbum) con mutagen si está instalado; si no, devuelve (None, None)."""
    try:
        from mutagen import File as MutagenFile  # type: ignore

        audio = MutagenFile(file_path, easy=True)
        if not audio or not audio.tags:
            return None, None
        artist_raw = (audio.tags.get("artist") or [None])[0]
        if not (isinstance(artist_raw, str) and artist_raw.strip()):
            artist_raw = (audio.tags.get("albumartist") or [None])[0]
        album_raw = (audio.tags.get("album") or [None])[0]
        return (
            clean_artist(artist_raw) if isinstance(artist_raw, str) else None,
            clean_album(album_raw) if isinstance(album_raw, str) else None,
        )
    except Exception:
        return None, None


def infer_from_filename(stem: str) -> tuple[str | None, str | None]:
    """Fallback de nombre de archivo: 'Artista - Canción' -> ('Artista', None)."""
    if " - " in stem:
        artist_part, _ = stem.split(" - ", 1)
        return clean_artist(artist_part), None
    return None, None


def infer_from_parent_folder(file_path: Path, library_dir: Path) -> tuple[str | None, str | None]:
    """Fallback usando la carpeta contenedora si sigue el patrón 'Artista - Álbum'."""
    if not same_path(file_path.parent, library_dir) and " - " in file_path.parent.name:
        p_artist, p_album = file_path.parent.name.split(" - ", 1)
        return clean_artist(p_artist), clean_album(p_album)
    return None, None


def resolve_artist_album(file_path: Path, library_dir: Path) -> tuple[str, str]:
    """Resuelve (artista, álbum) limpio aplicando tags y fallbacks."""
    artist, album = read_tags(file_path)
    if not artist:
        fn_artist, fn_album = infer_from_filename(file_path.stem)
        artist = fn_artist
        if not album:
            album = fn_album
    if not artist:
        pf_artist, pf_album = infer_from_parent_folder(file_path, library_dir)
        artist = pf_artist
        if not album:
            album = pf_album
    return artist or "Varios", album or "Sencillos"


def norm_path_key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def same_path(a: Path, b: Path) -> bool:
    return norm_path_key(a) == norm_path_key(b)


def is_uniform_folder_name(name: str) -> bool:
    """Comprueba si la carpeta cumple el formato 'Artista - Álbum' sin ';' ni caracteres inválidos."""
    if " - " not in name or INVALID_WIN_CHARS.search(name):
        return False
    artist_part, album_part = name.split(" - ", 1)
    return bool(artist_part.strip()) and bool(album_part.strip()) and ";" not in artist_part


def find_existing_folder(
    library_dir: Path,
    artist: str,
    album: str,
    known_dirs: list[Path] | None = None,
) -> Path:
    """Reutiliza una carpeta uniforme existente si coincide artista y álbum normalizados."""
    canonical_name = sanitize_name(f"{artist} - {album}")
    dirs = known_dirs if known_dirs is not None else [p for p in library_dir.iterdir() if p.is_dir()]
    uniform_dirs = [d for d in dirs if is_uniform_folder_name(d.name)]

    artist_k = norm_key(artist)
    album_k = norm_key(album)
    canonical_k = norm_key(canonical_name)

    # 1. Coincidencia exacta o insensible a mayúsculas/minúsculas
    for d in uniform_dirs:
        if d.name == canonical_name:
            return d
    for d in uniform_dirs:
        if d.name.lower() == canonical_name.lower():
            return d

    # 2. Coincidencia normalizada por partes (Artista y Álbum)
    if artist_k and album_k:
        for d in uniform_dirs:
            d_artist, d_album = d.name.split(" - ", 1)
            if norm_key(d_artist) == artist_k and norm_key(d_album) == album_k:
                return d

    # 3. Coincidencia normalizada sobre el nombre completo
    if canonical_k:
        for d in uniform_dirs:
            if norm_key(d.name) == canonical_k:
                return d

    return library_dir / canonical_name


def unique_dest_path(target_dir: Path, filename: str, reserved: set[str] | None = None) -> Path:
    """Genera una ruta de destino única sin sobrescribir archivos existentes ni planificados."""
    candidate = target_dir / filename
    key = norm_path_key(candidate)
    if not candidate.exists() and (reserved is None or key not in reserved):
        if reserved is not None:
            reserved.add(key)
        return candidate

    stem = candidate.stem
    suffix = candidate.suffix
    idx = 1
    while True:
        alt = target_dir / f"{stem} ({idx}){suffix}"
        alt_key = norm_path_key(alt)
        if not alt.exists() and (reserved is None or alt_key not in reserved):
            if reserved is not None:
                reserved.add(alt_key)
            return alt
        idx += 1


def cleanup_empty_dirs(library_dir: Path, candidate_dirs: set[Path]) -> list[Path]:
    """Elimina únicamente carpetas vacías dentro de library_dir, de más profunda a raíz."""
    lib_resolved = library_dir.resolve()
    removed: list[Path] = []
    seen: set[str] = set()

    ordered_dirs = sorted(
        candidate_dirs,
        key=lambda p: len(p.resolve().parts),
        reverse=True,
    )
    for start_dir in ordered_dirs:
        curr = start_dir
        while True:
            try:
                curr_resolved = curr.resolve()
            except OSError:
                break
            if curr_resolved == lib_resolved or lib_resolved not in curr_resolved.parents:
                break
            curr_key = norm_path_key(curr_resolved)
            if curr_key in seen:
                curr = curr.parent
                continue
            seen.add(curr_key)
            if not curr.exists() or not curr.is_dir():
                curr = curr.parent
                continue
            try:
                if any(curr.iterdir()):
                    break
                curr.rmdir()
                removed.append(curr)
            except OSError:
                break
            curr = curr.parent
    return removed


def organize(library_dir: Path, dry_run: bool = False, audit_all: bool = False) -> None:
    if not library_dir.exists() or not library_dir.is_dir():
        raise FileNotFoundError(f"No existe la carpeta: {library_dir}")

    if audit_all:
        target_files = sorted(
            (p for p in library_dir.rglob("*") if p.is_file() and p.suffix.lower() in AUDIO_EXTS),
            key=lambda p: p.relative_to(library_dir).as_posix().lower(),
        )
    else:
        target_files = [
            p for p in sorted(library_dir.iterdir())
            if p.is_file() and p.suffix.lower() in AUDIO_EXTS
        ]

    if not target_files:
        msg = "No se encontraron archivos de audio en library/." if audit_all else "No hay canciones sueltas en la raíz de library/."
        print(msg)
        return

    known_dirs = [p for p in library_dir.iterdir() if p.is_dir()]
    known_dir_keys = {norm_path_key(d) for d in known_dirs}
    reserved_dests: set[str] = set()
    source_dirs: set[Path] = set()

    already_ok = 0
    to_move = 0
    moved = 0

    for file_path in target_files:
        artist, album = resolve_artist_album(file_path, library_dir)
        dest_folder = find_existing_folder(library_dir, artist, album, known_dirs=known_dirs)

        dest_key = norm_path_key(dest_folder)
        if dest_key not in known_dir_keys:
            known_dirs.append(dest_folder)
            known_dir_keys.add(dest_key)

        if same_path(file_path.parent, dest_folder):
            already_ok += 1
            continue

        dest_file = unique_dest_path(dest_folder, file_path.name, reserved=reserved_dests)
        src_rel = file_path.relative_to(library_dir)
        dst_rel = dest_file.relative_to(library_dir)

        action = "[DRY-RUN]" if dry_run else "[MOVER]"
        print(f"{action} {src_rel}  -->  {dst_rel}")
        to_move += 1

        if not dry_run:
            dest_folder.mkdir(parents=True, exist_ok=True)
            if dest_file.exists():
                dest_file = unique_dest_path(dest_folder, file_path.name, reserved=reserved_dests)
            if not same_path(file_path.parent, library_dir):
                source_dirs.add(file_path.parent)
            shutil.move(str(file_path), str(dest_file))
            moved += 1

    removed_dirs: list[Path] = []
    if not dry_run and source_dirs:
        removed_dirs = cleanup_empty_dirs(library_dir, source_dirs)
        for d in removed_dirs:
            print(f"[LIMPIAR] Carpeta vacía eliminada: {d.relative_to(library_dir)}")

    if audit_all:
        print(
            f"\nResumen (--audit-all): {len(target_files)} archivos revisados | "
            f"{already_ok} ya en carpeta correcta | {to_move} por mover | "
            f"{moved} movidos | {len(removed_dirs)} carpetas vacías eliminadas."
        )
    else:
        print(
            f"\nResumen: {len(target_files)} archivos detectados | "
            f"{to_move} por mover | {moved} movidos."
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Organiza canciones en carpetas Artista - Álbum.")
    parser.add_argument("--dir", default="library", help="Ruta a la carpeta de música (por defecto: library)")
    parser.add_argument("--dry-run", action="store_true", help="Muestra qué movería sin tocar archivos")
    parser.add_argument(
        "--audit-all",
        action="store_true",
        help="Revisa recursivamente toda la biblioteca para detectar archivos fuera de su carpeta Artista - Álbum",
    )
    args = parser.parse_args()
    organize(Path(args.dir), dry_run=args.dry_run, audit_all=args.audit_all)


if __name__ == "__main__":
    main()
