"""Teste de navegação em navegador real, utilizando páginas e dados gerados no build."""
import json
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

def check_ipdo(frame):
    data=json.loads((ROOT/'ipdo.json').read_text(encoding='utf-8'))
    expected=data.get('demanda_detalhada')
    if expected and expected.get('demanda'):
        sin=next(x for x in expected['demanda'] if x['subsistema']=='SIN')
        terms=[f"{sin['recorde_mw']:,.0f}".replace(',','.')+' MW',
               '/'.join(reversed(sin['recorde_data'].split('-'))),sin['recorde_hora'],sin['recorde_dia_semana']]
        frame.locator('#demand-record-summary strong').wait_for(timeout=90000)
        for selector in ('#recorde-sin-top','#demand-record-summary','#demand-note'):
            text=frame.locator(selector).inner_text()
            assert all(t in text for t in terms), f'IPDO: recorde sem dia/hora em {selector}: {text}'
    editions=data.get('destaques_edicoes') or []
    if editions:
        assert len(editions)==1, 'IPDO deve conter apenas a edição mais recente'
        frame.locator('#highlights .highlights-flex').first.wait_for(timeout=90000)
        assert frame.locator('#highlights .highlights-flex').count()==1, 'IPDO exibiu mais de uma edição'
        text=frame.locator('#highlights').inner_text()
        for ed in editions:
            assert '/'.join(reversed(ed['data'].split('-'))) in text
            if ed['origem']=='excel-sintegre':
                assert 'Excel/SINtegre' in text
            for item in ed.get('destaques',[]):
                assert item in text,'Destaque validado ausente no painel'
        assert 'v=' in frame.locator('html').evaluate('()=>location.search'), 'iframe IPDO sem versão'


def check_comparativo(frame):
    frame.locator('main[data-pronto="true"]').wait_for(timeout=90000)
    result = frame.locator('main').evaluate("""main=>{
        const d=JSON.parse(main.ownerDocument.getElementById('deck-data').textContent);
        const plots=[...main.querySelectorAll('.deck-plot.js-plotly-plot')];
        const expected=d.grupos.flatMap(g=>g.series.map((s,i)=>({g,s,id:'deck-plot-'+g.tipo+'-'+i})));
        const fail=[];
        if(plots.length!==11||expected.length!==11)fail.push('Esperados 11 gráficos');
        for(const {g,s,id} of expected){
            const plot=main.ownerDocument.getElementById(id);
            if(!plot?._fullLayout?.yaxis2||plot.data.length!==3){fail.push(id+': gráfico/eixo secundário ausente');continue}
            const bars=plot.data[0],prev=plot.data[1],now=plot.data[2];
            const equal=(a,b)=>a.length===b.length&&a.every((v,i)=>v===b[i]);
            if(bars.type!=='bar'||bars.yaxis!=='y2'||!equal(bars.y,s.delta)||!equal(prev.y,s.anterior)||!equal(now.y,s.atual))
                fail.push(id+': linhas/barras divergentes');
            const labels=[...plot.querySelectorAll('.g-ytitle text,.g-y2title text')];
            if(labels.length!==2||labels.some(e=>!e.textContent.includes(g.unidade)))fail.push(id+': títulos dos dois eixos ausentes');
        }
        for(const g of d.grupos){
            const cards=[...main.querySelectorAll('#deck-'+g.tipo+' .annual-card')];
            if(cards.length!==g.anual.length)fail.push(g.tipo+': quantidade de cards divergente');
            for(const [i,ano] of g.anual.entries()){
                const card=cards[i];
                if(!card||Number(card.dataset.ano)!==ano.ano||card.querySelectorAll('tbody tr').length!==5||!card.querySelector('tr[data-sub="SIN"]'))
                    fail.push(g.tipo+' '+ano.ano+': card incompleto');
            }
        }
        if(main.scrollWidth>main.clientWidth+2)fail.push('Overflow horizontal do comparativo');
        return fail;
    }""")
    assert not result, '; '.join(result)

