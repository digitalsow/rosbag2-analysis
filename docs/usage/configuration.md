# Konfigurationsreferenz

Die CLI liest standardmäßig `config/config.yaml`; `--config <pfad>` wählt eine
andere Datei. [Schnellstart](quickstart.md) beschreibt eine lokale Kopie.
Es gibt derzeit kein allgemeines Environment-Overlay oder automatische
Zusammenführung mehrerer Configdateien. Die Schreibweise **`aquisition`** ist
Bestandteil des bestehenden YAML-Vertrags.

![Pfadkontexte der YAML-Konfiguration: Cache, Excel und Downloads liegen beim Client; Bags und Exportwurzeln auf der API-Seite.](../assets/illustrations/configuration-contexts.svg)

## Aufnahmeprofile und automatische Zuordnung

Die kommentierte `config/profiles/base.yaml` definiert Sensorrollen und Adapter.
`boris_kluge.yaml` und `a_swarm_model.yaml` ergänzen Quellen für Boris Kluge bzw.
das A-SWARM-Modellschiff (1:10). Profil-YAML wird relativ zum Paket aufgelöst;
Laufkonfigurationen erhalten dadurch kein allgemeines Config-Overlay.

```yaml
recording_profile: auto  # auto | boris_kluge | a_swarm_model
profile_assignments:
  /recordings/my_model_trial/rosbag: a_swarm_model
```

Eine explizite Profil-ID hat Vorrang vor Zuordnungen zur exakten API-Aufnahme;
danach folgt die Erkennung anhand von Topic-Namen, ROS-Typen und Nachrichtenzahlen.
Dateinamen entscheiden nicht. Treffen mehrere Profile zu oder keines, stoppt die
Auflösung vor dem Datenabruf mit einem Auswahlhinweis. CLI: `--profile boris_kluge`
oder `--profile a_swarm_model`. Der Desktopdialog bietet eine manuelle Auswahl und speichert Zuordnungen
in seiner Laufkonfiguration.

Quelllisten sind geordnete Prioritäten; fehlende Rollen bleiben unverfügbar.
Leere `camera.topics` und `lidar.point_topics` verwenden die vorhandenen
Profilrollen. Explizite Listen bleiben erhalten und werden gegen die Aufnahme
geprüft. Der gemeinsame Client verwendet die vorhandenen Modellschiff-Adapter
für PX4-GPS, Quaternionen, Pixhawk-IMU und Motorbefehl 187. Rohdaten, Topic-Identität
und exakte Zeitstempel bleiben erhalten; interne Aliasstrukturen bedienen
bestehende Berechnungen. IMU und IMU-raw können dieselbe Quelle darstellen.
Es erfolgt keine neue NED-/ENU-Umrechnung oder Maßstabsänderung.

Die allgemeine Topic-Tabellenzuordnung liegt in `src/utils/topic_utils.py`.
Das Boris-Kluge-Profil benötigt dafür kein Add-on. Modellspezifische Adapter
werden nur für entsprechende Quellen geladen; im Veröffentlichungsexport ohne
`addons/local_model_ship` sind diese Modellfunktionen nicht enthalten.

