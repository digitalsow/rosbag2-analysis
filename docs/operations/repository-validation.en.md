---
translation_of: docs/operations/repository-validation.md
translation_source_sha256: bc704c2a34ba6a9219317e330ec419e6781af8e40cf452821a739cedd9625dd0
---

# Repository validation {#repository-validierung}

[`tools/validate_repository.py`](../../tools/validate_repository.py) checks the
checkout read-only without starting pipelines, API, training, desktop or containers.

```bash
python tools/validate_repository.py
python tools/validate_repository.py --json
python /path/to/post_processing_raw_data/tools/validate_repository.py --root /path/to/post_processing_raw_data
```

The script location determines the default root; `--root` selects another
checkout. Exit **0** means success, **2** failure; JSON uses `schema_version=1`
and aggregated named check groups.

## Checks in the public export {#prufungen-im-veroffentlichungsexport}

`tools/validate_repository.py` checks the full development tree including
internal files and belongs to the source repository only. In the export use
`python -m pytest -m "not integration"`, `python tools/build_docs.py`
and `python tools/validate_docs_site.py`. `PUBLICATION_EXPORT.json` records
scope and SHA-256 digests of the exported files. The remaining instructions
on this page apply to the source repository.

## Scope and prerequisites {#umfang-und-voraussetzungen}

| Group | Checks |
| --- | --- |
| `required_paths`, `python_syntax` | Entry points/files and Python syntax without application execution |
| `documentation` | Local links and closed code fences, including work reports |
| `configuration` | YAML/preconditions, pipeline preflight, wiki navigation/sources/output and docs pins |
| `transport_contract` | Resource interface, no direct Requests bypasses/automatic global stops |
| `submodules` | Safe paths and `.gitmodules`/gitlink consistency |
| `tracked_artifacts` | New runtime/data/model/credential artifacts against explicit historical exceptions |

Structural checks need Python 3.10+ and Git; full preflight needs project
dependencies from `requirements.txt`, particularly PyYAML, NumPy, pandas and
PyArrow. Docs-only packages are insufficient. Git is used only for inventories
with invocation-scoped `safe.directory`, without global configuration changes.
Configuration checks import pure helpers, not training scripts or real data.
Relative paths resolve against the selected repository root for preflight.

Wiki hook mappings are parsed as AST data. Every published page needs unique
navigation; `docs/reports/` remains outside exports/search. The validator does
not build the wiki or establish runtime behaviour.

## Development checks {#entwicklungsprufungen}

From the repository root in the configured project environment:

```bash
python tools/validate_repository.py
python -B -m unittest discover -s tests -v
git diff --check
```

For wiki/build-helper changes, choose the relevant existing regressions:

```bash
python -B -m unittest discover -s tests -p test_documentation_site.py -v
python -B -m unittest discover -s tests -p test_wiki.py -v
python -B -m unittest discover -s tests -p test_validate_repository.py -v
python -B -m unittest discover -s tests -p test_validate_docs_site.py -v
```

Then run the [strict wiki build](documentation-site.en.md) and export check:

```bash
python tools/build_docs.py
python tools/validate_docs_site.py
```

Export validation compares HTML pages, canonical source paths, local links/
assets/anchors and search index. Wiki/export tests use the standard library;
validator regressions also need configuration dependencies. Inspect rendered
wide/narrow views using the [wiki checklist](documentation-site.en.md#wiki-prufen).
Local fixtures do not establish native ROS/desktop acceptance.

## Source archives, errors and acceptance {#quellarchive-fehler-und-abnahme}

An intentionally exported source archive without Git metadata requires explicit:

```bash
python tools/validate_repository.py --root /path/to/archive --archive --json
```

This mode reports unavailable Git/artifact checks as a limitation. Without
`--archive`, a missing Git inventory is an error. Clone/runtime acceptance also
requires submodule availability and native execution. Regressions:
[`test_validate_repository.py`](../../tests/test_validate_repository.py).
Potential future automation: CI planning.