def check_modulacao(frame):
    d=json.loads((ROOT/'modulacao.json').read_text(encoding='utf-8'))
    frame.locator('main[data-pronto="true"]').wait_for(timeout=90000)
    assert d["meses"][0]=="2021-01" and len(d["linhas"])==12*len(d["meses"])
    assert frame.locator('#monthly-matrix tbody td:not(:first-child)').count()==12
    assert frame.locator('#history tbody tr').count()==len(d["meses"])
    for fonte in ('hidraulica','eolica','solar'):
        plot=frame.locator('#mod-'+fonte+'.js-plotly-plot')
        plot.wait_for(timeout=90000)
        assert plot.evaluate("e=>e.data.length===4 && e.data.every(s=>s.x.length===s.y.length)")
    assert frame.locator('#monthly-matrix tbody').inner_text()
    month=frame.locator('#mes')
    month.select_option(d['meses'][0])
    assert month.input_value()==d['meses'][0] and 'dias' in frame.locator('#monthly-matrix tbody').inner_text()
    month.select_option(d['mes_atual'])
    assert frame.locator('main').evaluate("e=>e.scrollWidth<=e.clientWidth+2"), 'Modulação excede largura da tela'

def check_panorama(frame):
    d=json.loads((ROOT/'panorama.json').read_text(encoding='utf-8'))
    assert frame.locator('#panorama-pld tbody tr').count()==4
    assert frame.locator('#panorama-modulacao .stat').count()==3
    assert frame.locator('#panorama-gsf .stat').count()==3
    assert frame.locator('#panorama').evaluate("e=>e.scrollWidth<=e.clientWidth+2"), 'Panorama excede largura da tela'
    assert len(d['modulacao'])==3 and d['gsf']['mes']
    assert 'IPDO' not in frame.locator('.head').inner_text()
    assert frame.locator('section.panel').filter(has_text='PLDs').locator('h2').first.inner_text()=='PLDs'
    assert 'NEWAVE · carga SIN' not in frame.locator('#panorama').inner_text()
    assert frame.locator('#panorama-analise [data-horizonte]').count()==3
    assert frame.locator('#panorama-analise [data-fundamento]').count()==3
    assert [r['id'] for r in d['analise_mercado']['fundamentos']]==['conjuntural','estrutural','regulatorio']
    assert all(frame.locator('table th, table td').evaluate_all("els=>els.map(e=>getComputedStyle(e).textAlign==='center')"))
    assert d['analise_mercado']['insumos_sha256']==d['analise_insumos_hash']
    assert [r['id'] for r in d['analise_mercado']['horizontes']]==['curto','medio','longo']
    assert ('Análise da IA' if d['analise_mercado']['origem']=='ia' else 'Leitura automática por regras') in frame.locator('#panorama-analise').inner_text()
    for r in d['modulacao']:
        if r['valor_rs_mwh'] is not None:
            v=0 if abs(r['valor_rs_mwh'])<.005 else r['valor_rs_mwh']
            formatted=f"{v:+,.2f}".replace(',','X').replace('.',',').replace('X','.')
            assert formatted in frame.locator('#panorama-modulacao').inner_text()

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
                for kind,check in (('ear',check_labels),('operacao',check_legend),('pld',check_pld),
                                   ('comparativo_decks_newave',check_comparativo),('ipdo',check_ipdo),('modulacao',check_modulacao),('panorama',check_panorama)):
                    frame=activate(page,kind)
                    origin=frame.locator('html').evaluate('()=>performance.timeOrigin')
                    assert origin != previous.get(kind), f'{kind}: documento não foi recarregado'
                    previous[kind]=origin
                    check(frame)
            ctx.close()
            print(f'EAR, Operação, PLD, Comparativo Decks e IPDO: dois carregamentos por aba, títulos, cards e legendas, largura {width}px.')
        browser.close()
finally:
    server.shutdown()



