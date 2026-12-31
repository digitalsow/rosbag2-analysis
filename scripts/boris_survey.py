"""Create the reproducible Boris Kluge survey tables from cached API evidence."""
import argparse
from datetime import date
import openpyxl
import hashlib
import json
from pathlib import Path

import pandas as pd

from scripts.fetch_survey import select
from src.core.recording_profiles import load_profiles, bind_roles
from src.core.survey_inputs import STERN, catalog_counts, read_config, read_index, load_stern, stamp

SENSORS = {
    'Heck GNSS': STERN, 'Bug GNSS': '/gnss_bug/nav_sat_fix', 'Certus': '/certus_evo/nav_sat_fix',
    'IMU Heck': '/gnss_heck/imu', 'IMU Bug': '/gnss_bug/imu',
    'LiDAR vorn': '/lidar_front/points_raw', 'LiDAR achtern': '/lidar_aft/points_raw',
    'LiDAR links': '/lidar_left/points_raw', 'LiDAR rechts': '/lidar_right/points_raw',
    'LiDAR weit': '/lidar_long_range_left/points_raw',
    'Bild achtern': '/aft/camera/image_raw/compressed', 'Bild rechts': '/right/camera/image_raw/compressed',
    'Bild vorn': '/front/camera/image_raw/compressed', 'Bild links': '/left/camera/image_raw/compressed',
    'Antrieb Ist': '/antrieb/istwerte', 'Antrieb Soll': '/antrieb/sollwerte', 'Antrieb Status': '/antrieb/status',
    'Wind': '/hd52_3d/data', 'AIS eigen': '/ais/ownship/navsatfix', 'Sonar': '/sonar_pointcloud',
    'Unter Wasser': '/in_water_pointcloud', 'TF statisch': '/tf_static', 'TF dynamisch': '/tf',
    'URDF': '/robot_description'
}


def sheet(title, columns, widths, formats=None):
    cols = columns.split('|')
    assert len(cols) == len(widths), (title, len(cols), len(widths))
    return dict(title=title, cols=cols, widths=widths, formats=formats or {}, rows=[])


