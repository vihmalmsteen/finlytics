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


# Os valores mantêm o sinal da CVM (fator_natureza = 1): custos e despesas vêm negativos,
# então as linhas somam como na DRE (Lucro Bruto = Receita + Custos). Nos índices que usam
# custo ou despesa como base (ex.: prazo médio de estocagem), usar o valor absoluto.
# O mesmo vale para CapEx (saída de caixa, negativo) e D&A da DVA (retenção, negativo).
SEED_CONTAS_PADRAO = [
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
    # DFC
    ("DFC_FCO",                    "DFC", "Fluxo Caixa",        "Fluxo de Caixa Operacional",          10, 1.0),
    ("DFC_CAIXA_GERADO_OPER",      "DFC", "Fluxo Caixa",        "Caixa Gerado nas Operações",          20, 1.0),
    ("DFC_VARIACAO_ATIVOS_PASSIVOS", "DFC", "Fluxo Caixa",      "Variações nos Ativos e Passivos",     30, 1.0),
    ("DFC_OUTROS_OPER",            "DFC", "Fluxo Caixa",        "Outros (Operacional)",                40, 1.0),
    ("DFC_FCI",                    "DFC", "Fluxo Caixa",        "Fluxo de Caixa Investimento",         50, 1.0),
    ("DFC_CAPEX",                  "DFC", "Fluxo Caixa",        "CapEx (Imobilizado e Intangível)",    55, 1.0),
    ("DFC_FCF",                    "DFC", "Fluxo Caixa",        "Fluxo de Caixa Financiamento",        60, 1.0),
    ("DFC_VARIACAO_CAIXA",         "DFC", "Fluxo Caixa",        "Aumento (Redução) de Caixa",          70, 1.0),
    # DVA
    ("DVA_DEPREC_AMORT",           "DVA", "Valor Adicionado",   "Depreciação, Amortização e Exaustão", 10, 1.0),
]


