from typing import LiteralString
from typing import Any
import re
import sqlite3
import unicodedata
from pathlib import Path

DB_PATH = Path("demonstrativos_cvm.db")
TABELA_ORIGEM = "demonstrativos_brutos"  # gravada por 1_demonstrativos.py


DDL_SQL = """
CREATE TABLE IF NOT EXISTS dim_conta_padrao (
    conta_padrao_id   TEXT PRIMARY KEY,
    demonstrativo     TEXT NOT NULL,              -- 'BP', 'DRE', 'DFC', 'DVA'
    grupo             TEXT NOT NULL,              -- ex: 'Ativo', 'Resultado', 'Fluxo Caixa'
    nome_exibicao     TEXT NOT NULL,
    ordem_exibicao    INTEGER NOT NULL,
    fator_natureza    REAL NOT NULL DEFAULT 1.0
);

CREATE TABLE IF NOT EXISTS map_conta_cvm (
    map_id            INTEGER PRIMARY KEY AUTOINCREMENT,
    cnpj_cia          TEXT,                       -- NULL = regra global; preenchido = exceção da empresa
    demonstrativo     TEXT NOT NULL,              -- 'BPA', 'BPP', 'DRE', 'DFC_MI', 'DFC_MD', 'DVA'
    cd_conta          TEXT NOT NULL,              -- ex: '3.01', '2.01.04'
    conta_padrao_id   TEXT NOT NULL REFERENCES dim_conta_padrao(conta_padrao_id),
    fator_multiplicacao REAL NOT NULL DEFAULT 1.0,
    prioridade        INTEGER NOT NULL DEFAULT 100  -- menor vence (ex: 10 = empresa, 100 = global)
);

-- Unicidade via expressão: um UNIQUE comum não barra duplicatas quando cnpj_cia é NULL
-- (no SQLite, NULLs nunca colidem), e as regras globais seriam duplicadas a cada execução.
CREATE UNIQUE INDEX IF NOT EXISTS ux_map_conta
ON map_conta_cvm (COALESCE(cnpj_cia, ''), demonstrativo, cd_conta, conta_padrao_id);

CREATE INDEX IF NOT EXISTS idx_map_lookup
ON map_conta_cvm (demonstrativo, cd_conta, cnpj_cia, prioridade);

-- Regras por descrição, para linhas sem código fixo (ex.: CapEx, arrendamentos em "Outras
-- Obrigações"). Valem só para contas livres (ST_CONTA_FIXA = 'N') abaixo de cd_conta_pai,
-- em qualquer nível, nos documentos do plano geral.
CREATE TABLE IF NOT EXISTS map_conta_descricao (
    regra_id          TEXT PRIMARY KEY,
    demonstrativo     TEXT NOT NULL,
    cd_conta_pai      TEXT NOT NULL,
    regex_incluir     TEXT NOT NULL,              -- sobre a descrição normalizada (minúsculas, sem acentos)
    regex_excluir     TEXT,
    conta_padrao_id   TEXT NOT NULL REFERENCES dim_conta_padrao(conta_padrao_id),
    fator_multiplicacao REAL NOT NULL DEFAULT 1.0
);
"""

# Tabelas derivadas: recriadas do zero a cada execução, então mudar o schema aqui não exige
# migração. Como main() roda tudo numa transação, uma falha não as deixa vazias.
DDL_DERIVADAS = """
DROP TABLE IF EXISTS fact_demonstrativos_padrao;
DROP TABLE IF EXISTS contas_livres_classificadas;
DROP TABLE IF EXISTS contas_banco_classificadas;
DROP TABLE IF EXISTS contas_seguradora_classificadas;
DROP TABLE IF EXISTS plano_contas_documento;

-- Plano de contas de cada documento. Bancos e seguradoras usam os mesmos códigos com outro
-- significado (ex.: em bancos 1.01 é Caixa, não Ativo Circulante; em seguradoras o EBIT é 3.07).
CREATE TABLE plano_contas_documento (
    tipo_doc          TEXT NOT NULL,
    cnpj_cia          TEXT NOT NULL,
    dt_refer          TEXT NOT NULL,
    plano_contas      TEXT NOT NULL,              -- 'GERAL', 'BANCO', 'SEGURADORA', 'OUTRO'
    PRIMARY KEY (tipo_doc, cnpj_cia, dt_refer)
);

-- Contas livres que casaram com map_conta_descricao: serve de trilha de auditoria
-- (quais contas de cada empresa viraram CapEx, arrendamento etc.).
CREATE TABLE contas_livres_classificadas (
    tipo_doc          TEXT NOT NULL,
    plano_contas      TEXT NOT NULL,
    cnpj_cia          TEXT NOT NULL,
    denom_cia         TEXT,
    cd_cvm            TEXT,
    dt_refer          TEXT NOT NULL,
    dt_ini_exerc      TEXT NOT NULL,
    dt_fim_exerc      TEXT NOT NULL,
    versao            INTEGER NOT NULL,
    demonstrativo     TEXT NOT NULL,
    cd_conta          TEXT NOT NULL,
    ds_conta          TEXT,
    vl_ajustado       REAL NOT NULL,
    regra_id          TEXT NOT NULL,
    conta_padrao_id   TEXT NOT NULL,
    fator_multiplicacao REAL NOT NULL,
    PRIMARY KEY (tipo_doc, cnpj_cia, dt_refer, dt_ini_exerc, dt_fim_exerc, demonstrativo, cd_conta)
);

CREATE TABLE fact_demonstrativos_padrao (
    tipo_doc          TEXT NOT NULL,              -- 'ITR' | 'DFP'
    plano_contas      TEXT NOT NULL,              -- ver plano_contas_documento
    cnpj_cia          TEXT NOT NULL,
    denom_cia         TEXT,
    cd_cvm            TEXT,
    dt_refer          TEXT NOT NULL,
    dt_ini_exerc      TEXT,
    dt_fim_exerc      TEXT,
    versao            INTEGER NOT NULL,
    demonstrativo_padrao TEXT NOT NULL,         -- 'BP', 'DRE', 'DFC', 'DVA'
    conta_padrao_id   TEXT NOT NULL REFERENCES dim_conta_padrao(conta_padrao_id),
    nome_exibicao     TEXT NOT NULL,
    ordem_exibicao    INTEGER NOT NULL,
    vl_padrao         REAL NOT NULL,
    qtd_contas_origem INTEGER NOT NULL,
    PRIMARY KEY (tipo_doc, cnpj_cia, dt_refer, dt_ini_exerc, dt_fim_exerc, conta_padrao_id)
);
"""


# Contas dos documentos de bancos casadas com SEED_REGRAS_BANCO (trilha de auditoria). Uma linha
# pode aparecer duas vezes: na conta da sua regra e, com fator −1, recortada da conta da
# linha-mãe (regra_id terminado em _RECORTE). contas_seguradora_classificadas, com a mesma
# estrutura, faz o mesmo para os documentos de seguradoras (SEED_REGRAS_SEGURADORA).
DDL_CONTAS_PLANO = """
CREATE TABLE {tabela} (
    tipo_doc          TEXT NOT NULL,
    plano_contas      TEXT NOT NULL,
    cnpj_cia          TEXT NOT NULL,
    denom_cia         TEXT,
    cd_cvm            TEXT,
    dt_refer          TEXT NOT NULL,
    dt_ini_exerc      TEXT NOT NULL,
    dt_fim_exerc      TEXT NOT NULL,
    versao            INTEGER NOT NULL,
    demonstrativo     TEXT NOT NULL,
    cd_conta          TEXT NOT NULL,
    ds_conta          TEXT,
    vl_ajustado       REAL NOT NULL,
    regra_id          TEXT NOT NULL,
    conta_padrao_id   TEXT NOT NULL,
    fator_multiplicacao REAL NOT NULL,
    PRIMARY KEY (tipo_doc, cnpj_cia, dt_refer, dt_ini_exerc, dt_fim_exerc, demonstrativo, cd_conta, conta_padrao_id)
);
"""
TABELAS_CONTAS_PLANO = ("contas_banco_classificadas", "contas_seguradora_classificadas")