def layout():
    return {
        'Fahrten': sheet('Boris Kluge   /   Katalog und Prüfumfang 2026',
            'ID|Tag UTC|Verzeichnis|Beginn UTC|Ende UTC|Dauer min|MCAP|GB|Meldungen|Topics aktiv|Topics leer|Rollen aktiv|Index Zeilen|Indexanteil|URDF Haupttopic|GNSS-Quelle|Fix gültig|Weg 1 Hz km|Hinweis|Manöver laut Handliste',
            [8,14,34,13,13,11,8,11,15,10,10,10,15,12,17,21,12,12,55,64],
            dict(C='dd.mm.yyyy',E='hh:mm:ss',F='hh:mm:ss',G='0.00',I='0.000',O='0.00%',R='0.00%',S='0.000')),
        'Sensoren': sheet('Nachrichten je ausgewähltem Topic   /   leer bedeutet im Katalog nicht gelistet',
            'ID|Verzeichnis|'+'|'.join(SENSORS),[8,34]+[12]*len(SENSORS)),
        'Routen': sheet('Heck-GNSS   /   Strecken und räumliche Ausdehnung',
            'ID|Verzeichnis|Fixes|Gültig|Ungültig|Gültig %|Abschnitte|Pausen > 1 s|Belegt s|Rohweg m|Weg 1 Hz m|Diagonale m|Start °N|Start °E|Ende °N|Ende °E|Süd °N|West °E|Nord °N|Ost °E|Quelle|GNSS-Frame',
            [8,34]+[12]*10+[14]*8+[22,22],dict(H='0.00%',J='0.00',K='0.00',L='0.00',M='0.00',**{k:'0.000000' for k in 'NOPQRSTU'})),
        'Zeitvergleich': sheet('Heck-GNSS   /   identische Positionspaare für beide Geschwindigkeiten',
            'ID|Verzeichnis|Rohdaten n|Doppelt Bag|Doppelt Header|Header fehlt|Header rückwärts|Gleich bei gültigem Fix|Davon Ort anders|Paare beide Δt > 0|Bag ≥ 10 m/s|Header ≥ 10 m/s|Beide ≥ 10 m/s|Bag ≥ 100 m/s|Header ≥ 100 m/s|Max. Bag m/s|Max. Header m/s|P99 Bag m/s|P99 Header m/s|Median Bag ms|Median Header ms|Quelle|Min. Δt Bag ns|Min. Δt Header ns',
            [8,34]+[12]*13+[14]*6+[22,16,16], {k:'0.000' for k in 'QRSTUVW'}),
        'Modelle': sheet('Aufgezeichnete Fahrzeugbeschreibungen   /   jede URDF-Nachricht einzeln',
            'ID|Datei|Topic|Version|XML|Roboter|Links|Gelenke|Wurzel|Fehlerdetail|Bag-Zeit UTC|SHA-256',
            [8,39,30,16,13,21,10,10,24,61,40,74]),
        'Dateien': sheet('Speicherdateien   /   Umfang und zeitliche Abdeckung im Index',
            'ID|Datei|Größe Byte|GB|Index Zeilen|Topics aktiv|Erste Bag-Zeit UTC|Letzte Bag-Zeit UTC|Spanne s|URDF Haupttopic|Format|Heck-Fixes|Gültig|Doppelt Header|Weg 1 Hz m|Pausen > 1 s|Abstand vorher s',
            [8,40,20,12,15,10,39,39,13,17,13,13,13,12,12,12,14],dict(E='0.000',J='0.000',P='0.00',R='0.00')),
        'Frames': sheet('Punktwolken   /   beobachtete Frames und Auflösung laut API',
            'ID|Topic|Frame|Nachrichten|Auflösung|API-Hinweis',[8,42,33,15,27,51]),
        'Topics': sheet('Topic-Inventar   /   Nachrichten und Zeitabstände im gelieferten Index',
            'ID|Topic|Status|Katalog n|Index n|Abweichung n|Doppelt Bag|Gleich in Folge|Rückwärts|Median ms|P99 ms|Max. Δt s|Pausen|Spanne %|Beginn nach s|Endlücke s|Header n|Doppelt Header|Quelle Header|Rolle|ROS-Typ|Verzeichnis',
            [8,49,15]+[12]*15+[18,24,43,34],dict(K='0.000',L='0.000',M='0.000',O='0.00%',P='0.000',Q='0.000')),
        'Pruefliste': sheet('Prüfhinweise   /   Abweichungen und offene Nachweise',
            'ID|Bereich|Befund|Nächste Prüfung|Verzeichnis',[8,21,67,71,34]),
        'Abdeckung': sheet('Verfügbarkeit und zeitliche Abdeckung   /   ausgewählte Sensortopics',
            'Sensor|Aktiv|Leer|Fehlt|Aktiv %|Meldungen|Mit Index|Spanne ≥ 90 %|Median Hz|Median Spanne|Max. Pause s|Bag doppelt|Topic',
            [21,10,10,10,12,16,12,12,13,13,14,12,45],dict(F='0.0%',J='0.00',K='0.00%',L='0.000')),
        'Spitzenwerte': sheet('Prüfpaare   /   größter Geschwindigkeitswert je Zeitbasis im Heck-GNSS',
            'ID|Maximum nach|Zeile A|Zeile B|Abstand m|Δt Bag ns|Δt Header ns|Bag m/s|Header m/s|Bag A|Bag B|Header A|Header B|Verzeichnis',
            [8,14,10,10,14,16,16,13,13,28,28,28,28,34],dict(F='0.000000',I='0.000',J='0.000')),
        'Methodik': sheet('Leseschlüssel   /   Herkunft und Grenzen der Auswertung',
            'Bereich|Merkmal|Definition und Aussage',[21,31,109])
    }

def manual_rows(path):
    book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    rows = {r[2]:r[11] for r in list(book['Uebersicht_Manuell'].values)[2:] if r[2]}
    previous = {Path(r[2]).name for r in book['Message_Counts'].values
                if isinstance(r[2], str) and '/bagfiles/rosbag' in r[2] and '2026' in r[2]}
    book.close()
    return rows, previous


