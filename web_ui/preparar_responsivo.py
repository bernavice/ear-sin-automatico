"""Aplica a camada responsiva a todas as páginas publicadas, de forma idempotente."""
from pathlib import Path
from hashlib import sha256
import os
import re
import shutil
import sys

root = Path(sys.argv[1] if len(sys.argv) > 1 else 'site')
assets = Path(__file__).resolve().parent
dest = root / 'assets'
dest.mkdir(parents=True, exist_ok=True)
names = ('responsive.css', 'responsive.js')
version = sha256(b''.join((assets / name).read_bytes() for name in names)).hexdigest()[:12]
for name in names:
    shutil.copyfile(assets / name, dest / name)

count = 0
for page in sorted(root.rglob('*.html')):
    # O relatório dedicado à impressão tem paginação própria.
    if page.name == 'impressao.html':
        continue
    text = page.read_text(encoding='utf-8')
    text = re.sub(r'<!-- painel-responsivo:start -->.*?<!-- painel-responsivo:end -->', '', text, flags=re.S)
    prefix = Path(os.path.relpath(dest, page.parent)).as_posix()
    tags = (f'<!-- painel-responsivo:start -->\n'
            f'<link rel="stylesheet" href="{prefix}/responsive.css?v={version}">\n'
            f'<script defer src="{prefix}/responsive.js?v={version}"></script>\n'
            f'<!-- painel-responsivo:end -->\n')
    text, n = re.subn(r'</head\s*>', lambda m: tags + m.group(0), text, count=1, flags=re.I)
    if n != 1:
        raise ValueError(f'Página sem head: {page}')
    if page.name == 'index.html':
        # A camada compartilhada é a única responsável pelo redimensionamento na ativação.
        text = re.sub(r'      const plotly=quadro\.contentWindow\?\.Plotly;.*?(?=      quadro\.contentWindow\?\.postMessage)', '', text, count=1, flags=re.S)

        text = re.sub(r'<iframe\b(?![^>]*\ballowfullscreen\b)([^>]*)>', r'<iframe allowfullscreen\1>', text, flags=re.I)
    # Os módulos legados ainda recebem a mensagem; evitar concorrência com resize compartilhado.
    if page.name != 'index.html':
        text = text.replace("e.data?.tipo==='ativar-painel-plotly'", "e.data?.tipo==='ativar-painel-legado'")
        text = text.replace("e.data?.tipo === 'ativar-painel-plotly'", "e.data?.tipo === 'ativar-painel-legado'")
    page.write_text(text, encoding='utf-8')
    count += 1
if not count:
    raise ValueError('Nenhuma página preparada')
print(f'Responsividade compartilhada: {count} páginas; versão {version}')
