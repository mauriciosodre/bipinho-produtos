"""Junta à base nova os códigos da base anterior que deixaram de vir nas fontes.

    python scripts/juntar_base_anterior.py saida/produtos-off.db anterior/produtos-off.db <release-anterior>

Porquê (13/12/2026): o Parquet do Open Food Facts no Hugging Face deixou de trazer ~13 mil produtos
que continuam no OFF (por exemplo, sumos espanhóis lidos por dezenas de pessoas), e ~4,6 mil
produtos de Espanha desceram de 2 para 1 leitura. Um código que a base já sugeria não deve
desaparecer só por isso: a base nova manda nos códigos que tem; os outros vêm da anterior, tal
e qual. O número fica em meta.herdados e a origem em meta.herdados_de.
"""
from __future__ import annotations

import sqlite3
import sys

COLUNAS = 'codigo, nome, lingua, marca, quantidade, qtd_total, qtd_base, qtd_fonte, scans'


def juntar(nova: sqlite3.Connection, anterior_caminho: str, origem: str) -> int:
    nova.execute('ATTACH DATABASE ? AS anterior', (anterior_caminho,))
    try:
        with nova:
            cur = nova.execute(
                f'INSERT INTO produto ({COLUNAS}) SELECT {COLUNAS} FROM anterior.produto a '
                'WHERE NOT EXISTS (SELECT 1 FROM produto p WHERE p.codigo = a.codigo)')
            herdados = cur.rowcount
            total = nova.execute('SELECT count(*) FROM produto').fetchone()[0]
            nova.executemany('INSERT OR REPLACE INTO meta VALUES (?, ?)', [
                ('produtos', str(total)), ('herdados', str(herdados)), ('herdados_de', origem)])
    finally:
        nova.execute('DETACH DATABASE anterior')
    return herdados


def main() -> None:
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    nova_caminho, anterior_caminho, origem = sys.argv[1:]
    db = sqlite3.connect(nova_caminho)
    herdados = juntar(db, anterior_caminho, origem)
    db.execute('VACUUM')
    total = db.execute('SELECT count(*) FROM produto').fetchone()[0]
    db.close()
    print(f'herdados={herdados} produtos={total}')


if __name__ == '__main__':
    main()
