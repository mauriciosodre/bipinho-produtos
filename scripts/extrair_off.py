#!/usr/bin/env python3
"""
Extrai do Open Food Facts (OFF) os produtos que interessam ao Bipinho.

Lê o export Parquet oficial do OFF no Hugging Face (openfoodfacts/product-database, food.parquet,
~7,8 GB, ~4,8 milhões de produtos) numa revisão fixa e descarrega só as colunas precisas, por
pedidos Range (~0,4 GB mais o rodapé do Parquet, ~0,1 GB). O ficheiro inteiro nunca fica no disco.

Porquê o Parquet e não o JSONL (openfoodfacts-products.jsonl.gz, ~13 GB): o JSONL é substituído
todos os dias no mesmo endereço, e uma leitura de horas retomada a meio passa a ler bytes do
ficheiro novo (aconteceu a 26/09/2026, aos 63 %). Cada revisão do Hugging Face é imutável e o
Parquet deixa ler só as colunas de que precisamos.

Fica um superconjunto pequeno (JSONL comprimido) com os campos úteis e o motivo de cada produto
entrar. A abrangência final (Portugal + marcas das redes, decisão do Mauricio a 26/09/2026) e a
normalização dos nomes e das quantidades são do `normalizar_off.py`.

Uso:
    python scripts/extrair_off.py <pasta-de-saida> [--revisao SHA] [--grupos N]

Dados: Open Food Facts, https://world.openfoodfacts.org, licença ODbL 1.0 (base) e
Database Contents License 1.0 (conteúdos). Ver scripts/README.md.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import http.client
import io
import json
import os
import re
import struct
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import pyarrow.parquet as pq

from normalizar_off import etiquetas

REPOSITORIO = 'openfoodfacts/product-database'
FICHEIRO = 'food.parquet'
AGENTE = 'Bipinho/0.1 (extracao de produtos para app de compras; contacto no repositorio bipinho-produtos)'

COLUNAS = [
    'code', 'lang', 'product_name', 'generic_name', 'brands', 'brands_tags', 'quantity',
    'product_quantity', 'product_quantity_unit', 'countries_tags', 'stores_tags', 'unique_scans_n',
]
# Nomes guardados por língua (no Parquet, product_name é uma lista de {lang, text}; "main" é o
# nome na língua principal do produto, o product_name do JSONL).
LINGUAS_NOME = ('pt', 'es', 'en', 'fr')
LINGUAS_GENERICO = ('pt', 'es')

FOLGA = 16 << 10       # junta pedidos separados por menos de 16 KiB (menos pedidos, pouco a mais)
TRABALHADORES = 12     # ligações em paralelo
JANELA = 96            # grupos de linhas pedidos à frente do que está a ser lido
PEDACO_RODAPE = 8 << 20

# Marcas próprias das redes com lojas em Portugal (tags do OFF: minúsculas, hífens).
MARCAS_REDES = {
    # Mercadona
    'hacendado', 'deliplus', 'bosque-verde', 'compy', 'mercadona', 'casa-juncal',
    # Lidl
    'lidl', 'milbona', 'pilos', 'cien', 'freeway', 'solevita', 'crownfield', 'combino', 'deluxe',
    'fin-carre', 'alesto', 'chef-select', 'snack-day', 'vitasia', 'italiamo', 'sondey', 'lupilu', 'w5',
    'dulano', 'favorina', 'bellarom', 'baresa', 'gelatelli', 'trattoria-alfredo', 'ocean-sea', 'nixe',
    'perlenbacher', 'saskia', 'kania', 'choco-bistro', 'belbake', 'mcennedy', 'sol-mar', 'vitafit',
    'fairglobe', 'bio-organic', 'tastino', 'rivercote', 'grill-meister', 'pikok', 'harvest-basket',
    'eridanous', 'golden-sun', 'vemondo', 'lord-nelson', 'realvalle', 'chef-select-you', 'cruzzi',
    # Aldi
    'aldi', 'milsani', 'cucina-nobile', 'golden-bridge', 'gut-bio', 'moser-roth', 'choceur',
    'sweet-valley', 'lyttos', 'asia-green-garden', 'mucci', 'gourmet-finest-cuisine', 'envia',
    # Auchan
    'auchan', 'polegar', 'mmm', 'auchan-bio', 'alcampo',
    # Continente (Sonae)
    'continente', 'continente-selecao', 'continente-selecção', 'continente-equilibrio',
    'continente-equilíbrio', 'continente-bio', 'e-continente',
    # Pingo Doce / Jerónimo Martins
    'pingo-doce', 'amanhecer', 'pingo-doce-bio',
    # Dia / Minipreço
    'dia', 'minipreco', 'minipreço', 'dia-%',
    # Intermarché (Os Mosqueteiros) e E.Leclerc
    'intermarche', 'pouce', 'chabrior', 'paquito', 'top-budget', 'fiorini', 'saint-eloi',
    'monique-ranou', 'marque-repere', 'eco-plus',
}

# Lojas com presença em Portugal (stores_tags).
LOJAS_REDES = {
    'continente', 'pingo-doce', 'lidl', 'aldi', 'mercadona', 'auchan', 'jumbo', 'intermarche',
    'minipreco', 'minipreço', 'dia', 'e-leclerc', 'leclerc', 'spar', 'froiz', 'apolonia',
    'el-corte-ingles', 'makro', 'recheio', 'meu-super', 'amanhecer', 'coviran', 'alcampo',
}

MARCAS_REDES = etiquetas(MARCAS_REDES)
LOJAS_REDES = etiquetas(LOJAS_REDES)

CODIGO_GS1_PT = re.compile(r'^560\d{10}$')


def marcas(p: dict) -> set[str]:
    # No Parquet as marcas vêm como "xx:intermarche" ou, desde o outono de 2026, também como texto
    # livre ("Carrefour"); no JSONL, sem prefixo. Tudo passa pela mesma forma das tags.
    return etiquetas(p.get('brands_tags'))


def motivos(p: dict) -> list[str]:
    m = []
    paises = set(p.get('countries_tags') or [])
    if 'en:portugal' in paises:
        m.append('pt')
    if 'en:spain' in paises:
        m.append('es')
    if CODIGO_GS1_PT.match(str(p.get('code') or '')):
        m.append('gs1pt')
    if MARCAS_REDES & marcas(p):
        m.append('marca')
    if LOJAS_REDES & etiquetas(p.get('stores_tags')):
        m.append('loja')
    return m


def reduzir(p: dict, m: list[str]) -> dict:
    """Os campos com que o normalizar_off.py trabalha, com os nomes do JSONL do OFF."""
    r = {}
    for k in ('code', 'lang', 'brands', 'quantity', 'product_quantity', 'product_quantity_unit',
              'countries_tags', 'stores_tags', 'unique_scans_n'):
        v = p.get(k)
        if v not in (None, '', []):
            r[k] = v
    if marcas(p):
        r['brands_tags'] = sorted(marcas(p))
    for campo, linguas in (('product_name', LINGUAS_NOME), ('generic_name', LINGUAS_GENERICO)):
        for item in p.get(campo) or []:
            lingua, texto = item.get('lang'), (item.get('text') or '').strip()
            if not texto:
                continue
            if lingua == 'main':
                r[campo] = texto
            elif lingua in linguas:
                r[f'{campo}_{lingua}'] = texto
    r['motivos'] = m
    return r


# --- Rede ---------------------------------------------------------------------------------------

def pedir_json(url: str) -> dict:
    pedido = urllib.request.Request(url, headers={'User-Agent': AGENTE})
    with urllib.request.urlopen(pedido, timeout=60) as resposta:
        return json.load(resposta)


class Origem:
    """O food.parquet numa revisão. O Hugging Face redireciona para um endereço assinado do CDN
    que expira ao fim de algumas horas; renova-se quando o CDN responde 403."""

    def __init__(self, revisao: str):
        self.caminho = f'/datasets/{REPOSITORIO}/resolve/{revisao}/{FICHEIRO}'
        self._trinco = threading.Lock()
        self.cdn = ''
        self.tamanho = 0
        self.renovar('')

    def renovar(self, visto: str) -> None:
        with self._trinco:
            if self.cdn != visto:
                return  # outra ligação já renovou
            con = http.client.HTTPSConnection('huggingface.co', timeout=60)
            try:
                con.request('HEAD', self.caminho, headers={'User-Agent': AGENTE})
                r = con.getresponse()
                r.read()
                destino = r.getheader('Location')
                tamanho = r.getheader('X-Linked-Size') or r.getheader('Content-Length')
            finally:
                con.close()
            if r.status not in (302, 307) or not destino:
                raise ConnectionError(f'o Hugging Face respondeu {r.status} a {self.caminho}')
            self.cdn = urllib.parse.urljoin('https://huggingface.co', destino)
            self.tamanho = int(tamanho)


_local = threading.local()


def ler_intervalo(origem: Origem, inicio: int, fim: int) -> bytes:
    """Os bytes [inicio, fim) do ficheiro, com uma ligação persistente por fio de execução."""
    for tentativa in range(1, 9):
        url = origem.cdn
        partes = urllib.parse.urlsplit(url)
        try:
            con = getattr(_local, 'con', None)
            if con is None or _local.host != partes.netloc:
                con = http.client.HTTPSConnection(partes.netloc, timeout=90)
                _local.con, _local.host = con, partes.netloc
            con.request('GET', f'{partes.path}?{partes.query}', headers={
                'Range': f'bytes={inicio}-{fim - 1}', 'User-Agent': AGENTE,
            })
            r = con.getresponse()
            dados = r.read()
            if r.status == 206 and len(dados) == fim - inicio:
                return dados
            if r.status in (401, 403):
                origem.renovar(url)
            raise ConnectionError(f'HTTP {r.status} ({len(dados)} bytes) em {inicio}-{fim}')
        except Exception:
            con = getattr(_local, 'con', None)
            if con is not None:
                con.close()
            _local.con = None
            if tentativa == 8:
                raise
            time.sleep(min(30, 2 ** tentativa))
    raise AssertionError('inalcançável')


def ler_rodape(origem: Origem, cache: str, pool: ThreadPoolExecutor) -> bytes:
    """O rodapé do Parquet (metadados de todos os grupos de linhas), guardado em cache por revisão."""
    if os.path.exists(cache):
        with open(cache, 'rb') as f:
            return f.read()
    n = origem.tamanho
    fim = ler_intervalo(origem, n - 8, n)
    if fim[4:] != b'PAR1':
        raise ValueError('não é um ficheiro Parquet')
    inicio = n - 8 - struct.unpack('<I', fim[:4])[0]
    cortes = list(range(inicio, n, PEDACO_RODAPE))
    pedacos = pool.map(lambda a: ler_intervalo(origem, a, min(n, a + PEDACO_RODAPE)), cortes)
    rodape = b''.join(pedacos)
    with open(cache + '.tmp', 'wb') as f:
        f.write(rodape)
    os.replace(cache + '.tmp', cache)
    return rodape


# --- Parquet ------------------------------------------------------------------------------------

def plano(md, grupo: int) -> list[tuple[int, int]]:
    """Intervalos a descarregar para as COLUNAS de um grupo de linhas, juntando os próximos."""
    rg = md.row_group(grupo)
    intervalos = []
    for c in range(rg.num_columns):
        col = rg.column(c)
        if col.path_in_schema.split('.')[0] not in COLUNAS:
            continue
        inicio = col.dictionary_page_offset if col.has_dictionary_page and col.dictionary_page_offset else col.data_page_offset
        intervalos.append((inicio, inicio + col.total_compressed_size))
    intervalos.sort()
    juntos: list[list[int]] = []
    for a, b in intervalos:
        if juntos and a - juntos[-1][1] <= FOLGA:
            juntos[-1][1] = max(juntos[-1][1], b)
        else:
            juntos.append([a, b])
    return [(a, b) for a, b in juntos]


class Esparso(io.RawIOBase):
    """Um ficheiro de que só existem alguns pedaços: o rodapé e as colunas do grupo em leitura.
    O pyarrow lê cada coluna pelo deslocamento dos metadados, sempre dentro de um pedaço."""

    def __init__(self, tamanho: int, fixos: list[tuple[int, bytes]]):
        self.tamanho = tamanho
        self.fixos = fixos
        self.pedacos = list(fixos)
        self.pos = 0

    def trocar(self, pedacos: list[tuple[int, bytes]]) -> None:
        self.pedacos = self.fixos + pedacos

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, pos: int, de: int = 0) -> int:
        self.pos = pos if de == 0 else (self.pos + pos if de == 1 else self.tamanho + pos)
        return self.pos

    def read(self, n: int = -1) -> bytes:
        for inicio, dados in self.pedacos:
            if inicio <= self.pos < inicio + len(dados):
                i = self.pos - inicio
                parte = dados[i:] if n is None or n < 0 else dados[i:i + n]
                self.pos += len(parte)
                return parte
        if self.pos >= self.tamanho:
            return b''
        raise OSError(f'leitura fora dos pedaços descarregados (byte {self.pos})')


# --- Principal ----------------------------------------------------------------------------------

def main() -> None:
    args = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    args.add_argument('pasta')
    args.add_argument('--revisao', help='commit do dataset no Hugging Face (por omissão, o mais recente)')
    args.add_argument('--grupos', type=int, help='só os primeiros N grupos de linhas (para testar)')
    a = args.parse_args()

    os.makedirs(a.pasta, exist_ok=True)
    saida = os.path.join(a.pasta, 'off-superconjunto.jsonl.gz')
    progresso = os.path.join(a.pasta, 'progresso.txt')
    inicio = time.time()

    info = pedir_json(f'https://huggingface.co/api/datasets/{REPOSITORIO}' + (f'/revision/{a.revisao}' if a.revisao else ''))
    revisao, atualizado = info['sha'], info.get('lastModified')
    origem = Origem(revisao)

    with ThreadPoolExecutor(TRABALHADORES) as pool:
        rodape = ler_rodape(origem, os.path.join(a.pasta, f'food-{revisao[:12]}.rodape'), pool)
        md = pq.read_metadata(io.BytesIO(b'PAR1' + rodape))
        fonte = Esparso(origem.tamanho, [(origem.tamanho - len(rodape), rodape)])
        ficheiro = pq.ParquetFile(fonte, metadata=md)

        total = min(md.num_row_groups, a.grupos or md.num_row_groups)
        descarregados = 0

        def ler_grupo(g: int) -> list[tuple[int, bytes]]:
            return [(x, ler_intervalo(origem, x, y)) for x, y in plano(md, g)]

        lidas = guardadas = 0
        contagem: dict[str, int] = {}
        pendentes: collections.deque = collections.deque()
        proximo = 0
        with gzip.open(saida + '.tmp', 'wt', encoding='utf-8') as out:
            for g in range(total):
                while proximo < total and len(pendentes) < JANELA:
                    pendentes.append(pool.submit(ler_grupo, proximo))
                    proximo += 1
                pedacos = pendentes.popleft().result()
                descarregados += sum(len(d) for _, d in pedacos)
                fonte.trocar(pedacos)
                for p in ficheiro.read_row_group(g, columns=COLUNAS).to_pylist():
                    lidas += 1
                    m = motivos(p)
                    if not m:
                        continue
                    out.write(json.dumps(reduzir(p, m), ensure_ascii=False) + '\n')
                    guardadas += 1
                    for x in m:
                        contagem[x] = contagem.get(x, 0) + 1
                if g % 50 == 0 or g == total - 1:
                    with open(progresso, 'w', encoding='utf-8') as f:
                        f.write(
                            f'{time.strftime("%H:%M:%S")} grupos={g + 1}/{total} ({100 * (g + 1) / total:.1f}%) '
                            f'lidas={lidas} guardadas={guardadas} descarregados={descarregados / 1e6:.0f}MB '
                            f'{time.time() - inicio:.0f}s {contagem}\n'
                        )
    os.replace(saida + '.tmp', saida)

    with open(os.path.join(a.pasta, 'extracao.json'), 'w', encoding='utf-8') as f:
        json.dump(
            {'fonte': f'https://huggingface.co/datasets/{REPOSITORIO}', 'ficheiro': FICHEIRO,
             'revisao': revisao, 'revisao_data': atualizado, 'lidas': lidas, 'guardadas': guardadas,
             'motivos': contagem, 'bytes_descarregados': descarregados + len(rodape),
             'segundos': round(time.time() - inicio), 'data': time.strftime('%Y-%m-%d')},
            f, ensure_ascii=False, indent=2,
        )
    with open(progresso, 'a', encoding='utf-8') as f:
        f.write(f'FIM lidas={lidas} guardadas={guardadas} {contagem}\n')


if __name__ == '__main__':
    main()
