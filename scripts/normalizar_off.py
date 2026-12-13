#!/usr/bin/env python3
"""
Normaliza o superconjunto do Open Food Facts (saída do `extrair_off.py`) e gera a base que o
Bipinho usa para dar nome aos produtos lidos: `produtos-off.db` (SQLite, só de leitura).

Regras (decisão do Mauricio a 26/09/2026: "máximo de códigos, nomes legíveis e o peso/litro certo"):
- Abrangência: produtos vendidos em Portugal, marcas próprias das redes com lojas cá, códigos
  560 (GS1 Portugal) e produtos das redes ibéricas (ver `entra`).
- Códigos: só GTIN válidos (8, 12, 13 ou 14 dígitos, dígito de controlo certo), guardados como
  GTIN-14 (a chave `gtin:` do app). Os de circulação restrita (prefixo 2 / 02: balança e uso
  interno) nunca entram (RN-120).
- Nome: o primeiro legível por esta ordem: nome PT, nome genérico PT, nome principal quando a
  língua do produto é PT, ES, EN, FR, nome principal. Espaços e maiúsculas arrumados. Só contam
  nomes em pt, es, en, fr e it (LINGUAS_LEGIVEIS); um produto só com nome noutra língua fica
  sem nome, com a marca e a quantidade, e a pessoa escreve o nome no app (decisão do Mauricio,
  26/09/2026: "guardar o código sem o nome"). Sem nome, marca nem quantidade, sai.
- Quantidade: lida do texto (`quantity`) e conferida com `product_quantity` (g ou ml). Fica
  "confirmada" quando os dois batem, "texto" quando só há o texto legível, e sai quando não
  se percebe ou os dois discordam (melhor sem quantidade do que com uma errada).

Uso:
    python scripts/normalizar_off.py <superconjunto.jsonl.gz> [<outro superconjunto>...] <pasta-de-saida>

Dados: Open Food Facts (https://world.openfoodfacts.org), ODbL 1.0 / DbCL 1.0.
"""
from __future__ import annotations

import csv
import gzip
import json
import os
import random
import re
import sqlite3
import sys
import time
import unicodedata
from dataclasses import dataclass

# --- Abrangência --------------------------------------------------------------------------

_PREFIXO_LINGUA = re.compile(r'^[a-z]{2}:')
_SEPARADORES = re.compile(r'[^a-z0-9%]+')


def etiqueta(texto: str) -> str:
    """Põe uma loja ou marca na forma das tags do OFF: "Pingo Doce" → "pingo-doce",
    "Intermarché" → "intermarche", "xx:Lidl" → "lidl".

    Desde o outono de 2026 o Parquet do OFF traz em stores_tags (e em parte das brands_tags) o
    texto escrito pelas pessoas, com maiúsculas, espaços e acentos; comparado tal e qual, deixava
    de fora ~21 mil produtos das redes (base de 13/12/2026).
    """
    t = _PREFIXO_LINGUA.sub('', (texto or '').strip().lower())
    t = unicodedata.normalize('NFKD', t)
    t = ''.join(ch for ch in t if not unicodedata.combining(ch))
    return _SEPARADORES.sub('-', t).strip('-')


def etiquetas(lista) -> set[str]:
    return {e for e in (etiqueta(str(x)) for x in (lista or []) if x is not None) if e}


# Lojas só portuguesas (ou ibéricas): entram mesmo sem o país marcado.
LOJAS_PT = {
    'continente', 'pingo-doce', 'minipreco', 'minipreço', 'jumbo', 'recheio', 'meu-super', 'amanhecer',
    'apolonia', 'froiz', 'mercadona', 'el-corte-ingles', 'coviran', 'alcampo',
}
# Redes com lojas cá e noutros países: entram quando o produto também é da Península Ibérica.
LOJAS_IBERICAS = {'lidl', 'aldi', 'auchan', 'intermarche', 'dia', 'e-leclerc', 'leclerc', 'spar', 'makro'}
LOJAS_PT = etiquetas(LOJAS_PT)
LOJAS_IBERICAS = etiquetas(LOJAS_IBERICAS)


