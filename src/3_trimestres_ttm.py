"""Isola trimestres, calcula acumulado no ano (YTD), TTM e contas derivadas.

Lê fact_demonstrativos_padrao (gerada por 2_padronizar_contas.py) e grava fact_trimestral,
uma linha por empresa x data de fim de trimestre x conta padronizada:

- Contas de fluxo (DRE, DFC, DVA): vl_trimestre é o trimestre isolado (3 meses): o informado
  pela empresa quando o ITR traz, senão a diferença entre acumulados do ano consecutivos (o 4º
  trimestre sai de DFP anual − ITR de 9 meses). vl_acumulado_ano é o acumulado no exercício e
  vl_ttm os últimos 12 meses (acumulado atual + último ano − acumulado de um ano antes).
  Quando a empresa reapresenta um trimestre anterior do ano, a soma dos 4 trimestres pode
  diferir do TTM; origem_trimestre diz de onde veio cada trimestre.
- Contas de saldo (BP): vl_trimestre é o saldo na data; YTD e TTM ficam nulos.
- Contas derivadas (EBITDA, dívidas, fluxo de caixa livre): calculadas a partir das anteriores,
  em cada uma das três colunas.

Tudo é feito por datas, não pelo número do trimestre: funciona para exercícios que não
terminam em dezembro.

Uso:
    python 3_trimestres_ttm.py
"""
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

DB_PATH = Path("demonstrativos_cvm.db")
TABELA_SAIDA = "fact_trimestral"

DEMONSTRATIVOS_FLUXO = ["DRE", "DFC", "DVA"]
DOCUMENTO = ["tipo_doc", "cnpj_cia", "dt_refer"]
# Um trimestre tem de 90 a 92 dias e um ano de 365 ou 366: a folga absorve calendários
# fiscais irregulares, mas recusa períodos de 1 ou 6 meses tomados por trimestre.
DIAS_TRIMESTRE = (85, 95)
DIAS_ANO = (360, 370)
TOLERANCIA = (5000, 0.005)  # R$ 5 mil ou 0,5% do valor, como nas checagens do script 2

# Contas derivadas: (id, grupo, nome, ordem, parcelas). Cada parcela é
# (conta, coeficiente, usar_valor_absoluto, obrigatoria). Parcela opcional ausente conta como
# zero; obrigatória ausente deixa a derivada nula (lacuna visível em vez de valor subestimado).
CONTAS_DERIVADAS = [
    ("DER_EBITDA", "Resultado", "EBITDA (EBIT + D&A)", 10, [
        ("DRE_EBIT", 1, False, True),
        ("DVA_DEPREC_AMORT", 1, True, True),  # D&A vem negativo da DVA
    ]),
    ("DER_DIVIDA_BRUTA", "Endividamento", "Dívida Bruta (Empréstimos e Debêntures)", 20, [
        ("BP_EMPRESTIMOS_DEBENT_CP", 1, False, True),
        ("BP_EMPRESTIMOS_DEBENT_LP", 1, False, True),
    ]),
    ("DER_DIVIDA_BRUTA_C_ARREND", "Endividamento", "Dívida Bruta com Arrendamentos", 30, [
        ("BP_EMPRESTIMOS_DEBENT_CP", 1, False, True),
        ("BP_EMPRESTIMOS_DEBENT_LP", 1, False, True),
        ("BP_ARRENDAMENTOS_CP", 1, False, False),
        ("BP_ARRENDAMENTOS_LP", 1, False, False),
    ]),
    ("DER_DIVIDA_LIQUIDA", "Endividamento", "Dívida Líquida", 40, [
        ("BP_EMPRESTIMOS_DEBENT_CP", 1, False, True),
        ("BP_EMPRESTIMOS_DEBENT_LP", 1, False, True),
        ("BP_CAIXA_EQUIV", -1, False, True),
        ("BP_APLICACOES_FIN_CP", -1, False, False),
    ]),
    ("DER_DIVIDA_LIQUIDA_C_ARREND", "Endividamento", "Dívida Líquida com Arrendamentos", 50, [
        ("BP_EMPRESTIMOS_DEBENT_CP", 1, False, True),
        ("BP_EMPRESTIMOS_DEBENT_LP", 1, False, True),
        ("BP_ARRENDAMENTOS_CP", 1, False, False),
        ("BP_ARRENDAMENTOS_LP", 1, False, False),
        ("BP_CAIXA_EQUIV", -1, False, True),
        ("BP_APLICACOES_FIN_CP", -1, False, False),
    ]),
    ("DER_FCL", "Fluxo Caixa", "Fluxo de Caixa Livre (FCO + CapEx)", 60, [
        ("DFC_FCO", 1, False, True),
        ("DFC_CAPEX", 1, False, True),  # CapEx vem negativo (saída de caixa)
    ]),
]

