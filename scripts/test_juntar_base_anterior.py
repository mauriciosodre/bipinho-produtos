"""Testes do juntar_base_anterior.py: python -m unittest scripts/test_juntar_base_anterior.py"""
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))

from juntar_base_anterior import juntar  # noqa: E402
from normalizar_off import DDL  # noqa: E402


def base(caminho, linhas):
    db = sqlite3.connect(caminho)
    db.executescript(DDL)
    db.executemany('INSERT INTO produto (codigo, nome, lingua, scans) VALUES (?, ?, ?, ?)', linhas)
    db.execute("INSERT INTO meta VALUES ('produtos', ?)", (str(len(linhas)),))
    db.commit()
    return db


class Juntar(unittest.TestCase):
    def test_a_nova_manda_e_os_que_faltam_vem_da_anterior(self):
        with tempfile.TemporaryDirectory() as d:
            ant = base(os.path.join(d, 'a.db'), [('05601234567892', 'Leite antigo', 'pt', 3),
                                                 ('08410707000197', 'Zumo', 'es', 48)])
            ant.close()
            nova = base(os.path.join(d, 'n.db'), [('05601234567892', 'Leite meio-gordo', 'pt', 5),
                                                  ('05600000000008', 'Pão', 'pt', 1)])
            self.assertEqual(juntar(nova, os.path.join(d, 'a.db'), 'dados-x'), 1)
            linhas = dict(nova.execute('SELECT codigo, nome FROM produto').fetchall())
            self.assertEqual(linhas, {'05601234567892': 'Leite meio-gordo', '05600000000008': 'Pão',
                                      '08410707000197': 'Zumo'})
            meta = dict(nova.execute('SELECT chave, valor FROM meta').fetchall())
            self.assertEqual((meta['produtos'], meta['herdados'], meta['herdados_de']), ('3', '1', 'dados-x'))
            nova.close()
