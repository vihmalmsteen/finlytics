"""Calcula os índices financeiros a partir de fact_trimestral (gerada por 3_trimestres_ttm.py).

Grava fact_indicadores, uma linha por empresa x fim de trimestre x indicador, e dim_indicador,
com grupo, nome, unidade e fórmula de cada indicador.

Base de cálculo:
- Índices só de balanço (liquidez, estrutura): saldo na data.
- Índices que combinam fluxo e saldo (ROE, ROA, giro, prazos médios): fluxo dos últimos 12
  meses (TTM) sobre o saldo médio (média entre o saldo na data e o de um ano antes).
- Denominador zero ou negativo deixa o índice nulo (ex.: ROE com PL negativo, Dívida
  Líquida/EBITDA com EBITDA negativo), em vez de um número sem interpretação.

Unidades: 'x' (vezes), '%' (guardado como fração: 0,25 = 25%) e 'dias'.

Uso:
    python 4_indicadores.py
"""
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

DB_PATH = Path("demonstrativos_cvm.db")
DIAS_ANO = 365
# ROIC usa a alíquota nominal de IR + CSLL sobre o EBIT (premissa simplificadora).
ALIQUOTA_IR_NOMINAL = 0.34
# Contas de saldo (posição em data); as demais são fluxos com TTM.
PREFIXOS_SALDO = ("BP_", "DER_DIVIDA")


class Bases:
    """Valores alinhados por empresa x data: saldo na data, saldo médio de 12 meses e TTM."""

    def __init__(self, saldo: pd.DataFrame, medio: pd.DataFrame, ttm: pd.DataFrame):
        indice = saldo.index.union(ttm.index)
        self._saldo, self._medio, self._ttm = (f.reindex(indice) for f in (saldo, medio, ttm))
        self.indice = indice

    @staticmethod
    def _coluna(frame: pd.DataFrame, conta: str) -> pd.Series:
        return frame[conta] if conta in frame else pd.Series(np.nan, index=frame.index)

    def s(self, conta: str) -> pd.Series:
        return self._coluna(self._saldo, conta)

    def m(self, conta: str) -> pd.Series:
        return self._coluna(self._medio, conta)

    def t(self, conta: str) -> pd.Series:
        return self._coluna(self._ttm, conta)


def razao(numerador: pd.Series, denominador: pd.Series) -> pd.Series:
    """Divisão que só aceita denominador positivo."""
    return numerador / denominador.where(denominador > 0)


def pl_controladores(serie_pl: pd.Series, serie_nao_controladores: pd.Series) -> pd.Series:
    return serie_pl - serie_nao_controladores.fillna(0)


def prazo_recebimento(b: Bases) -> pd.Series:
    return razao(b.m("BP_CONTAS_RECEBER_CP"), b.t("DRE_RECEITA_LIQUIDA")) * DIAS_ANO


def prazo_estocagem(b: Bases) -> pd.Series:
    return razao(b.m("BP_ESTOQUES"), b.t("DRE_CUSTOS").abs()) * DIAS_ANO


def prazo_pagamento(b: Bases) -> pd.Series:
    # Aproximação usual: compras ≈ custo dos produtos vendidos (as compras não são publicadas).
    return razao(b.m("BP_FORNECEDORES"), b.t("DRE_CUSTOS").abs()) * DIAS_ANO


def passivo_exigivel(b: Bases) -> pd.Series:
    return b.s("BP_PASSIVO_CIRCULANTE") + b.s("BP_PASSIVO_NAO_CIRCULANTE")


