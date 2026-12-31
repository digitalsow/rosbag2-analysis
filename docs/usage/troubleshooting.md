# Fehlersuche

Mit `--json` stehen Schrittcode, Meldung, `quality` und `artifacts` strukturiert
zur Verfügung; Logs erscheinen auf stderr. Den fehlgeschlagenen Schritt zuerst
prüfen. Ein späteres `dependency_failed` ist häufig die Folge eines früheren
Abruf- oder Berechnungsfehlers. Die Gesamtstatus-/Exitcode-Tabelle steht in der
[Pipeline-Referenz](../operations/pipeline.md#start-und-ergebnis).

| Symptom / Code | Ursache prüfen | Nächster Schritt |
| --- | --- | --- |
| `invalid_config`, Exit 2 | YAML-Typen, doppelte Schlüssel, bekannte Operationen, ISO-Zeitfenster und Preconditions | Mit der [Konfigurationsreferenz](configuration.md) abgleichen; Strings für Zeiten und echte Boolesche Werte verwenden |
| `connection_error` | API-Prozess, `backend.base_url`, veröffentlichter Port und Netzwerkzugang | Adresse mit API-Betreiber abgleichen; ein lokal gebundener Remote-Port ist vom Client nicht automatisch erreichbar |
| `timeout` | Verbindungs- oder Leseinaktivität, lang laufender API-Export | Passendes HTTP-Budget prüfen; Serverzustand klären, bevor ein Export erneut gestartet wird |
| `busy`, HTTP 429 | Andere Arbeit belegt die API | Warten, ggf. `retry_after` beachten; keinen fremden Auftrag global stoppen |
| `http_error`, HTML statt Daten | Falscher Port/Pfad, Proxy, Redirect oder Serverfehler | `endpoint` und `status_code` prüfen; API-Logs heranziehen, nicht die Wiki-Adresse als Daten-API verwenden |
| Ungültige Metadaten / numerischer Zeitbereich | API liefert nicht den erwarteten vierteiligen Vertrag oder ns-Zahlen statt ISO-Strings | Unterstützten Serverstand und betroffenen Bag prüfen; veralteten API-Prozess neu starten lassen |
| `missing_metadata` | `paths.rosbag_dir` stimmt nicht mit einem entdeckten Bag-Pfad überein | Vollständigen API-Pfad aus `metadata.json` übernehmen; Lesbarkeit der Bag auf der API prüfen |
| `no_data` | Leeres Zeitfenster, fehlende Fixes, leeres Topic oder leeres Bildpaket | Zeitbasis und Topic-Metadaten vergleichen; Fenster innerhalb der Aufnahme wählen |
| `missing_columns`, `invalid_data` | Daten entsprechen nicht dem Sensorprofil oder sind zeitlich/inhaltlich ungültig | Tatsächliche Spalten und Topic-Typen prüfen; kein Umbenennen allein zur Unterdrückung des Fehlers |
| `insufficient_data`, `invalid_time_order` | Zu wenige GNSS-Samples oder nicht streng ansteigende Aufnahmezeiten | Mindestens zwei gültige Samples wählen; doppelte/rückläufige Zeiten anhand der Datenquelle klären |
| `invalid_camera_topic` / fehlende `camera.topics` | Keine explizite Bildauswahl oder Auswahl passt nicht zum aktuellen Bag | Image-/CompressedImage-Topics markieren und für den Viewer übernehmen; nach Bagwechsel prüfen |
| 404 auf `/camera_frames` | Laufender API-Prozess besitzt den Seitenendpunkt nicht oder falsche API-Adresse | API-Stand/Adresse prüfen und Service aktualisieren; der Viewer fällt nicht auf Einzelabrufe zurück |
| Kamera-Cursor / Quelländerung (400/409) | Cursor abgelaufen, Auswahl oder Bagdateien verändert | Viewerlauf ohne alten Cursor neu beginnen; Aufzeichnung während des Abrufs unverändert lassen |
| Kamera-Limit (413) | Einzelbild passt nicht ins Bytebudget oder serverseitige Ressourcengrenze erreicht | Meldung prüfen, `camera.page_max_bytes` im zulässigen Bereich erhöhen oder Zeit-/Topicauswahl verkleinern |
| `camera_source_limit`: „Window covers more than … MCAP chunks“ | Zu viele überlappende MCAP-Chunks im angefragten Zeitfenster; Seitenlimits verkleinern diesen Katalog nicht | Der Viewer verwendet automatisch 30-Sekunden-Fenster und unterteilt bei genau diesem Fehler begrenzt weiter. Bei weiterhin erreichtem Limit `camera.window_seconds` verkleinern bzw. Quelle prüfen; siehe [Kamera](camera.md) |
| Kamera-Format (415) | Nicht unterstützte komprimierte Bildpayload | Unterstütztes JPEG-/PNG-Topic oder passendes Raw-Topic wählen; MCAP-Chunkkompression ist davon unabhängig |
| `unsupported_encoding` | Raw-Kamerabild hat ein nicht unterstütztes Encoding | Bildtyp und Encoding mit der [Kamera-Anleitung](camera.md) abgleichen |
| `missing_identity` / Fehler bei Bildreferenzen | Verzeichnis, Split, exakte ns-Zeit oder DB3-ID fehlt bzw. ist mehrdeutig | Originalindex verwenden; keine gerundeten Zeiten oder erfundenen MCAP-IDs einsetzen |
| `write_failed` | Excel-Ziel gesperrt, falsche Vorlage, mehrdeutige Zuordnung oder fehlende Tabellenstruktur | Mappe schließen und Pfad/Blätter/Header prüfen; Details der Writer-Meldung lesen |
| `render_unavailable` | Desktop-/Grafikumgebung öffnet kein Fenster | Open3D-/Grafikinstallation prüfen oder einen Datei-Export verwenden; `--no-wait` ersetzt keine Grafikinstallation |
| `point_topics_required` | Unklassifizierte PointCloud2-Topics ohne LiDAR-Namenskonvention | Gewünschte Topics im UI oder unter `lidar.point_topics` ausdrücklich auswählen |
| `missing_transform`, `missing_frame_id`, `target_frame_required` | Aufgezeichnete Framekette fehlt oder ist mehrdeutig | Zielframe und API-Diagnose prüfen; optional gültige URDF als Override angeben |
| `dynamic_transform_not_supported` | Die benötigte Kette enthält eine bewegliche Verbindung | API unterstützt derzeit nur statische Auflösung; keine geratene Ersatztransformation verwenden |
| Warnung `all_frames_empty` | Alle gelesenen LiDAR-Frames enthalten null Punkte | Gültiger Lauf, kein Fehler; Aufnahme und gewähltes Zeitfenster bei Bedarf fachlich prüfen |