# Os valores mantêm o sinal da CVM (fator_natureza = 1): custos e despesas vêm negativos,
# então as linhas somam como na DRE (Lucro Bruto = Receita + Custos). Nos índices que usam
# custo ou despesa como base (ex.: prazo médio de estocagem), usar o valor absoluto.
# O mesmo vale para CapEx (saída de caixa, negativo) e D&A da DVA (retenção, negativo).
SEED_CONTAS_PADRAO: list[tuple[str, str, str, str, int, float]] = [
    # BP: Ativo
    ("BP_ATIVO_TOTAL",             "BP",  "Ativo",              "Ativo Total",                         10, 1.0),
    ("BP_ATIVO_CIRCULANTE",        "BP",  "Ativo",              "Ativo Circulante",                    20, 1.0),
    ("BP_CAIXA_EQUIV",             "BP",  "Ativo",              "Caixa e Equivalentes",                30, 1.0),
    ("BP_APLICACOES_FIN_CP",       "BP",  "Ativo",              "Aplicações Financeiras (CP)",         40, 1.0),
    ("BP_CONTAS_RECEBER_CP",       "BP",  "Ativo",              "Contas a Receber (CP)",               50, 1.0),
    ("BP_ESTOQUES",                "BP",  "Ativo",              "Estoques",                            60, 1.0),
    ("BP_ATIVO_NAO_CIRCULANTE",    "BP",  "Ativo",              "Ativo Não Circulante",                70, 1.0),
    ("BP_REALIZAVEL_LP",           "BP",  "Ativo",              "Realizável a Longo Prazo",            80, 1.0),
    ("BP_INVESTIMENTOS",           "BP",  "Ativo",              "Investimentos",                       90, 1.0),
    ("BP_IMOBILIZADO",             "BP",  "Ativo",              "Imobilizado",                        100, 1.0),
    ("BP_INTANGIVEL",              "BP",  "Ativo",              "Intangível",                         110, 1.0),
    # BP: Passivo e PL
    ("BP_PASSIVO_TOTAL",           "BP",  "Passivo",            "Passivo Total (inclui PL)",          120, 1.0),
    ("BP_PASSIVO_CIRCULANTE",      "BP",  "Passivo",            "Passivo Circulante",                 130, 1.0),
    ("BP_FORNECEDORES",            "BP",  "Passivo",            "Fornecedores",                       140, 1.0),
    ("BP_DIVIDA_CP",               "BP",  "Passivo",            "Empréstimos e Financ. (CP)",         150, 1.0),
    ("BP_EMPRESTIMOS_DEBENT_CP",   "BP",  "Passivo",            "Empréstimos e Debêntures (CP)",      152, 1.0),
    ("BP_ARRENDAMENTOS_CP",        "BP",  "Passivo",            "Arrendamentos (CP)",                 154, 1.0),
    ("BP_PASSIVO_NAO_CIRCULANTE",  "BP",  "Passivo",            "Passivo Não Circulante",             160, 1.0),
    ("BP_DIVIDA_LP",               "BP",  "Passivo",            "Empréstimos e Financ. (LP)",         170, 1.0),
    ("BP_EMPRESTIMOS_DEBENT_LP",   "BP",  "Passivo",            "Empréstimos e Debêntures (LP)",      172, 1.0),
    ("BP_ARRENDAMENTOS_LP",        "BP",  "Passivo",            "Arrendamentos (LP)",                 174, 1.0),
    ("BP_PATRIMONIO_LIQUIDO",      "BP",  "Patrimônio Líquido", "Patrimônio Líquido Consolidado",     180, 1.0),
    ("BP_PL_NAO_CONTROLADORES",    "BP",  "Patrimônio Líquido", "Participação de Não Controladores",  190, 1.0),
    # DRE
    ("DRE_RECEITA_LIQUIDA",        "DRE", "Resultado",          "Receita Líquida",                     10, 1.0),
    ("DRE_CUSTOS",                 "DRE", "Resultado",          "Custo Bens/Serviços Vendidos",        20, 1.0),
    ("DRE_LUCRO_BRUTO",            "DRE", "Resultado",          "Lucro Bruto",                         30, 1.0),
    ("DRE_DESP_REC_OPERACIONAIS",  "DRE", "Resultado",          "Despesas/Receitas Operacionais",      40, 1.0),
    ("DRE_DESP_VENDAS",            "DRE", "Resultado",          "Despesas com Vendas",                 50, 1.0),
    ("DRE_DESP_GERAIS_ADM",        "DRE", "Resultado",          "Despesas Gerais e Administrativas",   60, 1.0),
    ("DRE_EQUIVALENCIA_PATRIM",    "DRE", "Resultado",          "Resultado de Equivalência Patrim.",   70, 1.0),
    ("DRE_EBIT",                   "DRE", "Resultado",          "EBIT (Resultado Operac.)",            80, 1.0),
    ("DRE_RESULTADO_FIN",          "DRE", "Resultado",          "Resultado Financeiro",                90, 1.0),
    ("DRE_RECEITAS_FIN",           "DRE", "Resultado",          "Receitas Financeiras",               100, 1.0),
    ("DRE_DESPESAS_FIN",           "DRE", "Resultado",          "Despesas Financeiras",               110, 1.0),
    ("DRE_DESPESAS_FIN_EX_CAMBIAL", "DRE", "Resultado",         "Despesas Financeiras (ex-cambial)",  115, 1.0),
    ("DRE_LAIR",                   "DRE", "Resultado",          "Resultado Antes dos Tributos (LAIR)", 120, 1.0),
    ("DRE_IR_CSLL",                "DRE", "Resultado",          "IR e CSLL",                          130, 1.0),
    ("DRE_LUCRO_LIQUIDO",          "DRE", "Resultado",          "Lucro Líquido Consolidado",          140, 1.0),
    ("DRE_LUCRO_LIQ_CONTROLADORA", "DRE", "Resultado",          "Lucro Líquido da Controladora",      150, 1.0),
    ("DRE_LUCRO_LIQ_NAO_CONTROLADORES", "DRE", "Resultado",     "Lucro Líquido de Não Controladores", 160, 1.0),
    # DFC
    ("DFC_FCO",                    "DFC", "Fluxo Caixa",        "Fluxo de Caixa Operacional",          10, 1.0),
    ("DFC_CAIXA_GERADO_OPER",      "DFC", "Fluxo Caixa",        "Caixa Gerado nas Operações",          20, 1.0),
    ("DFC_VARIACAO_ATIVOS_PASSIVOS", "DFC", "Fluxo Caixa",      "Variações nos Ativos e Passivos",     30, 1.0),
    ("DFC_OUTROS_OPER",            "DFC", "Fluxo Caixa",        "Outros (Operacional)",                40, 1.0),
    ("DFC_FCI",                    "DFC", "Fluxo Caixa",        "Fluxo de Caixa Investimento",         50, 1.0),
    ("DFC_CAPEX",                  "DFC", "Fluxo Caixa",        "CapEx (Imobilizado e Intangível)",    55, 1.0),
    ("DFC_FCF",                    "DFC", "Fluxo Caixa",        "Fluxo de Caixa Financiamento",        60, 1.0),
    ("DFC_DIVIDENDOS_PAGOS",       "DFC", "Fluxo Caixa",        "Dividendos e JCP Pagos",              62, 1.0),
    ("DFC_VARIACAO_CAIXA",         "DFC", "Fluxo Caixa",        "Aumento (Redução) de Caixa",          70, 1.0),
    # DVA
    ("DVA_DEPREC_AMORT",           "DVA", "Valor Adicionado",   "Depreciação, Amortização e Exaustão", 10, 1.0),
    # Bancos (plano BANCO, ver SEED_REGRAS_BANCO). Ativo, passivo, PL, LAIR, IR e lucro usam as
    # contas acima; estas só existem no plano dos bancos. Saldos começam com BP_ (os scripts
    # seguintes reconhecem saldo pelo prefixo).
    ("BP_BANCO_CARTEIRA_CREDITO",  "BP",  "Ativo",              "Carteira de Crédito (bruta)",        112, 1.0),
    ("BP_BANCO_PROVISAO_CREDITO",  "BP",  "Ativo",              "Provisão para Perdas com Crédito",   114, 1.0),
    ("BP_BANCO_DEPOSITOS",         "BP",  "Passivo",            "Depósitos",                          176, 1.0),
    ("DRE_BANCO_RECEITA_INTERMEDIACAO", "DRE", "Resultado",     "Receitas da Intermediação Financeira", 11, 1.0),
    ("DRE_BANCO_DESPESA_INTERMEDIACAO", "DRE", "Resultado",     "Despesas da Intermediação Financeira", 12, 1.0),
    ("DRE_BANCO_PDD",              "DRE", "Resultado",          "Perdas com Crédito (PDD)",            13, 1.0),
    ("DRE_BANCO_RECEITA_SERVICOS", "DRE", "Resultado",          "Receitas de Serviços e Tarifas",      14, 1.0),
    ("DRE_BANCO_RESULTADO_SEGUROS", "DRE", "Resultado",         "Resultado de Seguros e Previdência",  15, 1.0),
    ("DRE_BANCO_DESP_PESSOAL",     "DRE", "Resultado",          "Despesas de Pessoal",                 16, 1.0),
    ("DRE_BANCO_DESP_ADMINISTRATIVAS", "DRE", "Resultado",      "Despesas Administrativas",            17, 1.0),
    ("DRE_BANCO_DESP_TRIBUTARIAS", "DRE", "Resultado",          "Despesas Tributárias",                18, 1.0),
    # Seguradoras (plano SEGURADORA, ver SEED_REGRAS_SEGURADORA). Ativo, passivo, PL, equivalência,
    # resultado financeiro, LAIR, IR, lucro e os totais da DFC usam as contas comuns. Prêmios
    # ganhos, sinistros e comercialização só existem até 2022: com a IFRS 17 (2023), a DRE traz
    # só a receita e a despesa de seguro.
    ("DRE_SEG_RECEITAS",           "DRE", "Resultado",          "Receitas de Seguros e Resseguros",    21, 1.0),
    ("DRE_SEG_PREMIOS_GANHOS",     "DRE", "Resultado",          "Prêmios Ganhos",                      22, 1.0),
    ("DRE_SEG_DESPESAS",           "DRE", "Resultado",          "Despesas de Seguros e Resseguros",    23, 1.0),
    ("DRE_SEG_SINISTROS",          "DRE", "Resultado",          "Sinistros Retidos",                   24, 1.0),
    ("DRE_SEG_COMERCIALIZACAO",    "DRE", "Resultado",          "Despesas de Comercialização",         25, 1.0),
    ("DRE_SEG_RESULTADO_BRUTO",    "DRE", "Resultado",          "Resultado das Operações de Seguro",   26, 1.0),
    ("DRE_SEG_DESP_ADMINISTRATIVAS", "DRE", "Resultado",        "Despesas Administrativas (Seguros)",  27, 1.0),
    ("DRE_SEG_RECEITA_COMISSOES",  "DRE", "Resultado",          "Receitas de Comissões",               28, 1.0),
]


