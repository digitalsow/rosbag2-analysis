"""Build the public developer wiki with local Python/MkDocs only."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
from uuid import uuid4


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--site-dir',type=Path)
    args=parser.parse_args(argv)
    root=Path(__file__).resolve().parents[1]
    # The API Dockerfile's documentation stage intentionally has no runtime api/.
    api=(root/'docs/openapi.json').is_file()
    site=args.site_dir.resolve() if args.site_dir else root/'var/docs-site'
    if site.is_symlink() or site.exists() and any(site.iterdir()):
        # A fresh unique directory avoids deleting an existing served export.
        site=site.parent/(site.name+'-'+uuid4().hex[:8])
    site.mkdir(parents=True,exist_ok=True)
    wiki=site/'developer' if api else site
    subprocess.run([sys.executable,'-B','-m','mkdocs','build','--strict','-f',str(root/'mkdocs.yml'),
                    '--site-dir',str(wiki)],cwd=root,check=True)
    if api:
        from docs_hooks import REFERENCE_FILES,reference_html
        for source,destination in REFERENCE_FILES.items():
            target=site/'api'/Path(destination).relative_to('reference')
            target.parent.mkdir(parents=True,exist_ok=True)
            content=(root/source).read_bytes()
            if target.suffix=='.html':
                english='/en/' in destination
                content=reference_html(content.decode('utf-8'),'../../developer/en/' if english else '../developer/',
                                       'en' if english else 'de').encode('utf-8')
            target.write_bytes(content)
        shutil.copyfile(root/'scripts/docs_portal.html',site/'index.html')
    print('Public documentation: '+str(site))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