def analyse(work, archive, book):
    sheets = layout()
    rows = {k:v['rows'] for k,v in sheets.items()}
    manual, previous = manual_rows(book)
    catalog = json.loads((work/'metadata.json').read_bytes())
    bags = select(catalog, 2026)
    if not bags:
        raise ValueError('No Boris Kluge bags selected')
    profile = load_profiles()['boris_kluge']
    plots = []
    for i, (name, (key, meta)) in enumerate(bags.items(), 1):
        label = f'B{i:02d}'
        a, b = [pd.Timestamp(t) for t in meta['time_range']]
        seconds = (b.value-a.value)/1e9
        counts, types = catalog_counts(meta)
        roles = bind_roles(profile, meta)
        cfg, sizes, models, frames = read_config(work, name, key, meta)
        index, files, stern = read_index(work/(name+'.index.zip'), key, meta)
        expected = counts.get(STERN)
        pos, trace, origin = load_stern(work, name, key, meta, expected, stern, archive)
        rec, hdr = pos.get('rec',{}), pos.get('hdr',{})
        pivot = [m for m in models if m['topic'] == '/robot_description']
        xml = ('offen' if not cfg else 'fehlt' if not pivot else
               'Fehler' if any(m['xml']=='Fehler' for m in pivot) else 'lesbar')
        notes = []

        def flag(field, message, action):
            rows['Pruefliste'].append([label,field,message,action,name])
            if field not in notes:
                notes.append(field)

        if len(meta['relative_file_paths']) > 1:
            if len(pivot)>1 or any(k.startswith('/sim/') for k in counts):
                flag('Mischbestand','Mehrere Beschreibungen oder simulierte Topics',
                     'Dateien einzeln interpretieren. Die Route verwendet nur das reale Hecktopic.')
        if xml != 'lesbar':
            flag('URDF', {'offen':'Sensorkonfiguration nicht abrufbar','fehlt':'Kein Hauptmodell',
                          'Fehler':'XML-Fehler im Hauptmodell'}[xml],
                 'Modellquelle und Fehlerstelle vor einer Sensorüberlagerung prüfen.')
        if cfg and cfg.get('conflicts'):
            causes = ', '.join(sorted({v['code'] for v in cfg['conflicts']}))
            flag('Konfiguration', causes, 'Statische Transformationen und betroffene Frames abgleichen.')
        if not expected or not pos:
            flag('Heck-GNSS',origin,'Positionsquelle oder Export prüfen. Keine ersetzte Route.')
        elif not pos.get('valid'):
            flag('Route','Keine verwertbare Spur oder offene Splitzuordnung.',
                 'Fixstatus und Zuordnung zum MCAP prüfen.')
        if pos.get('invalid'):
            flag('Fixstatus',f"{pos['invalid']} ungültige Fixes",'Unterbrechungen bei der Manöverauswahl berücksichtigen.')
        if hdr.get('repeats') or rec.get('repeats'):
            flag('Zeitstempel',f"Bag {rec['repeats']} und Header {hdr['repeats']} Wiederholungen",
                 'Paarweise Zeitdifferenzen prüfen. Keine Löschung anhand der Zeit allein.')
        if rec.get('speed10') or hdr.get('speed10'):
            flag('Geschwindigkeit',f"Ab 10 m/s bei {rec['speed10']} Bag- und {hdr['speed10']} Header-Paaren",
                 'Takt, Positionssprung und Messstatus prüfen.')
        total = meta['message_count']
        indexed = sum(t['stamps'] for t in index.values()) if index else None
        if sum(counts.values()) != total:
            flag('Katalog','Topic-Summe weicht von Gesamtzahl ab.','Metadaten erneut einlesen.')
        if not index:
            flag('Index','Kein vollständiger Zeitindex verfügbar.','Index abrufen und Zeilenzahlen prüfen.')
        elif {k:v['stamps'] for k,v in index.items()} != {k:n for k,n in counts.items() if n}:
            flag('Index','Abweichung je Topic','Topic- und Splitzahlen prüfen.')
        if hdr.get('backwards'):
            flag('Header-Rücklauf',f"Rückläufe {hdr['backwards']} · kleinstes Δt {hdr['min_delta_ns']} ns",
                 'Zeitfolge vor der Ableitung prüfen. Die ursprüngliche Reihenfolge bleibt erhalten.')
        if not counts.get('/gnss_bug/nav_sat_fix'):
            flag('Bug-GNSS','Kein Bug-Fix im Katalog','Zweiantennenauswertung hier nicht belegt.')
        active = sum(n>0 for n in counts.values())
        size = sum(sizes.values())/1e9 if sizes else None
        day = (a.date()-date(1899,12,30)).days
        fraction = pos['valid']/pos['n'] if 'valid' in pos else None
        path = pos['sample_m']/1000 if 'sample_m' in pos else None
        rows['Fahrten'].append([label, day, name, (a.value/1e9%86400)/86400, (b.value/1e9%86400)/86400,
            seconds/60,len(meta['relative_file_paths']),size,total,active,len(counts)-active,len(roles),
            indexed,indexed/total if indexed is not None and total else None,xml,origin,fraction,path,
            ' · '.join(notes) or 'ohne Hinweis',manual.get(name)])
        rows['Sensoren'].append([label,name]+[counts.get(t) for t in SENSORS.values()])
        rows['Routen'].append([label,name,pos.get('n'),pos.get('valid'),pos.get('invalid'),fraction]+
            [pos.get(k) for k in ('runs','gaps','seconds','raw_m','sample_m','extent','start_lat','start_lon',
                                  'end_lat','end_lon','south','west','north','east')]+[origin,pos.get('frame')])
        rows['Zeitvergleich'].append([label,name,pos.get('n'),rec.get('repeats'),hdr.get('repeats'),hdr.get('nulls'),
            hdr.get('backwards'),pos.get('repeated_valid'),pos.get('different'),pos.get('common'),rec.get('speed10'),
            hdr.get('speed10'),pos.get('both'),rec.get('speed100'),hdr.get('speed100'),rec.get('vmax'),hdr.get('vmax'),
            rec.get('v99'),hdr.get('v99'),rec.get('median_ms'),hdr.get('median_ms'),origin,rec.get('min_delta_ns'),hdr.get('min_delta_ns')])
        for peak in pos.get('peaks', []):
            rows['Spitzenwerte'].append([label,*peak,name])
        for model in models:
            rows['Modelle'].append([label,model['split'],model['topic'],model['sha'][:12]]+
                [model[k] for k in ('xml','model','links','joints','root','error','time','sha')])
        last = None
        for split in meta['relative_file_paths']:
            info = files.get(split,{})
            versions = {m['sha'][:12] for m in pivot if m['split']==split}
            span = (info['last']-info['first'])/1e9 if 'last' in info else None
            rows['Dateien'].append([label,split,sizes.get(split),sizes[split]/1e9 if split in sizes else None,
                info.get('rows'),info.get('topics'),stamp(info.get('first')),stamp(info.get('last')),span,
                ', '.join(sorted(versions)) or None,meta['storage_identifier'],
                *pos.get('by_file',{}).get(split, [0,None,None,None,None] if
                    indexed == total and (not expected or pos.get('by_file')) else [None]*5),
                (info['first']-last)/1e9 if 'first' in info and last is not None else None])
            last = info.get('last')
        for frame in frames:
            rows['Frames'].append([label]+frame)
        for topic,n in sorted(counts.items()):
            item = index.get(topic,{})
            fallback = topic == STERN and pos
            clock = item or (rec if fallback else {})
            header = hdr if fallback else item.get('header',{})
            source = origin.split(' +')[0] if fallback else ('Index' if header else None)
            state = 'leer' if n==0 else 'offen' if not index else 'gleich' if item.get('stamps')==n else 'prüfen'
            spread = (clock['last']-clock['first'])/1e9/seconds if clock and seconds else None
            rows['Topics'].append([label,topic,state,n,item.get('stamps'),
                item.get('stamps',0)-n if index and n else None,clock.get('repeats'),clock.get('equal'),
                clock.get('backwards'),clock.get('median_ms'),clock.get('p99_ms'),clock.get('longest_s'),
                clock.get('pauses'),spread,(clock['first']-a.value)/1e9 if clock else None,
                (b.value-clock['last'])/1e9 if clock else None,header.get('stamps'),header.get('repeats'),
                source,', '.join(k for k,v in roles.items() if v['topic']==topic),types[topic],name])
        if index:
            sparse = []
            for group, role in sorted(roles.items()):
                t = index.get(role['topic'])
                if t and t['stamps']>=100 and seconds>0 and (t['last']-t['first'])/1e9 < .9*seconds:
                    sparse.append(group)
            if sparse:
                flag('Kurze Spanne', ', '.join(sparse), 'Start und Ende mit dem Manöver abgleichen. Spanne unter 90 % bei mindestens 100 Meldungen.')
                rows['Fahrten'][-1][18] = ' · '.join(notes)
        plots.append((label,a.strftime('%d.%m.'),trace,pos))
    for sensor, topic in SENSORS.items():
        subset = [r for r in rows['Topics'] if r[1] == topic]
        active = [r for r in subset if r[3] > 0]
        verified = [r for r in active if r[2] == 'gleich']
        medians = [1000/r[9] for r in verified if r[9] is not None and r[9] > 0]
        spans = [r[13] for r in verified if r[13] is not None]
        gaps = [r[11] for r in verified if r[11] is not None]
        rows['Abdeckung'].append([sensor,len(active),len(subset)-len(active),len(bags)-len(subset),
            len(active)/len(bags),sum(r[3] for r in active) if subset else None,len(verified),
            sum(value>=.9 for value in spans) if spans else None,
            float(pd.Series(medians).median()) if medians else None,
            float(pd.Series(spans).median()) if spans else None,max(gaps,default=None),
            sum(r[6] for r in verified) if verified else None,topic])
    for missing in sorted(previous - set(bags)):
        rows['Pruefliste'].append(['Alt','Altliste','Nur in Message_Counts erfasst',
            'Aufbewahrung und Identität klären. Aus der Jahresbilanz ausgeschlossen.',missing])
    rows['Methodik'].extend(methods(catalog,bags,profile,work))
    for key, spec in sheets.items():
        assert all(len(r)==len(spec['cols']) for r in spec['rows']),key
    return sheets, plots

