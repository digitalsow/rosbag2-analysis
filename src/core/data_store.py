"""Store each bag's namespace, Parquet frames and JSON selections in SQLite."""

from __future__ import annotations

from contextlib import closing
from io import BytesIO
import json
import logging
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from typing import Any

import pandas as pd

logger = logging.getLogger(__name__)


def _store_path(cfg: dict[str, Any]) -> Path:
    paths = cfg.get("paths", {})
    override = paths.get("extracted_data_store")
    path = Path(override) if override else Path(paths["cache_dir"]) / "extracted_data_all.sqlite3"
    if path.suffix.lower() in {".pkl", ".pickle"}:
        raise ValueError("Choose a SQLite cache path and re-run acquisition to replace the legacy pickle cache.")
    return path


def load_combined_extracted_data(cfg: dict[str, Any]) -> SimpleNamespace:
    store_path = _store_path(cfg)
    combined = SimpleNamespace()
    if not store_path.exists():
        return combined

    with closing(sqlite3.connect(store_path.resolve().as_uri() + "?mode=ro", uri=True)) as database:
        database.execute("PRAGMA trusted_schema=OFF")
        rows = database.execute("SELECT bag, path, kind, payload FROM entries ORDER BY bag, length(path), path")
        for bag, encoded_path, kind, payload in rows:
            path = json.loads(encoded_path)
            if not isinstance(bag, str) or not isinstance(path, list) or not all(isinstance(part, str) for part in path):
                raise ValueError("Invalid namespace path in extracted data cache.")
            parent = combined
            name, *children = [bag, *path]
            for child in children:
                parent = vars(parent).get(name)
                if not isinstance(parent, SimpleNamespace):
                    raise ValueError("Missing parent namespace in extracted data cache.")
                name = child
            if kind == "namespace" and payload is None:
                vars(parent)[name] = SimpleNamespace()
            elif path and kind == "parquet" and isinstance(payload, bytes):
                vars(parent)[name] = pd.read_parquet(BytesIO(payload), engine="pyarrow")
            elif path and kind == "selection" and isinstance(payload, str):
                selection = json.loads(payload)
                if not isinstance(selection, dict):
                    raise ValueError("Invalid selection in extracted data cache.")
                vars(parent)[name] = selection
            else:
                raise ValueError("Invalid entry in extracted data cache.")
    return combined


def _rows(bag: str, value: SimpleNamespace | pd.DataFrame | dict, path: tuple[str, ...] = ()):
    encoded_path = json.dumps(path)
    if isinstance(value, SimpleNamespace):
        yield bag, encoded_path, "namespace", None
        for name, child in vars(value).items():
            yield from _rows(bag, child, (*path, name))
    elif isinstance(value, pd.DataFrame):
        yield bag, encoded_path, "parquet", value.to_parquet(engine="pyarrow")
    elif isinstance(value, dict):
        yield bag, encoded_path, "selection", json.dumps(value, allow_nan=False)
    else:
        raise TypeError(f"Expected a namespace, DataFrame or selection at {path!r}.")


def save_extracted_data(cfg: dict[str, Any], extracted_data: SimpleNamespace) -> Path:
    bag = cfg["time_window"]["bagfolder_name"]
    if not isinstance(bag, str) or not bag:
        raise ValueError("cfg['time_window']['bagfolder_name'] must be set to save extracted_data.")
    if not isinstance(extracted_data, SimpleNamespace):
        raise TypeError("Expected a namespace for the extracted bag.")

    store_path = _store_path(cfg)
    store_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(store_path)) as database, database:
        database.execute("PRAGMA trusted_schema=OFF")
        database.execute("BEGIN IMMEDIATE")
        database.execute("""CREATE TABLE IF NOT EXISTS entries (
            bag TEXT NOT NULL, path TEXT NOT NULL, kind TEXT NOT NULL, payload BLOB, PRIMARY KEY (bag, path)
        )""")
        if database.execute("DELETE FROM entries WHERE bag = ?", (bag,)).rowcount:
            logger.warning("Overwriting existing extracted_data for bag '%s' in %s", bag, store_path)
        database.executemany("INSERT INTO entries VALUES (?, ?, ?, ?)", _rows(bag, extracted_data))

    logger.info("Saved extracted_data for bag '%s' to %s.", bag, store_path)
    return store_path
