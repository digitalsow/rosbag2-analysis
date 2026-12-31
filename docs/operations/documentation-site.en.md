---
translation_of: docs/operations/documentation-site.md
translation_source_sha256: 208640c1b04c7e1d8d23cd7972f20c456cbdfd344e420dbca076620ba05fffe4
---

# Build and maintain the wikis {#wikis-bauen-und-pflegen}

Markdown is the source. Developer and internal wikis are built together but
each has its own navigation and search. Documentation needs neither the API,
ROS, training data nor desktop windows.

| View | Source | Local address on the default port |
| --- | --- | --- |
| Developer wiki | `docs/`, `mkdocs.yml` | <http://127.0.0.1:8001/> |
| Developer wiki, English | Corresponding `.en.md` files under `docs/` | <http://127.0.0.1:8001/en/> |
| Internal wiki | `docs-internal/`, `mkdocs-internal.yml` | <http://127.0.0.1:8001/internal/> |

The language selector switches between German and English developer pages.
`mkdocs-static-i18n` builds both versions from their paired sources and
translates navigation and source headers for the selected language.

“Internal” identifies the intended audience; the local server provides no login
or access separation between the two paths.

## One-time preparation {#einmalig-vorbereiten}

The normal project installation includes `requirements-docs.txt`. For
documentation-only work, the following is sufficient from the repository root
in the active Python environment:

```bash
python -m pip install -r requirements-docs.txt
```

The starter does not install packages automatically. Documentation pins are
not a complete lockfile for all transitive dependencies.

## Build and view {#bauen-und-ansehen}

```bash
python scripts/wiki.py --build
```

Both strict builds must succeed before `var/docs-site/` is replaced. A failure
preserves the previous version and starts no server. `python scripts/wiki.py`
only hosts the existing export. Choose another port with `--port 8002`; stop
with Ctrl+C. The server binds to loopback. The build uses the same interpreter
as the starter and requires no Docker.

Export only, then validate:

```bash
python tools/build_docs.py
python tools/validate_docs_site.py
```

## Canonical sources {#kanonische-quellen}

Usage and contracts belong in the developer wiki; planning, ADRs, model
evaluation and research tools belong in the internal wiki. YOLO/LaRS guides
remain under `yolo-lars-maritime/docs/` and are included virtually without
importing training code. Similarly, existing publication plans from
`docs/development/publication*.md` appear only in the internal export. Do not
maintain a second copy.

Work reports under `docs/reports/` remain outside both wikis and their search.
The source header identifies the canonical file and its UTC modification day
from file metadata; this is not a Git commit date. Do not manually edit
generated files under `var/`.

## Check the wiki {#wiki-prufen}

[Repository validation](repository-validation.en.md#entwicklungsprufungen)
collects preflight, targeted regressions and export checks. Check both
navigations, search indexes, source headers, local links, anchors and images.
This does not replace an application run or native target-host acceptance.
