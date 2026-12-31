# Wikis bauen und pflegen

Markdown ist die Quelle. Developer- und internes Wiki werden zusammen gebaut,
besitzen aber jeweils eine eigene Navigation und Suche. Für die Dokumentation
werden weder API, ROS, Trainingsdaten noch Desktopfenster benötigt.

| Ansicht | Quelle | Lokale Adresse beim Standardport |
| --- | --- | --- |
| Developer-Wiki | `docs/`, `mkdocs.yml` | <http://127.0.0.1:8001/> |
| Developer-Wiki, Englisch | Zugehörige `.en.md`-Dateien unter `docs/` | <http://127.0.0.1:8001/en/> |
| Internes Wiki | `docs-internal/`, `mkdocs-internal.yml` | <http://127.0.0.1:8001/internal/> |

Die Sprachwahl wechselt zwischen den deutschen und englischen Developer-Seiten.
`mkdocs-static-i18n` baut beide Fassungen aus den zusammengehörigen Quellen und
übersetzt Navigation und Quellheader entsprechend der gewählten Sprache.

„Intern“ bezeichnet die Zielgruppe; der lokale Server bietet keine Anmeldung
oder Zugriffstrennung zwischen den beiden Pfaden.

## Einmalig vorbereiten

Die normale Projektinstallation enthält `requirements-docs.txt`. Für reine
Doku-Arbeit genügt aus dem Repository-Root in der aktiven Python-Umgebung:

```bash
python -m pip install -r requirements-docs.txt
```

Der Starter installiert keine Pakete automatisch. Die Doku-Pins sind keine
vollständige Sperrdatei aller transitiven Abhängigkeiten.

## Bauen und ansehen

```bash
python scripts/wiki.py --build
```

Beide strikten Builds müssen erfolgreich sein, bevor `var/docs-site/` ersetzt
wird. Ein Fehler erhält den vorherigen Stand und startet keinen Server.
`python scripts/wiki.py` hostet nur den vorhandenen Export. Mit `--port 8002`
einen anderen Port wählen; Beenden mit Ctrl+C. Der Server bindet an Loopback.
Der Build verwendet denselben Interpreter wie der Starter und benötigt kein Docker.

Nur exportieren und anschließend prüfen:

```bash
python tools/build_docs.py
python tools/validate_docs_site.py
```

## Kanonische Quellen

Nutzung und Verträge gehören ins Developer-Wiki; Planung, ADRs, Modellbewertung
und Forschungswerkzeuge ins interne Wiki. Die YOLO-/LaRS-Anleitungen bleiben
unter `yolo-lars-maritime/docs/` und werden ohne Trainingsimports virtuell
eingebunden. Ebenso erscheinen die bestehenden Veröffentlichungspläne aus
`docs/development/publication*.md` nur im internen Export. Keine zweite Kopie pflegen.

Arbeitsberichte unter `docs/reports/` bleiben außerhalb beider Wikis und ihrer
Suche. Der Quellheader nennt die kanonische Datei und deren UTC-Änderungstag aus
Dateimetadaten; das ist kein Git-Commitdatum. Generierte Dateien unter `var/`
nicht manuell bearbeiten.

## Wiki prüfen

Die [Repository-Validierung](repository-validation.md#entwicklungsprufungen)
bündelt Preflight, gezielte Regressionen und Exportprüfung. Beide Navigationen,
Suchindizes, Quellheader, lokale Links, Sprungmarken und Bilder prüfen.
Einen Anwendungslauf oder native Zielhostabnahme ersetzt das nicht.
