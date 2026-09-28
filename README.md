# Produtos do Open Food Facts para o Bipinho

Base de nomes e quantidades de produtos de supermercado, por código de barras, que o app
**Bipinho** usa para dar nome a um produto lido pela primeira vez. É uma **base derivada do
[Open Food Facts](https://world.openfoodfacts.org)** e, por isso, é publicada com a mesma
licença (ver [Licença](#licenca)).

*In English:* a derived database of grocery product names and pack sizes by barcode (Portugal and
the store brands of the chains present in Portugal), built from Open Food Facts and released under
the ODbL. The `.db` file is in the [Releases](../../releases).

## Descarregar

O `produtos-off.db` (SQLite) está nas [Releases](../../releases), com o `relatorio.json` (contagens)
e o `extracao.json` (revisão do Open Food Facts usada).

## O que entra

Produtos do export completo do OFF, com estas regras. A fonte é o Parquet oficial do OFF no
Hugging Face ([`openfoodfacts/product-database`](https://huggingface.co/datasets/openfoodfacts/product-database),
`food.parquet`), numa revisão fixa que fica registada no `extracao.json`. Só se descarregam as
12 colunas usadas (~0,4 GB, mais ~0,1 GB de metadados), não os 13 GB do JSONL diário.

| Regra | Porquê |
| --- | --- |
| Vendidos em Portugal (`countries_tags` = Portugal) | O que as famílias compram |
| Código começado por 560 (GS1 Portugal) | Produtos portugueses, mesmo sem o país marcado |
| Marcas próprias das redes com lojas em Portugal (Hacendado, marcas do Lidl e do Aldi, Auchan/Polegar, Continente, Pingo Doce, Dia/Minipreço, Intermarché…) | Quase metade das compras é marca própria |
| Lojas só portuguesas ou ibéricas (Continente, Pingo Doce, Mercadona, Minipreço…) | Idem |
| Redes com lojas cá e noutros países (Lidl, Aldi, Auchan…), só com produtos da Península Ibérica | Evitar o sortido de outros países |

Ficam **sempre de fora**:

- códigos de circulação restrita: EAN-13 começados por 2, 02 ou 040–049 (e os UPC-A
  equivalentes) e EAN-8 começados por 0. São etiquetas de balança ou numeração interna de uma
  empresa, e o app nunca os procura. Os EAN-8 começados por 2 ficam, porque o app os procura
  (marcas próprias do Lidl, iguais em todas as lojas);
- códigos com o dígito de controlo errado;
- GTIN-14 de caixas (indicador 1–8);
- produtos sem nome legível, sem marca e sem quantidade.

## Nomes e quantidades

- **Nome:** o primeiro legível por esta ordem: nome em português, nome genérico em português,
  nome principal (só quando a língua do produto é o português), espanhol, inglês, francês, nome
  principal. Só contam nomes em **português, espanhol, inglês, francês e italiano**; um produto
  só com nome noutra língua (alemão, holandês, polaco…) ou noutro alfabeto fica **sem nome**,
  com a marca e a quantidade, e quem usa o app escreve o nome.
- O nome é arrumado: espaços, entidades HTML e nomes TODO EM MAIÚSCULAS ("LEITE MEIO GORDO UHT"
  → "Leite Meio Gordo UHT"). A língua do nome fica guardada.
- **Marca:** a primeira que não é uma razão social ("COCA-COLA SERVICES SA/NV, Coca-Cola" →
  "Coca-Cola").
- **Quantidade:** lida do texto do OFF (`quantity`) e conferida com o número (`product_quantity`,
  em g ou ml). Fica `confirmada` quando os dois batem (±2 %), `texto` quando só há o texto
  legível, e **sai** quando não se percebe ou os dois discordam: é melhor não mostrar uma
  quantidade do que mostrar uma errada. Onças e libras passam a g/ml. Formato:
  "500 g", "1,5 L", "6 × 33 cl", "12 un".

## Esquema de `produtos-off.db`

```sql
CREATE TABLE produto (
  codigo      TEXT PRIMARY KEY,  -- GTIN-14 (EAN-13 com um 0 à frente)
  nome        TEXT,              -- nome legível e arrumado; NULL quando só havia noutra língua
  lingua      TEXT,              -- pt, es, en, fr, it (NULL sem nome)
  marca       TEXT,
  quantidade  TEXT,              -- "500 g", "1,5 L", "6 × 33 cl", "12 un"
  qtd_total   REAL,              -- em g ou ml
  qtd_base    TEXT,              -- 'g' | 'ml'
  qtd_fonte   TEXT,              -- 'confirmada' | 'texto'
  scans       INTEGER            -- leituras únicas no OFF (popularidade)
) STRICT, WITHOUT ROWID;
CREATE TABLE meta (chave TEXT PRIMARY KEY, valor TEXT NOT NULL);  -- fonte, licença, data
```

## Como gerar

```bash
pip install pyarrow

# 1. Extrair (~0,5 GB por pedidos Range, sem gravar o Parquet; ~40 min numa ligação lenta)
python scripts/extrair_off.py saida [--revisao <commit do dataset no Hugging Face>]

# 2. Normalizar e gerar produtos-off.db + relatorio.json + amostra-para-conferir.csv
python scripts/normalizar_off.py saida/off-superconjunto.jsonl.gz saida

# Testes das regras
python -m unittest scripts/test_normalizar_off.py
```

## Conferir a qualidade

O `amostra-para-conferir.csv` tem 60 produtos sorteados entre os mais lidos, com a ligação ao
OFF e ao [product-search.net](https://pt.product-search.net). Serve para **conferir à mão** se o
nome e a quantidade batem com a embalagem. Esses sites e o GS1 servem para conferir amostras;
**não se copia em massa** de nenhum deles (termos de utilização e direito *sui generis* das bases
de dados na UE).

Um erro num produto corrige-se no próprio [Open Food Facts](https://world.openfoodfacts.org) e
entra na base seguinte.

<a id="licenca"></a>

## Licença

- **Dados** (`produtos-off.db` nas Releases): base derivada do Open Food Facts, disponibilizada
  sob a [Open Database License (ODbL) v1.0](https://opendatacommons.org/licenses/odbl/1-0/). Os
  conteúdos individuais estão sob a
  [Database Contents License (DbCL) v1.0](https://opendatacommons.org/licenses/dbcl/1-0/).
  Ver [LICENCA-DADOS.md](LICENCA-DADOS.md).
- **Atribuição:** "Dados de produtos: © contribuidores do Open Food Facts
  ([world.openfoodfacts.org](https://world.openfoodfacts.org)), ODbL."
- **Scripts** (`scripts/`): [MIT](LICENSE).
