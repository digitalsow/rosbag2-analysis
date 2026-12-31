"""Audit the xlsx against raw counts, full ns comparison and all original native Excel tables."""
from pathlib import Path
from zipfile import ZipFile
from datetime import datetime, timedelta, time
from math import isclose
import sys
import json

import openpyxl


def match(a,b):
    if b=='':
        return a is None or a==''
    if isinstance(a,datetime):
        return a.date()==(datetime(1899,12,30)+timedelta(days=b)).date()
    if isinstance(a,time):
        return abs((3600*a.hour+60*a.minute+a.second+a.microsecond/1e6)-86400*b)<.001
    if isinstance(b,(float,int)):
        return isinstance(a,(float,int)) and isclose(a,b,abs_tol=1e-8,rel_tol=1e-12)
    if isinstance(b,str) and b.startswith('2026-') and 'T' in b and '+00:00' in b:
        return a=='UTC '+b.replace('+00:00','').replace('T',' ')
    return a==b


def check(work,source,book):
    specs=json.loads((work/'survey.json').read_text(encoding='utf-8'))
    with ZipFile(source) as a, ZipFile(book) as b:
        assert b.testzip() is None
        for path in a.namelist():
            if path.startswith(('xl/worksheets/','xl/tables/','xl/theme/')):
                assert a.read(path).replace(b'tabSelected="1"',b'tabSelected="0"')==b.read(path),path
    x=openpyxl.load_workbook(book,data_only=True)
    assert x.active.title=='Jahresbilanz'
    assert x.calculation.fullCalcOnLoad and x.calculation.iterate and x.calculation.calcMode=='autoNoTable'
    assert len(x.sheetnames)==len(specs)+5
    assert sum(len(s.tables) for s in x)==4
    for name,spec in specs.items():
        tab=x[name]
        assert tab.freeze_panes=='C6' and tab.auto_filter.ref
        for i,row in enumerate(spec['rows'],6):
            for j,expected in enumerate(row,2):
                got=tab.cell(i,j)
                assert match(got.value,expected),(name,got.coordinate,got.value,expected)
    for name in ['Jahresbilanz',*specs]:
        assert not any(c.data_type=='e' for row in x[name] for c in row),name
    front=x['Jahresbilanz']
    assert len([c for row in front for c in row if c.hyperlink])==len(specs)
    f=specs['Fahrten']['rows']
    t=specs['Zeitvergleich']['rows']
    g=specs['Routen']['rows']
    def sum_at(data,idx):
        return sum(row[idx] or 0 for row in data)
    def audit(row,ids):
        f0=[f[i] for i in ids]
        tt=[t[i] for i in ids]
        gg=[g[i] for i in ids]
        targets=[len(ids),sum_at(f0,6),sum_at(f0,5)/60,sum_at(f0,8),sum_at(f0,7),
                 sum_at(gg,2),sum_at(tt,3),sum_at(tt,4),sum(v[17] is not None for v in f0),sum_at(f0,17)]
        for col,val in enumerate(targets,3):
            c=front.cell(row,col)
            if val==0 and col in (7,9,10,12) and c.value in ('',None):
                continue
            assert match(c.value,val),(c.coordinate,c.value,val)
    for row,day in enumerate(sorted(set(q[1] for q in f)),6):
        audit(row,[i for i,v in enumerate(f) if v[1]==day])
    audit(row+1,range(len(f)))
    for i,record in enumerate(f):
        bag=record[0]
        parts=[r for r in specs['Dateien']['rows'] if r[0]==bag]
        topics=[r for r in specs['Topics']['rows'] if r[0]==bag]
        assert len(parts)==record[6] and sum_at(topics,3)==record[8]
        if record[7] is not None:
            assert isclose(sum_at(parts,2)/1e9,record[7])
        if record[12] is not None:
            assert sum_at(parts,4)==record[12]==sum_at(topics,4)
        if g[i][3] is not None:
            assert sum_at(parts,11)==g[i][2] and sum_at(parts,12)==g[i][3]
            assert isclose(sum_at(parts,14),g[i][10] or 0,abs_tol=1e-6)
    for row in specs['Abdeckung']['rows']:
        assert row[1]+row[2]+row[3]==len(f) and row[6]<=row[1]
    by_label={row[0]:row for row in t}
    for row in specs['Spitzenwerte']['rows']:
        assert row[3]==row[2]+1
        for offset in (0,1):
            delta = int(row[10+offset*2][3:])-int(row[9+offset*2][3:])
            assert delta == row[5+offset] and delta>0
            assert isclose(row[4]/(delta/1e9),row[7+offset])
        off = int(row[1]=='Header')
        assert row[7+off]==by_label[row[0]][15+off]
    print('OK',book,len(f),'entries,',len(specs['Topics']['rows']),'topic rows, all values, totals, formulas and original tables checked')


if __name__=='__main__':
    check(*map(Path,sys.argv[1:]))