# Regras globais (cnpj_cia = None) do plano de contas geral da CVM, conferidas nos dados:
# todas são contas fixas (ST_CONTA_FIXA = 'S') com a mesma descrição em ~100% dos documentos.
SEED_MAPEAMENTO: list[tuple[None, str, str, str, float, int]] = [
    (None, "BPA",    "1",       "BP_ATIVO_TOTAL",             1.0, 100),
    (None, "BPA",    "1.01",    "BP_ATIVO_CIRCULANTE",        1.0, 100),
    (None, "BPA",    "1.01.01", "BP_CAIXA_EQUIV",             1.0, 100),
    (None, "BPA",    "1.01.02", "BP_APLICACOES_FIN_CP",       1.0, 100),
    (None, "BPA",    "1.01.03", "BP_CONTAS_RECEBER_CP",       1.0, 100),
    (None, "BPA",    "1.01.04", "BP_ESTOQUES",                1.0, 100),
    (None, "BPA",    "1.02",    "BP_ATIVO_NAO_CIRCULANTE",    1.0, 100),
    (None, "BPA",    "1.02.01", "BP_REALIZAVEL_LP",           1.0, 100),
    (None, "BPA",    "1.02.02", "BP_INVESTIMENTOS",           1.0, 100),
    (None, "BPA",    "1.02.03", "BP_IMOBILIZADO",             1.0, 100),
    (None, "BPA",    "1.02.04", "BP_INTANGIVEL",              1.0, 100),
    (None, "BPP",    "2",       "BP_PASSIVO_TOTAL",           1.0, 100),
    (None, "BPP",    "2.01",    "BP_PASSIVO_CIRCULANTE",      1.0, 100),
    (None, "BPP",    "2.01.02", "BP_FORNECEDORES",            1.0, 100),
    (None, "BPP",    "2.01.04", "BP_DIVIDA_CP",               1.0, 100),
    # 2.01.04 = Empréstimos e Financiamentos (.01) + Debêntures (.02) + Arrendamento (.03).
    # Empréstimos e Debêntures = 2.01.04 − 2.01.04.03, e não .01 + .02, porque ~5,5% dos
    # documentos preenchem só o total 2.01.04 e deixam as subcontas zeradas.
    # Muitas empresas lançam arrendamento em Outras Obrigações: ver SEED_REGRAS_DESCRICAO.
    (None, "BPP",    "2.01.04",    "BP_EMPRESTIMOS_DEBENT_CP",  1.0, 100),
    (None, "BPP",    "2.01.04.03", "BP_EMPRESTIMOS_DEBENT_CP", -1.0, 100),
    (None, "BPP",    "2.01.04.03", "BP_ARRENDAMENTOS_CP",       1.0, 100),
    (None, "BPP",    "2.02",    "BP_PASSIVO_NAO_CIRCULANTE",  1.0, 100),
    (None, "BPP",    "2.02.01", "BP_DIVIDA_LP",               1.0, 100),
    (None, "BPP",    "2.02.01",    "BP_EMPRESTIMOS_DEBENT_LP",  1.0, 100),
    (None, "BPP",    "2.02.01.03", "BP_EMPRESTIMOS_DEBENT_LP", -1.0, 100),
    (None, "BPP",    "2.02.01.03", "BP_ARRENDAMENTOS_LP",       1.0, 100),
    (None, "BPP",    "2.03",    "BP_PATRIMONIO_LIQUIDO",      1.0, 100),
    (None, "BPP",    "2.03.09", "BP_PL_NAO_CONTROLADORES",    1.0, 100),
    (None, "DRE",    "3.01",    "DRE_RECEITA_LIQUIDA",        1.0, 100),
    (None, "DRE",    "3.02",    "DRE_CUSTOS",                 1.0, 100),
    (None, "DRE",    "3.03",    "DRE_LUCRO_BRUTO",            1.0, 100),
    (None, "DRE",    "3.04",    "DRE_DESP_REC_OPERACIONAIS",  1.0, 100),
    (None, "DRE",    "3.04.01", "DRE_DESP_VENDAS",            1.0, 100),
    (None, "DRE",    "3.04.02", "DRE_DESP_GERAIS_ADM",        1.0, 100),
    (None, "DRE",    "3.04.06", "DRE_EQUIVALENCIA_PATRIM",    1.0, 100),
    (None, "DRE",    "3.05",    "DRE_EBIT",                   1.0, 100),
    (None, "DRE",    "3.06",    "DRE_RESULTADO_FIN",          1.0, 100),
    (None, "DRE",    "3.06.01", "DRE_RECEITAS_FIN",           1.0, 100),
    (None, "DRE",    "3.06.02", "DRE_DESPESAS_FIN",           1.0, 100),
    # Ex-cambial = 3.06.02 − subcontas de variação cambial (regra CAMBIAL_DESP_FIN). ~13% das
    # empresas lançam o câmbio dentro de 3.06.02, às vezes como ganho, o que distorce a
    # cobertura de juros. Variação monetária (inflação sobre dívida indexada) permanece.
    (None, "DRE",    "3.06.02", "DRE_DESPESAS_FIN_EX_CAMBIAL", 1.0, 100),
    (None, "DRE",    "3.07",    "DRE_LAIR",                   1.0, 100),
    (None, "DRE",    "3.08",    "DRE_IR_CSLL",                1.0, 100),
    (None, "DRE",    "3.11",    "DRE_LUCRO_LIQUIDO",          1.0, 100),
    (None, "DRE",    "3.11.01", "DRE_LUCRO_LIQ_CONTROLADORA", 1.0, 100),
    (None, "DRE",    "3.11.02", "DRE_LUCRO_LIQ_NAO_CONTROLADORES", 1.0, 100),
    (None, "DFC_MI", "6.01",    "DFC_FCO",                    1.0, 100),
    (None, "DFC_MI", "6.01.01", "DFC_CAIXA_GERADO_OPER",      1.0, 100),
    (None, "DFC_MI", "6.01.02", "DFC_VARIACAO_ATIVOS_PASSIVOS", 1.0, 100),
    (None, "DFC_MI", "6.01.03", "DFC_OUTROS_OPER",            1.0, 100),
    (None, "DFC_MI", "6.02",    "DFC_FCI",                    1.0, 100),
    (None, "DFC_MI", "6.03",    "DFC_FCF",                    1.0, 100),
    (None, "DFC_MI", "6.05",    "DFC_VARIACAO_CAIXA",         1.0, 100),
    # No método direto, as subcontas de 6.01 são livres (cada empresa usa de um jeito).
    (None, "DFC_MD", "6.01",    "DFC_FCO",                    1.0, 100),
    (None, "DFC_MD", "6.02",    "DFC_FCI",                    1.0, 100),
    (None, "DFC_MD", "6.03",    "DFC_FCF",                    1.0, 100),
    (None, "DFC_MD", "6.05",    "DFC_VARIACAO_CAIXA",         1.0, 100),
    # D&A tem conta fixa na DVA (na DFC fica em contas livres, com descrições heterogêneas).
    # EBITDA = EBIT + D&A, como na Resolução CVM 156/2022.
    (None, "DVA",    "7.04.01", "DVA_DEPREC_AMORT",           1.0, 100),
]


# Regras por descrição, conferidas nos dados (descrições casadas e excluídas, sinal, cobertura).
# As regex rodam sobre a descrição normalizada: minúsculas, sem acentos, espaços simples.
# Concessionárias (energia, saneamento) investem via ativo contratual / ativo da concessão.
CAPEX_INCLUIR = (r"imobilizad|intangive|propriedades? (?:para|de) investimento|ativos? biologic|ativo fixo"
                 r"|ativos? (?:contratua|de contrato|da concessao)|custo de obra")
CAPEX_EXCLUIR = r"vend|alienac|baixa|recebid|recebiment|resgate|dividend|ganho|reembols|indeniza|sinistro"
ARRENDAMENTO_INCLUIR = r"arrendamento|direitos? de uso|ifrs ?16|cpc ?06|leasing"
# Dividendos e JCP pagos aos acionistas da controladora, no fluxo de financiamento. Ficam de fora os
# recebidos, os propostos ou declarados e as conversões (sem saída de caixa) e os pagos a não
# controladores (o payout é sobre o lucro da controladora). "Proventos" = dividendos + JCP (B3).
DIVIDENDOS_INCLUIR = (r"dividend|capital proprio|\bjs?cp\b|juros s/ ?(?:o )?cap|proventos"
                      r"|remuneracao (?:paga )?aos acionistas|distribuicao de lucros")
DIVIDENDOS_EXCLUIR = r"receb|^dividendos? (?:propostos|declarados)|a pagar|conversao|nao[ -]controlador|minoritari"

SEED_REGRAS_DESCRICAO: list[tuple[str, str, str, str, str, str, float] | tuple[str, str, str, str, None, str, float]] = [
    # (regra_id, demonstrativo, cd_conta_pai, regex_incluir, regex_excluir, conta_padrao_id, fator)
    ("ARRENDAMENTO_CP", "BPP",    "2.01.05", ARRENDAMENTO_INCLUIR, None,          "BP_ARRENDAMENTOS_CP", 1.0),
    ("ARRENDAMENTO_LP", "BPP",    "2.02.02", ARRENDAMENTO_INCLUIR, None,          "BP_ARRENDAMENTOS_LP", 1.0),
    ("CAPEX_DFC_MD",    "DFC_MD", "6.02",    CAPEX_INCLUIR,        CAPEX_EXCLUIR, "DFC_CAPEX",           1.0),
    ("CAPEX_DFC_MI",    "DFC_MI", "6.02",    CAPEX_INCLUIR,        CAPEX_EXCLUIR, "DFC_CAPEX",           1.0),
    ("CAMBIAL_DESP_FIN", "DRE",   "3.06.02", r"cambia",            None,          "DRE_DESPESAS_FIN_EX_CAMBIAL", -1.0),
    ("DIVIDENDOS_DFC_MD", "DFC_MD", "6.03",  DIVIDENDOS_INCLUIR,   DIVIDENDOS_EXCLUIR, "DFC_DIVIDENDOS_PAGOS", 1.0),
    ("DIVIDENDOS_DFC_MI", "DFC_MI", "6.03",  DIVIDENDOS_INCLUIR,   DIVIDENDOS_EXCLUIR, "DFC_DIVIDENDOS_PAGOS", 1.0),
]

# Planos de contas em que cada regra por descrição vale (padrão: só o geral). Dividendos pagos
# também valem nos bancos e nas seguradoras: a linha fica no fluxo de financiamento nos três planos.
# O CapEx vale também nas seguradoras, cuja DFC tem as mesmas linhas de compra de imobilizado e
# intangível (a dos bancos não está no catálogo).
PLANOS_REGRA_DESCRICAO: dict[str, set[str]] = {
    "DIVIDENDOS_DFC_MD": {"GERAL", "BANCO", "SEGURADORA"},
    "DIVIDENDOS_DFC_MI": {"GERAL", "BANCO", "SEGURADORA"},
    "CAPEX_DFC_MD": {"GERAL", "SEGURADORA"},
    "CAPEX_DFC_MI": {"GERAL", "SEGURADORA"},
}


