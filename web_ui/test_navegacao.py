"""Teste de navegação em navegador real, utilizando páginas e dados gerados no build."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from playwright.sync_api import sync_playwright
from plotly.offline import get_plotlyjs

ROOT = Path('site').resolve()
JS = get_plotlyjs()
server = ThreadingHTTPServer(('127.0.0.1', 0), partial(SimpleHTTPRequestHandler, directory=str(ROOT)))
Thread(target=server.serve_forever, daemon=True).start()
base = f'http://127.0.0.1:{server.server_port}/'

# O teste usa a versão do Plotly instalada no build, sem depender do CDN.
def cdn(route):
    route.fulfill(content_type='application/javascript', body=JS)

def check_labels(frame):
    labels = frame.locator('.ear-y-title')
    assert labels.count() == 5, 'EAR deve apresentar cinco títulos de eixo Y'
    for i in range(labels.count()):
        label = labels.nth(i)
        assert label.is_visible() and label.inner_text().strip() == 'Níveis dos reservatórios (%)'
        assert label.evaluate("""e=>{const a=e.getBoundingClientRect(),b=e.parentElement.getBoundingClientRect();
            return a.width>0&&a.height>0&&a.left>=b.left-1&&a.right<=b.right+1&&a.top>=b.top-1&&a.bottom<=b.bottom+1;}"""), 'Título EAR fora da caixa'

def check_legend(frame):
    legend = frame.locator('#legenda-chart-sin')
    legend.locator('button').first.wait_for(timeout=90000)
    assert legend.locator('button').count() == 6, 'Legenda SIN deve ter seis fontes'
    assert legend.evaluate("""e=>{
        const a=[...e.querySelectorAll('button')].map(x=>x.getBoundingClientRect()),b=e.getBoundingClientRect();
        return a.every((r,i)=>r.left>=b.left-1&&r.right<=b.right+1&&
        a.slice(i+1).every(s=>r.right<=s.left+1||s.right<=r.left+1||r.bottom<=s.top+1||s.bottom<=r.top+1));
    }"""), 'Legenda SIN sobreposta ou fora do contêiner'
    first=legend.locator('button').first
    pressed=first.get_attribute('aria-pressed')
    first.click()
    legend.locator('button[data-indice="0"][aria-pressed="'+('false' if pressed=='true' else 'true')+'"]').wait_for(timeout=15000)
    first.click()
    legend.locator('button[data-indice="0"][aria-pressed="'+pressed+'"]').wait_for(timeout=15000)

def check_pld(frame):
    charts = ('plot-pld-0', 'plot-pld-mensal', 'hist-spread-chart',
              'hist-precos-anuais', 'hist-risco-anuais')
    # O resize/relayout do Plotly pode substituir o SVG entre chamadas ao
    # Playwright. Verificar os cinco gráficos a partir do documento atual,
    # numa única avaliação por amostra, sem reter handles de títulos SVG.
    # Aguardar uma janela estável, mas nunca aprovar título ausente/cortado.
    result = frame.locator('html').evaluate("""(doc, ids) => new Promise(resolve => {
        const deadline = performance.now() + 90000;
        let stableSince = null;
        function sample() {
            const problems = ids.map(id => {
                const chart = doc.querySelector('#' + id);
                if (!chart || !chart.isConnected || !chart.matches('.js-plotly-plot'))
                    return id + ': gráfico não renderizado';
                const titles = [...chart.querySelectorAll('.g-ytitle text')];
                if (titles.length !== 1) return id + ': ' + titles.length + ' títulos Y';
                const title = titles[0];
                if (!title.isConnected || title.closest('.js-plotly-plot') !== chart)
                    return id + ': título em renderização';
                const text = (title.textContent || '').trim();
                if (!text.includes('Preço')) return id + ': título inválido (' + text + ')';
                const a = title.getBoundingClientRect(), b = chart.getBoundingClientRect();
                const style = getComputedStyle(title);
                if (style.visibility !== 'visible' || style.display === 'none' ||
                    !title.getClientRects().length || a.width <= 0 || a.height <= 0 ||
                    b.width <= 0 || b.height <= 0 ||
                    a.left < b.left - 2 || a.right > b.right + 2)
                    return id + ': título invisível ou cortado (' + a.left + ', ' + a.right +
                        '; gráfico ' + b.left + ', ' + b.right + ')';
                return null;
            }).filter(Boolean);
            const now = performance.now();
            if (problems.length) stableSince = null;
            else if (stableSince === null) stableSince = now;
            else if (now - stableSince >= 1000) return resolve({ok: true, problems: []});
            if (now >= deadline)
                return resolve({ok: false, problems: problems.length ? problems :
                    ['Títulos PLD não permaneceram estáveis durante a janela de validação']});
            setTimeout(sample, 100);
        }
        sample();
    })""", list(charts))
    assert result['ok'], 'Falha nos títulos PLD: ' + '; '.join(result['problems'])

def activate(page, kind):
    page.locator('#botao-'+kind).click()
    page.locator('#quadro-'+kind+'[data-estado="pronto"]').wait_for(timeout=90000)
    f=page.frame_locator('#quadro-'+kind)
    f.locator('main').wait_for(state='visible',timeout=90000)
    assert page.locator('main .aba:not(.ativa) iframe[src]').count() == 0, 'Iframe oculto não deve carregar um módulo'
    return f

try:
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        for width in (390,1366):
            ctx=browser.new_context(viewport={'width':width,'height':900})
            ctx.route('https://cdn.plot.ly/**', cdn)
            page=ctx.new_page()
            page.goto(base+'index.html',wait_until='domcontentloaded',timeout=90000)
            previous = {}
            for _ in range(2):
                for kind,check in (('ear',check_labels),('operacao',check_legend),('pld',check_pld)):
                    frame=activate(page,kind)
                    origin=frame.locator('html').evaluate('()=>performance.timeOrigin')
                    assert origin != previous.get(kind), f'{kind}: documento não foi recarregado'
                    previous[kind]=origin
                    check(frame)
            ctx.close()
            print(f'EAR, Operação e PLD: dois carregamentos por aba, títulos e legendas, largura {width}px.')
        browser.close()
finally:
    server.shutdown()