# Produtos de Espanha sem rede ibérica marcada entram quando pelo menos esta quantidade de pessoas
# os leu no OFF (decisão do Mauricio, 28/09/2026: "só os mais lidos da Espanha"; o Monster, por
# exemplo, está no OFF como vendido em Espanha numa loja qualquer).
LEITURAS_ESPANHA = 2


def entra(motivos: list[str], lojas: set[str], scans: int = 0) -> bool:
    m = set(motivos)
    if m & {'pt', 'gs1pt', 'marca'}:
        return True
    if lojas & LOJAS_PT:
        return True
    return 'es' in m and (bool(lojas & LOJAS_IBERICAS) or scans >= LEITURAS_ESPANHA)


# --- Códigos ------------------------------------------------------------------------------

def gtin14(codigo: str) -> str | None:
    """GTIN-14 com o dígito de controlo certo, ou None (inválido, balança ou uso interno)."""
    c = re.sub(r'\D', '', codigo or '')
    if len(c) not in (8, 12, 13, 14):
        return None
    c = c.zfill(14)
    corpo, controlo = c[:13], int(c[13])
    soma = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(corpo))
    if (10 - soma % 10) % 10 != controlo:
        return None
    # Circulação restrita (RN-120 do app): EAN-13 começado por 2, 02 ou 040–049 (balança e uso
    # interno; UPC-A começados por 2 ou 4 caem aqui) e EAN-8 começados por 0 (RCN-8 de uso interno,
    # GTIN-14 "0000000…"). O app nunca os procura. Os EAN-8 começados por 2 ficam: o app procura-os
    # (marcas próprias do Lidl, iguais em todas as lojas).
    ean13 = c[1:]
    if ean13.startswith('2') or ean13.startswith('02') or ean13.startswith('04') or c.startswith('0000000'):
        return None
    # GTIN-14 de caixas (indicador 1–8) não é o que se lê numa prateleira: fica de fora.
    if c[0] != '0':
        return None
    return c


# --- Nomes --------------------------------------------------------------------------------

SIGLAS = {
    'UHT', 'BIO', 'DOP', 'IGP', 'ETG', 'XL', 'XXL', 'L', 'M', 'S', 'XS', 'ML', 'CL', 'KG', 'G', 'PET',
    'PVP', 'AOP', 'IGT', 'DOC', 'DOCG', 'VQPRD', 'UE', 'EU', 'USA', 'UK', 'BBQ', 'TV', 'CD', 'DVD',
    'LED', 'USB', 'SPF', 'DHA', 'Q10', 'B12', 'D3', 'C', 'E', 'A', 'B',
}
MINUSCULAS = {
    'de', 'da', 'do', 'das', 'dos', 'e', 'com', 'sem', 'em', 'a', 'o', 'as', 'os', 'para', 'por', 'ao',
    'à', 'na', 'no', 'nas', 'nos', 'y', 'con', 'sin', 'del', 'la', 'el', 'las', 'los', 'en', 'al',
    'and', 'with', 'of', 'the', 'in', 'et', 'au', 'aux', 'des', 'du', 'le', 'les',
}
LETRAS = re.compile(r'[A-Za-zÀ-ÖØ-öø-ÿ]')
# Grego, cirílico, hebraico, árabe, chinês/japonês e coreano: ilegíveis para quem usa o app.
OUTRO_ALFABETO = re.compile(r'[Ͱ-ϿЀ-ӿ֐-ۿ぀-鿿가-힯]')
# Razões sociais que o OFF guarda às vezes no lugar da marca ("COCA-COLA SERVICES SA/NV, Coca-Cola").
EMPRESA = re.compile(
    r'\b(s\.?\s?a\.?(/n\.?v\.?)?|s\.?l\.?u?|lda|ltd|limited|plc|gmbh|ag|b\.?v\.?|n\.?v\.?|inc|llc|'
    r's\.p\.a|s\.?r\.?l|s\.?a\.?s|sarl|co\.?\s?kg|kg|group|groupe|trading|services|'
    r'soci[eé]t[eé] des produits|p\.?l\.?r\.?i)\b\.?\s*$',
    re.I,
)


def _grita(texto: str) -> bool:
    letras = [ch for ch in texto if ch.isalpha()]
    return len(letras) >= 4 and sum(ch.isupper() for ch in letras) / len(letras) > 0.8


