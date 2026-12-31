"""Immutable metadata generations, activated by one atomic pointer replacement.

Readers resolve the pointer once and retain those four paths for their whole
operation. Old generations remain available to concurrent readers. Legacy flat
files are read only when no pointer exists; a damaged pointer never falls back
silently to an unrelated/stale cache.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from time import sleep
from uuid import uuid4

from src.core.pipeline_result import OperationError

NAMES = ('metadata.json', 'time_ranges.json', 'post_process_metadata.json', 'post_process_time_ranges.json')
POINTER = 'metadata-current.json'


@dataclass(frozen=True)
class MetadataSnapshot:
    directory: Path
    generation: str | None = None
    backend: str | None = None

    def path(self, name):
        if name not in NAMES:
            raise ValueError('Unknown metadata section')
        return self.directory / name


def read_snapshot(cache_dir, backend=None):
    root = Path(cache_dir).resolve()
    pointer = root / POINTER
    if not pointer.exists():
        if pointer.is_symlink():
            raise OperationError('invalid_metadata_cache', 'Broken metadata pointer symlink')
        return MetadataSnapshot(root)
    try:
        if pointer.is_symlink():
            raise ValueError('Metadata pointer cannot be a symlink')
        info = json.loads(pointer.read_text(encoding='utf-8'))
        generation = info['generation']
        if (type(info['schema_version']) is not int or info['schema_version'] != 1
                or not isinstance(generation, str) or not re.fullmatch('[0-9a-f]{32}', generation)
                or not isinstance(info['backend'], str) or not info['backend']):
            raise ValueError('Invalid metadata generation')
        if backend is not None and info['backend'] != backend.rstrip('/'):
            raise ValueError('Metadata snapshot belongs to another backend')
        folder = root / 'metadata-snapshots' / generation
        if not folder.resolve().is_relative_to(root) or folder.is_symlink():
            raise ValueError('Metadata generation leaves the cache directory')
        snapshot = MetadataSnapshot(folder, generation, info['backend'])
        if any(not snapshot.path(name).is_file() or snapshot.path(name).is_symlink() for name in NAMES):
            raise ValueError('Metadata generation is incomplete')
        return snapshot
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise OperationError('invalid_metadata_cache', str(exc)) from exc


def resolve_metadata_path(path):
    """Legacy filename arguments remain valid, but point at the active generation."""
    path = Path(path)
    return read_snapshot(path.parent).path(path.name) if path.name in NAMES else path


def client_metadata_path(client, cache_dir, name='metadata.json'):
    snapshot = getattr(client, 'metadata_snapshot', None)
    return (snapshot if isinstance(snapshot, MetadataSnapshot) else read_snapshot(cache_dir)).path(name)


def _json_file(path, value):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, allow_nan=False)
        stream.flush()
        os.fsync(stream.fileno())


def atomic_json(root, name, value):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=root, prefix='.metadata-', suffix='.json', delete=False) as stream:
            temporary = Path(stream.name)
        temporary.unlink()
        _json_file(temporary, value)
        # Windows may briefly deny replacement while another reader/stat call
        # holds the old pointer. Retry only those local sharing/access errors,
        # with a small finite budget; never remove the currently active file.
        for attempt in range(6):
            try:
                os.replace(temporary, root / name)
                break
            except PermissionError as error:
                if getattr(error, 'winerror', None) not in (5, 32, 33) or attempt == 5:
                    raise
                sleep(.01 * 2**attempt)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def publish_snapshot(cache_dir, sections, backend, *, run_id=None):
    if set(sections) != set(NAMES) or not all(isinstance(value, dict) for value in sections.values()):
        raise OperationError('invalid_response', 'Metadata requires four mapping sections')
    root = Path(cache_dir).resolve()
    generations = root / 'metadata-snapshots'
    generations.mkdir(parents=True, exist_ok=True)
    if generations.is_symlink() or (root / POINTER).is_symlink():
        raise OperationError('invalid_metadata_cache', 'Metadata targets cannot be symlinks')
    generation = uuid4().hex
    folder = generations / generation
    folder.mkdir()
    published = False
    try:
        for name in NAMES:
            _json_file(folder / name, sections[name])
        atomic_json(root, POINTER, dict(schema_version=1, generation=generation, backend=backend.rstrip('/'), run_id=run_id,
                                       created_at_utc=datetime.now(timezone.utc).isoformat()))
        published = True
        return MetadataSnapshot(folder, generation, backend.rstrip('/'))
    finally:
        if not published and folder.exists() and not folder.is_symlink() and folder.resolve().parent == generations.resolve():
            shutil.rmtree(folder)
