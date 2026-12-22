"""Valida catálogo, marcação de vencidos e XLSX no navegador real."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
import math
from io import BytesIO

import pandas as pd
from openpyxl import load_workbook
from playwright.sync_api import sync_playwright
from plotly.offline import get_plotlyjs

pld = pd.read_csv('dados/pld_historico_long.csv', sep=';', decimal=',')
q3 = pld.loc[(pld['submercado'] == 'SE/CO') &
             pld['data'].between('2026-07-01', '2026-09-30')]
assert len(q3) == 2208 and not q3.duplicated(['data','hora']).any()
expected = float(q3['pld'].mean())
assert math.isfinite(expected)
root = Path('site').resolve()
js = get_plotlyjs()
server = ThreadingHTTPServer(('127.0.0.1', 0), partial(SimpleHTTPRequestHandler, directory=str(root)))
Thread(target=server.serve_forever, daemon=True).start()
url = f'http://127.0.0.1:{server.server_port}/mercado.html'

try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for width in (390, 1366):
            ctx = browser.new_context(viewport={'width': width, 'height': 900}, accept_downloads=True)
            ctx.route('https://cdn.plot.ly/**', lambda r: r.fulfill(content_type='application/javascript', body=js))
            page = ctx.new_page()
            page.goto(url, wait_until='domcontentloaded', timeout=90000)
            page.wait_for_function("typeof mtmQuoteInfo === 'function' && document.querySelector('#market-chart').data", timeout=90000)
            assert math.isclose(page.evaluate("mtmPrice('Q3_26', HOJE)"), expected, abs_tol=1e-8)
            assert page.evaluate("mtmQuoteInfo('Q3_26','2026-10-01').source") == 'PLD realizado SE/CO'
            assert page.evaluate("mtmQuoteInfo('Q3_26','2026-09-30')?.source !== 'PLD realizado SE/CO'")
            assert page.evaluate("mtmQuoteInfo('JUL/27','2026-12-22').source") == 'BBCE'
            assert page.evaluate("mtmHours('Q3_26')") == 2208
            assert page.evaluate("mtmHours('FEV/24')") == 696
            assert page.evaluate("mtmHours('2024')") == 8784
            page.locator('#clear').click()
            page.locator('#market-tipo').select_option('TRI')
            page.locator('#market-status').select_option('past')
            for query in ('Q326', 'Q3/26', 'Q3_26'):
                page.locator('#search').fill(query)
                assert page.locator('#catalog input').count() == 1
            page.locator('#catalog input[data-name="Q3_26"]').check()
            page.wait_for_function("document.querySelector('#market-chart').data?.some(t => t.name === 'Q3_26 · PLD realizado' && t.mode === 'markers')")
            page.locator('.card-produto').first.select_option('Q3_26')
            assert 'PLD realizado SE/CO' in page.locator('.card').first.inner_text()
            page.locator('#market-tipo').select_option('MEN')
            page.locator('#market-status').select_option('all')
            page.locator('#search').fill('JUL/27')
            assert page.locator('#catalog input[data-name="JUL/27"]').count() == 1
            assert page.evaluate("mtmCheck(['Q3_26','JUL/26'])")
            mtm = (expected - 100) * 5 * 2208 / 1e6
            assert math.isclose(page.evaluate("mtmValuePosition({side:'compra',mw:5,price:100},'Q3_26',HOJE)"), mtm, abs_tol=1e-9)
            assert math.isclose(page.evaluate("mtmValuePosition({side:'venda',mw:5,price:100},'Q3_26',HOJE)"), -mtm, abs_tol=1e-9)
            if width == 1366:
                page.evaluate("""() => {
                  mtmOps=[{id:'regression-test',name:'Teste Q3',date:HOJE,
                    positions:[{side:'compra',mw:5,price:100,products:['Q3_26']}]}];
                  mtmRender();document.querySelector('#mtm-focus').value='all';
                }""")
                with page.expect_download() as download:
                    page.evaluate('mtmExportExcel()')
                wb = load_workbook(BytesIO(download.value.path().read_bytes()), data_only=True)
                row = list(wb['Memória de cálculo'].values)[1]
                assert row[5] == 'Q3_26' and row[8] == 2208
                assert math.isclose(row[9], expected, abs_tol=1e-8)
                assert math.isclose(row[12], mtm, abs_tol=1e-9)
                assert row[14] == 'PLD realizado SE/CO'
                wb.close()
            ctx.close()
            print(f'Mercado {width}px: catálogo, PLD realizado, BBCE e MTM OK.')
        browser.close()
finally:
    server.shutdown()