def methods(catalog, bags, profile, work):
    return [
        ['Umfang','Aufzeichnungen',f'{len(bags)} von {len(catalog[0])} Originaleinträgen im API-Katalog sind im Jahr 2026 gestartet und durch das Profil Boris Kluge eindeutig zugeordnet.'],
        ['Umfang','Zeitbezug','Beginn, Ende und Tag in UTC laut Bag-Metadaten. Dauer umfasst Pausen. Ein Verzeichnis kann mehrere Dateien enthalten.'],
        ['Umfang','Abgrenzung','Andere Fahrzeugprofile und der separat dokumentierte Gazebo-Test im Januar gehen nicht in die Jahressummen ein.'],
        ['Umfang','Handliste','Die Spalte Manöver gibt den manuellen Eintrag aus Uebersicht_Manuell für denselben Ordner wieder. Leere Felder bleiben offen.'],
        ['Umfang','Bestand','Die vier historischen Tabellen bleiben erhalten. Ihre Kennwerte können aus einem älteren Katalog oder einer früheren Berechnung stammen.'],
        ['Nachweis','Katalog SHA-256',hashlib.sha256((work/'metadata.json').read_bytes()).hexdigest()],
        ['Nachweis','Profildatei',f"config/profiles/boris_kluge.yaml · Revision {profile['revision']}"],
        ['Nachweis','Abdeckung je Sensor','Aktiv, leer und fehlt zählen Verzeichnisse. Zeitkennwerte verwenden nur Topics mit übereinstimmenden Index- und Katalogzahlen.'],
        ['Nachweis','Median Hz','Je Verzeichnis der Kehrwert des Medians positiver Bag-Zeitabstände. Die Tabelle zeigt den Median dieser Raten über die verfügbaren Verzeichnisse.'],
        ['Nachweis','Spitzenwerte','Je Uhr das erste Paar mit maximalem Wert im gemeinsamen Vergleich. Zeilen im Rohdatenexport ab 1 ohne Kopfzeile. Exakte Zeiten sind als Text in ns gespeichert.'],
        ['Nachweis','Rollen','Anzahl der über Topic-Name und Typ zugeordneten Rollen. Sie beschreibt die nutzbaren Quellen für dieses Profil.'],
        ['Nachweis','Abdeckung','Indexzeilen geteilt durch Katalogmeldungen. Vollständigkeit bezieht sich auf den dokumentierten Bestand. Verluste vor dem Recorder bleiben unbekannt.'],
        ['Nachweis','Leer und null','Leere Zahlenfelder haben keine belegte Messung. Null ist ein ermittelter Wert. In Sensoren bedeutet leer, dass das Topic im Katalog fehlt.'],
        ['Nachweis','Dateigrenzen','Abstand vorher vergleicht den ersten Zeitwert mit dem letzten der vorigen Datei in Katalogreihenfolge. Leere Angaben bedeuten einen fehlenden Vergleich.'],
        ['Nachweis','Geteilte Aufzeichnungen','Heckpositionen werden über die exakte Zeitreihe im Index auf die Dateien verteilt. Ein leeres URDF-Feld bedeutet keine zugeordnete Veröffentlichung in der Datei.'],
        ['Nachweis','Prüfliste','Kurze Spanne markiert Profilrollen ab 100 Nachrichten mit weniger als 90 % Zeitspanne. Später gestartete Sensoren können beabsichtigt sein.'],
        ['Nachweis','Größe','Dezimale GB aus der Dateisignatur der Sensorkonfiguration. Die Bilanz summiert nur Dateien bekannter Größe.'],
        ['Nachweis','Modell','Jede URDF-Nachricht einzeln. Hauptmodell ist /robot_description. Der Versionsschlüssel zeigt die ersten zwölf Zeichen der SHA-256 der XML-Quelle.'],
        ['Nachweis','XML und Frames','Lesbares XML belegt weder korrekte Geometrie noch Kalibrierung. Frames zeigt den Auflösungsstatus der API für beobachtete Punktwolken.'],
        ['Zeit','Wiederholung','Je Topic und Aufzeichnung die Zahl der vorhandenen Zeitwerte abzüglich der Anzahl verschiedener Werte. Getrennte Uhren, ganzzahlige Nanosekunden.'],
        ['Zeit','Abstände','Median und P99 beziehen sich auf positive Zeitabstände. Pausen sind größer als fünf Medianabstände und länger als eine Sekunde.'],
        ['Zeit','Spanne','Zeit zwischen erster und letzter Topic-Meldung geteilt durch Bag-Dauer. Innere Lücken können auch bei hoher Spanne auftreten.'],
        ['Zeit','Reihenfolge','Gleich in Folge und Rückläufe beziehen sich auf die gelieferte Indexreihenfolge. Der Index kann bereits zeitlich sortiert sein.'],
        ['Zeit','Header','Quelle ist der originale Nachrichtenheader. Fehlende, ungültige und Nullzeiten bleiben ausgeschlossen. Eine Wiederholung belegt keine identische Nutzlast.'],
        ['GNSS','Position','Ausschließlich /gnss_heck/nav_sat_fix. Archiv und Studio enthalten exportierte Originalmeldungen. Katalogumfang und Zeitfenster werden geprüft.'],
        ['GNSS','Gültiger Fix','Status mindestens null, Koordinaten im gültigen Bereich und ungleich dem Nullpunkt. Umrechnung von WGS 84 nach UTM 33N.'],
        ['GNSS','Zwei Zeitbasen','Geschwindigkeit aus horizontalem Abstand benachbarter gültiger Fixes derselben Datei. Beide Zeitabstände müssen positiv sein. Kein Glätten.'],
        ['GNSS','Schwellen','10 und 100 m/s sind Prüfmarken. Treffer zählen Paare und erlauben keine Aussage über die wahre Höchstgeschwindigkeit.'],
        ['GNSS','Route','Ein neuer Abschnitt beginnt bei ungültigem Fix, Dateiwechsel, nicht positiver Bag-Zeitdifferenz oder Pause über einer Sekunde.'],
        ['GNSS','Rohweg und Weg 1 Hz','Rohweg summiert alle Schritte je Abschnitt. Für den Vergleichsweg zählt je belegter UTC-Sekunde der erste Fix, zusätzlich der Endpunkt. Beide enthalten Positionsrauschen.'],
        ['GNSS','Diagonale','Diagonale des umschließenden Rechtecks in UTM. Koordinaten und Grenzen stammen von gültigen Fixes.'],
        ['GNSS','Prüfbereich','Start und Ende zeigen verfügbare Positionen. Strecken können durch Lücken verkürzt sein. Kein Ersatz durch Bug, AIS oder simulierte Topics.'],
    ] + [['Sensoren',k,t] for k,t in SENSORS.items()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work', type=Path)
    parser.add_argument('--archive', type=Path)
    parser.add_argument('--book', type=Path, default=Path('Versuchsuebersicht.xlsx'))
    parser.add_argument('--plots', type=Path)
    args = parser.parse_args()
    sheets, plots = analyse(args.work, args.archive, args.book)
    if args.plots:
        from src.exports.survey_plots import draw
        draw(args.plots, sheets, plots)
    (args.work/'survey.json').write_text(json.dumps(sheets, ensure_ascii=False, allow_nan=False,
        default=lambda n:n.item()),encoding='utf-8')
    print({k:len(v['rows']) for k,v in sheets.items()})


if __name__ == '__main__':
    main()
