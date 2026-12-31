"""Check local public HTML links without ROS, Docker or application imports."""
import argparse
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote,urlsplit


class Page(HTMLParser):
    def __init__(self,path):
        super().__init__();self.ids=set();self.links=[]
        self.feed(path.read_text(encoding='utf-8'))
    def handle_starttag(self,tag,attributes):
        attrs=dict(attributes)
        if attrs.get('id'):self.ids.add(attrs['id'])
        for key in ('href','src'):
            if attrs.get(key):self.links.append(attrs[key])


def validate_portal(root,site):
    site=Path(site).resolve()
    pages={p:Page(p) for p in site.rglob('*.html')}
    if site/'index.html' not in pages:raise ValueError('Missing public index')
    for path,page in pages.items():
        if path.name=='404.html':continue
        for link in page.links:
            value=urlsplit(link)
            if value.scheme or value.netloc:continue
            target=(site/unquote(value.path).lstrip('/') if value.path.startswith('/') else path.parent/unquote(value.path) if value.path else path).resolve()
            if target.is_dir():target/='index.html'
            if not target.is_relative_to(site) or not target.is_file():raise ValueError('Missing public link: '+link+' in '+str(path.relative_to(site)))
            if value.fragment and target in pages and unquote(value.fragment) not in pages[target].ids:
                raise ValueError('Missing public anchor: '+link)
    return {'page_count':len(pages)}


validate_site=validate_portal
if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--site-dir',type=Path,default=Path(__file__).resolve().parents[1]/'var/docs-site')
    args=parser.parse_args()
    print(validate_portal(Path(__file__).resolve().parents[1],args.site_dir))