def _palavra(p: str, primeira: bool) -> str:
    base = p.strip('().,;:!?-/+"\'«»')
    if base.upper() in SIGLAS and len(base) <= 4:
        return p.upper()
    minuscula = p.lower()
    if not primeira and base.lower() in MINUSCULAS:
        return minuscula
    # "1,5L" / "0%" / "x2": números e medidas ficam como estão, em minúsculas.
    if not base or base[0].isdigit():
        return minuscula
    return minuscula[:1].upper() + minuscula[1:]


def arrumar_nome(texto: str) -> str:
    """Espaços, aspas e maiúsculas: "LEITE MEIO GORDO  UHT" → "Leite Meio Gordo UHT"."""
    t = re.sub(r'\s+', ' ', texto.replace(' ', ' ')).strip(' -–—·,;.')
    t = t.replace('&amp;', '&').replace('&quot;', '"').replace('&#39;', "'")
    if _grita(t):
        t = ' '.join(_palavra(p, i == 0) for i, p in enumerate(t.split(' ')))
    elif t[:1].islower():
        t = t[:1].upper() + t[1:]
    return t


def legivel(nome: str, codigo: str) -> bool:
    if not nome or len(nome) < 3 or len(nome) > 120:
        return False
    if len(LETRAS.findall(nome)) < 3:
        return False
    so_digitos = re.sub(r'\D', '', nome)
    # O "nome" é o próprio código. Só com 8+ dígitos: "Muesli 4 Noix" tem um 4 que também está no código.
    if len(so_digitos) >= 8 and so_digitos in codigo:
        return False
    if re.search(r'[�]|https?://|www\.', nome):
        return False
    if OUTRO_ALFABETO.search(nome):  # "Соус Sweet Chili": passa ao nome seguinte
        return False
    return True


# Línguas que quem usa o app lê; um nome noutra língua não se mostra (fica só marca e quantidade).
LINGUAS_LEGIVEIS = {'pt', 'es', 'en', 'fr', 'it'}


def escolher_nome(p: dict, codigo: str) -> tuple[str, str] | None:
    """(nome, língua) do primeiro candidato legível numa das LINGUAS_LEGIVEIS, ou None."""
    lingua = p.get('lang') or ''
    candidatos = [
        (p.get('product_name_pt'), 'pt'),
        (p.get('generic_name_pt'), 'pt'),
        (p.get('product_name'), lingua) if lingua == 'pt' else (None, ''),
        (p.get('product_name_es'), 'es'),
        (p.get('generic_name_es'), 'es'),
        (p.get('product_name_en'), 'en'),
        (p.get('product_name_fr'), 'fr'),
        (p.get('product_name'), lingua or '?'),
        (p.get('generic_name'), lingua or '?'),
    ]
    for texto, ling in candidatos:
        if not texto or ling not in LINGUAS_LEGIVEIS:
            continue
        nome = arrumar_nome(str(texto))
        if legivel(nome, codigo):
            return nome, ling
    return None


def arrumar_marca(brands: str | None) -> str | None:
    """A primeira marca que não é uma razão social; sem nenhuma, fica sem marca."""
    if not brands:
        return None
    for marca in (m.strip() for m in brands.split(',')):
        if not marca or len(marca) > 60 or EMPRESA.search(marca):
            continue
        return arrumar_nome(marca) if _grita(marca) else marca
    return None


# --- Quantidades --------------------------------------------------------------------------

