# Repository-Validierung

[`tools/validate_repository.py`](../../tools/validate_repository.py) prüft den
Checkout lesend, ohne Pipeline, API, Training, Desktop oder Containerstart.

```bash
python tools/validate_repository.py
python tools/validate_repository.py --json
python /path/to/post_processing_raw_data/tools/validate_repository.py --root /path/to/post_processing_raw_data
```

Standardroot ist die Scriptposition; `--root` wählt einen anderen Checkout.
Exit **0** bedeutet bestanden, **2** Fehler; JSON verwendet `schema_version=1`
und aggregierte benannte Prüfgruppen.

## Prüfungen im Veröffentlichungsexport

`tools/validate_repository.py` prüft die vollständige Entwicklungsumgebung
einschließlich interner Dateien und gehört nur zum Quellrepository.
Im Export `python -m pytest -m "not integration"`, `python tools/build_docs.py`
und `python tools/validate_docs_site.py` ausführen. `PUBLICATION_EXPORT.json`
enthält den Umfang und die SHA-256-Prüfsummen des erzeugten Dateistands.
Die weiteren Schritte dieser Seite gelten für das Quellrepository.

## Umfang und Voraussetzungen

| Gruppe | Prüft |
| --- | --- |
| `required_paths`, `python_syntax` | Einstiegspunkte/Dateien und Python-Syntax ohne Anwendungsausführung |
| `documentation` | Lokale Links und geschlossene Codeblöcke, auch in Arbeitsberichten |
| `configuration` | YAML/Preconditions, Pipeline-Preflight, Wiki-Navigation/Quellen/Output und Doku-Pins |
| `transport_contract` | Ressourceninterface, keine direkten Requests-Bypässe/automatischen Globalstopps |
| `submodules` | Sichere Pfade und `.gitmodules`/Gitlink-Konsistenz |
| `tracked_artifacts` | Neue Runtime-/Daten-/Modell-/Credential-Artefakte gegen explizite historische Ausnahmen |

Strukturelle Prüfungen benötigen Python 3.10+ und Git; vollständiger Preflight
die Projektabhängigkeiten aus `requirements.txt`, insbesondere PyYAML, NumPy,
pandas und PyArrow. Reine Doku-Pakete genügen nicht. Git wird nur für Inventare
mit aufrufbezogenem `safe.directory` verwendet; keine globale Konfigurationsänderung.
Configprüfung importiert reine Hilfsmodule, keine Trainingsskripte oder echten Daten.
Relative Pfade werden für den Preflight am ausgewählten Repositoryroot aufgelöst.

Wiki-Hookmappings werden als AST-Daten gelesen. Jede veröffentlichte Seite
braucht eindeutige Navigation; `docs/reports/` bleibt aus Export/Suche ausgeschlossen.
Der Validator baut kein Wiki und belegt kein Laufzeitverhalten.

## Entwicklungsprüfungen

In der eingerichteten Projektumgebung aus dem Repositoryroot:

```bash
python tools/validate_repository.py
python -B -m unittest discover -s tests -v
git diff --check
```

Für Wiki-/Buildhelper-Änderungen die passenden vorhandenen Regressionen wählen:

```bash
python -B -m unittest discover -s tests -p test_documentation_site.py -v
python -B -m unittest discover -s tests -p test_wiki.py -v
python -B -m unittest discover -s tests -p test_validate_repository.py -v
python -B -m unittest discover -s tests -p test_validate_docs_site.py -v
```

Danach [strikten Wiki-Build](documentation-site.md) und Exportprüfung ausführen:

```bash
python tools/build_docs.py
python tools/validate_docs_site.py
```

Die Exportprüfung vergleicht HTML-Seiten, kanonische Quellpfade, lokale
Links/Assets/Sprungmarken und Suchindex. Wiki-/Exporttests verwenden die
Standardbibliothek; Validatorregressionen zusätzlich die Configabhängigkeiten.
Gerenderte breite und schmale Ansichten gemäß [Wiki-Prüfung](documentation-site.md#wiki-prufen)
kontrollieren. Lokale Fixtures belegen keine native ROS-/Desktop-Abnahme.

## Quellarchive, Fehler und Abnahme

Ein bewusst exportiertes Archiv ohne Git-Metadaten verlangt explizit:

```bash
python tools/validate_repository.py --root /path/to/archive --archive --json
```

Dieser Modus weist die fehlende Git-/Artefaktprüfung als Grenze aus. Ohne
`--archive` ist fehlendes Git-Inventar ein Fehler. Clone-/Laufzeitabnahme muss
Submodulverfügbarkeit und native Ausführung zusätzlich prüfen.
Regressionen: [`test_validate_repository.py`](../../tests/test_validate_repository.py).
Mögliche spätere Automatisierung: CI-Planung.
