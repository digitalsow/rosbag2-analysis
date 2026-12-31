"""Publish a downloaded ZIP and its extracted directory under one target lock."""
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
import os
import shutil
import stat
import tempfile
import zipfile


@contextmanager
def target_lock(path):
    with path.open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                if lock.tell() == 0:
                    lock.write(b"0")
                    lock.flush()
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Another download is publishing this target") from exc
        try:
            yield
        finally:
            if os.name == "nt":
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def extract_checked(path, destination, limit):
    with zipfile.ZipFile(path) as archive:
        if sum(info.file_size for info in archive.infolist()) > limit:
            raise ValueError("Extracted ZIP exceeds configured byte limit")
        names = set()
        for info in archive.infolist():
            name = info.filename.replace("\\", "/")
            relative = PurePosixPath(name)
            if (relative.is_absolute() or ".." in relative.parts or not relative.parts
                    or any(":" in part for part in relative.parts)
                    or stat.S_ISLNK(info.external_attr >> 16)):
                raise ValueError("Unsafe API ZIP member")
            normalized = relative.as_posix().casefold() if os.name == "nt" else relative.as_posix()
            if normalized in names:
                raise ValueError("Duplicate API ZIP member")
            names.add(normalized)
            target = destination.joinpath(*relative.parts)
            if not target.resolve().is_relative_to(destination.resolve()):
                raise ValueError("API ZIP member leaves output directory")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output, length=1024 * 1024)


def download_archive(out_dir, filename, copy_response, limit):
    if (not filename or "/" in filename or "\\" in filename
            or ":" in filename or Path(filename).suffix.lower() != ".zip"
            or filename in (".zip", "..zip")):
        raise ValueError("zip_filename must be a plain .zip filename")
    root = Path(out_dir)
    root.mkdir(parents=True, exist_ok=True)
    final_zip, final_dir = root / filename, root / Path(filename).stem
    with target_lock(root / ("." + filename + ".lock")):
        if final_zip.is_symlink() or final_dir.is_symlink():
            raise ValueError("Download targets must not be symlinks")
        if ((final_zip.exists() and not final_zip.is_file())
                or (final_dir.exists() and not final_dir.is_dir())):
            raise ValueError("Download targets have unexpected file types")
        with tempfile.TemporaryDirectory(prefix=".api-download-", dir=root) as temp:
            stage = Path(temp)
            new_zip, new_dir = stage / "new.zip", stage / "extracted"
            with new_zip.open("wb") as output:
                copy_response(output)
            new_dir.mkdir()
            extract_checked(new_zip, new_dir, limit)
            moved, published = [], []
            try:
                for number, final in enumerate((final_zip, final_dir)):
                    if final.exists():
                        backup = stage / ("old-" + str(number))
                        final.replace(backup)
                        moved.append((backup, final))
                for source, final in ((new_zip, final_zip), (new_dir, final_dir)):
                    source.replace(final)
                    published.append(final)
            except BaseException:
                for final in reversed(published):
                    if final.is_symlink() or final.resolve().parent != root.resolve():
                        raise RuntimeError("Refusing cleanup outside the download directory")
                    if final.is_dir():
                        shutil.rmtree(final)
                    else:
                        final.unlink()
                for backup, final in reversed(moved):
                    backup.replace(final)
                raise
    return {"zip_path": str(final_zip), "extract_dir": str(final_dir)}
