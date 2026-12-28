"""Regressões da leitura dos decks e das comparações mensais/anuais."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import atualizar_comparativo_decks_newave as c


def linha(ano, valores):
    return f"{ano}  " + ''.join(' '*8 if v is None else f'{v:7.0f}.' for v in valores)


def sistema(anos):
    rows = ['MERCADO DE ENERGIA TOTAL']
    for i in range(1,5):
        rows.append(f'   {i}')
        for ano, valores in anos.items():
            rows.append(linha(ano,[v*i if v is not None else None for v in valores]))
        rows.append('POS'+''.join('   9999.' for _ in range(12)))
    return '\n'.join(rows+[' 999'])


def cadic(anos):
    rows = ['   1 SUDESTE CONS.ITAIPU',linha(2027,[999]*12)]
    for (id,sub,desc),nome in c.CADIC_BLOCOS.items():
        rows.append(f'   {id} {sub} {desc}')
        for ano,valores in anos.items():
            rows.append(linha(ano,[v*id if v is not None else None for v in valores]))
        rows.append('POS'+''.join('   9999.' for _ in range(12)))
    return '\n'.join(rows+[' 999'])


class ComparativoTest(unittest.TestCase):
    def test_campos_vazios_nao_se_tornam_zero(self):
        self.assertEqual(c.linha_mensal(linha(2026,[None]*11+[3757])),{'2026-12':3757})
        self.assertEqual(c.linha_mensal(linha(2026,[0]+[None]*11)),{'2026-01':0})

    def test_fonte_ultimos_dois_e_pos_sem_extrapolacao(self):
        with TemporaryDirectory() as tmp:
            p=Path(tmp)
            a={2027:[120]*12,2028:[130]*12}
            prev={2026:[None]*11+[90],2027:[100]*12}
            for tipo,fn in [('SISTEMA',sistema),('C_ADIC',cadic)]:
                (p/f'{tipo} - 012027.DAT').write_text(fn(a))
                (p/f'{tipo} - 122026.DAT').write_text(fn(prev))
                (p/f'{tipo} - 112026.DAT').write_text('ignorar deck mais antigo')
            (p/'teste').write_text('ignorar')
            d=c.consolidar(p)['grupos']
            self.assertEqual([len(g['series']) for g in d],[5,1,5])
            self.assertEqual(d[0]['meses_comuns'],12)
            sin=d[0]['series'][0]
            self.assertEqual(sin['atual'][0],1200)
            self.assertEqual(sin['anterior'][0],1000)
            self.assertEqual(sin['delta'][0],200)
            self.assertEqual(sin['atual'][12],1300)
            self.assertIsNone(sin['anterior'][12])
            self.assertIsNone(sin['delta'][12])
            self.assertIsNone(d[0]['anual'][1]['linhas'][0]['anterior'])
            self.assertEqual(d[1]['series'][0]['atual'][0],120)
            self.assertEqual(d[2]['series'][0]['atual'][0],1200)

    def test_ponderacao_horaria_e_delta_sem_mes_comum(self):
        self.assertAlmostEqual(c.media_ponderada({'2028-01':10,'2028-02':20},['2028-01','2028-02']), (31*10+29*20)/60,places=3)

    def test_deck_com_lacuna_rejeitado(self):
        with TemporaryDirectory() as tmp:
            p=Path(tmp)/'SISTEMA - 012027.DAT'
            p.write_text(sistema({2027:[100,None]+[110]*10}))
            with self.assertRaisesRegex(ValueError,'lacunas'):
                c.ler_deck('SISTEMA','2027-01',p)

    def test_aba_idempotente(self):
        idx='<nav><button id="botao-newave">Newave</button></nav><main><section id="aba-newave"></section></main>'
        nova=c.integrar_index(idx)
        self.assertEqual(c.integrar_index(nova),nova)
        self.assertIn('comparativo_decks_newave.html',nova)


if __name__=='__main__':
    unittest.main()