# Plano dos bancos (BANCO). Convivem três variantes do modelo de instituição financeira da CVM
# (ex.: PL em 2.05, 2.07 ou 2.08; lucro em 3.09, 3.11 ou 3.13), e cada banco preenche as linhas a
# seu modo: o Itaú põe serviços dentro de 3.01 e a PDD em 3.02; Bradesco e BB, a PDD em 3.04.01; o
# Santander, dentro das despesas administrativas (3.04.04.05). Por isso o mapeamento é pela
# descrição, em qualquer conta (fixa ou livre), restrito aos níveis de cada regra (nível 2 =
# '3.01', 3 = '3.04.01'). A primeira regra que casa com a linha vence: as específicas vêm antes.
# pai: conta padronizada que a linha-mãe precisa ter (ex.: lucro da controladora só como filha
# do lucro líquido, e não do lucro antes das participações).
# recorta: a linha tira de si as descendentes casadas por outras regras (a PDD que o Itaú lança
# nas despesas da intermediação sai delas e vai para a PDD), para os conceitos não se sobreporem.
PDD_INCLUIR = (r"perdas?\)? (?:de credito )?esperadas?|provisao para (?:perdas?|creditos?)|liq(?:uidacao|\.)? duvidosa"
               r"|perdas com (?:ativos financeiros|creditos|operacoes de credito)"
               r"|(?:reducao )?ao valor recuperavel de ativos financeiros|impairment (?:em|de|sobre) ativos financeiros")
SEED_REGRAS_BANCO: list[tuple[str, str, str, str | None, str, int, int, str | None, bool]] = [
    # (regra_id, demonstrativo, regex_incluir, regex_excluir, conta_padrao_id, nível mín., nível máx., pai, recorta)
    ("BANCO_ATIVO_TOTAL",          "BPA", r"^ativo total$", None, "BP_ATIVO_TOTAL", 1, 1, None, False),
    ("BANCO_PROVISAO_CREDITO",     "BPA", r"^\(-\) ?provis|provisao para (?:perdas?|creditos?|devedores)"
                                          r"|perdas? (?:de credito )?esperadas?|liquidacao duvidosa",
                                          None, "BP_BANCO_PROVISAO_CREDITO", 3, 5, None, False),
    ("BANCO_CARTEIRA_CREDITO",     "BPA", r"^operacoes de credito|^emprestimos e adiantamentos a clientes|^carteira de credito",
                                          r"provis|rendas?\b|receitas?", "BP_BANCO_CARTEIRA_CREDITO", 3, 4, None, True),
    ("BANCO_PASSIVO_TOTAL",        "BPP", r"^passivo total$", None, "BP_PASSIVO_TOTAL", 1, 1, None, False),
    ("BANCO_PL_NAO_CONTROLADORES", "BPP", r"participacao dos (?:acionistas )?nao controladores"
                                          r"|atribuido aos (?:socios )?nao controladores",
                                          None, "BP_PL_NAO_CONTROLADORES", 3, 3, "BP_PATRIMONIO_LIQUIDO", False),
    ("BANCO_PL",                   "BPP", r"^patrimonio liquido(?: consolidado)?$", None, "BP_PATRIMONIO_LIQUIDO", 2, 2, None, False),
    ("BANCO_DEPOSITOS",            "BPP", r"^depositos(?: totais| de clientes)?$|^passivos com clientes$", None, "BP_BANCO_DEPOSITOS", 3, 3, None, False),
    ("BANCO_PDD",                  "DRE", PDD_INCLUIR, r"judicia|contingenc|trabalhist|tribut|fisca",
                                          "DRE_BANCO_PDD", 3, 5, None, False),
    ("BANCO_SERVICOS",             "DRE", r"prestacao de servicos|tarifas|comissoes", r"^despesas?|^\(-\)",
                                          "DRE_BANCO_RECEITA_SERVICOS", 3, 4, None, False),
    ("BANCO_SEGUROS",              "DRE", r"seguros?\b|previdencia|sinistros?|capitalizacao", None,
                                          "DRE_BANCO_RESULTADO_SEGUROS", 3, 3, None, False),
    ("BANCO_LUCRO_CONTROLADORA",   "DRE", r"atribuido a(?:os)? socios da (?:empresa )?controladora", None,
                                          "DRE_LUCRO_LIQ_CONTROLADORA", 3, 3, "DRE_LUCRO_LIQUIDO", False),
    ("BANCO_LUCRO_NAO_CONTROLADORES", "DRE", r"atribuido a(?:os)? socios nao controladores", None,
                                          "DRE_LUCRO_LIQ_NAO_CONTROLADORES", 3, 3, "DRE_LUCRO_LIQUIDO", False),
    ("BANCO_RECEITA_INTERMEDIACAO", "DRE", r"^receitas? d[ae] intermediacao financeira$", None,
                                          "DRE_BANCO_RECEITA_INTERMEDIACAO", 2, 2, None, True),
    ("BANCO_DESPESA_INTERMEDIACAO", "DRE", r"^despesas? d[ae] intermediacao financeira$", None,
                                          "DRE_BANCO_DESPESA_INTERMEDIACAO", 2, 2, None, True),
    ("BANCO_DESP_PESSOAL",         "DRE", r"^despesas? (?:com|de) pessoal$", None, "DRE_BANCO_DESP_PESSOAL", 3, 3, None, True),
    ("BANCO_DESP_ADMINISTRATIVAS", "DRE", r"^(?:outras )?despesas (?:de )?administrativas$", None,
                                          "DRE_BANCO_DESP_ADMINISTRATIVAS", 3, 3, None, True),
    ("BANCO_DESP_TRIBUTARIAS",     "DRE", r"^despesas tributarias$", None, "DRE_BANCO_DESP_TRIBUTARIAS", 3, 3, None, True),
    ("BANCO_EQUIVALENCIA",         "DRE", r"equivalencia patrimonial", None, "DRE_EQUIVALENCIA_PATRIM", 3, 3, None, False),
    ("BANCO_LAIR",                 "DRE", r"^resultado antes (?:dos tributos sobre o lucro|tributacao/participacoes)$", None,
                                          "DRE_LAIR", 2, 2, None, False),
    ("BANCO_IR_CSLL",              "DRE", r"^(?:imposto de renda e contribuicao social sobre o lucro"
                                          r"|provisao para ir e contribuicao social|ir diferido)$", None, "DRE_IR_CSLL", 2, 2, None, False),
    ("BANCO_LUCRO_LIQUIDO",        "DRE", r"^lucro ?(?:ou|/) ?prejuizo (?:liquido )?(?:consolidado )?do periodo$", None,
                                          "DRE_LUCRO_LIQUIDO", 2, 2, None, False),
]

# Plano das seguradoras (SEGURADORA): BB Seguridade, IRB e Aliança da Bahia. Os códigos se repetem,
# mas a CVM tem dois leiautes (até 2022: "Receitas das Operações", com prêmios ganhos e sinistros no
# nível 4; desde a IFRS 17: "Receitas das Atividades Seguradoras/Resseguradoras", só os totais), e o
# lucro fica em 3.13, não em 3.11. Por isso, como nos bancos, o mapeamento é pela descrição, restrito
# aos níveis (mesmo formato de SEED_REGRAS_BANCO; nenhuma regra recorta).
SEED_REGRAS_SEGURADORA: list[tuple[str, str, str, str | None, str, int, int, str | None, bool]] = [
    ("SEG_ATIVO_TOTAL",            "BPA", r"^ativo total$", None, "BP_ATIVO_TOTAL", 1, 1, None, False),
    ("SEG_PASSIVO_TOTAL",          "BPP", r"^passivo total$", None, "BP_PASSIVO_TOTAL", 1, 1, None, False),
    ("SEG_PL",                     "BPP", r"^patrimonio liquido(?: consolidado)?$", None, "BP_PATRIMONIO_LIQUIDO", 2, 2, None, False),
    ("SEG_RECEITAS",               "DRE", r"^receitas das (?:operacoes|atividades seguradoras)", None, "DRE_SEG_RECEITAS", 2, 2, None, False),
    ("SEG_PREMIOS_GANHOS",         "DRE", r"^premios de (?:seguros|resseguros) ganhos$", None, "DRE_SEG_PREMIOS_GANHOS", 4, 4, None, False),
    ("SEG_DESPESAS",               "DRE", r"^sinistros e despesas das operacoes$|^despesas da atividade seguradora", None,
                                          "DRE_SEG_DESPESAS", 2, 2, None, False),
    ("SEG_SINISTROS",              "DRE", r"^sinistros retidos", None, "DRE_SEG_SINISTROS", 4, 4, None, False),
    ("SEG_COMERCIALIZACAO",        "DRE", r"^despesas de comercializacao", None, "DRE_SEG_COMERCIALIZACAO", 4, 4, None, False),
    ("SEG_RESULTADO_BRUTO",        "DRE", r"^resultado bruto$", None, "DRE_SEG_RESULTADO_BRUTO", 2, 2, None, False),
    ("SEG_DESP_ADMINISTRATIVAS",   "DRE", r"^despesas administrativas$", None, "DRE_SEG_DESP_ADMINISTRATIVAS", 2, 2, None, False),
    ("SEG_COMISSOES",              "DRE", r"^receitas? de comissoes", None, "DRE_SEG_RECEITA_COMISSOES", 3, 3, None, False),
    ("SEG_EQUIVALENCIA",           "DRE", r"^resultado de equivalencia patrimonial$", None, "DRE_EQUIVALENCIA_PATRIM", 2, 2, None, False),
    ("SEG_RESULTADO_FIN",          "DRE", r"^resultado financeiro$", None, "DRE_RESULTADO_FIN", 2, 2, None, False),
    ("SEG_RECEITAS_FIN",           "DRE", r"^receitas financeiras$", None, "DRE_RECEITAS_FIN", 3, 3, None, False),
    ("SEG_DESPESAS_FIN",           "DRE", r"^despesas financeiras$", None, "DRE_DESPESAS_FIN", 3, 3, None, False),
    ("SEG_LAIR",                   "DRE", r"^resultado antes dos tributos sobre o lucro$", None, "DRE_LAIR", 2, 2, None, False),
    ("SEG_IR_CSLL",                "DRE", r"^imposto de renda e contribuicao social sobre o lucro$", None, "DRE_IR_CSLL", 2, 2, None, False),
    ("SEG_LUCRO_LIQUIDO",          "DRE", r"^lucro ?(?:ou|/) ?prejuizo (?:liquido )?(?:consolidado )?do periodo$", None,
                                          "DRE_LUCRO_LIQUIDO", 2, 2, None, False),
    ("SEG_LUCRO_CONTROLADORA",     "DRE", r"atribuido a(?:os)? socios da (?:empresa )?controladora", None,
                                          "DRE_LUCRO_LIQ_CONTROLADORA", 3, 3, "DRE_LUCRO_LIQUIDO", False),
    ("SEG_LUCRO_NAO_CONTROLADORES", "DRE", r"atribuido a(?:os)? socios nao controladores", None,
                                          "DRE_LUCRO_LIQ_NAO_CONTROLADORES", 3, 3, "DRE_LUCRO_LIQUIDO", False),
    *[(f"SEG_{conta}_{dfc}", dfc, regex, None, f"DFC_{conta}", 2, 2, None, False)
      for dfc in ("DFC_MI", "DFC_MD")
      for conta, regex in (("FCO", r"^caixa liquido (?:das )?atividades (?:operacionais|seguradora)"),
                           ("FCI", r"^caixa liquido (?:das )?atividades de investimento"),
                           ("FCF", r"^caixa liquido (?:das )?atividades de financiamento"),
                           ("VARIACAO_CAIXA", r"^aumento \(reducao\) de caixa"))],
]

