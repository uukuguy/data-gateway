"""Use the workbench's fixed navigation and title area for every auxiliary page."""
from html import escape
import hashlib
from pathlib import Path
import re

ASSETS = Path(__file__).parent / 'assets'
VERSIONED_ASSETS = (
    'mark.svg',
    'sgai-tokens.css',
    'sgai-shell.css',
    'sgai-shell.js',
    'workbench-parameters.js',
    'workbench-contracts.js',
)


def version_assets(html):
    for name in VERSIONED_ASSETS:
        path = ASSETS / name
        if path.is_file():
            version = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
            html = html.replace('/assets/' + name, '/assets/' + name + '?v=' + version)
    return html


def page_title():
    from .instance_identity import deployment_environment
    return '业务数据网关 · ' + deployment_environment()['label']


def apply_page_title(document):
    tag = '<title>' + escape(page_title()) + '</title>'
    return re.sub(r'<title>.*?</title>', lambda _: tag, document, count=1, flags=re.S)


def inject_provider_view(html):
    script=(ASSETS/'workbench-provider-data.js').read_text()
    return html.replace('<!-- provider-data-script -->','<script>'+script+'</script>')


def render_page(filename, title, route):
    shell = (ASSETS / 'workbench.html').read_text()
    page = (ASSETS / filename).read_text()
    prefix = apply_page_title(inject_provider_view(shell[:shell.index('<main>')]))
    prefix = prefix.replace('href="#overview"', 'href="/#overview"')
    prefix = re.sub(r'<button class="nav-item[^\"]*" data-page="([^"]+)"[^>]*>(.*?)</button>',
                    lambda match: '<a class="nav-item" href="/#' + match[1] + '">' + match[2] + '</a>', prefix, flags=re.S)
    prefix = prefix.replace('class="nav-item" href="' + route + '"', 'class="nav-item active" aria-current="page" href="' + route + '"')
    prefix = prefix.replace('<span id="breadcrumb">网关能力总览</span>', '<span id="breadcrumb">' + title + '</span>')
    css = re.search(r'<style>(.*?)</style>', page, re.S)[1].replace('main{', '.page-content{')
    content = re.search(r'<body>(.*?)<script>', page, re.S)[1]
    content = re.sub(r'<header>.*?</header>', '', content, flags=re.S)
    content = re.sub(r'<a href="/">.*?</a>', '', content, flags=re.S)
    content = content.replace('<main>', '<div class="page-content">').replace('</main>', '</div>')
    scripts = re.search(r'<script>(.*?)</script>', page, re.S)[1]
    # The fixed title area owns refresh; page-local controls keep distinct IDs.
    content = content.replace('id="refresh"', 'id="page-refresh"')
    scripts = scripts.replace("$('refresh')", "$('page-refresh')")
    shared = (ASSETS / 'workbench-layout.js').read_text()
    return version_assets(
        prefix + '<style>@scope (.workspace-page) {' + css + '}</style>'
        + '<style>.workspace-page .page-content{max-width:none;margin:0;padding:0}</style>'
        + '<main class="workspace-page">' + content + '</main></div>'
        + '<script>' + scripts + '</script><script>' + shared + '</script>'
        + '<script src="/assets/sgai-shell.js"></script></body></html>'
    )
