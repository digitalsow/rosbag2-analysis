"""Attach generated annual sheets without round-tripping native Excel table definitions.

Usage: python -m scripts.assemble_survey WORK BASE DEST
BASE is the backed-up pre-survey workbook. Write a new staged file, never the source.
"""
import argparse
from copy import deepcopy
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from lxml import etree as ET

MAIN = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
REL = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
PKG = '{http://schemas.openxmlformats.org/package/2006/relationships}'
CT = '{http://schemas.openxmlformats.org/package/2006/content-types}'
WORKBOOK = 'xl/workbook.xml'
STYLES = 'xl/styles.xml'
RELS = 'xl/_rels/workbook.xml.rels'
TYPES = '[Content_Types].xml'


def xml(el):
    return ET.tostring(el, encoding='UTF-8', xml_declaration=True, standalone=True)


def combine_styles(base, addition):
    """Keep all old native style IDs and remap only the new sheet formats."""
    def part(root, name):
        return root.find(MAIN+name)
    nums = part(base, 'numFmts')
    if nums is None:
        nums = ET.Element(MAIN+'numFmts')
        base.insert(0,nums)
    remap = {}
    new_nums = part(addition, 'numFmts')
    if new_nums is not None:
        for record in new_nums:
            copy = deepcopy(record)
            fresh = max([163]+[int(item.get('numFmtId')) for item in nums])+1
            remap[record.get('numFmtId')] = str(fresh)
            copy.set('numFmtId',str(fresh))
            nums.append(copy)
    nums.set('count',str(len(nums)))
    offset = {}
    for name in ('fonts','fills','borders','cellXfs'):
        existing, addon = part(base,name),part(addition,name)
        offset[name] = len(existing)
        for record in addon:
            copy = deepcopy(record)
            if name == 'cellXfs':
                for key in ('font','fill','border'):
                    field = key+'Id'
                    copy.set(field,str(int(record.get(field,'0'))+offset[key+'s']))
                copy.set('xfId','0')
                if record.get('numFmtId') in remap:
                    copy.set('numFmtId',remap[record.get('numFmtId')])
            existing.append(copy)
        existing.set('count',str(len(existing)))
    return offset['cellXfs']


def postprocess(root, name, layout, offset, shared):
    for c in root.iter(MAIN+'c'):
        c.set('s',str(int(c.get('s','0'))+offset))
        if c.get('t')=='s':
            v=c.find(MAIN+'v')
            text=deepcopy(shared[int(v.text)])
            text.tag=MAIN+'is'
            c.replace(v,text)
            c.set('t','inlineStr')
    for col in root.iter(MAIN+'col'):
        if 'style' in col.attrib:
            col.set('style',str(int(col.get('style'))+offset))
    for row in root.iter(MAIN+'row'):
        if 's' in row.attrib:
            row.set('s',str(int(row.get('s'))+offset))
    view=root.find(MAIN+'sheetViews/'+MAIN+'sheetView')
    view.set('showGridLines','0')
    view.set('zoomScale','90')
    view.set('tabSelected','1' if name=='Jahresbilanz' else '0')
    for child in list(view):
        if child.tag in (MAIN+'pane',MAIN+'selection'):
            view.remove(child)
    if name!='Jahresbilanz':
        view.insert(0,ET.Element(MAIN+'pane', xSplit='2', ySplit='5', topLeftCell='C6',
                                 activePane='bottomRight',state='frozen'))
        for pane,cell in [('topRight','C1'),('bottomLeft','A6'),('bottomRight','C6')]:
            ET.SubElement(view,MAIN+'selection',pane=pane,activeCell=cell,sqref=cell)
    # Excel's schema orders these directly after sheetData and mergeCells, respectively.
    props = root.find(MAIN+'sheetPr')
    if props is None:
        props=ET.Element(MAIN+'sheetPr')
        root.insert(0,props)
    for child in list(props):
        if child.tag in (MAIN+'tabColor',MAIN+'pageSetUpPr'):
            props.remove(child)
    props.insert(0,ET.Element(MAIN+'tabColor',rgb='FF007870' if name in
                              ('Jahresbilanz','Fahrten','Routen','Zeitvergleich','Sensoren') else 'FF56748A'))
    ET.SubElement(props,MAIN+'pageSetUpPr',fitToPage='1')
    for child in list(root):
        if child.tag in (MAIN+'autoFilter',MAIN+'pageSetup',MAIN+'pageMargins',MAIN+'hyperlinks',MAIN+'headerFooter'):
            root.remove(child)
    if name!='Jahresbilanz':
        data = root.find(MAIN+'sheetData')
        root.insert(root.index(data)+1,ET.Element(MAIN+'autoFilter',ref='B5:'+layout['right']+str(layout['lastRow'])))
    links = ET.SubElement(root,MAIN+'hyperlinks')
    for ref, target in layout.get('nav',[('B3','Jahresbilanz')]):
        ET.SubElement(links,MAIN+'hyperlink',ref=ref,location=f"'{target}'!B2",tooltip=target)
    ET.SubElement(root,MAIN+'pageMargins',left='0.28',right='0.28',top='0.45',bottom='0.45',header='0.2',footer='0.2')
    ET.SubElement(root,MAIN+'pageSetup',paperSize='8' if name in ('Topics','Sensoren','Routen','Zeitvergleich','Fahrten') else '9',
                  orientation='landscape',fitToWidth='1',fitToHeight='1' if name=='Jahresbilanz' else '0')
    ET.SubElement(ET.SubElement(root,MAIN+'headerFooter'),MAIN+'oddFooter').text='&LBoris Kluge   /   2026&C&A&R&P / &N'
    return xml(root)