COLUNAS_VALOR = ["vl_trimestre", "vl_acumulado_ano", "vl_ttm"]
COLUNAS_SAIDA = [
    "cnpj_cia", "denom_cia", "dt_fim", "ano_fiscal", "trimestre_fiscal", "tipo_doc",
    "demonstrativo_padrao", "conta_padrao_id", *COLUNAS_VALOR, "origem_trimestre",
]

DDL_SAIDA = f"""
DROP TABLE IF EXISTS {TABELA_SAIDA};
CREATE TABLE {TABELA_SAIDA} (
    cnpj_cia             TEXT NOT NULL,
    denom_cia            TEXT,
    dt_fim               TEXT NOT NULL,      -- data de fim do trimestre (posição, para o BP)
    ano_fiscal           INTEGER,            -- ano em que termina o exercício
    trimestre_fiscal     INTEGER,            -- 1 a 4, contado a partir do início do exercício
    tipo_doc             TEXT,               -- documento de origem (NULL nas derivadas)
    demonstrativo_padrao TEXT NOT NULL,      -- 'BP', 'DRE', 'DFC', 'DVA', 'DERIVADA'
    conta_padrao_id      TEXT NOT NULL,
    vl_trimestre         REAL,               -- fluxo do trimestre isolado ou saldo na data
    vl_acumulado_ano     REAL,               -- só fluxos
    vl_ttm               REAL,               -- só fluxos: últimos 12 meses
    origem_trimestre     TEXT,               -- 'INFORMADO', 'DIFERENCA_YTD', 'SALDO' (BP) ou NULL
    PRIMARY KEY (cnpj_cia, dt_fim, conta_padrao_id)
);
"""


def carregar(conn: sqlite3.Connection) -> pd.DataFrame:
    df = pd.read_sql(
        """
        SELECT tipo_doc, cnpj_cia, denom_cia, dt_refer, dt_ini_exerc, dt_fim_exerc,
               demonstrativo_padrao, conta_padrao_id, vl_padrao
        FROM fact_demonstrativos_padrao
        """,
        conn,
    )
    for coluna in ("dt_refer", "dt_ini_exerc", "dt_fim_exerc"):
        df[coluna] = pd.to_datetime(df[coluna], errors="coerce")  # '' (BP) vira NaT
    df["dt_fim_exerc"] = df["dt_fim_exerc"].fillna(df["dt_refer"])
    return df


def inicio_exercicio(df: pd.DataFrame) -> pd.Series:
    """Início do exercício de cada documento: o menor DT_INI entre suas contas de fluxo.

    Os acumulados do ano começam no início do exercício; os trimestres isolados do ITR
    começam depois, então o mínimo identifica o exercício.
    """
    fluxos = df[df["demonstrativo_padrao"].isin(DEMONSTRATIVOS_FLUXO)]
    return fluxos.groupby(DOCUMENTO)["dt_ini_exerc"].min().rename("ini_exercicio")


