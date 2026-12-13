"""Testes do extrair_irmas.py: python -m unittest scripts/test_extrair_irmas.py"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

from extrair_irmas import para_parquet  # noqa: E402
from extrair_off import motivos, reduzir  # noqa: E402


class Irmas(unittest.TestCase):
    def test_nomes_do_jsonl_passam_ao_formato_do_parquet(self):
        p = {'code': '8410000000009', 'product_name': 'Lejía', 'product_name_es': 'Lejía',
             'product_name_pt': 'Lixívia', 'generic_name_pt': 'Detergente', 'countries_tags': ['en:spain']}
        r = reduzir(para_parquet(p), motivos(p))
        self.assertEqual(r['product_name'], 'Lejía')
        self.assertEqual(r['product_name_pt'], 'Lixívia')
        self.assertEqual(r['generic_name_pt'], 'Detergente')
        self.assertEqual(r['motivos'], ['es'])

    def test_marcas_do_jsonl_sem_prefixo_tambem_contam(self):
        self.assertIn('marca', motivos({'brands_tags': ['bosque-verde']}))
        self.assertIn('marca', motivos({'brands_tags': ['xx:bosque-verde']}))


if __name__ == '__main__':
    unittest.main()


class MotivosComTextoLivre(unittest.TestCase):
    def test_lojas_e_marcas_escritas_a_mao_contam(self):
        self.assertIn('loja', motivos({'code': '1', 'stores_tags': ['Pingo Doce']}))
        self.assertIn('loja', motivos({'code': '1', 'stores_tags': ['Intermarché']}))
        self.assertIn('marca', motivos({'code': '1', 'brands_tags': ['xx:Hacendado']}))
        self.assertNotIn('loja', motivos({'code': '1', 'stores_tags': ['Carrefour']}))

    def test_reduzir_continua_a_dar_json(self):
        import json
        p = {'code': '1', 'brands_tags': ['Lidl', 'xx:milbona'], 'stores_tags': ['Pingo Doce']}
        r = reduzir(p, motivos(p))
        self.assertEqual(json.loads(json.dumps(r))['brands_tags'], ['lidl', 'milbona'])
