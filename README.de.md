# rosbag2-analysis

[Quellcode auf GitHub](https://github.com/digitalsow/rosbag2-analysis)

Veröffentlichungskandidat mit eingeschränktem Umfang. Modulversion: VERSION;
Quellstand und Dateiinventar: PUBLICATION_EXPORT.json. Bestehende Git-Historie
wird nicht übernommen. Die vollständige Startanleitung steht im [README](README.md).

Enthalten sind API-/Analysecode, Offline-Tests, öffentliche DE/EN-Anleitungen
und Lizenzhinweise. Training, Gewichte, private Daten, interne Wikis,
Forschungsbilder, Geometrien und experimentbezogene Kalibrierungsdateien sind
ausgeschlossen. Die Objekterkennung ist standardmäßig deaktiviert. Wie du einen
[eigenen Detektor mit optionalen Gewichten](docs/usage/camera.md#detector-plugin)
einbindest, erklärt das Wiki. Die interne Inferenz wird nicht mitgeliefert.
Für das LiDAR-Overlay brauchst du eine eigene freigegebene Kalibrierung.
Das Kalibrierverfahren bleibt einer separaten Veröffentlichung vorbehalten.

Das A-SWARM-Add-on `addons/local_model_ship` ist ausgeschlossen. Bereinigung
und Überführung folgen erst nach der Veröffentlichung. Boris Kluge verwendet
die gemeinsame Topic-Tabellenzuordnung und benötigt dieses Add-on nicht.
Modellprofile und Verweise bleiben im gemeinsamen Code; modellspezifische
Adapter und Plots gehören jedoch nicht zu diesem Export. Die bisherige
Clusterprüfung galt einem älteren Export; der aktuelle Kandidat benötigt eine
eigene Laufzeitprüfung.

Öffentliche Dokumentation: `python tools/build_docs.py` und
`python scripts/wiki.py --build`. Die Anleitungen beschreiben teilweise den
größeren Upstream-Umfang; für diesen Kandidaten gelten die genannten Ausschlüsse.
Native ROS-/Desktop-Prüfung, wissenschaftliche Validierung und Rechtefreigabe
sind durch den Export nicht nachgewiesen. Urheber- und Fremdlizenzen bleiben erhalten.

**Eingereichtes Manuskript** · *Multisensor Data Post-Processing for Maritime Robotics on Inland Waterways*. Das [Reproduktionsprotokoll](docs/research/reproducibility.md) ordnet Tests und Skripte den Versuchen zu und nennt die gesondert benötigten Daten.

Für die Offline-Tests `python -m pip install -r requirements-test.txt` nach Installation des Headless-Profils und dann `python -m pytest -m "not integration"` ausführen. Die Laufzeitnamen `db3_rest_api` und `post_processing_raw_data` bleiben in beiden Exporten erhalten.