def isolar_trimestres(df: pd.DataFrame, ini_doc: pd.Series) -> pd.DataFrame:
    """Uma linha por empresa x conta x fim de período acumulado, com trimestre, YTD e TTM.

    Trimestre isolado: o valor informado pela empresa quando o ITR traz (DRE do 2T e 3T),
    senão a diferença entre acumulados consecutivos (DFC, DVA, 1T e 4T). O informado é
    preferido porque, quando a empresa reapresenta um trimestre anterior dentro do ano, o novo
    acumulado já vem ajustado e a diferença jogaria o ajuste inteiro no trimestre atual.

    TTM = acumulado atual + último exercício completo − acumulado do mesmo ponto no exercício
    anterior. Usa só números acumulados publicados e não depende de ITRs intermediários.
    """
    fluxos = df[df["demonstrativo_padrao"].isin(DEMONSTRATIVOS_FLUXO)].join(ini_doc, on=DOCUMENTO)
    duracao = (fluxos["dt_fim_exerc"] - fluxos["dt_ini_exerc"]).dt.days + 1
    eh_acumulado = fluxos["dt_ini_exerc"] == fluxos["ini_exercicio"]
    periodo = ["cnpj_cia", "conta_padrao_id", "dt_fim_exerc"]

    # Só com ~3 meses: há ITRs com "trimestre" de um mês preenchido por engano.
    informados = (
        fluxos[~eh_acumulado & duracao.between(*DIAS_TRIMESTRE)]
        .sort_values("tipo_doc")
        .drop_duplicates(periodo)[periodo + ["vl_padrao"]]
        .rename(columns={"vl_padrao": "vl_informado"})
    )

    # Mesmo período em dois documentos: prefere a DFP (anual, auditada). 'DFP' < 'ITR'.
    ytd = (
        fluxos[eh_acumulado]
        .sort_values("tipo_doc")
        .drop_duplicates(["cnpj_cia", "conta_padrao_id", "dt_ini_exerc", "dt_fim_exerc"])
        .sort_values(["cnpj_cia", "conta_padrao_id", "dt_ini_exerc", "dt_fim_exerc"])
    )
    por_exercicio = ytd.groupby(["cnpj_cia", "conta_padrao_id", "dt_ini_exerc"])
    fim_anterior = por_exercicio["dt_fim_exerc"].shift()
    inicio_trimestre = (fim_anterior + pd.Timedelta(days=1)).fillna(ytd["dt_ini_exerc"])
    dias = (ytd["dt_fim_exerc"] - inicio_trimestre).dt.days + 1
    # Sem o acumulado anterior (ex.: ITR faltando), a diferença cobriria mais de um trimestre:
    # fica nula em vez de errada.
    diferenca = (ytd["vl_padrao"] - por_exercicio["vl_padrao"].shift().fillna(0)).where(
        dias.between(*DIAS_TRIMESTRE)
    )
    ytd = ytd.assign(vl_acumulado_ano=ytd["vl_padrao"], vl_diferenca=diferenca)
    # Mudança de exercício pode gerar duas linhas com o mesmo fim: fica a do exercício mais recente.
    ytd = ytd.sort_values("dt_ini_exerc").drop_duplicates(periodo, keep="last")

    ytd = ytd.merge(informados, on=periodo, how="left")
    ytd["vl_trimestre"] = ytd["vl_informado"].combine_first(ytd["vl_diferenca"])
    ytd["origem_trimestre"] = np.select(
        [ytd["vl_informado"].notna(), ytd["vl_diferenca"].notna()],
        ["INFORMADO", "DIFERENCA_YTD"],
        default=None,
    )

    # TTM. Compara por mês (não por dia) para não perder exercícios que terminam em fevereiro.
    mes = lambda serie: serie.dt.to_period("M")  # noqa: E731
    ytd = ytd.assign(
        mes_ini=mes(ytd["dt_ini_exerc"]),
        mes_fim=mes(ytd["dt_fim_exerc"]),
        mes_ini_ant=mes(ytd["dt_ini_exerc"] - pd.DateOffset(years=1)),
        mes_fim_ant=mes(ytd["dt_fim_exerc"] - pd.DateOffset(years=1)),
        ano_completo=((ytd["dt_fim_exerc"] - ytd["dt_ini_exerc"]).dt.days + 1).between(*DIAS_ANO),
    )
    chave_conta = ["cnpj_cia", "conta_padrao_id"]
    acumulado_ant = ytd[chave_conta + ["mes_ini", "mes_fim", "vl_acumulado_ano"]].rename(
        columns={"mes_ini": "mes_ini_ant", "mes_fim": "mes_fim_ant", "vl_acumulado_ano": "vl_acumulado_ant"}
    )
    anual_ant = ytd.loc[ytd["ano_completo"], chave_conta + ["mes_ini", "vl_acumulado_ano"]].rename(
        columns={"mes_ini": "mes_ini_ant", "vl_acumulado_ano": "vl_anual_ant"}
    )
    ytd = (
        ytd.merge(acumulado_ant.drop_duplicates(chave_conta + ["mes_ini_ant", "mes_fim_ant"]),
                  on=chave_conta + ["mes_ini_ant", "mes_fim_ant"], how="left")
        .merge(anual_ant.drop_duplicates(chave_conta + ["mes_ini_ant"]),
               on=chave_conta + ["mes_ini_ant"], how="left")
    )
    ytd["vl_ttm"] = np.where(
        ytd["ano_completo"],
        ytd["vl_acumulado_ano"],
        ytd["vl_acumulado_ano"] + ytd["vl_anual_ant"] - ytd["vl_acumulado_ant"],
    )
    return ytd