# Regras globais (cnpj_cia = None) do plano de contas geral da CVM, conferidas nos dados:
# todas são contas fixas (ST_CONTA_FIXA = 'S') com a mesma descrição em ~100% dos documentos.
SEED_MAPEAMENTO = [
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
CAPEX_INCLUIR = r"imobilizad|intangive|propriedades? (?:para|de) investimento|ativos? biologic|ativo fixo"
CAPEX_EXCLUIR = r"vend|alienac|baixa|recebid|recebiment|resgate|dividend|ganho|reembols|indeniza|sinistro"
ARRENDAMENTO_INCLUIR = r"arrendamento|direitos? de uso|ifrs ?16|cpc ?06|leasing"

SEED_REGRAS_DESCRICAO = [
    # (regra_id, demonstrativo, cd_conta_pai, regex_incluir, regex_excluir, conta_padrao_id, fator)
    ("ARRENDAMENTO_CP", "BPP",    "2.01.05", ARRENDAMENTO_INCLUIR, None,          "BP_ARRENDAMENTOS_CP", 1.0),
    ("ARRENDAMENTO_LP", "BPP",    "2.02.02", ARRENDAMENTO_INCLUIR, None,          "BP_ARRENDAMENTOS_LP", 1.0),
    ("CAPEX_DFC_MD",    "DFC_MD", "6.02",    CAPEX_INCLUIR,        CAPEX_EXCLUIR, "DFC_CAPEX",           1.0),
    ("CAPEX_DFC_MI",    "DFC_MI", "6.02",    CAPEX_INCLUIR,        CAPEX_EXCLUIR, "DFC_CAPEX",           1.0),
    ("CAMBIAL_DESP_FIN", "DRE",   "3.06.02", r"cambia",            None,          "DRE_DESPESAS_FIN_EX_CAMBIAL", -1.0),
]


# Identidades contábeis conferidas a cada execução: (nome, total, parcelas). Uma queda na taxa
# de acerto costuma indicar mapeamento errado ou exceção por empresa mal cadastrada.
CHECAGENS = [
    ("Ativo = AC + ANC",               "BP_ATIVO_TOTAL",    ["BP_ATIVO_CIRCULANTE", "BP_ATIVO_NAO_CIRCULANTE"]),
    ("Ativo = Passivo Total",          "BP_ATIVO_TOTAL",    ["BP_PASSIVO_TOTAL"]),
    ("Passivo Total = PC + PNC + PL",  "BP_PASSIVO_TOTAL",  ["BP_PASSIVO_CIRCULANTE", "BP_PASSIVO_NAO_CIRCULANTE",
                                                             "BP_PATRIMONIO_LIQUIDO"]),
    ("Lucro Bruto = Receita + Custos", "DRE_LUCRO_BRUTO",   ["DRE_RECEITA_LIQUIDA", "DRE_CUSTOS"]),
    ("EBIT = LB + Desp./Rec. Oper.",   "DRE_EBIT",          ["DRE_LUCRO_BRUTO", "DRE_DESP_REC_OPERACIONAIS"]),
    ("LAIR = EBIT + Res. Financeiro",  "DRE_LAIR",          ["DRE_EBIT", "DRE_RESULTADO_FIN"]),
    ("Res. Fin. = Receitas + Despesas", "DRE_RESULTADO_FIN", ["DRE_RECEITAS_FIN", "DRE_DESPESAS_FIN"]),
    ("FCO = Gerado + Variações + Outros", "DFC_FCO",        ["DFC_CAIXA_GERADO_OPER", "DFC_VARIACAO_ATIVOS_PASSIVOS",
                                                             "DFC_OUTROS_OPER"]),
]

# Contas que não vêm de código fixo em todo documento: (nome, conta medida, conta que define o
# universo de documentos). Mostra em que fração dos documentos a conta foi encontrada.
COBERTURAS = [
    ("CapEx (DFC, por descrição)", "DFC_CAPEX",        "DFC_FCI"),
    ("D&A (DVA 7.04.01)",          "DVA_DEPREC_AMORT", "DRE_EBIT"),
]

# Colunas que as regras por código e por descrição entregam à etapa final da padronização.
COLUNAS_CANDIDATO = [
    "tipo_doc", "plano_contas", "cnpj_cia", "denom_cia", "cd_cvm", "dt_refer",
    "dt_ini_exerc", "dt_fim_exerc", "versao", "demonstrativo", "cd_conta", "vl_ajustado",
]


def normalizar(texto: str | None) -> str:
    """Minúsculas, sem acentos e com espaços simples: base das regras por descrição."""
    if not texto:
        return ""
    sem_acento = "".join(ch for ch in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(ch))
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


def gerar_sql_checagem(total: str, parcelas: list[str]) -> str:
    """Conta os períodos checados e quantos não fecham (tolerância: R$ 5 mil ou 0,5% do total).

    Entram os períodos com o total e ao menos uma parcela; parcela ausente conta como zero.
    Assim a DFC pelo método direto, que não tem as subcontas de 6.01 mapeadas, fica de fora.
    """
    contas = [total] + parcelas
    colunas = ",\n            ".join(
        f"SUM(CASE WHEN conta_padrao_id = '{c}' THEN vl_padrao END) AS c{i}" for i, c in enumerate(contas)
    )
    soma_parcelas = " + ".join(f"COALESCE(c{i}, 0)" for i in range(1, len(contas)))
    alguma_parcela = " OR ".join(f"c{i} IS NOT NULL" for i in range(1, len(contas)))
    return f"""
    WITH periodos AS (
        SELECT
            {colunas}
        FROM fact_demonstrativos_padrao
        WHERE conta_padrao_id IN ({", ".join(f"'{c}'" for c in contas)})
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
    """Aplica map_conta_descricao às contas livres do plano geral e grava contas_livres_classificadas.

    Roda em Python porque a regra é uma regex sobre a descrição normalizada. Se uma conta e uma
    subconta dela casam com a mesma regra, só a mais rasa entra (a subconta já está somada nela).
    """
    regras = conn.execute(
        """
        SELECT regra_id, demonstrativo, cd_conta_pai, regex_incluir, regex_excluir,
               conta_padrao_id, fator_multiplicacao
        FROM map_conta_descricao
        ORDER BY regra_id
        """
    ).fetchall()
    if not regras:
        return

    filtro = " OR ".join("(d.demonstrativo = ? AND d.cd_conta LIKE ? || '.%')" for _ in regras)
    linhas = conn.execute(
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
          AND p.plano_contas = 'GERAL'
          AND ({filtro})
        """,
        [valor for regra in regras for valor in (regra[1], regra[2])],
    ).fetchall()

    compiladas = [
        (regra, re.compile(regra[3]), re.compile(regra[4]) if regra[4] else None)
        for regra in regras
    ]
    casadas = []
    for linha in linhas:
        demonstrativo, cd_conta, descricao = linha[9], linha[10], normalizar(linha[11])
        for regra, incluir, excluir in compiladas:
            if (
                demonstrativo == regra[1]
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


def gerar_sql_padronizacao(tabela_origem: str) -> str:
    colunas_b = ", ".join(f"b.{c}" for c in COLUNAS_CANDIDATO)
    colunas_l = ", ".join(f"l.{c}" for c in COLUNAS_CANDIDATO)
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
        conn.execute(gerar_sql_padronizacao(TABELA_ORIGEM))

        total_padrao = conn.execute(
            "SELECT COUNT(*) FROM fact_demonstrativos_padrao"
        ).fetchone()[0]
        planos = conn.execute(
            """
            SELECT plano_contas, COUNT(*), COUNT(DISTINCT cnpj_cia)
            FROM plano_contas_documento
            GROUP BY plano_contas
            ORDER BY COUNT(*) DESC
            """
        ).fetchall()
        livres = conn.execute(
            """
            SELECT regra_id, COUNT(*), COUNT(DISTINCT cnpj_cia)
            FROM contas_livres_classificadas
            GROUP BY regra_id
            ORDER BY regra_id
            """
        ).fetchall()
        coberturas = [
            (nome, *conn.execute(SQL_COBERTURA, (conta, universo)).fetchone())
            for nome, conta, universo in COBERTURAS
        ]
        checagens = [
            (nome, *conn.execute(gerar_sql_checagem(total, parcelas)).fetchone())
            for nome, total, parcelas in CHECAGENS
        ]
        nao_mapeadas = conn.execute(gerar_sql_nao_mapeadas(TABELA_ORIGEM)).fetchall()
        conn.commit()

    print(f"Padronização concluída. Linhas em fact_demonstrativos_padrao: {total_padrao}")
    print("\nDocumentos por plano de contas (regras globais só se aplicam ao GERAL):")
    for plano, qtd_docs, qtd_cias in planos:
        print(f"  {plano:<10} | {qtd_docs:>5} documentos | {qtd_cias:>4} empresas")
    print("\nContas livres classificadas por descrição (detalhe em contas_livres_classificadas):")
    for regra_id, qtd_linhas, qtd_cias in livres:
        print(f"  {regra_id:<16} | {qtd_linhas:>6} linhas | {qtd_cias:>4} empresas")
    print("\nCobertura de contas sem código fixo em todo documento:")
    for nome, universo, encontrados in coberturas:
        taxa = (encontrados or 0) / universo if universo else 0.0
        print(f"  {nome:<34} | {taxa:7.2%} dos {universo:>5} documentos")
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
