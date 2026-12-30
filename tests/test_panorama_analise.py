import copy
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from panorama_analise import build_inputs, digest, enrich, delivery, market_curve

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
        note={"schema":1,"data":self.asof.isoformat(),"insumos_sha256":h,"horizontes":[
            {"id":i,"vies":"Viés","texto":"Análise","atencao":"Risco"} for i in ["curto","medio","longo"]]}
        path=self.root/"dados/panorama/analise_ia.json"
        path.write_text(json.dumps(note))
        self.assertEqual(enrich(self.root,copy.deepcopy(self.pano),self.asof)["analise_mercado"]["origem"],"ia")
        self.pano["ear"]["earsin"]=62
        d=enrich(self.root,copy.deepcopy(self.pano),self.asof)
        self.assertEqual(d["analise_mercado"]["origem"],"regras")
        self.assertNotEqual(d["analise_insumos_hash"],h)
        self.assertEqual(len(d["analise_mercado"]["horizontes"]),3)
        self.assertEqual(enrich(self.root,copy.deepcopy(self.pano),date(2026,12,31))["analise_mercado"]["origem"],"regras")
    def test_missing_sources(self):
        (self.root/"dados/precos_mercado_diario.csv").unlink()
        result=enrich(self.root,{},self.asof)
        self.assertEqual(result["analise_mercado"]["origem"],"regras")
        self.assertEqual(len(result["analise_mercado"]["horizontes"]),3)

if __name__=="__main__":unittest.main()
