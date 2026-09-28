#!/usr/bin/env python3
"""
Extrai das bases irmãs do Open Food Facts os produtos que não são alimentos:
Open Products Facts (limpeza, casa, bricolage…) e Open Beauty Facts (higiene e cosmética).

Lê o export JSONL de cada uma em fluxo (~40 MB e ~100 MB comprimidos, sem os gravar) e escreve um
superconjunto no mesmo formato do `extrair_off.py`, com as mesmas regras de abrangência (Portugal,
Espanha, GS1 Portugal, marcas e lojas das redes), para o `normalizar_off.py`.

Os exports são substituídos todos os dias no mesmo endereço. São pequenos e lêem-se de uma vez; se
a ligação cair ou o ficheiro mudar a meio (outra ETag), recomeça do princípio (até 3 vezes).

Uso:
    python scripts/extrair_irmas.py <pasta-de-saida> [--fonte opf|obf ...]

Dados: Open Products Facts e Open Beauty Facts, ODbL 1.0 / DbCL 1.0.
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import sys
import time
import urllib.request
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from extrair_off import AGENTE, motivos, reduzir  # noqa: E402

FONTES = {
    'opf': 'https://static.openproductsfacts.org/data/openproductsfacts-products.jsonl.gz',
    'obf': 'https://static.openbeautyfacts.org/data/openbeautyfacts-products.jsonl.gz',
}
BLOCO = 1 << 20
LINGUAS_NOME = ('pt', 'es', 'en', 'fr')
LINGUAS_GENERICO = ('pt', 'es')


def para_parquet(p: dict) -> dict:
    """O produto do JSONL com os nomes em lista {lang, text}, como no Parquet (o `reduzir` espera isso)."""
    q = dict(p)
    for campo, linguas in (('product_name', LINGUAS_NOME), ('generic_name', LINGUAS_GENERICO)):
        itens = [{'lang': 'main', 'text': p.get(campo)}] if p.get(campo) else []
        itens += [{'lang': l, 'text': p.get(f'{campo}_{l}')} for l in linguas if p.get(f'{campo}_{l}')]
        q[campo] = itens
    return q


def extrair(fonte: str, url: str, saida: str) -> dict:
    for tentativa in range(1, 4):
        try:
            return _extrair(fonte, url, saida)
        except Exception as erro:  # rede ou ficheiro trocado a meio: recomeça do princípio
            print(f'{fonte}: {erro!r}; tentativa {tentativa}', file=sys.stderr)
            time.sleep(10 * tentativa)
    raise RuntimeError(f'{fonte}: falhou 3 vezes')


def _extrair(fonte: str, url: str, saida: str) -> dict:
    pedido = urllib.request.Request(url, headers={'User-Agent': AGENTE})
    descompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    resto = b''
    lidas = guardadas = 0
    contagem: dict[str, int] = {}
    with urllib.request.urlopen(pedido, timeout=120) as resposta, \
            gzip.open(saida + '.tmp', 'wt', encoding='utf-8') as out:
        etag = resposta.headers.get('ETag')
        modificado = resposta.headers.get('Last-Modified')
        while not descompressor.eof:
            bloco = resposta.read(BLOCO)
            if not bloco:
                raise ConnectionError('ligação fechada antes do fim do gzip')
            linhas = (resto + descompressor.decompress(bloco)).split(b'\n')
            resto = linhas.pop()
            for linha in linhas + ([resto] if descompressor.eof and resto.strip() else []):
                lidas += 1
                try:
                    p = json.loads(linha)
                except json.JSONDecodeError:
                    continue
                m = motivos(p)
                if not m:
                    continue
                r = reduzir(para_parquet(p), m)
                r['fonte'] = fonte
                out.write(json.dumps(r, ensure_ascii=False) + '\n')
                guardadas += 1
                for x in m:
                    contagem[x] = contagem.get(x, 0) + 1
    os.replace(saida + '.tmp', saida)
    return {'fonte': url, 'etag': etag, 'last_modified': modificado, 'lidas': lidas,
            'guardadas': guardadas, 'motivos': contagem, 'data': time.strftime('%Y-%m-%d')}


def main() -> None:
    args = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    args.add_argument('pasta')
    args.add_argument('--fonte', action='append', choices=sorted(FONTES), help='por omissão, todas')
    a = args.parse_args()
    os.makedirs(a.pasta, exist_ok=True)
    resumo = {}
    for fonte in a.fonte or sorted(FONTES):
        resumo[fonte] = extrair(fonte, FONTES[fonte], os.path.join(a.pasta, f'{fonte}-superconjunto.jsonl.gz'))
        print(json.dumps({fonte: resumo[fonte]}, ensure_ascii=False))
    with open(os.path.join(a.pasta, 'extracao-irmas.json'), 'w', encoding='utf-8') as f:
        json.dump(resumo, f, ensure_ascii=False, indent=2)


if __name__ == '__main__':
    main()
