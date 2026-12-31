"""Public developer documentation only; no internal pages or runtime imports."""
from html import escape
from pathlib import Path
import posixpath
import re
from urllib.parse import unquote, urlsplit

REFERENCE_FILES = {
    'docs/index.html':'reference/index.html', 'docs/openapi.json':'reference/openapi.json',
    'docs/assets/reference.css':'reference/assets/reference.css',
    'docs/assets/reference.js':'reference/assets/reference.js',
    'docs/en/index.html':'reference/en/index.html', 'docs/en/openapi.json':'reference/en/openapi.json',
}


def route(path):
    path=Path(path)
    return ('' if str(path.parent)=='.' else path.parent.as_posix()+'/') if path.name in ('README.md','index.md') else path.with_suffix('').as_posix()+'/'


def reference_html(content, prefix='../', language='de'):
    def replace(match):
        value=match[1];parsed=urlsplit(value)
        if parsed.scheme or parsed.netloc or not parsed.path.endswith('.md'):return match[0]
        name=parsed.path.removeprefix('../') if language=='en' else parsed.path
        name=name.removesuffix('.en.md')+'.md' if name.endswith('.en.md') else name
        return 'href="'+prefix+route(name)+('#'+parsed.fragment if parsed.fragment else '')+'"'
    return re.sub(r'href="([^"]+)"',replace,content)


def on_files(files, *, config):
    from mkdocs.structure.files import File
    root=Path(config.config_file_path).resolve().parent
    for file in list(files.documentation_pages()):
        source=root/'docs'/file.src_uri
        text=file.content_string
        def link(match):
            label,url=match[1],match[2];parsed=urlsplit(url)
            if parsed.scheme or parsed.netloc or not parsed.path or parsed.path.startswith('/'):
                return match[0]
            target=(source.parent/unquote(parsed.path)).resolve()
            if target.is_relative_to(root/'docs') and target.is_file():
                name=target.relative_to(root/'docs').as_posix()
                if name.endswith('.en.md') and not file.src_uri.endswith('.en.md'):
                    prefix='/developer/' if (root/'docs/openapi.json').is_file() else '/'
                    url=prefix+'en/'+route(name.removesuffix('.en.md')+'.md')
                    return '['+label+']('+url+('#'+parsed.fragment if parsed.fragment else '')+')'
                repository_path=target.relative_to(root).as_posix()
                if repository_path in REFERENCE_FILES:
                    name=REFERENCE_FILES[repository_path]
                    url=posixpath.relpath(name,posixpath.dirname(file.src_uri) or '.')
                    return '['+label+']('+url+('#'+parsed.fragment if parsed.fragment else '')+')'
                return match[0]
            return label+' (`'+parsed.path+'`)'
        lines=[];fence=False
        for line in text.splitlines(keepends=True):
            if re.match(r'^\s*```',line):fence=not fence
            lines.append(line if fence or line.lstrip().startswith('```') else re.sub(r'(?<!!)\[([^\]]+)\]\(([^)]+)\)',link,line))
        file.content_string=''.join(lines)
    if (root/'docs/openapi.json').is_file():
        for source,destination in REFERENCE_FILES.items():
            content=(root/source).read_bytes()
            if destination.endswith('.html'):
                english='/en/' in destination
                content=reference_html(content.decode('utf-8'),'../../en/' if english else '../',
                                       'en' if english else 'de').encode('utf-8')
            files.append(File.generated(config,destination,content=content))
    return files


def on_page_content(content, *, page, config, files):
    root=Path(config.config_file_path).resolve().parent
    original_path=getattr(page.file,'abs_src_path',None)
    original=Path(original_path) if original_path else root/'docs'/page.file.src_uri
    source=original.relative_to(root).as_posix() if original.is_relative_to(root) else 'docs/'+page.file.src_uri
    return '<p class="page-source" data-source-path="'+escape(source,quote=True)+'"><strong>Source:</strong> <code>'+escape(source)+'</code></p>\n'+content


on_files.mkdocs_priority=-110


def on_post_build(*, config):
    """Keep the cumulative i18n search index separate for German and English."""
    import json
    import shutil
    plugin=config.plugins.get('i18n')
    if plugin is not None and getattr(plugin,'building',False):return
    site=Path(config.site_dir)
    if not (site/'en/index.html').is_file():return
    index=site/'search/search_index.json'
    document=json.loads(index.read_text(encoding='utf-8'))
    shutil.copytree(site/'search',site/'en/search',dirs_exist_ok=True)
    for language in ('de','en'):
        localized=dict(document)
        localized['docs']=[dict(entry,location=entry['location'][3:] if language=='en' else entry['location'])
                           for entry in document['docs'] if entry['location'].startswith('en/')==(language=='en')]
        target=site/('en/search/search_index.json' if language=='en' else 'search/search_index.json')
        target.write_text(json.dumps(localized,ensure_ascii=False),encoding='utf-8')
    for page in (site/'en').rglob('*.html'):
        content=page.read_text(encoding='utf-8')
        base=posixpath.relpath((site/'en').as_posix(),page.parent.as_posix())
        content=re.sub(r'(var base_url = )([\"\'])(.*?)(\2);',
                       lambda m:m[1]+m[2]+base+m[2]+';',content)
        page.write_text(content,encoding='utf-8')


on_post_build.mkdocs_priority=-200