# Contas das seguradoras cuja presença é medida nos documentos do plano SEGURADORA.
COBERTURAS_SEGURADORA: list[tuple[str, str]] = [
    ("Patrimônio Líquido", "BP_PATRIMONIO_LIQUIDO"),
    ("Lucro Líquido", "DRE_LUCRO_LIQUIDO"),
    ("Receitas de Seguros e Resseguros", "DRE_SEG_RECEITAS"),
    ("Prêmios Ganhos (até 2022)", "DRE_SEG_PREMIOS_GANHOS"),
    ("Sinistros Retidos (até 2022)", "DRE_SEG_SINISTROS"),
    ("Despesas Administrativas", "DRE_SEG_DESP_ADMINISTRATIVAS"),
    ("Receitas de Comissões", "DRE_SEG_RECEITA_COMISSOES"),
    ("Equivalência Patrimonial", "DRE_EQUIVALENCIA_PATRIM"),
    ("Fluxo de Caixa Financiamento", "DFC_FCF"),
    ("Dividendos e JCP pagos (DFC)", "DFC_DIVIDENDOS_PAGOS"),
]

# Contas dos bancos cuja presença é medida nos documentos do plano BANCO (o resto sai em todos).
COBERTURAS_BANCO: list[tuple[str, str]] = [
    ("Patrimônio Líquido", "BP_PATRIMONIO_LIQUIDO"),
    ("Lucro Líquido", "DRE_LUCRO_LIQUIDO"),
    ("LAIR", "DRE_LAIR"),
    ("Receitas da Intermediação", "DRE_BANCO_RECEITA_INTERMEDIACAO"),
    ("Perdas com Crédito (PDD)", "DRE_BANCO_PDD"),
    ("Receitas de Serviços", "DRE_BANCO_RECEITA_SERVICOS"),
    ("Despesas de Pessoal", "DRE_BANCO_DESP_PESSOAL"),
    ("Despesas Administrativas", "DRE_BANCO_DESP_ADMINISTRATIVAS"),
    ("Carteira de Crédito", "BP_BANCO_CARTEIRA_CREDITO"),
    ("Depósitos", "BP_BANCO_DEPOSITOS"),
    ("Dividendos e JCP pagos (DFC)", "DFC_DIVIDENDOS_PAGOS"),
]


# Identidades contábeis conferidas a cada execução: (nome, total, parcelas). Uma queda na taxa
# de acerto costuma indicar mapeamento errado ou exceção por empresa mal cadastrada.
CHECAGENS: list[tuple[str, str, list[str], str]] = [
    # (nome, total, parcelas, plano de contas dos documentos checados)
    ("Ativo = AC + ANC",               "BP_ATIVO_TOTAL",    ["BP_ATIVO_CIRCULANTE", "BP_ATIVO_NAO_CIRCULANTE"], "GERAL"),
    ("Ativo = Passivo Total",          "BP_ATIVO_TOTAL",    ["BP_PASSIVO_TOTAL"], "GERAL"),
    ("Passivo Total = PC + PNC + PL",  "BP_PASSIVO_TOTAL",  ["BP_PASSIVO_CIRCULANTE", "BP_PASSIVO_NAO_CIRCULANTE",
                                                             "BP_PATRIMONIO_LIQUIDO"], "GERAL"),
    ("Lucro Bruto = Receita + Custos", "DRE_LUCRO_BRUTO",   ["DRE_RECEITA_LIQUIDA", "DRE_CUSTOS"], "GERAL"),
    ("EBIT = LB + Desp./Rec. Oper.",   "DRE_EBIT",          ["DRE_LUCRO_BRUTO", "DRE_DESP_REC_OPERACIONAIS"], "GERAL"),
    ("LAIR = EBIT + Res. Financeiro",  "DRE_LAIR",          ["DRE_EBIT", "DRE_RESULTADO_FIN"], "GERAL"),
    ("Res. Fin. = Receitas + Despesas", "DRE_RESULTADO_FIN", ["DRE_RECEITAS_FIN", "DRE_DESPESAS_FIN"], "GERAL"),
    ("FCO = Gerado + Variações + Outros", "DFC_FCO",        ["DFC_CAIXA_GERADO_OPER", "DFC_VARIACAO_ATIVOS_PASSIVOS",
                                                             "DFC_OUTROS_OPER"], "GERAL"),
    ("Lucro = Controladora + Não Contr.", "DRE_LUCRO_LIQUIDO", ["DRE_LUCRO_LIQ_CONTROLADORA",
                                                             "DRE_LUCRO_LIQ_NAO_CONTROLADORES"], "GERAL"),
    ("Bancos: Ativo = Passivo Total",  "BP_ATIVO_TOTAL",    ["BP_PASSIVO_TOTAL"], "BANCO"),
    ("Bancos: Lucro = Contr. + Não Contr.", "DRE_LUCRO_LIQUIDO", ["DRE_LUCRO_LIQ_CONTROLADORA",
                                                             "DRE_LUCRO_LIQ_NAO_CONTROLADORES"], "BANCO"),
    ("Seguradoras: Ativo = Passivo Total", "BP_ATIVO_TOTAL", ["BP_PASSIVO_TOTAL"], "SEGURADORA"),
    ("Seguradoras: Res. Bruto = Rec. + Desp.", "DRE_SEG_RESULTADO_BRUTO", ["DRE_SEG_RECEITAS", "DRE_SEG_DESPESAS"], "SEGURADORA"),
    ("Seguradoras: Lucro = Contr. + Não Contr.", "DRE_LUCRO_LIQUIDO", ["DRE_LUCRO_LIQ_CONTROLADORA",
                                                             "DRE_LUCRO_LIQ_NAO_CONTROLADORES"], "SEGURADORA"),
]

# Muitas empresas sem minoritários deixam 3.11.01 (atribuído aos controladores) vazia ou zerada e
# preenchem só 3.11; algumas alternam entre trimestres, o que também distorce os trimestres por
# diferença. Nesses documentos o lucro da controladora vira 3.11 − 3.11.02. A linha preenchida
# assim fica com qtd_contas_origem = 0, para ser identificável.
SQL_LUCRO_CONTROLADORA_FALTANTE = """
INSERT INTO fact_demonstrativos_padrao (
    tipo_doc, plano_contas, cnpj_cia, denom_cia, cd_cvm, dt_refer, dt_ini_exerc, dt_fim_exerc,
    versao, demonstrativo_padrao, conta_padrao_id, nome_exibicao, ordem_exibicao, vl_padrao,
    qtd_contas_origem
)
SELECT
    ll.tipo_doc, ll.plano_contas, ll.cnpj_cia, ll.denom_cia, ll.cd_cvm, ll.dt_refer,
    ll.dt_ini_exerc, ll.dt_fim_exerc, ll.versao, ll.demonstrativo_padrao,
    d.conta_padrao_id, d.nome_exibicao, d.ordem_exibicao,
    ll.vl_padrao - COALESCE(nc.vl_padrao, 0),
    0
FROM fact_demonstrativos_padrao ll
JOIN dim_conta_padrao d
  ON d.conta_padrao_id = 'DRE_LUCRO_LIQ_CONTROLADORA'
LEFT JOIN fact_demonstrativos_padrao lc
  ON lc.tipo_doc = ll.tipo_doc AND lc.cnpj_cia = ll.cnpj_cia AND lc.dt_refer = ll.dt_refer
 AND lc.dt_ini_exerc = ll.dt_ini_exerc AND lc.dt_fim_exerc = ll.dt_fim_exerc
 AND lc.conta_padrao_id = 'DRE_LUCRO_LIQ_CONTROLADORA'
LEFT JOIN fact_demonstrativos_padrao nc
  ON nc.tipo_doc = ll.tipo_doc AND nc.cnpj_cia = ll.cnpj_cia AND nc.dt_refer = ll.dt_refer
 AND nc.dt_ini_exerc = ll.dt_ini_exerc AND nc.dt_fim_exerc = ll.dt_fim_exerc
 AND nc.conta_padrao_id = 'DRE_LUCRO_LIQ_NAO_CONTROLADORES'
WHERE ll.conta_padrao_id = 'DRE_LUCRO_LIQUIDO'
  AND ll.vl_padrao <> 0
  AND COALESCE(lc.vl_padrao, 0) = 0
ON CONFLICT (tipo_doc, cnpj_cia, dt_refer, dt_ini_exerc, dt_fim_exerc, conta_padrao_id) DO UPDATE SET
    vl_padrao = excluded.vl_padrao,
    qtd_contas_origem = 0;
"""

