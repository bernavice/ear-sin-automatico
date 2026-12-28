"""Regressões do horizonte Newave: projeções futuras e meses realizados."""
import unittest
from datetime import date
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch

import numpy as np

import atualizar_newave as nw


def matriz(n, periodos):
    """Cenários sintéticos distintos por mês, série e submercado."""
    x = np.arange(n, dtype=float)[:, None] * 0.01 + np.arange(len(periodos))
    result = {s:x + 100 + 10*i for i,s in enumerate(nw.SUBMERCADOS)}
    result['GSF'] = np.full(x.shape, -0.08)
    result['EAR SIN'] = np.full(x.shape, 55.0)
    return result


class TestHorizonteNewave(unittest.TestCase):
    def consolidar(self, periodos, mat, hoje, precos, ears):
        with TemporaryDirectory() as tmp, patch.object(nw, 'DADOS', Path(tmp)), \
             patch.object(nw, 'ler_preco_realizado', return_value=precos), \
             patch.object(nw, 'ler_ear_realizado', return_value=ears), \
             patch.object(nw, 'ler_precos_mercado_anuais', return_value={}), \
             patch.object(nw, 'date') as relogio:
            relogio.today.return_value = hoje
            return nw.consolidar(periodos, mat, len(mat['GSF']))

    def test_horizonte_jan_2027_dez_2031_sem_realizados(self):
        periodos = [(a,m) for a in range(2027,2032) for m in range(1,13)]
        mat = matriz(2000, periodos)
        original = {k:v.copy() for k,v in mat.items()}
        precos = {(2026,11,s):120.0 for s in nw.SUBMERCADOS}
        resumo = self.consolidar(periodos, mat, date(2026,12,28), precos, {(2026,11):45.0})
        self.assertEqual(resumo['anos'], list(range(2027,2032)))
        self.assertEqual(len(resumo['periodos']), 60)
        self.assertEqual(resumo['quantidade_series'], 2000)
        self.assertEqual(resumo['newave_referencia'], 'Jan/2027')
        self.assertIsNone(resumo['ultimo_realizado'])
        self.assertEqual(resumo['referencias_realizadas'], {})
        self.assertFalse(any(p['realizado'] for p in resumo['periodos']))
        for s in nw.SUBMERCADOS + ['EAR SIN']:
            np.testing.assert_array_equal(mat[s], original[s])
        np.testing.assert_allclose(mat['GSF'], original['GSF']*100)
        self.assertEqual(resumo['descolamento']['original'], resumo['descolamento']['consolidada'])
        for ano in resumo['anos']:
            for s in nw.SUBMERCADOS + ['GSF']:
                self.assertEqual(resumo['anual'][s][str(ano)]['n'], 2000)

    def test_mes_corrente_ainda_projetado(self):
        periodos = [(2027,m) for m in range(1,13)]
        resumo = self.consolidar(periodos, matriz(4, periodos), date(2027,1,20), {}, {})
        self.assertIsNone(resumo['ultimo_realizado'])
        self.assertEqual(resumo['newave_referencia'], 'Jan/2027')

    def test_substitui_apenas_mes_com_pld_completo_e_ear(self):
        periodos = [(2027,m) for m in range(1,13)]
        mat = matriz(4, periodos)
        original = {k:v.copy() for k,v in mat.items()}
        mat['GSF'][:,0] = -1
        precos = {(2027,1,s):250.0 for s in nw.SUBMERCADOS}
        precos.update({(2027,2,s):300.0 for s in nw.SUBMERCADOS})
        resumo = self.consolidar(periodos, mat, date(2027,3,1), precos, {(2027,1):70.0})
        self.assertEqual(resumo['ultimo_realizado'], '2027-01')
        self.assertEqual(resumo['newave_referencia'], 'Fev/2027')
        self.assertEqual(list(resumo['referencias_realizadas']), ['2027-01'])
        self.assertEqual(resumo['gsf_mes_sem_realizado'], ['2027-01'])
        for s in nw.SUBMERCADOS:
            np.testing.assert_array_equal(mat[s][:,0], np.full(4,250.0))
            np.testing.assert_array_equal(mat[s][:,1:], original[s][:,1:])
        np.testing.assert_array_equal(mat['EAR SIN'][:,0], np.full(4,70.0))
        self.assertTrue(np.isnan(mat['GSF'][:,0]).all())
        self.assertTrue(resumo['periodos'][0]['realizado'])
        self.assertFalse(resumo['periodos'][1]['realizado'])

    def test_horizonte_encerrado_sem_realizados_deve_sinalizar_falha(self):
        periodos = [(2026,m) for m in range(1,13)]
        with self.assertRaisesRegex(ValueError, 'meses encerrados'):
            self.consolidar(periodos, matriz(4, periodos), date(2027,1,1), {}, {})


if __name__ == '__main__':
    unittest.main()
