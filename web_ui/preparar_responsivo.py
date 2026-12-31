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
names = ('responsive.css', 'responsive.js', 'navegacao.js', 'persistencia.js')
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
            f'<script defer src="{prefix}/persistencia.js?v={version}"></script>\n'
            f'<!-- painel-responsivo:end -->\n')
    text, n = re.subn(r'</head\s*>', lambda m: tags + m.group(0), text, count=1, flags=re.I)
    if n != 1:
        raise ValueError(f'Página sem head: {page}')
    if page.name == 'index.html':
        # Retira src antes de o navegador começar a carregar iframes ocultos.
        # O HTML de origem continua gerado pelos scripts existentes.
        def preparar_frame(m):
            tag = m.group(0)
            if not re.search(r'\bid="quadro-[^"]+"', tag):
                return tag
            tag = re.sub(r'\ssrc="([^"]+)"', r' data-src="\1"', tag, count=1)
            tag = re.sub(r'\sloading="[^"]*"', ' loading="eager"', tag, count=1)
            altura = re.search(r'style="height:([^";]+)', tag)
            return tag[:-1] + f' data-altura-inicial="{altura.group(1) if altura else "700px"}" data-estado="inativo" allowfullscreen>'
        text = re.sub(r'<iframe\b[^>]*>', preparar_frame, text, flags=re.I)
        # Substitui só o script de navegação; impressão e demais scripts permanecem.
        nav_tag = f'<script src="{prefix}/navegacao.js?v={version}"></script>'
        text, n = re.subn(r'<script>\s*// Os graficos do Plotly carregados em iframes ocultos.*?</script>',
                          lambda m: nav_tag, text, count=1, flags=re.S)
        if n != 1:
            raise ValueError('Rotina original de navegação não encontrada')
    # Os módulos legados ainda recebem a mensagem; evitar concorrência com resize compartilhado.
    if page.name != 'index.html':
        text = text.replace("e.data?.tipo==='ativar-painel-plotly'", "e.data?.tipo==='ativar-painel-legado'")
        text = text.replace("e.data?.tipo === 'ativar-painel-plotly'", "e.data?.tipo === 'ativar-painel-legado'")
    page.write_text(text, encoding='utf-8')
    count += 1
if not count:
    raise ValueError('Nenhuma página preparada')
print(f'Responsividade compartilhada: {count} páginas; versão {version}')