# Contas que não vêm de código fixo em todo documento: (nome, conta medida, conta que define o
# universo de documentos). Mostra em que fração dos documentos a conta foi encontrada.
COBERTURAS: list[tuple[str, str, str]] = [
    ("CapEx (DFC, por descrição)", "DFC_CAPEX",        "DFC_FCI"),
    ("Dividendos e JCP pagos (DFC)", "DFC_DIVIDENDOS_PAGOS", "DFC_FCF"),
    ("D&A (DVA 7.04.01)",          "DVA_DEPREC_AMORT", "DRE_EBIT"),
]

# Colunas que as regras por código e por descrição entregam à etapa final da padronização.
COLUNAS_CANDIDATO: list[str] = [
    "tipo_doc", "plano_contas", "cnpj_cia", "denom_cia", "cd_cvm", "dt_refer",
    "dt_ini_exerc", "dt_fim_exerc", "versao", "demonstrativo", "cd_conta", "vl_ajustado",
]


def normalizar(texto: str | None) -> str:
    """Minúsculas, sem acentos e com espaços simples: base das regras por descrição."""
    if not texto:
        return ""
    sem_acento: str = "".join(ch for ch in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(ch))
    return " ".join(sem_acento.lower().split())


def sql_ultima_versao(tabela_origem: str) -> str:
    """CTE com as linhas limpas da tabela bruta e a maior versão de cada documento/demonstrativo."""
    return f"""
    dados_ultima_versao AS (
        SELECT
            TRIM(TIPO_DOC) AS tipo_doc,
            TRIM(CNPJ_CIA) AS cnpj_cia,
            TRIM(DENOM_CIA) AS denom_cia,
            TRIM(CD_CVM) AS cd_cvm,
            TRIM(DT_REFER) AS dt_refer,
            COALESCE(TRIM(DT_INI_EXERC), '') AS dt_ini_exerc,
            COALESCE(TRIM(DT_FIM_EXERC), '') AS dt_fim_exerc,
            TRIM(DEMONSTRATIVO) AS demonstrativo,
            TRIM(CD_CONTA) AS cd_conta,
            TRIM(DS_CONTA) AS ds_conta,
            TRIM(ST_CONTA_FIXA) AS st_conta_fixa,
            CAST(VL_AJUSTADO AS REAL) AS vl_ajustado,
            CAST(VERSAO AS INTEGER) AS versao,
            MAX(CAST(VERSAO AS INTEGER)) OVER (
                PARTITION BY TRIM(TIPO_DOC), TRIM(CNPJ_CIA), TRIM(DT_REFER), TRIM(DEMONSTRATIVO)
            ) AS max_versao
        FROM {tabela_origem}
        WHERE VL_AJUSTADO IS NOT NULL
    )"""


def gerar_sql_checagem(total: str, parcelas: list[str], plano: str) -> str:
    """Conta os períodos checados e quantos não fecham (tolerância: R$ 5 mil ou 0,5% do total).

    Entram os períodos com o total e ao menos uma parcela; parcela ausente conta como zero.
    Assim a DFC pelo método direto, que não tem as subcontas de 6.01 mapeadas, fica de fora.
    """
    contas: list[str] = [total] + parcelas
    colunas: str = ",\n            ".join(
        f"SUM(CASE WHEN conta_padrao_id = '{c}' THEN vl_padrao END) AS c{i}" for i, c in enumerate(contas)
    )
    soma_parcelas: str = " + ".join(f"COALESCE(c{i}, 0)" for i in range(1, len(contas)))
    alguma_parcela: str = " OR ".join(f"c{i} IS NOT NULL" for i in range(1, len(contas)))
    return f"""
    WITH periodos AS (
        SELECT
            {colunas}
        FROM fact_demonstrativos_padrao
        WHERE conta_padrao_id IN ({", ".join(f"'{c}'" for c in contas)})
          AND plano_contas = '{plano}'
        GROUP BY tipo_doc, cnpj_cia, dt_refer, dt_ini_exerc, dt_fim_exerc
    )
    SELECT
        COUNT(*),
        COALESCE(SUM(ABS(c0 - ({soma_parcelas})) > MAX(5000, ABS(c0) * 0.005)), 0)
    FROM periodos
    WHERE c0 IS NOT NULL AND ({alguma_parcela});
    """


SQL_COBERTURA = """
SELECT
    COUNT(*),
    SUM(EXISTS (
        SELECT 1
        FROM fact_demonstrativos_padrao f
        WHERE f.tipo_doc = u.tipo_doc
          AND f.cnpj_cia = u.cnpj_cia
          AND f.dt_refer = u.dt_refer
          AND f.conta_padrao_id = ?
    ))
FROM (
    SELECT DISTINCT tipo_doc, cnpj_cia, dt_refer
    FROM fact_demonstrativos_padrao
    WHERE conta_padrao_id = ?
) u;
"""


def gerar_sql_plano_contas(tabela_origem: str) -> str:
    """Classifica cada documento pela descrição de duas contas fixas que diferem entre os planos."""
    return f"""
    INSERT INTO plano_contas_documento (tipo_doc, cnpj_cia, dt_refer, plano_contas)
    SELECT
        tipo_doc,
        cnpj_cia,
        dt_refer,
        CASE
            WHEN ds_1_01 = 'Ativo Circulante' AND ds_3_01 LIKE 'Receita de Venda%' THEN 'GERAL'
            WHEN ds_3_01 LIKE '%Intermedia%Financeira%' OR ds_1_01 LIKE 'Caixa%' THEN 'BANCO'
            WHEN ds_3_01 LIKE '%Segurad%' OR ds_3_01 LIKE 'Receitas das Opera%' THEN 'SEGURADORA'
            ELSE 'OUTRO'
        END AS plano_contas
    FROM (
        SELECT
            TRIM(TIPO_DOC) AS tipo_doc,
            TRIM(CNPJ_CIA) AS cnpj_cia,
            TRIM(DT_REFER) AS dt_refer,
            MAX(CASE WHEN DEMONSTRATIVO = 'BPA' AND CD_CONTA = '1.01' THEN TRIM(DS_CONTA) END) AS ds_1_01,
            MAX(CASE WHEN DEMONSTRATIVO = 'DRE' AND CD_CONTA = '3.01' THEN TRIM(DS_CONTA) END) AS ds_3_01
        FROM {tabela_origem}
        GROUP BY 1, 2, 3
    );
    """