# (id, grupo, nome, unidade, fórmula, cálculo). A ordem da lista é a ordem de exibição.
INDICADORES = [
    # Liquidez (saldo na data)
    ("LIQ_CORRENTE", "Liquidez", "Liquidez Corrente", "x",
     "Ativo Circulante / Passivo Circulante",
     lambda b: razao(b.s("BP_ATIVO_CIRCULANTE"), b.s("BP_PASSIVO_CIRCULANTE"))),
    ("LIQ_SECA", "Liquidez", "Liquidez Seca", "x",
     "(Ativo Circulante − Estoques) / Passivo Circulante",
     lambda b: razao(b.s("BP_ATIVO_CIRCULANTE") - b.s("BP_ESTOQUES").fillna(0), b.s("BP_PASSIVO_CIRCULANTE"))),
    ("LIQ_IMEDIATA", "Liquidez", "Liquidez Imediata", "x",
     "(Caixa + Aplicações Financeiras CP) / Passivo Circulante",
     lambda b: razao(b.s("BP_CAIXA_EQUIV") + b.s("BP_APLICACOES_FIN_CP").fillna(0), b.s("BP_PASSIVO_CIRCULANTE"))),
    ("LIQ_GERAL", "Liquidez", "Liquidez Geral", "x",
     "(Ativo Circulante + Realizável LP) / (Passivo Circulante + Passivo Não Circulante)",
     lambda b: razao(b.s("BP_ATIVO_CIRCULANTE") + b.s("BP_REALIZAVEL_LP").fillna(0), passivo_exigivel(b))),

    # Estrutura de capital
    ("EST_ENDIVIDAMENTO_GERAL", "Estrutura de Capital", "Endividamento Geral", "%",
     "(Passivo Circulante + Passivo Não Circulante) / Ativo Total",
     lambda b: razao(passivo_exigivel(b), b.s("BP_ATIVO_TOTAL"))),
    ("EST_CAPITAL_TERCEIROS_PL", "Estrutura de Capital", "Capital de Terceiros / PL", "x",
     "(Passivo Circulante + Passivo Não Circulante) / Patrimônio Líquido",
     lambda b: razao(passivo_exigivel(b), b.s("BP_PATRIMONIO_LIQUIDO"))),
    ("EST_COMPOSICAO_ENDIV", "Estrutura de Capital", "Composição do Endividamento", "%",
     "Passivo Circulante / (Passivo Circulante + Passivo Não Circulante)",
     lambda b: razao(b.s("BP_PASSIVO_CIRCULANTE"), passivo_exigivel(b))),
    ("EST_IMOBILIZACAO_PL", "Estrutura de Capital", "Imobilização do PL", "%",
     "(Investimentos + Imobilizado + Intangível) / Patrimônio Líquido",
     lambda b: razao(b.s("BP_INVESTIMENTOS").fillna(0) + b.s("BP_IMOBILIZADO").fillna(0)
                     + b.s("BP_INTANGIVEL").fillna(0), b.s("BP_PATRIMONIO_LIQUIDO"))),
    ("EST_DIV_LIQ_PL", "Estrutura de Capital", "Dívida Líquida / PL", "x",
     "Dívida Líquida / Patrimônio Líquido",
     lambda b: razao(b.s("DER_DIVIDA_LIQUIDA"), b.s("BP_PATRIMONIO_LIQUIDO"))),
    ("EST_DIV_LIQ_EBITDA", "Estrutura de Capital", "Dívida Líquida / EBITDA", "x",
     "Dívida Líquida / EBITDA TTM",
     lambda b: razao(b.s("DER_DIVIDA_LIQUIDA"), b.t("DER_EBITDA"))),
    ("EST_DIV_LIQ_EBITDA_C_ARREND", "Estrutura de Capital", "Dívida Líquida c/ Arrend. / EBITDA", "x",
     "Dívida Líquida com Arrendamentos / EBITDA TTM",
     lambda b: razao(b.s("DER_DIVIDA_LIQUIDA_C_ARREND"), b.t("DER_EBITDA"))),
    # Sem a variação cambial, que algumas empresas lançam dentro das despesas financeiras
    # (às vezes como ganho) e que não é custo da dívida.
    ("EST_COBERTURA_JUROS", "Estrutura de Capital", "Cobertura de Juros", "x",
     "EBIT TTM / |Despesas Financeiras ex-variação cambial TTM|",
     lambda b: razao(b.t("DRE_EBIT"), b.t("DRE_DESPESAS_FIN_EX_CAMBIAL").abs())),

    # Rentabilidade e lucratividade (fluxo TTM; retorno sobre saldo médio)
    ("RENT_MARGEM_BRUTA", "Rentabilidade e Lucratividade", "Margem Bruta", "%",
     "Lucro Bruto TTM / Receita Líquida TTM",
     lambda b: razao(b.t("DRE_LUCRO_BRUTO"), b.t("DRE_RECEITA_LIQUIDA"))),
    ("RENT_MARGEM_EBITDA", "Rentabilidade e Lucratividade", "Margem EBITDA", "%",
     "EBITDA TTM / Receita Líquida TTM",
     lambda b: razao(b.t("DER_EBITDA"), b.t("DRE_RECEITA_LIQUIDA"))),
    ("RENT_MARGEM_EBIT", "Rentabilidade e Lucratividade", "Margem EBIT", "%",
     "EBIT TTM / Receita Líquida TTM",
     lambda b: razao(b.t("DRE_EBIT"), b.t("DRE_RECEITA_LIQUIDA"))),
    ("RENT_MARGEM_LIQUIDA", "Rentabilidade e Lucratividade", "Margem Líquida", "%",
     "Lucro Líquido Consolidado TTM / Receita Líquida TTM",
     lambda b: razao(b.t("DRE_LUCRO_LIQUIDO"), b.t("DRE_RECEITA_LIQUIDA"))),
    ("RENT_ROE", "Rentabilidade e Lucratividade", "ROE", "%",
     "Lucro Líquido da Controladora TTM / PL dos Controladores médio (PL − Não Controladores)",
     lambda b: razao(b.t("DRE_LUCRO_LIQ_CONTROLADORA"),
                     pl_controladores(b.m("BP_PATRIMONIO_LIQUIDO"), b.m("BP_PL_NAO_CONTROLADORES")))),
    ("RENT_ROA", "Rentabilidade e Lucratividade", "ROA", "%",
     "Lucro Líquido Consolidado TTM / Ativo Total médio",
     lambda b: razao(b.t("DRE_LUCRO_LIQUIDO"), b.m("BP_ATIVO_TOTAL"))),
    ("RENT_ROIC", "Rentabilidade e Lucratividade", "ROIC", "%",
     f"EBIT TTM × (1 − {ALIQUOTA_IR_NOMINAL:.0%}) / (PL + Dívida Líquida com Arrendamentos) médio",
     lambda b: razao(b.t("DRE_EBIT") * (1 - ALIQUOTA_IR_NOMINAL),
                     b.m("BP_PATRIMONIO_LIQUIDO") + b.m("DER_DIVIDA_LIQUIDA_C_ARREND"))),
    ("RENT_GIRO_ATIVO", "Rentabilidade e Lucratividade", "Giro do Ativo", "x",
     "Receita Líquida TTM / Ativo Total médio",
     lambda b: razao(b.t("DRE_RECEITA_LIQUIDA"), b.m("BP_ATIVO_TOTAL"))),

    # Atividade (prazos médios em dias: saldo médio / fluxo TTM × 365)
    ("ATIV_PMR", "Atividade", "Prazo Médio de Recebimento", "dias",
     "Contas a Receber CP médio / Receita Líquida TTM × 365",
     prazo_recebimento),
    ("ATIV_PME", "Atividade", "Prazo Médio de Estocagem", "dias",
     "Estoques médio / |Custo dos Produtos Vendidos TTM| × 365",
     prazo_estocagem),
    ("ATIV_PMP", "Atividade", "Prazo Médio de Pagamento", "dias",
     "Fornecedores médio / |Custo dos Produtos Vendidos TTM| × 365 (compras ≈ custo)",
     prazo_pagamento),
    ("ATIV_CICLO_OPERACIONAL", "Atividade", "Ciclo Operacional", "dias",
     "Prazo Médio de Estocagem + Prazo Médio de Recebimento",
     lambda b: prazo_estocagem(b) + prazo_recebimento(b)),
    ("ATIV_CICLO_FINANCEIRO", "Atividade", "Ciclo Financeiro (de Caixa)", "dias",
     "Ciclo Operacional − Prazo Médio de Pagamento",
     lambda b: prazo_estocagem(b) + prazo_recebimento(b) - prazo_pagamento(b)),
]

