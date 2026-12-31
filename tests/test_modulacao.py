import unittest
from datetime import date
import numpy as np
import pandas as pd
from atualizar_modulacao import calculate, FONTES, SUBS
from panorama_indicadores import gsf_indicators


def sample():
    rows=[]; prices=[]
    # Dia 1: energia 240 MWh, receita real 4.800, flat 2.400, +10 R$/MWh.
    # Dia 2: energia 480 MWh, receita real 2.400, flat 4.800, -5 R$/MWh.
    # Resultado combinado: 0 (soma das receitas / soma da energia), não 2,5.
    for day in (1,2,3):
        for sub in SUBS:
            for h in range(24):
                ts=pd.Timestamp(f"2021-01-{day:02}")
                gen = ((0 if h<12 else 20) if day==1 else (30 if h<12 else 10))
                v=0 if h<12 else 20
                rows.append(dict(data=ts,hora=h,submercado=sub,hidraulica=gen,eolica=gen,solar=0))
                if day!=3 or h!=23:
                    prices.append(dict(data=ts,hora=h,submercado=sub,pld=v))
    return pd.DataFrame(rows),pd.DataFrame(prices)


class ModulationTests(unittest.TestCase):
    def test_weighted_and_missing(self):
        g,p=sample();d=calculate(g,p,date(2021,1,3))
        self.assertEqual(len(d["linhas"]),12)
        r=next(x for x in d["linhas"] if x["submercado"]=="NE" and x["fonte"]=="eolica")
        # day 1: +2400; day 2: -2400, combined 0; independently compute.
        real=0; flat=0; energy=0
        for day in (1,2):
            a=g[(g.data.dt.day==day)&(g.submercado=="NE")].eolica.to_numpy()
            b=p[(p.data.dt.day==day)&(p.submercado=="NE")].pld.to_numpy()
            real+=np.dot(a,b);flat+=np.dot(np.full(24,a.mean()),b);energy+=a.sum()
        self.assertAlmostEqual(r["valor_rs_mwh"],(real-flat)/energy)
        self.assertEqual(r["dias_validos"],2)
        self.assertEqual(r["energia_mwh"],720)
        # Zero generation is a defined energy sum but not a defined R$/MWh.
        z=next(x for x in d["linhas"] if x["fonte"]=="solar")
        self.assertIsNone(z["valor_rs_mwh"])
        self.assertEqual(z["energia_mwh"],0)

    def test_flat_price_zero(self):
        g,p=sample();p["pld"]=75
        d=calculate(g,p,date(2021,1,3))
        self.assertTrue(all(abs(x["valor_rs_mwh"])<1e-10 for x in d["linhas"] if x["valor_rs_mwh"] is not None))

    def test_sign(self):
        g,p=sample()
        a=calculate(g[g.data.dt.day==1],p[p.data.dt.day==1],date(2021,1,1))
        b=calculate(g[g.data.dt.day==2],p[p.data.dt.day==2],date(2021,1,2))
        self.assertAlmostEqual(next(x["valor_rs_mwh"] for x in a["linhas"] if x["fonte"]=="eolica"),10)
        self.assertAlmostEqual(next(x["valor_rs_mwh"] for x in b["linhas"] if x["fonte"]=="eolica"),-5)

    def test_pld_min_max(self):
        g,p=sample();d=calculate(g,p,date(2021,1,3))
        self.assertEqual(d["pld_dia"],"2021-01-02")
        self.assertEqual(len(d["pld_diario"]),4)
        for r in d["pld_diario"]:
            self.assertEqual((r["media"],r["minimo"],r["maximo"],r["amplitude"]),(10,0,20,20))

    def test_gsf_factor(self):
        d={"meta":{"g_default":.9,"gf_default":1},"tabelas":{"gsf":{"2026":{"1":-.2,"2":0}},"gf_aj":{"2026":{"1":100,"2":100}},"gf_sem":{"2026":{"3":100}}},"ons":{"2026":{"3":100}}}
        r=gsf_indicators(d,{},date(2026,3,10),date(2026,3,10))
        self.assertEqual(r["mensal_status"],"estimado ONS")
        self.assertAlmostEqual(r["ytd"],(80*31+100*28+90*10)/69)
        self.assertAlmostEqual(r["mensal"],90)
        self.assertIsNone(r["fechamento"])


if __name__=="__main__":unittest.main()
