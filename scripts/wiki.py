"""Serve existing public docs; --build explicitly builds them first."""
import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
import subprocess
import sys
from uuid import uuid4


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build',action='store_true')
    parser.add_argument('--host',default='127.0.0.1')
    parser.add_argument('--port',type=int,default=8768)
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[1]
    site=root/'var/docs-site'
    if args.build:
        site=root/'var'/('docs-site-'+uuid4().hex[:8])
        subprocess.run([sys.executable,'-B',str(root/'tools/build_docs.py'),'--site-dir',str(site)],check=True)
    if not (site/'index.html').is_file():parser.error('Build the public documentation first')
    print(f'Public documentation: http://{args.host}:{args.port}/')
    with ThreadingHTTPServer((args.host,args.port),partial(SimpleHTTPRequestHandler,directory=str(site))) as server:
        try:server.serve_forever()
        except KeyboardInterrupt:pass


if __name__=='__main__':main()