UNIDADES = {
    'g': ('g', 1), 'gr': ('g', 1), 'grs': ('g', 1), 'gram': ('g', 1), 'grams': ('g', 1), 'gramas': ('g', 1),
    'gramos': ('g', 1), 'gramm': ('g', 1), 'grammes': ('g', 1),
    'kg': ('g', 1000), 'kgs': ('g', 1000), 'kilo': ('g', 1000), 'kilos': ('g', 1000), 'quilo': ('g', 1000),
    'mg': ('g', 0.001),
    'oz': ('g', 28.349523125), 'lb': ('g', 453.59237), 'lbs': ('g', 453.59237),
    'ml': ('ml', 1), 'mls': ('ml', 1), 'cl': ('ml', 10), 'dl': ('ml', 100),
    'l': ('ml', 1000), 'lt': ('ml', 1000), 'lts': ('ml', 1000), 'litro': ('ml', 1000), 'litros': ('ml', 1000),
    'litre': ('ml', 1000), 'litres': ('ml', 1000), 'liter': ('ml', 1000), 'liters': ('ml', 1000),
    'fl oz': ('ml', 29.5735295625), 'fl. oz': ('ml', 29.5735295625),
}
NUM = r'(\d+(?:[.,]\d+)?)'
UN = (
    r'(fl\.? oz|kgs?|kilos?|quilo|gramas|gramos|grammes|gramm|grams?|grs?|g|mg|oz|lbs?|'
    r'mls?|cl|dl|litros?|litres?|liters?|lts?|l)(?![a-zà-ÿ])'
)
PADRAO_MULTI = re.compile(rf'(\d+)\s*[x×*]\s*{NUM}\s*{UN}', re.I)
PADRAO_SIMPLES = re.compile(rf'{NUM}\s*{UN}', re.I)
CONTAGEM = (
    r'un|und|uds?|unidades?|units?|pcs?|pi[eè]ces?|piezas?|pe[cç]as?|packs?|saquetas?|sachets?|bolsitas?|'
    r'tea bags?|bags?|c[aá]psulas?|capsules?|ovos|huevos|eggs|rolos|rollos|rolls|doses|toalhitas|wipes'
)
PADRAO_UNIDADES = re.compile(rf'^\s*(\d+)\s*({CONTAGEM})(?![a-zà-ÿ])', re.I)
PADRAO_SO_NUMERO = re.compile(rf'^\s*~?\s*{NUM}\s*$')


@dataclass
class Quantidade:
    texto: str          # "500 g" · "1,5 L" · "6 × 33 cl" · "12 un"
    total: float | None  # em g ou ml (None nas unidades)
    base: str | None     # 'g' | 'ml' | None
    confianca: str       # 'confirmada' | 'texto'


def _numero(s: str) -> float:
    return float(s.replace(',', '.'))


def _fmt(valor: float) -> str:
    texto = f'{valor:.3f}'.rstrip('0').rstrip('.')
    return texto.replace('.', ',')


def _mostrar(un: str, valor: float) -> tuple[str, str]:
    """(valor, unidade) como se mostram: g/kg/mg, ml/cl/dl/L; onças e libras passam a g ou ml."""
    base, fator = UNIDADES[un.lower()]
    if fator not in (1, 10, 100, 1000, 0.001):
        return _fmt(round(valor * fator)), base
    if base == 'g':
        return _fmt(valor), ('kg' if fator == 1000 else ('mg' if fator == 0.001 else 'g'))
    return _fmt(valor), {1: 'ml', 10: 'cl', 100: 'dl', 1000: 'L'}[fator]


def _conferir(visivel: str, total: float, base: str, pq: float | None, upq: str | None) -> Quantidade | None:
    # Limites de sanidade: 1 g/ml a 50 kg/L.
    if not (1 <= total <= 50_000):
        return None
    if pq is not None and pq > 0 and upq in ('g', 'ml'):
        # Aceita-se g por ml (e o contrário): o OFF guarda às vezes "1 L" como 1000 g.
        if abs(pq - total) <= max(1.0, 0.02 * total):
            return Quantidade(visivel, total, base, 'confirmada')
        return None  # o texto e o número discordam: melhor sem quantidade do que errada
    return Quantidade(visivel, total, base, 'texto')