def classificar_contas_livres(conn: sqlite3.Connection, tabela_origem: str) -> None:
    """Aplica map_conta_descricao às contas livres e grava contas_livres_classificadas.

    Cada regra vale nos planos de PLANOS_REGRA_DESCRICAO (padrão: só o geral).

    Roda em Python porque a regra é uma regex sobre a descrição normalizada. Se uma conta e uma
    subconta dela casam com a mesma regra, só a mais rasa entra (a subconta já está somada nela).
    """
    regras: list[Any] = conn.execute(
        """
        SELECT regra_id, demonstrativo, cd_conta_pai, regex_incluir, regex_excluir,
               conta_padrao_id, fator_multiplicacao
        FROM map_conta_descricao
        ORDER BY regra_id
        """
    ).fetchall()
    if not regras:
        return

    filtro: LiteralString = " OR ".join("(d.demonstrativo = ? AND d.cd_conta LIKE ? || '.%')" for _ in regras)
    planos: list[str] = sorted({"GERAL"}.union(*PLANOS_REGRA_DESCRICAO.values()))
    linhas: list[Any] = conn.execute(
        f"""
        WITH {sql_ultima_versao(tabela_origem)}
        SELECT
            d.tipo_doc, p.plano_contas, d.cnpj_cia, d.denom_cia, d.cd_cvm, d.dt_refer,
            d.dt_ini_exerc, d.dt_fim_exerc, d.versao, d.demonstrativo, d.cd_conta,
            d.ds_conta, d.vl_ajustado
        FROM dados_ultima_versao d
        JOIN plano_contas_documento p
          ON p.tipo_doc = d.tipo_doc
         AND p.cnpj_cia = d.cnpj_cia
         AND p.dt_refer = d.dt_refer
        WHERE d.versao = d.max_versao
          AND d.st_conta_fixa = 'N'
          AND p.plano_contas IN ({', '.join('?' for _ in planos)})
          AND ({filtro})
        """,
        [*planos, *(valor for regra in regras for valor in (regra[1], regra[2]))],
    ).fetchall()

    compiladas: list[tuple[Any, re.Pattern[Any], re.Pattern[Any] | None]] = [
        (regra, re.compile(regra[3]), re.compile(regra[4]) if regra[4] else None)
        for regra in regras
    ]
    casadas: list[Any] = []
    for linha in linhas:
        demonstrativo, cd_conta, descricao = linha[9], linha[10], normalizar(linha[11])
        for regra, incluir, excluir in compiladas:
            if (
                linha[1] in PLANOS_REGRA_DESCRICAO.get(regra[0], {"GERAL"})
                and demonstrativo == regra[1]
                and cd_conta.startswith(regra[2] + ".")
                and incluir.search(descricao)
                and not (excluir and excluir.search(descricao))
            ):
                casadas.append((linha, regra))
                break  # a primeira regra (por regra_id) vence

    def periodo(linha: tuple) -> tuple:
        # tipo_doc, cnpj_cia, dt_refer, dt_ini_exerc, dt_fim_exerc, demonstrativo
        return linha[0], linha[2], linha[5], linha[6], linha[7], linha[9]

    codigos_casados = {(periodo(linha), regra[0], linha[10]) for linha, regra in casadas}

    def tem_ancestral_casado(linha: tuple, regra: tuple) -> bool:
        partes = linha[10].split(".")
        return any(
            (periodo(linha), regra[0], ".".join(partes[:i])) in codigos_casados
            for i in range(1, len(partes))
        )

    conn.executemany(
        """
        INSERT INTO contas_livres_classificadas (
            tipo_doc, plano_contas, cnpj_cia, denom_cia, cd_cvm, dt_refer, dt_ini_exerc,
            dt_fim_exerc, versao, demonstrativo, cd_conta, ds_conta, vl_ajustado,
            regra_id, conta_padrao_id, fator_multiplicacao
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (*linha, regra[0], regra[5], regra[6])
            for linha, regra in casadas
            if not tem_ancestral_casado(linha, regra)
        ],
    )


def nivel(cd_conta: str) -> int:
    return cd_conta.count(".") + 1


def classificar_contas_plano(conn: sqlite3.Connection, tabela_origem: str, plano: str,
                             regras_seed: list[tuple], destino: str, demonstrativos: tuple[str, ...]) -> None:
    """Aplica as regras por descrição de um plano (SEED_REGRAS_BANCO, SEED_REGRAS_SEGURADORA) às
    contas dos documentos desse plano e grava a tabela de destino (contas_*_classificadas).

    Por período (documento, datas e demonstrativo): 1) cada linha fica com a primeira regra que
    casa; 2) descendente da mesma regra sai (já está somada na mãe); 3) regra com pai só vale se a
    linha-mãe for daquela conta; 4) a linha casada mais próxima acima de cada outra, se for de
    regra que recorta, perde o valor dela (linha extra com fator −1).
    """
    linhas: list[Any] = conn.execute(
        f"""
        WITH {sql_ultima_versao(tabela_origem)}
        SELECT
            d.tipo_doc, p.plano_contas, d.cnpj_cia, d.denom_cia, d.cd_cvm, d.dt_refer,
            d.dt_ini_exerc, d.dt_fim_exerc, d.versao, d.demonstrativo, d.cd_conta,
            d.ds_conta, d.vl_ajustado
        FROM dados_ultima_versao d
        JOIN plano_contas_documento p
          ON p.tipo_doc = d.tipo_doc
         AND p.cnpj_cia = d.cnpj_cia
         AND p.dt_refer = d.dt_refer
        WHERE d.versao = d.max_versao
          AND p.plano_contas = ?
          AND d.demonstrativo IN ({', '.join('?' for _ in demonstrativos)})
        """,
        (plano, *demonstrativos),
    ).fetchall()

    regras = [
        (regra, re.compile(regra[2]), re.compile(regra[3]) if regra[3] else None)
        for regra in regras_seed
    ]
    por_periodo: dict[tuple, dict[str, tuple]] = {}
    for linha in linhas:
        demonstrativo, cd_conta, descricao = linha[9], linha[10], normalizar(linha[11])
        for regra, incluir, excluir in regras:
            if (
                demonstrativo == regra[1]
                and regra[5] <= nivel(cd_conta) <= regra[6]
                and incluir.search(descricao)
                and not (excluir and excluir.search(descricao))
            ):
                periodo = (linha[0], linha[2], linha[5], linha[6], linha[7], demonstrativo)
                por_periodo.setdefault(periodo, {})[cd_conta] = (linha, regra)
                break

    def ancestrais(cd_conta: str) -> list[str]:
        """Do pai até a raiz: '3.04.04.05' -> ['3.04.04', '3.04', '3']."""
        partes = cd_conta.split(".")
        return [".".join(partes[:i]) for i in range(len(partes) - 1, 0, -1)]

    saida: list[tuple] = []
    for casadas in por_periodo.values():
        # 2) Descendente da mesma regra sai.
        casadas = {
            cd: (linha, regra) for cd, (linha, regra) in casadas.items()
            if not any(casadas.get(a, (None, (None,)))[1][0] == regra[0] for a in ancestrais(cd))
        }
        # 3) Regra com pai: a linha-mãe precisa estar casada com a conta exigida.
        casadas = {
            cd: (linha, regra) for cd, (linha, regra) in casadas.items()
            if regra[7] is None or (ancestrais(cd)[:1] and ancestrais(cd)[0] in casadas
                                    and casadas[ancestrais(cd)[0]][1][4] == regra[7])
        }
        for cd, (linha, regra) in casadas.items():
            saida.append((*linha, regra[0], regra[4], 1.0))
            # 4) Recorte na linha casada mais próxima acima, se a regra dela recorta.
            mae = next((a for a in ancestrais(cd) if a in casadas), None)
            if mae is not None:
                regra_mae = casadas[mae][1]
                if regra_mae[8] and regra_mae[4] != regra[4]:
                    saida.append((*linha, regra_mae[0] + "_RECORTE", regra_mae[4], -1.0))

    conn.executemany(
        f"""
        INSERT INTO {destino} (
            tipo_doc, plano_contas, cnpj_cia, denom_cia, cd_cvm, dt_refer, dt_ini_exerc,
            dt_fim_exerc, versao, demonstrativo, cd_conta, ds_conta, vl_ajustado,
            regra_id, conta_padrao_id, fator_multiplicacao
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        saida,
    )


def gerar_sql_padronizacao(tabela_origem: str) -> str:
    colunas_b: str = ", ".join(f"b.{c}" for c in COLUNAS_CANDIDATO)
    colunas_l: str = ", ".join(f"l.{c}" for c in COLUNAS_CANDIDATO)
    return f"""
    WITH {sql_ultima_versao(tabela_origem)},
    base_filtrada AS (
        SELECT d.*, p.plano_contas
        FROM dados_ultima_versao d
        JOIN plano_contas_documento p
          ON p.tipo_doc = d.tipo_doc
         AND p.cnpj_cia = d.cnpj_cia
         AND p.dt_refer = d.dt_refer
        WHERE d.versao = d.max_versao
    ),
    candidatos AS (
        -- Regras por código: exceção da própria empresa (ordem 0) ou regra global (ordem 2),
        -- que só vale no plano geral.
        SELECT
            {colunas_b},
            m.conta_padrao_id,
            m.fator_multiplicacao,
            CASE WHEN m.cnpj_cia IS NOT NULL THEN 0 ELSE 2 END AS ordem_regra,
            m.prioridade,
            m.map_id AS id_regra
        FROM base_filtrada b
        JOIN map_conta_cvm m
          ON m.demonstrativo = b.demonstrativo
         AND m.cd_conta = b.cd_conta
         AND (m.cnpj_cia = b.cnpj_cia OR (m.cnpj_cia IS NULL AND b.plano_contas = 'GERAL'))

        UNION ALL

        -- Regras por descrição (ordem 1): contas livres já classificadas em Python.
        SELECT
            {colunas_l},
            l.conta_padrao_id,
            l.fator_multiplicacao,
            1 AS ordem_regra,
            100 AS prioridade,
            0 AS id_regra
        FROM contas_livres_classificadas l

        UNION ALL

        -- Bancos e seguradoras (ordem 1): contas e recortes já classificados em Python
        -- (SEED_REGRAS_BANCO, SEED_REGRAS_SEGURADORA).
        SELECT
            {colunas_l},
            l.conta_padrao_id,
            l.fator_multiplicacao,
            1 AS ordem_regra,
            100 AS prioridade,
            0 AS id_regra
        FROM contas_banco_classificadas l

        UNION ALL

        SELECT
            {colunas_l},
            l.conta_padrao_id,
            l.fator_multiplicacao,
            1 AS ordem_regra,
            100 AS prioridade,
            0 AS id_regra
        FROM contas_seguradora_classificadas l
    ),
    -- Uma conta de origem pode alimentar várias contas padronizadas (ex.: 2.01.04.03 entra
    -- com +1 em Arrendamentos e −1 em Empréstimos e Debêntures). Para cada par conta de
    -- origem × conta padronizada vale só a regra mais específica.
    candidatos_numerados AS (
        SELECT
            c.*,
            ROW_NUMBER() OVER (
                PARTITION BY tipo_doc, cnpj_cia, dt_refer, dt_ini_exerc, dt_fim_exerc, demonstrativo,
                             cd_conta, conta_padrao_id
                ORDER BY ordem_regra, prioridade, id_regra
            ) AS rn
        FROM candidatos c
    ),
    contas_resolvidas AS (
        SELECT
            c.tipo_doc,
            c.plano_contas,
            c.cnpj_cia,
            c.denom_cia,
            c.cd_cvm,
            c.dt_refer,
            c.dt_ini_exerc,
            c.dt_fim_exerc,
            c.versao,
            d.demonstrativo AS demonstrativo_padrao,
            d.conta_padrao_id,
            d.nome_exibicao,
            d.ordem_exibicao,
            (c.vl_ajustado * c.fator_multiplicacao * d.fator_natureza) AS vl_item,
            c.cd_conta
        FROM candidatos_numerados c
        JOIN dim_conta_padrao d
          ON d.conta_padrao_id = c.conta_padrao_id
        WHERE c.rn = 1
    )
    INSERT INTO fact_demonstrativos_padrao (
        tipo_doc,
        plano_contas,
        cnpj_cia,
        denom_cia,
        cd_cvm,
        dt_refer,
        dt_ini_exerc,
        dt_fim_exerc,
        versao,
        demonstrativo_padrao,
        conta_padrao_id,
        nome_exibicao,
        ordem_exibicao,
        vl_padrao,
        qtd_contas_origem
    )
    SELECT
        tipo_doc,
        MAX(plano_contas) AS plano_contas,
        cnpj_cia,
        MAX(denom_cia) AS denom_cia,
        MAX(cd_cvm) AS cd_cvm,
        dt_refer,
        dt_ini_exerc,
        dt_fim_exerc,
        MAX(versao) AS versao,
        demonstrativo_padrao,
        conta_padrao_id,
        MAX(nome_exibicao) AS nome_exibicao,
        MAX(ordem_exibicao) AS ordem_exibicao,
        SUM(vl_item) AS vl_padrao,
        COUNT(DISTINCT cd_conta) AS qtd_contas_origem
    FROM contas_resolvidas
    GROUP BY
        tipo_doc,
        cnpj_cia,
        dt_refer,
        dt_ini_exerc,
        dt_fim_exerc,
        demonstrativo_padrao,
        conta_padrao_id;
    """


