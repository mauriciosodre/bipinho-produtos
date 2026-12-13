"""Testes do normalizar_off.py: python -m unittest scripts/test_normalizar_off.py"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

from normalizar_off import arrumar_marca, arrumar_nome, entra, escolher_nome, etiqueta, etiquetas, gtin14, legivel, ler_quantidade  # noqa: E402


class Codigos(unittest.TestCase):
    def test_ean13_valido_vira_gtin14(self):
        self.assertEqual(gtin14('5601234567892'), '05601234567892')
        self.assertEqual(gtin14('5449000054227'), '05449000054227')

    def test_digito_errado_sai(self):
        self.assertIsNone(gtin14('5601234567891'))

    def test_ean8_e_upca(self):
        self.assertEqual(gtin14('96385074'), '00000096385074')
        self.assertEqual(gtin14('036000291452'), '00036000291452')

    def test_circulacao_restrita_nunca_entra(self):
        self.assertIsNone(gtin14('2601234009289'))  # balança
        self.assertIsNone(gtin14('0200000000007'.zfill(13)))
        self.assertIsNone(gtin14('abc'))
        self.assertIsNone(gtin14('0412345678903'))  # 040–049: uso interno da empresa
        self.assertIsNone(gtin14('01234565'))  # EAN-8 começado por 0 (RCN-8)
        self.assertEqual(gtin14('20001230'), '00000020001230')  # EAN-8 com 2: o app procura-o

    def test_caixas_gtin14_ficam_de_fora(self):
        self.assertIsNone(gtin14('15601234567899'))


class Nomes(unittest.TestCase):
    def test_arrumar_maiusculas(self):
        self.assertEqual(arrumar_nome('LEITE MEIO GORDO  UHT'), 'Leite Meio Gordo UHT')
        self.assertEqual(arrumar_nome('IOGURTE DE MORANGO'), 'Iogurte de Morango')
        self.assertEqual(arrumar_nome('  bolachas maria '), 'Bolachas maria')
        self.assertEqual(arrumar_nome('Café &amp; Leite'), 'Café & Leite')

    def test_legivel(self):
        self.assertTrue(legivel('Leite meio-gordo', '05601234567892'))
        self.assertFalse(legivel('ab', '05601234567892'))
        self.assertFalse(legivel('5601234567892', '05601234567892'))
        self.assertFalse(legivel('123 456', '05601234567892'))
        # Números curtos do nome que também aparecem no código não fazem dele o código.
        self.assertTrue(legivel('Muesli 4 Noix', '03564706612792'))
        self.assertTrue(legivel('Barilla Penne Rigate Nº73', '08076802085738'))
        self.assertFalse(legivel('EAN 5601234567892', '05601234567892'))

    def test_prefere_portugues(self):
        p = {'lang': 'es', 'product_name': 'Leche entera', 'product_name_pt': 'Leite gordo', 'product_name_es': 'Leche entera'}
        self.assertEqual(escolher_nome(p, '0'), ('Leite gordo', 'pt'))

    def test_nome_principal_so_conta_como_pt_se_a_lingua_for_pt(self):
        p = {'lang': 'pt', 'product_name': 'Queijo flamengo'}
        self.assertEqual(escolher_nome(p, '0'), ('Queijo flamengo', 'pt'))
        p = {'lang': 'es', 'product_name': 'Queso', 'product_name_es': 'Queso curado'}
        self.assertEqual(escolher_nome(p, '0'), ('Queso curado', 'es'))

    def test_sem_nome_legivel(self):
        self.assertIsNone(escolher_nome({'product_name': '12'}, '0'))

    def test_so_linguas_legiveis(self):
        # "Guardar o código sem o nome" (26/09/2026): alemão, polaco… não contam como nome.
        self.assertIsNone(escolher_nome({'lang': 'de', 'product_name': 'Kokosnussmilch Klassik'}, '0'))
        p = {'lang': 'de', 'product_name': 'Kokosnussmilch', 'product_name_it': 'Latte di cocco'}
        self.assertIsNone(escolher_nome(p, '0'))  # product_name_it não é lido
        p = {'lang': 'it', 'product_name': 'Latte di cocco'}
        self.assertEqual(escolher_nome(p, '0'), ('Latte di cocco', 'it'))

    def test_outro_alfabeto_passa_ao_nome_seguinte(self):
        self.assertFalse(legivel('Соус Sweet Chili', '0'))
        p = {'lang': 'ru', 'product_name': 'Соус Sweet Chili', 'product_name_fr': 'Sauce chili douce'}
        self.assertEqual(escolher_nome(p, '0'), ('Sauce chili douce', 'fr'))

    def test_marca_nao_e_a_razao_social(self):
        self.assertEqual(arrumar_marca('COCA-COLA SERVICES SA/NV, Coca-Cola'), 'Coca-Cola')
        self.assertEqual(arrumar_marca('SOCIETE DES PRODUITS NESTLE S.A., Nestlé'), 'Nestlé')
        self.assertIsNone(arrumar_marca('Koninklijke A-ware Food Group B.V.'))
        self.assertIsNone(arrumar_marca('Lactalis Nestle P.L.R.I. S.A.'))
        self.assertEqual(arrumar_marca('Hacendado'), 'Hacendado')
        self.assertEqual(arrumar_marca('Spa, Spa Reine'), 'Spa')
        self.assertEqual(arrumar_marca('Casa Santos Lima'), 'Casa Santos Lima')
        self.assertEqual(arrumar_marca('MIMOSA'), 'Mimosa')


class Quantidades(unittest.TestCase):
    def test_simples_confirmada(self):
        q = ler_quantidade('500 g', 500, 'g')
        self.assertEqual((q.texto, q.total, q.base, q.confianca), ('500 g', 500, 'g', 'confirmada'))

    def test_litros_e_virgula(self):
        q = ler_quantidade('1,5L', 1500, 'ml')
        self.assertEqual((q.texto, q.confianca), ('1,5 L', 'confirmada'))
        q = ler_quantidade('75 cl', 750, 'ml')
        self.assertEqual(q.texto, '75 cl')

    def test_multiplo(self):
        q = ler_quantidade('6 x 33 cl', 1980, 'ml')
        self.assertEqual((q.texto, q.total, q.confianca), ('6 × 33 cl', 1980, 'confirmada'))
        q = ler_quantidade('4x125g', None, None)
        self.assertEqual((q.texto, q.total, q.confianca), ('4 × 125 g', 500, 'texto'))

    def test_kg(self):
        q = ler_quantidade('1 kg', 1000, 'g')
        self.assertEqual((q.texto, q.confianca), ('1 kg', 'confirmada'))

    def test_discordancia_tira_a_quantidade(self):
        self.assertIsNone(ler_quantidade('500 g', 250, 'g'))

    def test_litro_guardado_como_gramas_aceita(self):
        q = ler_quantidade('1 L', 1000, 'g')
        self.assertEqual(q.confianca, 'confirmada')

    def test_unidades(self):
        q = ler_quantidade('12 unidades', None, None)
        self.assertEqual((q.texto, q.total), ('12 un', None))

    def test_gram_oz_e_texto_a_volta(self):
        self.assertEqual(ler_quantidade('250 gram', 250, 'g').texto, '250 g')
        self.assertEqual(ler_quantidade('7.9 oz', 223.96, 'g').texto, '224 g')
        self.assertEqual(ler_quantidade('1 pieza, 500 g (mín)', 500, 'g').texto, '500 g')
        self.assertEqual(ler_quantidade('Bouteille de 1 litre', 1000, 'ml').texto, '1 L')
        self.assertEqual(ler_quantidade('~90 g', 90, 'g').texto, '90 g')

    def test_so_numero_precisa_do_numero_do_off(self):
        self.assertEqual(ler_quantidade('500', 500, 'g').texto, '500 g')
        self.assertIsNone(ler_quantidade('500', None, None))
        self.assertIsNone(ler_quantidade('10', 250, 'g'))

    def test_contagens(self):
        self.assertEqual(ler_quantidade('4 pieces', None, None).texto, '4 un')
        self.assertEqual(ler_quantidade('12 huevos', None, None).texto, '12 un')
        self.assertEqual(ler_quantidade('20 tea bags', 0, None).texto, '20 un')

    def test_numero_do_off_errado_tira_a_quantidade(self):
        self.assertIsNone(ler_quantidade('92 g (4 x 2 x 11,5 g)', 23, 'g'))

    def test_ilegivel_ou_absurda(self):
        self.assertIsNone(ler_quantidade('embalagem familiar', None, None))
        self.assertIsNone(ler_quantidade('0 g', None, None))
        self.assertIsNone(ler_quantidade('900 kg', None, None))
        self.assertIsNone(ler_quantidade(None, 500, 'g'))


class Abrangencia(unittest.TestCase):
    def test_regras(self):
        self.assertTrue(entra(['pt'], set()))
        self.assertTrue(entra(['gs1pt'], set()))
        self.assertTrue(entra(['marca'], set()))
        self.assertTrue(entra(['es', 'loja'], {'mercadona'}))
        self.assertTrue(entra(['es', 'loja'], {'lidl'}))
        self.assertFalse(entra(['loja'], {'lidl'}))  # Lidl da Alemanha, sem Península
        self.assertFalse(entra(['es'], set()))       # Espanha sem rede com lojas cá
        self.assertFalse(entra(['es'], set(), 1))    # … lido por uma só pessoa
        self.assertTrue(entra(['es'], set(), 2))     # … mas os mais lidos entram (28/09/2026)
        self.assertFalse(entra(['loja'], {'lidl'}, 50))  # as leituras só valem para Espanha


if __name__ == '__main__':
    unittest.main()


class Etiquetas(unittest.TestCase):
    """Desde o outono de 2026 o Parquet do OFF traz lojas e marcas como texto livre."""

    def test_texto_livre_fica_na_forma_das_tags(self):
        self.assertEqual(etiqueta('Pingo Doce'), 'pingo-doce')
        self.assertEqual(etiqueta('Intermarché'), 'intermarche')
        self.assertEqual(etiqueta('El Corte Inglés'), 'el-corte-ingles')
        self.assertEqual(etiqueta('xx:Lidl'), 'lidl')
        self.assertEqual(etiqueta('  Aldi Süd '), 'aldi-sud')
        self.assertEqual(etiqueta('minipreço'), 'minipreco')
        self.assertEqual(etiqueta('pingo-doce'), 'pingo-doce')
        self.assertEqual(etiquetas(['Mercadona', '', None, 'mercadona']), {'mercadona'})

    def test_lojas_em_texto_livre_entram(self):
        self.assertTrue(entra([], etiquetas(['Pingo Doce'])))
        self.assertTrue(entra(['es'], etiquetas(['Lidl'])))
        self.assertFalse(entra(['es'], etiquetas(['Carrefour']), scans=1))