# Polaridade: 1 = maior é melhor, -1 = menor é melhor, 0 = neutro. Usada no relatório para
# colorir a variação (verde = melhorou, vermelho = piorou), sempre acompanhada da seta.
POLARIDADE = {
    "LIQ_CORRENTE": 1, "LIQ_SECA": 1, "LIQ_IMEDIATA": 1, "LIQ_GERAL": 1,
    "EST_ENDIVIDAMENTO_GERAL": -1, "EST_CAPITAL_TERCEIROS_PL": -1, "EST_COMPOSICAO_ENDIV": -1,
    "EST_IMOBILIZACAO_PL": -1, "EST_DIV_LIQ_PL": -1, "EST_DIV_LIQ_EBITDA": -1,
    "EST_DIV_LIQ_EBITDA_C_ARREND": -1, "EST_COBERTURA_JUROS": 1,
    "RENT_MARGEM_BRUTA": 1, "RENT_MARGEM_EBITDA": 1, "RENT_MARGEM_EBIT": 1, "RENT_MARGEM_LIQUIDA": 1,
    "RENT_ROE": 1, "RENT_ROA": 1, "RENT_ROIC": 1, "RENT_GIRO_ATIVO": 1,
    "ATIV_PMR": -1, "ATIV_PME": -1, "ATIV_PMP": 1, "ATIV_CICLO_OPERACIONAL": -1, "ATIV_CICLO_FINANCEIRO": -1,
}

