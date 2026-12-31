# Glossar

| Begriff | Bedeutung in diesem Repository |
| --- | --- |
| Bag / Rosbag | Aufgezeichnete ROS2-Daten mit Topic-Nachrichten und Aufnahmezeiten; kann mehrere Dateien umfassen |
| Daten-API / `db3_rest_api` | Separater HTTP-Dienst, der ROS-2-Bags auf dem Server liest und diesem Client Metadaten, Tabellen, Bilder und Punktwolken liefert; siehe [Zuständigkeiten](../README.md#verwendete-daten-api) |
| DB3 | SQLite-basierter Rosbag-Speicher; Message-IDs gehören zur jeweiligen Datenbank |
| MCAP | Alternativer Rosbag-Speicher; besitzt keine SQLite-Message-ID |
| Split | Teil-Datei einer Bag; ein Dateiname allein identifiziert sie nicht global |
| Topic | Benannter Nachrichtenkanal, etwa ein GNSS- oder Kamerastream |
| Metadaten | Bag-/Topic-Informationen und Zeitbereiche, die von der API abgefragt und lokal gespeichert werden |
| Aufzeichnungszeit (Aufnahmezeit) | Zeitpunkt der Speicherung einer Nachricht in der Bag; häufig als Nanosekunden seit Unix-Epoche |
| Headerzeit | Sensor-/Nachrichtenzeit aus `header.stamp`; kann von Aufnahmezeit abweichen |
| UTC / ns | Zeitzonenbezug bzw. Nanosekunden; genaue ns-Werte nicht über unpräzise Gleitkommazahlen transportieren |
| Zeitfenster | Auswahl von Anfang bis Ende auf einer definierten Zeitbasis; die Raw-API filtert inklusive Grenzen |
| Original / Postprocessing | Aufgezeichnete Quelldaten bzw. daraus erzeugte Bag-Daten; eigene Zeitfenster und Metadaten |
| Index | Tabelle mit Referenzen auf Nachrichten; enthält noch nicht automatisch die Bild-/Punktwolkenpayload |
| Ordinal | `timestamp_ordinal` zählt ab null die früheren Nachrichten mit gleicher Aufzeichnungszeit im selben Split und Topic. Ein Seitenwechsel setzt ihn nicht zurück. |
| GNSS / GPS | Satellitengestützte Positionierung; Schalternamen verwenden historisch `gps` |
| Fix | Als gültig ausgewiesene GNSS-Lösung; Koordinaten allein garantieren keinen gültigen Fix |
| Odometrie | Geschätzte Bewegung/Pose; benötigt zum Vergleich passende Zeit- und Koordinatenbezüge |
| URDF | Beschreibung eines Roboters einschließlich Sensorpositionen; im LAZ-Export API-seitig verwendet |
| Parquet / Arrow | Tabellarisches Speicherformat und zugehörige Typ-/Metadatenrepräsentation |
| NPZ / NPY | NumPy-Container bzw. einzelnes Array; ein NPZ-Sensorpayload und ein XYZ-NPY-Export sind verschiedene Formate |
| LAZ | Komprimierte Punktwolkendatei; der Client lädt entsprechende API-Exporte als ZIP |
| Akquisition | Abruf benötigter Daten; YAML-Abschnitt heißt aus Kompatibilitätsgründen `aquisition` |
| Job | Hier ein Export-/Schreibschritt; noch kein persistenter Hintergrundauftrag mit Queue |
| Erforderlich / optional | Steuert die Bewertung fehlgeschlagener Schritte; optional bedeutet nicht unsichtbar |
| Teilresultat / `partial` | Mindestens ein angefordertes Ergebnis ist unvollständig, andere Ergebnisse können nutzbar sein |
| Artefakt | Erzeugte Datei bzw. Verweis darauf; nicht jede interne Tabelle wird automatisch als Datei gespeichert |
| Cache | Lokal gespeicherte API-Metadaten; aktuell bei jedem Refresh neu abgefragt |
| Headless | Ausführung ohne interaktive Desktopdarstellung; vollständige Paket-/Importtrennung ist noch geplant |
| Standalone | Nutzung dieses Repositories mit Daten-API, mit eigener CLI und optionalem Desktopdialog |
| ADR | Versionierte Begründung einer Architekturentscheidung; Nummerierung gilt pro Repository |