Für A-SWARM unterstützt der Client auch das ältere [PX4-SensorGps-Format](https://docs.px4.io/v1.13/en/msg_docs/sensor_gps).
Fehlen gültige Positionen, enthält der Qualitätsbericht die Anzahl der verworfenen
Messungen. Die Rohwerte bleiben dann unter `nav_sat_fix_rejected` verfügbar.
Bei Pods-Aufnahmen verwendet das Profil nach den üblichen Quellen den ersten
verfügbaren NavSatFix-Empfänger von `/a_swarm/vl_1/fix` bis `/a_swarm/vl_4/fix`.
Die Ansicht „Schub und Ruder“ zeigt Drehzahl und Azimut für Bug und Heck auf
getrennten Achsen in U/min und Radiant. Diese Messwerte sind keine Schubkräfte.

Der Ergebnisschritt `profile.resolve` enthält ID, Quellrevision, Zuordnung und
gebundene Rollen. Kalibrierungsreferenzen gehören zum Profil; das Modellprofil
übernimmt keine Boris-Kamerakalibrierung. Aufgezeichnete URDF/TF und explizite
Overrides bestimmen weiterhin die Montagegeometrie. Ein Profil ersetzt keine
Kalibrierungsabnahme. Die Georeferenzierungs-API erhält die aufgelösten KISS-/
NavSatFix-Quellen; fehlende Quellen werden ausdrücklich deaktiviert. PX4-GPS wird
clientseitig für Tabellen/Karten angepasst; serverseitiger Punktwolken-Kartenbezug
verlangt weiterhin NavSatFix und passende Pose oder zwei Antennen. Alte
Laufdateien ohne `recording_profile` behalten den bisherigen Boris-Topicvertrag;
neue Konfigurationen verwenden `auto`.

## Defaults und Vorprüfung

„Pflicht“ bedeutet hier: Der Schlüssel muss für den genannten Ablauf angegeben
werden. Pfade, Bag-Identität und Zeitfenster werden nicht automatisch erfunden.
Werte in der getrackten Config sind bearbeitbare Vorgaben und können lokale
Aufnahmekontexte enthalten; sie sind keine allgemeingültigen Bibliotheksdefaults.

Die Vorprüfung verlangt ein YAML-Mapping ohne doppelte Schlüssel. Unbekannte
Operationen und HTTP-Optionen werden abgelehnt. Nicht jeder übrige Schlüssel
wird bereits gegen ein vollständiges Schema geprüft; ein akzeptiertes YAML
belegt noch keine verfügbaren Daten auf der API.

## Backend

Dieser Abschnitt verbindet den Client mit der ROSbag-Daten-API `db3_rest_api`.
`backend.base_url` ist deren erreichbare Serveradresse, etwa
`http://api-server.local:5001`, ohne `/api`-Zusatz oder Wiki-Pfad.
Welche Daten darüber geladen werden, zeigt die
[Aufrufübersicht](../operations/http-client.md#genutzte-api-aufrufe).

| Schlüssel | Default / Pflicht | Bedeutung |
| --- | --- | --- |
| `backend.base_url` | Pflicht | HTTP(S)-Basisadresse der `db3_rest_api`, ohne URL-Credentials, Query oder Fragment |
| `backend.http.connect_timeout_s` | 5 Sekunden beim normalen CLI-Client | Verbindungsbudget |
| `backend.http.request_timeout_s` | 300 Sekunden | Leseinaktivitätsbudget allgemeiner Abrufe |
| `backend.http.metadata_timeout_s` | 300 Sekunden | Leseinaktivitätsbudget Metadaten |
| `backend.http.export_timeout_s` | 1800 Sekunden | Leseinaktivitätsbudget großer Exporte |
| `backend.force_quit_token` | Legacy-Default `quit_process` | Nur für ausdrücklich aufgerufene Administration; normale Analysen verwenden keinen globalen Stop |

Timeoutwerte müssen endlich und positiv sein. Ein Lese-Timeout ist keine
maximale Gesamtdauer eines Downloads. Details und Fehlercodes:
[HTTP-Client](../operations/http-client.md).

## GNSS-Datenumfang und Positionsausdünnung

```yaml
gnss:
  mode: positions  # auto | positions | full; Standard: auto
  sample_every: 1  # 1 | 2 | 5 | 10; Standard: alle Positionen
```

`positions` lädt nur `/gnss_heck/nav_sat_fix`; `auto` reduziert reine
Positionsansichten, `full` erhält das vollständige Profil. Unvereinbare
Sensorplots werden vor Abruf abgelehnt. `sample_every` erlaubt 1, 2, 5, 10;
lokale Ausdünnung vor Cache/Berechnung erhält Endpunkte und Lückengrenzen.
Dieselben Optionen stehen im Dialog. Auswirkungen: [GPS](gps-route.md).

## Lokale und serverseitige Pfade

| Schlüssel unter `paths` | Kontext | Verwendung / Default |
| --- | --- | --- |
| `cache_dir` | Lokal, Pflicht | Vier Metadaten-/Zeitbereichsdateien; Kamera-ZIPs liegen relativ zu dessen Elternordner |
| `preconditions_dir` | Lokal, Pflicht | Ordner mit `preconditions.yaml`; normalerweise `./config/preconditions` |
| `excel_path` | Lokal, optional | Excel-Ziel; Default `./Versuchsuebersicht.xlsx` |
| `rosbag_dir` | API-Dateisystem | Vollständiger Original-Bag-Pfad; Pflicht bei Rohdatenabrufen und Raw-Exporten |
| `post_process_rosbag_dir` | API-Dateisystem, optional | Explizites Bag für nachverarbeitete Odometrie-Tabellen; ohne Angabe gilt `rosbag_dir`. Bei einem getrennten Ergebnis-Bag hier dessen Identität aus den API-Metadaten setzen |
| `sonar_export_dir`, `lidar_export_dir` | API-Dateisystem | Serverseitige Exportwurzeln der jeweiligen LAZ-Jobs |
| `local_sonar_out_dir`, `local_lidar_out_dir`, `local_kiss_out_dir` | Lokal | Download-/Entpackziele der jeweiligen LAZ-Jobs; bei Aktivierung Pflicht |

Relative lokale Pfade gelten aktuell **ab dem Arbeitsverzeichnis**, nicht ab
der Configdatei. Serverseitige Pfade müssen im API-Prozess bzw. Container
auflösbar sein; ein Windows-Clientpfad ist dort gewöhnlich nicht verwendbar.
Der Client prüft deren Existenz nicht lokal. Pro Arbeitskopie eigene Cache- und
Ausgabeordner verwenden; eine allgemeine Isolation gleichzeitiger Läufe ist
noch nicht implementiert. Details: [Ausgaben](outputs.md).

Den Standalone-Client deshalb aus der Repositorywurzel starten. Ein absoluter
Pfad hinter `--config` ändert die Bedeutung relativer Pfade innerhalb der YAML
nicht. Auch die Karten-Unterkonfiguration wird aktuell unter
`./config/plot_sub_configs/plot_route_map.yaml` im Arbeitsverzeichnis gesucht.

## Zeitfenster und Bag-Zuordnung

| Schlüssel unter `time_window` | Bedingung | Bedeutung |
| --- | --- | --- |
| `start_utc`, `stop_utc` | Aktiver Rohdatenabruf oder Raw-Export | Anfang/Ende der Aufnahmezeit, inklusive Grenzen |
| `post_start_utc`, `post_stop_utc` | Odometrie-Abruf oder KISS-LAZ-Job | Separates Fenster für Postprocessing-Daten |
| `bagfolder_name` | Berechnungs-Excel | Bag-Zuordnung zur vorhandenen Zeile in `Berechnungen` |
| `post_bagfolder_name` | KISS-LAZ-Job | Bag-Name für den entsprechenden API-Aufruf |

Zeitwerte als **Strings mit Zeitzone** schreiben, vorzugsweise UTC mit `Z`, etwa
`"2026-01-01T12:00:00.000000001Z"`. Maximal neun Nachkommastellen, Beginn kleiner
oder gleich Ende. Für den Lauf die tatsächlichen Aufnahmezeiten verwenden. Inaktive Postprocessing-Fenster dürfen leer bleiben.
Bag-Auswahl und Zeitfenster ersetzen keine durchgängige Bag-/Splitidentität;
die [Kompatibilitätsübersicht](../operations/api-compatibility.md) nennt Grenzen.

## Kamera-Topics und Wiedergabe

| Schlüssel unter `camera` | Default / Bereich | Wirkung |
| --- | --- | --- |
| `topics` | Explizite Bildtopicliste für Index/Viewer | Dialog belegt bagabhängig vor |
| `mode` | `first_frame` oder `stream` | Erster Frame je Topic oder fortlaufender Abruf |
| `max_fps` | 10; größer 0 bis 60 | Nur gemeinsame Neuzeichnungsrate |
| `source_rate` | `null` oder `{count: 10, unit: "s"}` | Frames je Topic/Aufnahmezeiteinheit; `s`, `min`, `h` |
| `prefetch_pages` | 2; 1–4 | Wartende ZIP-Seiten |
| `page_max_frames` | 128; 1–512 | Bilder je Seite |
| `page_max_bytes` | 16777216; 4096–67108864 | Ganzes ZIP einschließlich Manifest |
| `window_seconds` | 30; ganze Sekunden 1–3600 | Lokale Teilfenster, kein API-Parameter |
| `lidar_overlay` | `false` | Benötigt beide Sensorabfragen und Kamera-Viewer |
| `overlay_max_delta_ms` | 25; ganze ms 0–1000 | Inklusive Headerzeit-Toleranz |
| `overlay_matches_only` | `false` | Nur mit Overlay; bestätigte Paare, andere Kameras zeitlich zugeordnet |
| `detection.enabled`, `detection.model`, `detection.confidence` | `false`, `none`, 0.25 (größer 0 bis 1) | Benötigt Kamera-Viewer; registrierte Modell-ID, keine freien Pfade/URLs |

Jedes Teilfenster wird vollständig ausgeblättert; Cursor werden nicht in YAML
gespeichert. `first_frame` bleibt der echte erste Frame. Quellrate gilt für
Stream/Index/ZIP, Neuzeichnungsrate nur für Anzeige. Bedienung und Grenzen:
[Kamera](camera.md), [Quellrate](source-rate.md), [Overlay](camera-lidar-overlay.md).
Topicpaare/Kalibrierung stehen in `config/plot_sub_configs/camera_lidar_overlay.yaml`.

## Operationen aktivieren

Fehlende Abschnitte `aquisition`, `jobs`, `plots` gelten als leer; fehlende
Schalter als deaktiviert. Ein boolesches `true` aktiviert einen erforderlichen
Schritt. Ein Mapping erlaubt zusätzlich optionale Verarbeitung:

```yaml
jobs:
  download_camera_images_zip:
    enabled: true
    required: false
    max_items: 20
```

`enabled` muss im Mapping explizit boolesch sein; `required` ist standardmäßig
`true`. Ein optionaler Fehler bleibt als Teilresultat sichtbar. Nur der
Kamera-ZIP-Job unterstützt zusätzlich `items` und `max_items` als positive
Ganzzahlen; `items` hat bei gemeinsamer Angabe Vorrang. Ohne Limit werden alle
Indexeinträge des ausgewählten Kameratopics angefordert.

### Akquisition

| Schlüssel unter `aquisition` | Ergebnis / Voraussetzung |
| --- | --- |
| `fetch_gps_data` | GNSS-/Pose-/IMU-Daten des implementierten Sensorprofils; startet anschließend auch GNSS-Berechnungen |
| `post_process_odom_data` | Aufbereitete Odometrie im Postprocessing-Zeitfenster |
| `fetch_motors_data` | Motordaten des implementierten Profils |
| `fetch_anemometer_data` | Anemometerdaten des implementierten Profils |
| `fetch_lidar_timestamps` | LiDAR-Index; noch kein Datei-Export |
| `fetch_camera_timestamps` | Explizite Kameraauswahl; bei aktivem Viewer dessen Seitenabruf vorbereiten, sonst bagbezogener Bildindex |

### Jobs

| Schlüssel unter `jobs` | Zusätzliche Voraussetzung |
| --- | --- |
| `write_message_counts_excel` | Vorhandene Excel-Vorlage, Metadaten; zählt alle Bags im Cache |
| `write_calculation_results_excel` | `fetch_gps_data`, `bagfolder_name`, passende Berechnungszeile |
| `download_camera_images_zip` | Rohzeitfenster, Original-Bag-Metadaten, unterstütztes Kameratopic |
| `download_sonar_laz_tiles` | Rohzeitfenster, Bag-Pfad, Sonar-Exportwurzel und lokales Ziel |
| `download_lidar_laz_tiles` | Rohzeitfenster, Bag-Pfad, LiDAR-Exportwurzel und lokales Ziel; externe URDF optional |
| `download_kiss_local_map_laz_tiles` | Postprocessing-Zeitfenster/-Bag-Name und lokales KISS-Ziel |

### Plots und Viewer

Alle hier genannten Namen sind Schlüssel unter `plots`:

| Namen | Erforderliche Akquisition |
| --- | --- |
| `plot_gps_pose_over_time`, `plot_gps_pose_over_time_bug_vs_heck`, `plot_nav_sat_fix_over_time`, `plot_twist_over_time` | `fetch_gps_data` |
| `plot_imu_over_time`, `plot_imu_raw_over_time`, `plot_imu_and_imu_raw_over_time` | `fetch_gps_data` |
| `plot_magnetic_field_over_time`, `plot_barometric_pressure_over_time`, `plot_filter_status_over_time`, `plot_temperature_over_time` | `fetch_gps_data` |
| `plot_gnss_velocity_over_time`, `plot_gnss_acceleration_over_time` | `fetch_gps_data` und verwertbare berechnete Reihen |
| `plot_route_map` | `fetch_gps_data` und gültige GNSS-Fixes |
| `plot_route_map_all_odom` | Zusätzlich `post_process_odom_data` |
| `plot_motor_over_time_propulsion_and_steering`, `plot_motor_over_time_powerconsumption` | `fetch_motors_data` |
| `plot_anemometer_data_over_time` | `fetch_anemometer_data` |
| `plot_pose_w_over_anemometer_compass` | `fetch_gps_data` und `fetch_anemometer_data` |
| `show_camera_viewer` | `fetch_camera_timestamps` |
| `show_lidar_viewer` | `fetch_lidar_timestamps` |

Zusätzlich müssen die konkreten Topics/Spalten des jeweiligen Verbrauchers
vorliegen. Ein aktivierter Abruf allein garantiert keinen darstellbaren Plot.

## Karte und Sensorprofil

| Schlüssel | Default / Bedingung | Verwendung |
| --- | --- | --- |
| `map.mapbox_token` | Optionaler String | Für den OpenStreetMap-Hintergrund nicht erforderlich; bestehende Konfigurationen bleiben lesbar |
| `map.datasource` | Historischer Wert | Wird vom LiDAR-Viewer nicht mehr als Geometrieprofil ausgewertet |

Die zusätzliche Datei `config/plot_sub_configs/plot_route_map.yaml` wird aktuell
von einem festen Pfad relativ zum Repository-Root geladen. Unter `plot` wirken:

| Schlüssel | Fallback im Renderer | Bedeutung |
| --- | --- | --- |
| `gnss_max_points` | 8000 | Maximale GNSS-Punktzahl der Darstellung |
| `display_gnss_markers` | `true` | Einzelpunkte anzeigen |
| `gnss_marker_size` | 5 | Markergröße |
| `display_route_line` | `true` | Routenlinie anzeigen; nicht zusammen mit Markern deaktivieren |
| `zoom` | Automatisch | Expliziter Kartenzoom überschreibt automatischen Ausschnitt |
| `odom_max_points` | 8000 | Punktelimit der zusätzlichen Odometriespuren |

`display_boundaries`, `boundary_line_color` und `enable_depth` stehen noch in der
Subconfig, werden von den aktuellen Routenrenderern aber nicht ausgewertet.
Die LiDAR-Geometrie kommt aus der bagbezogenen API-Konfiguration.

## LiDAR-Konfiguration

| Schlüssel unter `lidar` | Default | Bedeutung |
| --- | --- | --- |
| `point_topics` | `[]` | Explizite Liste von PointCloud2-Topics; leer verwendet Kandidaten mit `lidar` im Namen |
| `target_frame` | `null` | Eindeutige aufgezeichnete Wurzel; andernfalls gemeinsamen Zielframe ausdrücklich angeben |
| `urdf_file` | `null` ohne Override | Lokale UTF-8-Datei; der Client sendet ihren XML-Inhalt im POST-Body an Diagnose und LAZ |
| `robot_description_topics` | `[]` | Optionale Topicliste für remappte Roboterbeschreibungen; sonst API-Erkennung |
| `tf_static_topics` | `[]` | Optionale Topicliste für remappte statische TFs; sonst API-Erkennung |

Topiclisten enthalten eindeutige absolute Topicnamen. `lidar.urdf_file: null`
verwendet die aufgezeichnete Konfiguration. Eine mitgelieferte aufnahmespezifische
URDF ist ein optionaler Override; vor Verwendung ihre Bag-Zuordnung prüfen.
`lidar.urdf_path` und `paths.urdf_path` sind entfernt; alte Werte nicht ungeprüft als
lokalen Pfad übernehmen. Fehlende/leere/nicht UTF-8-kodierte oder über 2 MiB große
lokale Dateien werden vor dem HTTP-Aufruf abgelehnt. URDF-/TF-Parsing bleibt bei der API.
Die UI bietet Topic-Auswahl, Zielframe und lokalen Dateidialog; die Auflösung verwendet
jeweils die aktuelle Bag-Auswahl. Details und Leerframe-Semantik:
[LiDAR anzeigen und exportieren](lidar.md).

## Zusätzliche Preconditions

`paths.preconditions_dir/preconditions.yaml` muss `plots` und `jobs` als
Mappings enthalten. Pro Operation ist ein nicht leeres `all` oder `any` aus
`type`/`key`-Bedingungen erlaubt; die bestehende Verschachtelung `_preconditions`
wird unterstützt. Die Datei ergänzt die festen Abhängigkeiten aus
`workflow_contract.py`. Sie führt keine neuen Operationen oder Ausführungsreihenfolgen ein.