# Componentes de cada índice, espelhando as fórmulas acima: (papel, conta, base, sinal).
# Base: 'Saldo' (na data), 'Saldo médio' (data e um ano antes) ou 'TTM'. Sinal -1 = subtraído.
S, SM, T = "Saldo", "Saldo médio", "TTM"
NUM, DEN = "Numerador", "Denominador"
PME, PMR, PMP = "Estocagem (PME)", "Recebimento (PMR)", "Pagamento (PMP, subtraído)"
ORDEM_PAPEL = {NUM: 1, DEN: 2, PME: 3, PMR: 4, PMP: 5}
PC, PNC, PL, REC = "BP_PASSIVO_CIRCULANTE", "BP_PASSIVO_NAO_CIRCULANTE", "BP_PATRIMONIO_LIQUIDO", "DRE_RECEITA_LIQUIDA"
COMPONENTES = {
    "LIQ_CORRENTE": [(NUM, "BP_ATIVO_CIRCULANTE", S, 1), (DEN, PC, S, 1)],
    "LIQ_SECA": [(NUM, "BP_ATIVO_CIRCULANTE", S, 1), (NUM, "BP_ESTOQUES", S, -1), (DEN, PC, S, 1)],
    "LIQ_IMEDIATA": [(NUM, "BP_CAIXA_EQUIV", S, 1), (NUM, "BP_APLICACOES_FIN_CP", S, 1), (DEN, PC, S, 1)],
    "LIQ_GERAL": [(NUM, "BP_ATIVO_CIRCULANTE", S, 1), (NUM, "BP_REALIZAVEL_LP", S, 1), (DEN, PC, S, 1), (DEN, PNC, S, 1)],
    "EST_ENDIVIDAMENTO_GERAL": [(NUM, PC, S, 1), (NUM, PNC, S, 1), (DEN, "BP_ATIVO_TOTAL", S, 1)],
    "EST_CAPITAL_TERCEIROS_PL": [(NUM, PC, S, 1), (NUM, PNC, S, 1), (DEN, PL, S, 1)],
    "EST_COMPOSICAO_ENDIV": [(NUM, PC, S, 1), (DEN, PC, S, 1), (DEN, PNC, S, 1)],
    "EST_IMOBILIZACAO_PL": [(NUM, "BP_INVESTIMENTOS", S, 1), (NUM, "BP_IMOBILIZADO", S, 1),
                            (NUM, "BP_INTANGIVEL", S, 1), (DEN, PL, S, 1)],
    "EST_DIV_LIQ_PL": [(NUM, "DER_DIVIDA_LIQUIDA", S, 1), (DEN, PL, S, 1)],
    "EST_DIV_LIQ_EBITDA": [(NUM, "DER_DIVIDA_LIQUIDA", S, 1), (DEN, "DER_EBITDA", T, 1)],
    "EST_DIV_LIQ_EBITDA_C_ARREND": [(NUM, "DER_DIVIDA_LIQUIDA_C_ARREND", S, 1), (DEN, "DER_EBITDA", T, 1)],
    "EST_COBERTURA_JUROS": [(NUM, "DRE_EBIT", T, 1), (DEN, "DRE_DESPESAS_FIN_EX_CAMBIAL", T, 1)],
    "RENT_MARGEM_BRUTA": [(NUM, "DRE_LUCRO_BRUTO", T, 1), (DEN, REC, T, 1)],
    "RENT_MARGEM_EBITDA": [(NUM, "DER_EBITDA", T, 1), (DEN, REC, T, 1)],
    "RENT_MARGEM_EBIT": [(NUM, "DRE_EBIT", T, 1), (DEN, REC, T, 1)],
    "RENT_MARGEM_LIQUIDA": [(NUM, "DRE_LUCRO_LIQUIDO", T, 1), (DEN, REC, T, 1)],
    "RENT_ROE": [(NUM, "DRE_LUCRO_LIQ_CONTROLADORA", T, 1), (DEN, PL, SM, 1), (DEN, "BP_PL_NAO_CONTROLADORES", SM, -1)],
    "RENT_ROA": [(NUM, "DRE_LUCRO_LIQUIDO", T, 1), (DEN, "BP_ATIVO_TOTAL", SM, 1)],
    "RENT_ROIC": [(NUM, "DRE_EBIT", T, 1), (DEN, PL, SM, 1), (DEN, "DER_DIVIDA_LIQUIDA_C_ARREND", SM, 1)],
    "RENT_GIRO_ATIVO": [(NUM, REC, T, 1), (DEN, "BP_ATIVO_TOTAL", SM, 1)],
    "ATIV_PMR": [(NUM, "BP_CONTAS_RECEBER_CP", SM, 1), (DEN, REC, T, 1)],
    "ATIV_PME": [(NUM, "BP_ESTOQUES", SM, 1), (DEN, "DRE_CUSTOS", T, 1)],
    "ATIV_PMP": [(NUM, "BP_FORNECEDORES", SM, 1), (DEN, "DRE_CUSTOS", T, 1)],
    "ATIV_CICLO_OPERACIONAL": [(PME, "BP_ESTOQUES", SM, 1), (PME, "DRE_CUSTOS", T, 1),
                               (PMR, "BP_CONTAS_RECEBER_CP", SM, 1), (PMR, REC, T, 1)],
    "ATIV_CICLO_FINANCEIRO": [(PME, "BP_ESTOQUES", SM, 1), (PME, "DRE_CUSTOS", T, 1),
                              (PMR, "BP_CONTAS_RECEBER_CP", SM, 1), (PMR, REC, T, 1),
                              (PMP, "BP_FORNECEDORES", SM, 1), (PMP, "DRE_CUSTOS", T, 1)],
}