def assemble(work, base, dest):
    if base.resolve()==dest.resolve():
        raise ValueError('Use a separate staging file')
    with ZipFile(base) as archive:
        parts={n:archive.read(n) for n in archive.namelist()}
    layout=json.loads((work/'layout.json').read_text(encoding='utf-8'))
    wb=ET.fromstring(parts[WORKBOOK])
    rels=ET.fromstring(parts[RELS])
    types=ET.fromstring(parts[TYPES])
    styles=ET.fromstring(parts[STYLES])
    sheets=wb.find(MAIN+'sheets')
    names=wb.find(MAIN+'definedNames')
    if names is None:
        names=ET.Element(MAIN+'definedNames')
        wb.insert(wb.index(sheets)+1,names)
    if set(layout).intersection(node.get('name') for node in sheets):
        raise ValueError('Use the pre-survey source workbook for a refresh')
    count=len(layout)
    for defined in names:
        if 'localSheetId' in defined.attrib:
            defined.set('localSheetId',str(int(defined.get('localSheetId'))+count))
    for i in range(len(sheets)):
        path=f'xl/worksheets/sheet{i+1}.xml'
        parts[path]=parts[path].replace(b'tabSelected="1"',b'tabSelected="0"')
    native_count=len(sheets)
    calc = wb.find(MAIN+'calcPr')
    if calc is None:
        calc = ET.SubElement(wb,MAIN+'calcPr')
    calc.attrib.update(dict(calcMode='autoNoTable',iterate='1',iterateCount='100',
                            iterateDelta='0.001',fullCalcOnLoad='1'))
    view=wb.find(MAIN+'bookViews/'+MAIN+'workbookView')
    view.set('activeTab','0')
    view.set('firstSheet','0')
    with ZipFile(work/'sheets.xlsx') as source:
        offset=combine_styles(styles,ET.fromstring(source.read(STYLES)))
        shared=ET.fromstring(source.read('xl/sharedStrings.xml')) if 'xl/sharedStrings.xml' in source.namelist() else []
        extra=ET.fromstring(source.read(WORKBOOK)).find(MAIN+'sheets')
        if [s.get('name') for s in extra]!=['Jahresbilanz']+[n for n in layout if n!='Jahresbilanz']:
            raise ValueError('Unexpected generated sheet order')
        for idx,node in enumerate(extra):
            name=node.get('name')
            sheet_id=native_count+idx+1
            rid='rIdSurvey'+str(sheet_id)
            sheets.insert(idx, ET.Element(MAIN+'sheet',name=name,sheetId=str(sheet_id),attrib={REL+'id':rid}))
            target=f'worksheets/sheet{sheet_id}.xml'
            ET.SubElement(rels,PKG+'Relationship',Id=rid,Target=target,Type=REL[1:-1]+'/worksheet')
            ET.SubElement(types,CT+'Override',PartName='/xl/'+target,
                          ContentType='application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml')
            root=ET.fromstring(source.read(f'xl/worksheets/sheet{idx+1}.xml'))
            parts['xl/'+target]=postprocess(root,name,layout[name],offset,shared)
            ET.SubElement(names,MAIN+'definedName',name='_xlnm.Print_Titles',localSheetId=str(idx)).text=f"'{name}'!$1:$5"
    parts.update({WORKBOOK:xml(wb),TYPES:xml(types),RELS:xml(rels),STYLES:xml(styles)})
    with ZipFile(dest,'w',compression=ZIP_DEFLATED) as out:
        for part,content in parts.items():
            out.writestr(part,content)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for k in ('work','base','dest'):
        parser.add_argument(k,type=Path)
    args=parser.parse_args()
    assemble(args.work,args.base,args.dest)