def ler_quantidade(texto: str | None, product_quantity, unidade_pq: str | None) -> Quantidade | None:
    """A quantidade legível e conferida, ou None quando não se percebe ou não bate certo."""
    if not texto:
        return None
    t = re.sub(r'\s+', ' ', str(texto)).strip().lower()
    try:
        pq = float(product_quantity) if product_quantity not in (None, '') else None
    except (TypeError, ValueError):
        pq = None
    upq = (unidade_pq or '').lower() or None

    # "12 unidades", "4 pieces", "20 tea bags" (sem peso nem volume no texto).
    m = PADRAO_UNIDADES.match(t)
    if m and 1 <= int(m.group(1)) <= 500 and not PADRAO_SIMPLES.search(t):
        return Quantidade(f'{int(m.group(1))} un', None, None, 'texto')

    # "500" sem unidade: só quando o número do OFF (em g ou ml) diz o mesmo.
    m = PADRAO_SO_NUMERO.match(t)
    if m:
        valor = _numero(m.group(1))
        if valor >= 1 and pq is not None and upq in ('g', 'ml') and abs(pq - valor) <= max(1.0, 0.02 * valor):
            return _conferir(f'{_fmt(valor)} {upq}', valor, upq, pq, upq)
        return None

    # O primeiro "n × valor unidade" ou "valor unidade" do texto ("1 pieza, 500 g", "Bouteille de 1 litre").
    multi = PADRAO_MULTI.search(t)
    simples = PADRAO_SIMPLES.search(t)
    if multi and (not simples or multi.start() <= simples.start()):
        n, valor, un = int(multi.group(1)), _numero(multi.group(2)), multi.group(3)
        base, fator = UNIDADES[un.lower()]
        if not (1 < n <= 100 and valor > 0):
            return None
        numero, unidade = _mostrar(un, valor)
        return _conferir(f'{n} × {numero} {unidade}', n * valor * fator, base, pq, upq)
    if simples:
        valor, un = _numero(simples.group(1)), simples.group(2)
        base, fator = UNIDADES[un.lower()]
        if valor <= 0:
            return None
        numero, unidade = _mostrar(un, valor)
        return _conferir(f'{numero} {unidade}', valor * fator, base, pq, upq)
    return None


# --- Base ---------------------------------------------------------------------------------

DDL = """
CREATE TABLE produto (
  codigo      TEXT PRIMARY KEY CHECK (length(codigo) = 14 AND codigo NOT GLOB '*[^0-9]*'),
  nome        TEXT CHECK (nome IS NULL OR length(nome) BETWEEN 3 AND 120),
  lingua      TEXT CHECK ((nome IS NULL) = (lingua IS NULL)),
  marca       TEXT,
  quantidade  TEXT,
  qtd_total   REAL,
  qtd_base    TEXT CHECK (qtd_base IS NULL OR qtd_base IN ('g', 'ml')),
  qtd_fonte   TEXT CHECK (qtd_fonte IS NULL OR qtd_fonte IN ('confirmada', 'texto')),
  scans       INTEGER NOT NULL DEFAULT 0
) STRICT, WITHOUT ROWID;
CREATE TABLE meta (chave TEXT PRIMARY KEY, valor TEXT NOT NULL) STRICT, WITHOUT ROWID;
"""