def saldos_balanco(df: pd.DataFrame, ini_doc: pd.Series) -> pd.DataFrame:
    bp = df[df["demonstrativo_padrao"] == "BP"].join(ini_doc, on=DOCUMENTO)
    bp = bp.sort_values("tipo_doc").drop_duplicates(["cnpj_cia", "conta_padrao_id", "dt_fim_exerc"])
    return bp.assign(vl_trimestre=bp["vl_padrao"], vl_acumulado_ano=np.nan, vl_ttm=np.nan, origem_trimestre="SALDO")


def rotular_periodo(base: pd.DataFrame) -> pd.DataFrame:
    """Ano fiscal (ano em que o exercício termina) e trimestre fiscal (1 a 4)."""
    dias_no_exercicio = (base["dt_fim_exerc"] - base["ini_exercicio"]).dt.days + 1
    trimestre = (dias_no_exercicio / 91.3).round().clip(1, 4)
    ano = (base["ini_exercicio"] + pd.Timedelta(days=364)).dt.year
    return base.assign(trimestre_fiscal=trimestre.astype("Int64"), ano_fiscal=ano.astype("Int64"))


def calcular_derivadas(base: pd.DataFrame) -> pd.DataFrame:
    chave = ["cnpj_cia", "dt_fim"]
    rotulos = base.drop_duplicates(chave)[chave + ["denom_cia", "ano_fiscal", "trimestre_fiscal"]]
    largas = {
        coluna: base.pivot_table(index=chave, columns="conta_padrao_id", values=coluna, aggfunc="first")
        for coluna in COLUNAS_VALOR
    }
    resultados = []
    for conta_id, _grupo, _nome, _ordem, parcelas in CONTAS_DERIVADAS:
        colunas = {}
        for coluna, larga in largas.items():
            total = pd.Series(0.0, index=larga.index)
            for conta, coeficiente, usar_abs, obrigatoria in parcelas:
                valores = larga[conta] if conta in larga else pd.Series(np.nan, index=larga.index)
                valores = valores.abs() if usar_abs else valores
                total = total + coeficiente * (valores if obrigatoria else valores.fillna(0))
            colunas[coluna] = total
        derivada = pd.DataFrame(colunas).dropna(how="all").reset_index()
        resultados.append(derivada.assign(conta_padrao_id=conta_id))
    derivadas = pd.concat(resultados, ignore_index=True).merge(rotulos, on=chave, how="left")
    return derivadas.assign(demonstrativo_padrao="DERIVADA", tipo_doc=None, origem_trimestre=None)


