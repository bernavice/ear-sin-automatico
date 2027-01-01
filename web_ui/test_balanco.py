import json, os
from pathlib import Path
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from playwright.sync_api import sync_playwright
ROOT=Path('site').resolve();d=json.loads((ROOT/'balanco_estrutural.json').read_text());m=d['matriz'];rows=d['linhas']
assert m[0]['ano']<=2000 and m[-1]['ano']>=2025
assert all(abs(sum(v or 0 for v in x['fontes_mw'].values())-x['total_mw'])<2 for x in m)
assert all(abs(x['oferta_mwmed']-sum(x['geracao_por_fonte'].values())-x['mmgd_mwmed'])<.01 and abs(x['saldo_mwmed']-x['carga_mwmed']+x['oferta_mwmed'])<.01 for x in rows if x['oferta_mwmed'] is not None)
assert all(x['oferta_mwmed'] is None for x in rows if x['ano']<2023)
server=ThreadingHTTPServer(('127.0.0.1',0),partial(SimpleHTTPRequestHandler,directory=str(ROOT)));Thread(target=server.serve_forever,daemon=True).start();base=f'http://127.0.0.1:{server.server_port}/'
try:
 with sync_playwright() as p:
  browser=p.chromium.launch(headless=True,**({'executable_path':os.environ['CHROMIUM_PATH']} if os.environ.get('CHROMIUM_PATH') else {}))
  for width in (390,1366):
   ctx=browser.new_context(viewport={'width':width,'height':900});ctx.route('https://cdn.plot.ly/**',lambda route:route.abort());page=ctx.new_page();page.goto(base+'index.html?visao=balanco_estrutural',wait_until='domcontentloaded');frame=page.frame_locator('#quadro-balanco_estrutural');frame.locator('main[data-pronto=true]').wait_for(timeout=30000)
   sels=frame.locator('#matrix-cards select');assert sels.count()==2 and sels.nth(0).input_value()==str(m[0]['ano']) and sels.nth(1).input_value()==str(m[-1]['ano']);sels.nth(0).select_option('2001');frame.locator('#add-year').click();assert sels.count()==3;sels.nth(2).select_option('2021');frame.locator('#from-year').select_option('2000');assert frame.locator('#balance-table tbody tr').count()==len(rows);assert frame.locator('.hole strong').count()==3
   assert frame.locator('main').evaluate('e=>e.scrollWidth<=e.clientWidth+2')
   assert all(frame.locator('#balance-table th, #balance-table td').evaluate_all("els=>els.map(e=>getComputedStyle(e).textAlign==='center')"))
   # Transferência real entre módulos, depois F5 e retorno pela URL sem visao.
   page.locator('#botao-modulacao').click();page.locator('#quadro-modulacao[data-estado=pronto]').wait_for(timeout=30000);mod=page.frame_locator('#quadro-modulacao');mod.locator('#mes').wait_for(timeout=30000);opts=mod.locator('#mes option');old=opts.nth(opts.count()-1).get_attribute('value');mod.locator('#mes').focus();mod.locator('#mes').press('End');assert mod.locator('#mes').input_value()==old
   page.locator('#botao-balanco_estrutural').click();frame.locator('main[data-pronto=true]').wait_for(timeout=30000);assert [v.input_value() for v in sels.all()]==['2001',str(m[-1]['ano']),'2021'];assert frame.locator('#from-year').input_value()=='2000';page.reload();frame.locator('main[data-pronto=true]').wait_for(timeout=30000);assert sels.count()==3 and sels.nth(2).input_value()=='2021'
   page.locator('#botao-modulacao').click();page.locator('#quadro-modulacao[data-estado=pronto]').wait_for(timeout=30000);mod.locator('#mes').wait_for(timeout=30000);assert mod.locator('#mes').input_value()==old or mod.locator('#mes').evaluate('(e,v)=>new Promise(resolve=>{let start=Date.now();const i=setInterval(()=>{if(e.value===v||Date.now()-start>3000){clearInterval(i);resolve(e.value===v)}},100)})',old)
   page.goto(base+'index.html',wait_until='domcontentloaded');page.locator('#quadro-modulacao[data-estado=pronto]').wait_for(timeout=30000)
   ctx.close();print('Balanço, matriz e persistência validados',width)
  browser.close()
finally:server.shutdown()