def main() -> None:
    *entradas, pasta = sys.argv[1:]
    if not entradas:
        sys.exit('uso: normalizar_off.py <superconjunto.jsonl.gz> [<outro>...] <pasta-de-saida>')
    entrada = entradas[0]
    os.makedirs(pasta, exist_ok=True)
    caminho_db = os.path.join(pasta, 'produtos-off.db')
    if os.path.exists(caminho_db):
        os.remove(caminho_db)

    st = {
        'lidos': 0, 'fora_da_abrangencia': 0, 'codigo_invalido_ou_interno': 0, 'sem_nome_legivel': 0,
        'sem_nome_marca_nem_quantidade': 0, 'repetidos': 0, 'guardados': 0, 'lingua': {}, 'quantidade': {'confirmada': 0, 'texto': 0, 'sem': 0},
        'motivos': {},
    }
    produtos: dict[str, tuple] = {}
    amostra_sem_qtd: list[tuple] = []
    for linha in (l for e in entradas for l in gzip.open(e, 'rt', encoding='utf-8')):
        st['lidos'] += 1
        p = json.loads(linha)
        lojas = etiquetas(p.get('stores_tags'))
        if not entra(p.get('motivos') or [], lojas, int(p.get('unique_scans_n') or 0)):
            st['fora_da_abrangencia'] += 1
            continue
        codigo = gtin14(p.get('code') or '')
        if not codigo:
            st['codigo_invalido_ou_interno'] += 1
            continue
        escolha = escolher_nome(p, codigo)
        nome, lingua = escolha or (None, None)
        marca = arrumar_marca(p.get('brands'))
        q = ler_quantidade(p.get('quantity'), p.get('product_quantity'), p.get('product_quantity_unit'))
        if not escolha:
            # Sem nome legível, o código ainda serve com a marca ou a quantidade; sem nada, sai.
            if not marca and not q:
                st['sem_nome_marca_nem_quantidade'] += 1
                continue
            st['sem_nome_legivel'] += 1
        scans = int(p.get('unique_scans_n') or 0)
        registo = (codigo, nome, lingua, marca, q.texto if q else None,
                   q.total if q else None, q.base if q else None, q.confianca if q else None, scans)
        anterior = produtos.get(codigo)
        if anterior:
            st['repetidos'] += 1
            if anterior[8] >= scans:
                continue
        produtos[codigo] = registo
        if not q and p.get('quantity') and len(amostra_sem_qtd) < 400:
            amostra_sem_qtd.append((codigo, p.get('quantity'), p.get('product_quantity'), p.get('product_quantity_unit')))
        for x in p.get('motivos') or []:
            st['motivos'][x] = st['motivos'].get(x, 0) + 1

    for r in produtos.values():
        st['lingua'][r[2] or 'sem_nome'] = st['lingua'].get(r[2] or 'sem_nome', 0) + 1
        st['quantidade'][r[7] or 'sem'] += 1
    st['guardados'] = len(produtos)

    db = sqlite3.connect(caminho_db)
    db.executescript(DDL)
    db.executemany('INSERT INTO produto VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', sorted(produtos.values()))
    meta = {
        'fonte': ('Open Food Facts (https://world.openfoodfacts.org), Open Products Facts '
                  '(https://world.openproductsfacts.org) e Open Beauty Facts (https://world.openbeautyfacts.org)'),
        'licenca': 'Open Database License (ODbL) 1.0; conteúdos: Database Contents License (DbCL) 1.0',
        'gerado_em': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'produtos': str(len(produtos)),
        'script': 'https://github.com/mauriciosodre/bipinho-produtos',
    }
    # A revisão do OFF de onde veio o superconjunto (extracao.json do extrair_off.py, ao lado).
    extracao = os.path.join(os.path.dirname(os.path.abspath(entrada)), 'extracao.json')
    if os.path.exists(extracao):
        with open(extracao, encoding='utf-8') as f:
            e = json.load(f)
        meta.update({k: str(e[k]) for k in ('revisao', 'revisao_data') if e.get(k)})
    db.executemany('INSERT INTO meta VALUES (?, ?)', sorted(meta.items()))
    db.commit()
    db.execute('VACUUM')
    db.close()
    st['tamanho_db_bytes'] = os.path.getsize(caminho_db)

    with open(os.path.join(pasta, 'relatorio.json'), 'w', encoding='utf-8') as f:
        json.dump(st, f, ensure_ascii=False, indent=2)

    # Amostra para conferir à mão (product-search.net, GS1): produtos com mais leituras primeiro.
    aleatorio = random.Random(26092026)
    populares = sorted(produtos.values(), key=lambda r: -r[8])[:2000]
    amostra = aleatorio.sample(populares, min(60, len(populares)))
    with open(os.path.join(pasta, 'amostra-para-conferir.csv'), 'w', encoding='utf-8', newline='') as f:
        w = csv.writer(f)
        w.writerow(['codigo_ean13', 'nome', 'lingua', 'marca', 'quantidade', 'qtd_fonte', 'off', 'product_search'])
        for r in amostra:
            ean = r[0][1:]
            w.writerow([ean, r[1], r[2], r[3] or '', r[4] or '', r[7] or '',
                        f'https://world.openfoodfacts.org/product/{ean}', f'https://pt.product-search.net/?q={ean}'])
    with open(os.path.join(pasta, 'quantidades-rejeitadas.csv'), 'w', encoding='utf-8', newline='') as f:
        w = csv.writer(f)
        w.writerow(['codigo', 'quantity', 'product_quantity', 'unidade'])
        w.writerows(amostra_sem_qtd)
    print(json.dumps(st, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
