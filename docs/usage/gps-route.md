# GPS-Daten und Routenkarte

[Schnellstart](quickstart.md) einrichten, Original-Bag und UTC-Fenster prüfen.
Die ROSbag-Daten-API `db3_rest_api` liefert über `GET /download_topic_data` die
ausgewählten GNSS-/IMU-Topic-Tabellen. Qualitätsprüfung, Bewegungsrechnung und
Routenkarte entstehen anschließend in diesem Client; die API liefert keine fertige Karte.
Positionsansichten benötigen `/gnss_heck/nav_sat_fix` im gewählten Bag;
das vollständige Profil steht in `RosbagBackendClient.get_pose_gnss_imu_data`.

![GNSS-Abruf, Qualitätsprüfung und schematische Routenkarte; Berechnungen und Kartenplot liefern getrennte Ergebnisse.](../assets/illustrations/gnss-route-flow.svg)

## Ablauf

1. `aquisition.fetch_gps_data: true` und `plots.plot_route_map: true` setzen;
   nicht benötigte Schalter deaktivieren.
2. `gnss.mode` wählen: `auto` reduziert reine Positionsansichten,
   `positions` lädt nur NavSatFix und verbietet unvereinbare Sensorplots,
   `full` lädt das vollständige GNSS-/IMU-/Lageprofil.
3. Optional `gnss.sample_every` auf 2, 5 oder 10 setzen (Default 1). Die lokale
   Ausdünnung vor Cache/Berechnung erhält Endpunkte, ungültige Fixes und deren
   Nachbarn; sie spart keine bereits übertragenen Daten und kann Kennwerte ändern.
4. Aus dem Repository starten:

```bash
python scripts/main.py --config var/config.local.yaml --json
```

Für Odometrievergleiche `plot_route_map_all_odom`, `aquisition.post_process_odom_data`
und das eigene Postprocessing-Fenster verwenden.

## Wie werden Geschwindigkeit und Beschleunigung berechnet?

Für den Heckempfänger `gnss_heck.nav_sat_fix` beide Felder des ROS-Headers
und alle Positionspunkte behalten (`gnss.sample_every: 1`). Der reduzierte
Positionsabruf genügt. Die Bewegungsrechnung braucht weder Twist noch IMU.
Das Bag-Zeitfenster bestimmt die Auswahl, die Header-Zeit das Messintervall.
Identische Header behalten die erste gültige Nachricht. Rückwärts laufende Zeiten
und unvollständige Header-Spalten sind Fehler. Ohne Header dient die Aufnahmezeit
als eigene Zeitbasis, bevorzugt `bag_timestamp_ns`.

In UTM-Zone 33N werden die horizontalen Abstände in EPSG:32633 berechnet,
außerhalb geodätisch auf WGS84. Die Strecke summiert gültige Positionsschritte
vor der Geschwindigkeitsfilterung. Positionssprünge können die Summe erhöhen.
Die Beschleunigung beschreibt die Änderung des Geschwindigkeitsbetrags entlang
der Bahn. Sie enthält keine Querbeschleunigung.

Bei 50 Hz (Median 18 bis 22 ms) und vollständiger Abtastung gilt folgender Ablauf.

1. Strecke durch die exakte Header-Zeitdifferenz teilen. Ungültige Fixes und
   Zeitabstände ab 100 ms trennen die Segmente.
2. Hampel-Variante des lokalen Versuchs verwenden. Zentrierte gleitende Mediane
   über je 3 s liefern zuerst die Geschwindigkeit und dann die absolute Abweichung
   vom jeweiligen lokalen Median. Ausreißer oberhalb des größeren Grenzwerts
   von 0,05 m/s und dem 3 × 1,4826-Fachen dieser zweiten Reihe entfallen.
3. Ab dem ersten verbleibenden Geschwindigkeitswert im Segment linear auf
   20 ms interpolieren. Lücken ab 100 ms bleiben offen. Ohne 151 Rasterpunkte
   entfällt der Fit für diesen Abschnitt.
4. Savitzky-Golay mit 151 Punkten und Grad 2 auf der interpolierten Reihe
   berechnen. Geschwindigkeit und erste Ableitung stammen aus demselben Fit.
   An den Rändern können einseitige Fits die Extremwerte beeinflussen.

Die beiden Bewegungsdiagramme zeigen oben die Rohwerte und unten auf eigener
Skala den türkisfarbenen Fit bzw. seine Ableitung. Orange Kreuze markieren
in der Geschwindigkeit die vom Hampel-Test verworfenen Werte, blaue Punkte
die übrigen. Bei der Beschleunigung markieren die Kreuze Rohdifferenzen
Δv/Δt, an denen mindestens eine verworfene Geschwindigkeit beteiligt ist.
Für die Beschleunigung gibt es keinen eigenen Ausreißertest.

Reihen ohne Header, mit anderer Rate oder expliziter Ausdünnung verwenden
native Zeitintervalle (`native_intervals`). Ein einzelnes Intervall unter
0,5 s liefert dort nur eine Strecke. Der Qualitätsbericht nennt Zeitquelle,
Filter, Duplikate, Ausschlüsse und Lücken. `partial_coverage` weist auf
eingeschränkte Abdeckung hin. Der Web-Export enthält die segmentierte Zeitreihe
als `calculated-gnss_motion-*.csv.gz`.

### Ausgewählte Aufzeichnungen lokal nachrechnen

```bash
python scripts/main_local.py --store var/cache/extracted_data_all.sqlite3 --bag rosbag_20260313_105309 --figures rosbag_20260313_105309 --output var/gnss-study
```

`--bag` pro gewünschter Aufzeichnung wiederholen. Alternativ liest
`--parquet-dir` anstelle von `--store` genau eine Heck-NavSatFix-Tabelle
`<Bagname>.parquet` je Auswahl. Das Ziel muss neu sein. Es enthält
`summary.csv`, `quality.json` und die Bewegungsreihen als Parquet.
`--figures` ergänzt für eine gültige 50-Hz-Fahrt die Zwischenwerte, den Vergleich
der Fenster 25, 51, 151 und 301 sowie Grafiken in PNG und PDF.
`timing.csv` trennt die historische Millisekundenanzeige mit Gleitkommavergleich
von der strikten Prüfung auf mehr als 1 ms. `steps.csv` enthält zusätzlich die
Vergleichsmaske mit einem einzigen Median je Fenster ohne Mindestschwelle.
