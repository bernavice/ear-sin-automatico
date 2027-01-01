import copy
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from panorama_indicadores import gsf_indicators, curtailment_indicators
from atualizar_balanco_estrutural import annual_weight
from panorama_analise import build_inputs, digest, enrich, delivery, market_curve, history_summary, structural_inputs

class TestAnalise(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        (self.root/"dados/panorama").mkdir(parents=True)
        self.asof=date(2026,12,30)
        (self.root/"dados/precos_mercado_diario.csv").write_text(
            "APELIDO,DIA,PRECO_MEDIO,VOLUME_MWH,NEGOCIOS\nJAN/27,2026-12-29,90,100,1\nJAN/27,2026-12-30,100,200,2\nJAN/27,2026-12-31,200,100,1\n2028,2026-12-23,250,100,1\nDEZ/26,2026-12-30,50,100,1\n")
        self.pano={"pld_data":"2026-12-30","pld_diario":[{"submercado":"SE/CO","media":57.31}],
                   "ear":{"earsin":61.3},"ena":{"enasinpp":104},"gsf":{}}
    def test_market_period_and_no_future_trade(self):
        out=market_curve(self.root,self.asof)
        self.assertEqual([x["produto"] for x in out],["JAN/27","2028"])
        self.assertEqual(out[0]["preco"],100)
        self.assertEqual(out[0]["data"],"2026-12-30")
        self.assertIsNotNone(delivery("Q4_27"))
    def test_note_bound_to_inputs(self):
        x=build_inputs(self.root,self.pano,self.asof)
        self.assertEqual(x["periodos"]["curto"],["2027-01","2027-03"])
        h=digest(x)
        note={"schema":2,"data":self.asof.isoformat(),"insumos_sha256":h,"horizontes":[
            {"id":i,"vies":"Viés","texto":"Análise","atencao":"Risco"} for i in ["curto","medio","longo"]], "fundamentos":[{"id":i,"vies":"Viés","texto":"Fundamento","atencao":"Risco"} for i in ["conjuntural","estrutural","regulatorio"]],"fontes":[]}
        path=self.root/"dados/panorama/analise_ia.json"
        path.write_text(json.dumps(note))
        self.assertEqual(enrich(self.root,copy.deepcopy(self.pano),self.asof)["analise_mercado"]["origem"],"ia")
        self.pano["ear"]["earsin"]=62
        d=enrich(self.root,copy.deepcopy(self.pano),self.asof)
        self.assertEqual(d["analise_mercado"]["origem"],"regras")
        self.assertNotEqual(d["analise_insumos_hash"],h)
        self.assertEqual(len(d["analise_mercado"]["horizontes"]),3)
        self.assertEqual([r["id"] for r in d["analise_mercado"]["fundamentos"]],["conjuntural","estrutural","regulatorio"])
        self.assertIn("não verificado",d["analise_mercado"]["fundamentos"][2]["vies"])
        self.assertEqual(enrich(self.root,copy.deepcopy(self.pano),date(2026,12,31))["analise_mercado"]["origem"],"regras")
    def test_history_same_cutoff_and_weighted_ena(self):
        ear=["data;earsin"]
        ena=["data;enasinabs;enasinmlt"]
        for y in range(2021,2027):
            ear.append(f"{y}-12-02;{40+y-2021}")
            # Day 1 at 100% MLT, day 2 at 200% with three times the weight.
            ena.extend([f"{y}-12-01;100;100",f"{y}-12-02;600;300"])
        ear.append("2026-12-03;99")
        ena.append("2026-12-03;10000;1")
        (self.root/"dados/ear_diaria.csv").write_text("\n".join(ear))
        (self.root/"dados/ena_diaria.csv").write_text("\n".join(ena))
        p={"ear":{"data":"2026-12-02"},"ena":{"data":"2026-12-02"}}
        h=history_summary(self.root,p,self.asof)
        er=h["ear"]["linhas"][0];nr=h["ena"]["linhas"][0]
        self.assertEqual((er["atual"],er["media_5"],er["posicao"]),(45,42,1))
        self.assertEqual(nr["atual"],175)
        self.assertEqual(nr["anos_anteriores"],5)
        # Missing day and duplicate day are not silently replaced with zero.
        (self.root/"dados/ena_diaria.csv").write_text("\n".join(ena[:-2]))
        self.assertIsNone(history_summary(self.root,p,self.asof)["ena"]["linhas"][0]["atual"])
    def test_gsf_current_ytd_and_forecast(self):
        t={"meta":{"g_default":1,"gf_default":1},"tabelas":{"gsf":{"2026":{"1":-.2}},
            "gf_aj":{"2026":{"1":100}},"gf_sem":{"2026":{str(m):200 for m in range(1,13)}}},
            "ons":{"2026":{"2":180}}}
        n={"periodos":[{"ano":2026,"mes":m,"realizado":False} for m in range(3,13)],
           "mensal":{"GSF":[{"media":-10} for m in range(3,13)]}}
        x=gsf_indicators(t,n,date(2026,2,15),date(2026,2,15))
        self.assertAlmostEqual(x["mensal"],90)
        self.assertAlmostEqual(x["ytd"],(80*100*31+90*200*15)/(100*31+200*15))
        self.assertIsNotNone(x["fechamento"])
        # No historic months -> no false cumulative / year close.
        d=gsf_indicators(t,n,date(2026,12,31),date(2026,12,30))
        self.assertIsNone(d["ytd"]);self.assertIsNone(d["fechamento"])
    def test_december_and_rates(self):
        t={"meta":{"g_default":1,"gf_default":1},"tabelas":{"gsf":{"2026":{str(i):-.1 for i in range(1,12)}},
          "gf_aj":{"2026":{str(i):100 for i in range(1,12)}},"gf_sem":{"2026":{"12":200}}},
          "ons":{"2026":{"12":160}}}
        g=gsf_indicators(t,{},date(2026,12,31),date(2026,12,20))
        self.assertAlmostEqual(g["mensal"],80)
        self.assertEqual(g["ytd"],g["fechamento"])
        # 2 days, different totals: ratio of energies, not mean of ratios.
        series=[{"data":d,"fonte":f,"mwh":c} for d,c in [("2026-01-01",0),("2026-01-02",240)] for f in ("Eólica","Solar")]
        daily=[["2026-01-01",0,10,10,0,0,0],["2026-01-02",0,30,30,0,0,0]]
        result=curtailment_indicators(series,daily,date(2026,1,2))
        self.assertAlmostEqual(result["linhas"][0]["mes"]["pct"],20)
        self.assertEqual(result["linhas"][0]["ytd"]["dias"],2)
        result=curtailment_indicators(series[2:],daily,date(2026,1,2))
        self.assertIsNone(result["linhas"][0]["ytd"]["pct"])
        self.assertEqual(annual_weight(2028,date(2028,7,1)),184/366)
    def test_structural_input_excludes_partial_years(self):
        g={"tipo":"mercado","unidade":"MWm","atual":{"referencia":"2027-01"},"anual":[{"ano":2026,"meses_atual":12},{"ano":2027,"meses_atual":12},{"ano":2028,"meses_atual":11}]}
        v=structural_inputs({"grupos":[g]},self.asof)
        self.assertEqual([a["ano"] for a in v["mercado"]["anual"]],[2027])
        self.assertNotIn("saldo",v)
    def test_missing_sources(self):
        (self.root/"dados/precos_mercado_diario.csv").unlink()
        result=enrich(self.root,{},self.asof)
        self.assertEqual(result["analise_mercado"]["origem"],"regras")
        self.assertEqual(len(result["analise_mercado"]["horizontes"]),3)

if __name__=="__main__":unittest.main()