def gerar_sql_nao_mapeadas(tabela_origem: str) -> str:
    return f"""
    WITH {sql_ultima_versao(tabela_origem)},
    nao_mapeadas AS (
        SELECT a.cnpj_cia, a.demonstrativo, a.cd_conta, a.ds_conta
        FROM dados_ultima_versao a
        -- Regras globais só valem no plano geral, então só ele entra no relatório.
        JOIN plano_contas_documento p
          ON p.tipo_doc = a.tipo_doc
         AND p.cnpj_cia = a.cnpj_cia
         AND p.dt_refer = a.dt_refer
         AND p.plano_contas = 'GERAL'
        WHERE a.versao = a.max_versao
          -- Só contas do plano padrão da CVM: as livres ('N') têm código e significado por empresa.
          AND a.st_conta_fixa = 'S'
          AND LENGTH(a.cd_conta) <= 7
          AND NOT EXISTS (
              SELECT 1
              FROM map_conta_cvm m
              WHERE m.demonstrativo = a.demonstrativo
                AND m.cd_conta = a.cd_conta
                AND (m.cnpj_cia IS NULL OR m.cnpj_cia = a.cnpj_cia)
          )
    ),
    descricao_mais_comum AS (
        SELECT
            demonstrativo,
            cd_conta,
            ds_conta,
            ROW_NUMBER() OVER (
                PARTITION BY demonstrativo, cd_conta
                ORDER BY COUNT(*) DESC, ds_conta
            ) AS rn
        FROM nao_mapeadas
        GROUP BY demonstrativo, cd_conta, ds_conta
    )
    SELECT
        n.demonstrativo,
        n.cd_conta,
        d.ds_conta,
        COUNT(DISTINCT n.cnpj_cia) AS qtd_empresas
    FROM nao_mapeadas n
    JOIN descricao_mais_comum d
      ON d.demonstrativo = n.demonstrativo
     AND d.cd_conta = n.cd_conta
     AND d.rn = 1
    GROUP BY n.demonstrativo, n.cd_conta, d.ds_conta
    ORDER BY qtd_empresas DESC, n.demonstrativo, n.cd_conta
    LIMIT 25;
    """


def main() -> None:
    if not DB_PATH.exists():
        raise FileNotFoundError(f"Banco SQLite não encontrado em: {DB_PATH.resolve()}")

    # autocommit=False: tudo, inclusive DROP/CREATE das derivadas, roda numa única transação.
    # Se algo falhar, o bloco faz rollback e o banco fica como estava.
    with sqlite3.connect(DB_PATH, autocommit=False) as conn:
        conn.executescript(DDL_SQL)
        conn.executescript(DDL_DERIVADAS)
        for tabela in TABELAS_CONTAS_PLANO:
            conn.executescript(DDL_CONTAS_PLANO.format(tabela=tabela))

        # Catálogo: upsert (alterações nas seeds valem na próxima execução; contas cadastradas
        # direto no banco são preservadas, porque exceções por empresa podem apontar para elas).
        conn.executemany(
            """
            INSERT INTO dim_conta_padrao
                (conta_padrao_id, demonstrativo, grupo, nome_exibicao, ordem_exibicao, fator_natureza)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (conta_padrao_id) DO UPDATE SET
                demonstrativo  = excluded.demonstrativo,
                grupo          = excluded.grupo,
                nome_exibicao  = excluded.nome_exibicao,
                ordem_exibicao = excluded.ordem_exibicao,
                fator_natureza = excluded.fator_natureza
            """,
            SEED_CONTAS_PADRAO,
        )

        # Regras globais e por descrição: o código é a fonte. São sincronizadas a cada execução,
        # então remover uma regra das seeds remove do banco. Exceções por empresa (cnpj_cia
        # preenchido) ficam no banco e são preservadas; se vierem das seeds, entram por upsert.
        conn.execute("DELETE FROM map_conta_cvm WHERE cnpj_cia IS NULL")
        conn.executemany(
            """
            INSERT INTO map_conta_cvm
                (cnpj_cia, demonstrativo, cd_conta, conta_padrao_id, fator_multiplicacao, prioridade)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (COALESCE(cnpj_cia, ''), demonstrativo, cd_conta, conta_padrao_id) DO UPDATE SET
                fator_multiplicacao = excluded.fator_multiplicacao,
                prioridade          = excluded.prioridade
            """,
            SEED_MAPEAMENTO,
        )

        conn.execute("DELETE FROM map_conta_descricao")
        conn.executemany(
            """
            INSERT INTO map_conta_descricao
                (regra_id, demonstrativo, cd_conta_pai, regex_incluir, regex_excluir,
                 conta_padrao_id, fator_multiplicacao)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            SEED_REGRAS_DESCRICAO,
        )

        conn.execute(gerar_sql_plano_contas(TABELA_ORIGEM))
        classificar_contas_livres(conn, TABELA_ORIGEM)
        classificar_contas_plano(conn, TABELA_ORIGEM, "BANCO", SEED_REGRAS_BANCO,
                                 "contas_banco_classificadas", ("BPA", "BPP", "DRE"))
        classificar_contas_plano(conn, TABELA_ORIGEM, "SEGURADORA", SEED_REGRAS_SEGURADORA,
                                 "contas_seguradora_classificadas", ("BPA", "BPP", "DRE", "DFC_MI", "DFC_MD"))
        conn.execute(gerar_sql_padronizacao(TABELA_ORIGEM))
        lucro_controladora_preenchido = conn.execute(SQL_LUCRO_CONTROLADORA_FALTANTE).rowcount

        total_padrao = conn.execute(
            "SELECT COUNT(*) FROM fact_demonstrativos_padrao"
        ).fetchone()[0]
        planos: list[Any] = conn.execute(
            """
            SELECT plano_contas, COUNT(*), COUNT(DISTINCT cnpj_cia)
            FROM plano_contas_documento
            GROUP BY plano_contas
            ORDER BY COUNT(*) DESC
            """
        ).fetchall()
        livres: list[Any] = conn.execute(
            """
            SELECT regra_id, COUNT(*), COUNT(DISTINCT cnpj_cia)
            FROM contas_livres_classificadas
            GROUP BY regra_id
            ORDER BY regra_id
            """
        ).fetchall()
        coberturas: list[tuple[str, *tuple[Any, ...]]] = [
            (nome, *conn.execute(SQL_COBERTURA, (conta, universo)).fetchone())
            for nome, conta, universo in COBERTURAS
        ]
        checagens: list[tuple[str, *tuple[Any, ...]]] = [
            (nome, *conn.execute(gerar_sql_checagem(total, parcelas, plano)).fetchone())
            for nome, total, parcelas, plano in CHECAGENS
        ]
        nao_mapeadas: list[Any] = conn.execute(gerar_sql_nao_mapeadas(TABELA_ORIGEM)).fetchall()
        def cobertura_plano(plano: str, contas: list[tuple[str, str]]) -> tuple[int, list[tuple[str, int]]]:
            docs: int = conn.execute(
                "SELECT COUNT(*) FROM plano_contas_documento WHERE plano_contas = ?", (plano,)
            ).fetchone()[0]
            return docs, [
                (nome, conn.execute(
                    """
                    SELECT COUNT(DISTINCT tipo_doc || cnpj_cia || dt_refer)
                    FROM fact_demonstrativos_padrao
                    WHERE plano_contas = ? AND conta_padrao_id = ? AND vl_padrao <> 0
                    """,
                    (plano, conta),
                ).fetchone()[0])
                for nome, conta in contas
            ]

        docs_banco, coberturas_banco = cobertura_plano("BANCO", COBERTURAS_BANCO)
        docs_seguradora, coberturas_seguradora = cobertura_plano("SEGURADORA", COBERTURAS_SEGURADORA)
        recortes: list[Any] = conn.execute(
            """
            SELECT regra_id, COUNT(*), COUNT(DISTINCT cnpj_cia)
            FROM contas_banco_classificadas
            WHERE regra_id LIKE '%_RECORTE'
            GROUP BY regra_id
            ORDER BY regra_id
            """
        ).fetchall()
        conn.commit()

    print(f"Padronização concluída. Linhas em fact_demonstrativos_padrao: {total_padrao}")
    print(f"Lucro da controladora preenchido com 3.11 − 3.11.02 (3.11.01 vazia ou zerada): "
          f"{lucro_controladora_preenchido} documentos")
    print("\nDocumentos por plano de contas (regras globais só se aplicam ao GERAL):")
    for plano, qtd_docs, qtd_cias in planos:
        print(f"  {plano:<10} | {qtd_docs:>5} documentos | {qtd_cias:>4} empresas")
    print("\nContas livres classificadas por descrição (detalhe em contas_livres_classificadas):")
    for regra_id, qtd_linhas, qtd_cias in livres:
        print(f"  {regra_id:<16} | {qtd_linhas:>6} linhas | {qtd_cias:>4} empresas")
    print("\nCobertura de contas sem código fixo em todo documento:")
    for nome, universo, encontrados in coberturas:
        taxa: float | Any = (encontrados or 0) / universo if universo else 0.0
        print(f"  {nome:<34} | {taxa:7.2%} dos {universo:>5} documentos")
    print(f"\nBancos: contas encontradas nos {docs_banco} documentos do plano BANCO (por descrição, SEED_REGRAS_BANCO):")
    for nome, encontrados in coberturas_banco:
        taxa = encontrados / docs_banco if docs_banco else 0.0
        print(f"  {nome:<34} | {taxa:7.2%} dos documentos")
    if recortes:
        print("  Recortes (conta de outra regra lançada dentro da linha; sai dela):")
        for regra_id, qtd_linhas, qtd_cias in recortes:
            print(f"    {regra_id:<38} | {qtd_linhas:>5} linhas | {qtd_cias:>3} empresas")
    print(f"\nSeguradoras: contas encontradas nos {docs_seguradora} documentos do plano SEGURADORA "
          f"(por descrição, SEED_REGRAS_SEGURADORA):")
    for nome, encontrados in coberturas_seguradora:
        taxa = encontrados / docs_seguradora if docs_seguradora else 0.0
        print(f"  {nome:<34} | {taxa:7.2%} dos documentos")
    print("\nChecagens de consistência (tolerância: R$ 5 mil ou 0,5% do total):")
    for nome, qtd, falhas in checagens:
        taxa = (qtd - falhas) / qtd if qtd else 0.0
        print(f"  {nome:<34} | {taxa:7.2%} fecham | {falhas:>4} de {qtd:>5} períodos não fecham")
    if nao_mapeadas:
        print("\nTop contas fixas do plano CVM (níveis 1-3) ainda não mapeadas, por nº de empresas:")
        for demo, cd, desc, qtd in nao_mapeadas:
            print(f"  [{demo:<6}] {cd:<8} | {qtd:>4} empresas | {desc}")
    else:
        print("\nNenhuma conta fixa de até 3 níveis ficou sem mapeamento.")


if __name__ == "__main__":
    main()