DDL = """
DROP TABLE IF EXISTS fact_indicadores;
DROP TABLE IF EXISTS dim_indicador_componente;
DROP TABLE IF EXISTS dim_indicador;

CREATE TABLE dim_indicador (
    indicador_id      TEXT PRIMARY KEY,
    grupo             TEXT NOT NULL,
    nome              TEXT NOT NULL,
    unidade           TEXT NOT NULL,       -- 'x', '%' (guardado como fração) ou 'dias'
    formula           TEXT NOT NULL,
    ordem_exibicao    INTEGER NOT NULL,
    polaridade        INTEGER NOT NULL     -- 1 maior é melhor, -1 menor é melhor, 0 neutro
);

-- Componentes de cada índice (contas, papel na fórmula e base de cálculo), para o relatório.
CREATE TABLE dim_indicador_componente (
    indicador_id      TEXT NOT NULL REFERENCES dim_indicador(indicador_id),
    ordem             INTEGER NOT NULL,
    papel             TEXT NOT NULL,
    papel_ordem       INTEGER NOT NULL,
    componente        TEXT NOT NULL,       -- nome da conta, com "(−) " quando subtraída
    conta_padrao_id   TEXT NOT NULL,
    base              TEXT NOT NULL,       -- 'Saldo', 'Saldo médio' ou 'TTM'
    sinal             INTEGER NOT NULL,
    PRIMARY KEY (indicador_id, ordem)
);

CREATE TABLE fact_indicadores (
    cnpj_cia          TEXT NOT NULL,
    denom_cia         TEXT,
    dt_fim            TEXT NOT NULL,
    ano_fiscal        INTEGER,
    trimestre_fiscal  INTEGER,
    indicador_id      TEXT NOT NULL REFERENCES dim_indicador(indicador_id),
    valor             REAL NOT NULL,
    PRIMARY KEY (cnpj_cia, dt_fim, indicador_id)
);
"""


def montar_bases(df: pd.DataFrame) -> Bases:
    """Pivota por empresa x mês de fim do trimestre (o mês casa o saldo de um ano antes)."""
    chave = ["cnpj_cia", "mes"]
    eh_saldo = df["conta_padrao_id"].str.startswith(PREFIXOS_SALDO)
    saldo = df[eh_saldo].pivot_table(index=chave, columns="conta_padrao_id", values="vl_trimestre", aggfunc="first")
    ttm = df[~eh_saldo].pivot_table(index=chave, columns="conta_padrao_id", values="vl_ttm", aggfunc="first")
    um_ano_antes = saldo.set_axis(
        pd.MultiIndex.from_arrays(
            [saldo.index.get_level_values("cnpj_cia"), saldo.index.get_level_values("mes") + 12], names=chave
        ),
        axis=0,
    )
    # Sem o saldo de um ano antes, o médio fica nulo (e os índices que dependem dele também).
    medio = (saldo + um_ano_antes.reindex(saldo.index)) / 2
    return Bases(saldo, medio, ttm)