def taxa_reapresentacao(fluxos: pd.DataFrame) -> tuple[int, int]:
    """Onde há trimestre informado e diferença de acumulados, quantos não batem.

    Não bater indica que a empresa reapresentou um trimestre anterior do mesmo ano: é por
    isso que o informado tem preferência.
    """
    ambos = fluxos.dropna(subset=["vl_informado", "vl_diferenca"])
    diferenca = (ambos["vl_informado"] - ambos["vl_diferenca"]).abs()
    limite = (ambos["vl_informado"].abs() * TOLERANCIA[1]).clip(lower=TOLERANCIA[0])
    return len(ambos), int((diferenca > limite).sum())


def main() -> None:
    if not DB_PATH.exists():
        raise FileNotFoundError(f"Banco SQLite não encontrado em: {DB_PATH.resolve()}")

    with sqlite3.connect(DB_PATH, autocommit=False) as conn:
        df = carregar(conn)
        ini_doc = inicio_exercicio(df)
        fluxos = isolar_trimestres(df, ini_doc)
        saldos = saldos_balanco(df, ini_doc)

        base = rotular_periodo(pd.concat([fluxos, saldos], ignore_index=True))
        nomes_atuais = df.sort_values("dt_refer").groupby("cnpj_cia")["denom_cia"].last()
        base = base.assign(dt_fim=base["dt_fim_exerc"], denom_cia=base["cnpj_cia"].map(nomes_atuais))
        derivadas = calcular_derivadas(base)
        saida = pd.concat([base[COLUNAS_SAIDA], derivadas[COLUNAS_SAIDA]], ignore_index=True)
        saida["dt_fim"] = saida["dt_fim"].dt.strftime("%Y-%m-%d")

        conn.executescript(DDL_SAIDA)
        linhas = saida.astype(object).where(saida.notna(), None).itertuples(index=False, name=None)
        conn.executemany(
            f"INSERT INTO {TABELA_SAIDA} ({', '.join(COLUNAS_SAIDA)}) "
            f"VALUES ({', '.join('?' for _ in COLUNAS_SAIDA)})",
            linhas,
        )
        conn.executemany(
            """
            INSERT INTO dim_conta_padrao
                (conta_padrao_id, demonstrativo, grupo, nome_exibicao, ordem_exibicao, fator_natureza)
            VALUES (?, 'DERIVADA', ?, ?, ?, 1.0)
            ON CONFLICT (conta_padrao_id) DO UPDATE SET
                demonstrativo  = excluded.demonstrativo,
                grupo          = excluded.grupo,
                nome_exibicao  = excluded.nome_exibicao,
                ordem_exibicao = excluded.ordem_exibicao
            """,
            [(conta_id, grupo, nome, ordem) for conta_id, grupo, nome, ordem, _ in CONTAS_DERIVADAS],
        )
        conn.commit()

    comparados, reapresentados = taxa_reapresentacao(fluxos)
    origem = fluxos["origem_trimestre"].value_counts() / len(fluxos)
    print(f"{TABELA_SAIDA}: {len(saida)} linhas, {saida['cnpj_cia'].nunique()} empresas.")
    print(f"\nContas de fluxo (DRE, DFC, DVA): {len(fluxos)} períodos acumulados lidos")
    print(f"  trimestre isolado informado pela empresa:   {origem.get('INFORMADO', 0):7.2%}")
    print(f"  trimestre isolado por diferença de YTD:     {origem.get('DIFERENCA_YTD', 0):7.2%}")
    print(f"  sem trimestre isolado (ITR anterior falta): {fluxos['origem_trimestre'].isna().mean():7.2%}")
    print(f"  com TTM:                                    {fluxos['vl_ttm'].notna().mean():7.2%}")
    taxa = reapresentados / comparados if comparados else 0.0
    print(f"  trimestres afetados por reapresentação de trimestre anterior: {taxa:.2%} de {comparados}")
    print("\nContas derivadas (linhas com algum valor):")
    for conta_id, *_ in CONTAS_DERIVADAS:
        print(f"  {conta_id:<28} {int((derivadas['conta_padrao_id'] == conta_id).sum()):>6}")


if __name__ == "__main__":
    main()