def main() -> None:
    if not DB_PATH.exists():
        raise FileNotFoundError(f"Banco SQLite não encontrado em: {DB_PATH.resolve()}")

    with sqlite3.connect(DB_PATH, autocommit=False) as conn:
        df = pd.read_sql(
            """
            SELECT cnpj_cia, denom_cia, dt_fim, ano_fiscal, trimestre_fiscal,
                   conta_padrao_id, vl_trimestre, vl_ttm
            FROM fact_trimestral
            """,
            conn,
            parse_dates=["dt_fim"],
        )
        df["mes"] = df["dt_fim"].dt.to_period("M")
        bases = montar_bases(df)

        resultados = []
        for indicador_id, *_meta, calculo in INDICADORES:
            valores = calculo(bases).replace([np.inf, -np.inf], np.nan).dropna()
            resultados.append(valores.rename("valor").reset_index().assign(indicador_id=indicador_id))
        rotulos = (
            df.sort_values("ano_fiscal")
            .drop_duplicates(["cnpj_cia", "mes"])[["cnpj_cia", "mes", "dt_fim", "denom_cia", "ano_fiscal", "trimestre_fiscal"]]
        )
        saida = pd.concat(resultados, ignore_index=True).merge(rotulos, on=["cnpj_cia", "mes"], how="left")
        saida["dt_fim"] = saida["dt_fim"].dt.strftime("%Y-%m-%d")
        colunas = ["cnpj_cia", "denom_cia", "dt_fim", "ano_fiscal", "trimestre_fiscal", "indicador_id", "valor"]

        ids = [i for i, *_ in INDICADORES]
        assert set(POLARIDADE) == set(ids) and set(COMPONENTES) == set(ids), "polaridade/componentes incompletos"
        nomes_conta = dict(conn.execute("SELECT conta_padrao_id, nome_exibicao FROM dim_conta_padrao").fetchall())
        faltando = {c for lista in COMPONENTES.values() for _, c, _, _ in lista} - set(nomes_conta)
        assert not faltando, f"componentes sem conta no catálogo: {faltando}"

        conn.executescript(DDL)
        conn.executemany(
            "INSERT INTO dim_indicador VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(i, grupo, nome, unidade, formula, ordem, POLARIDADE[i])
             for ordem, (i, grupo, nome, unidade, formula, _) in enumerate(INDICADORES, start=1)],
        )
        conn.executemany(
            "INSERT INTO dim_indicador_componente VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(i, ordem, papel, ORDEM_PAPEL[papel], ("(−) " if sinal < 0 else "") + nomes_conta[conta], conta, base, sinal)
             for i, lista in COMPONENTES.items() for ordem, (papel, conta, base, sinal) in enumerate(lista, start=1)],
        )
        conn.executemany(
            f"INSERT INTO fact_indicadores ({', '.join(colunas)}) VALUES ({', '.join('?' for _ in colunas)})",
            saida[colunas].astype(object).where(saida[colunas].notna(), None).itertuples(index=False, name=None),
        )
        conn.commit()

    print(f"fact_indicadores: {len(saida)} linhas, {saida['cnpj_cia'].nunique()} empresas, "
          f"{len(INDICADORES)} indicadores.")
    # Retrato de sanidade: mediana no fechamento mais recente com cobertura ampla (≥ 90% do
    # maior número de empresas num fechamento; o exercício corrente ainda está incompleto).
    fechamentos = saida[saida["trimestre_fiscal"] == 4]
    empresas_por_ano = fechamentos.groupby("ano_fiscal")["cnpj_cia"].nunique()
    ano = empresas_por_ano[empresas_por_ano >= 0.9 * empresas_por_ano.max()].index.max()
    print(f"\nMediana e cobertura no fechamento do exercício {ano} (4º trimestre fiscal):")
    base_ano = fechamentos[fechamentos["ano_fiscal"] == ano]
    empresas = base_ano["cnpj_cia"].nunique()
    for indicador_id, grupo, nome, unidade, *_ in INDICADORES:
        v = base_ano.loc[base_ano["indicador_id"] == indicador_id, "valor"]
        mediana = f"{v.median():.1%}" if unidade == "%" else f"{v.median():.2f} {unidade}"
        print(f"  {nome:<36} | mediana {mediana:>12} | {len(v) / empresas:6.1%} das empresas")


if __name__ == "__main__":
    main()
