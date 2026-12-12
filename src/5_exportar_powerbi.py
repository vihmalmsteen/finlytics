"""Exporta o esquema estrela para o Power BI em Parquet (pasta powerbi/dados).

Tabelas:
- dim_empresa: uma linha por companhia com dados na base (cadastro da CVM + plano de contas).
- dim_conta: catálogo de contas padronizadas e derivadas, com a natureza (SALDO ou FLUXO) e a
  conta-base da análise vertical (Ativo Total para saldos, Receita Líquida para fluxos).
- dim_indicador: catálogo dos índices (grupo, unidade, fórmula, polaridade).
- dim_indicador_componente: contas que compõem cada índice (papel, base de cálculo, sinal).
- dim_calendario: um dia por linha, do início do primeiro ano ao fim do último ano da base.
- fato_contas: fact_trimestral (trimestre isolado ou saldo, acumulado no ano, TTM).
- fato_indicadores: fact_indicadores.

Relacionamentos esperados no modelo: as dimensões filtram as duas fatos por cnpj_cia,
conta_padrao_id / indicador_id e data (dim_calendario[data] -> dt_fim).

Uso:
    python 5_exportar_powerbi.py
"""
import os
import sqlite3
from pathlib import Path

import pandas as pd

DB_PATH = Path("demonstrativos_cvm.db")
PASTA_SAIDA = Path("powerbi") / "dados"
PASTA_REFERENCIAS = Path("referencias")
PREFIXOS_SALDO = ("BP_", "DER_DIVIDA")
NOMES_MES = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
# Ordem de exibição no Power BI (sem ela, os nomes sairiam em ordem alfabética).
ORDEM_DEMONSTRATIVO = {"BP": 1, "DRE": 2, "DFC": 3, "DVA": 4, "DERIVADA": 5}
ORDEM_GRUPO_INDICADOR = {"Liquidez": 1, "Estrutura de Capital": 2, "Rentabilidade e Lucratividade": 3, "Atividade": 4}

# Polaridade das contas (1 = maior é melhor, -1 = menor é melhor, 0 = neutro), para colorir a
# variação no relatório. Na DRE, custos e despesas vêm negativos, então "maior" (menos negativo)
# é melhor em todas as linhas. Ativos, passivos operacionais e fluxos de investimento e
# financiamento ficam neutros: subir não é bom nem ruim por si só.
POLARIDADE_POR_DEMONSTRATIVO = {"DRE": 1}
POLARIDADE_CONTA = {
    "BP_PATRIMONIO_LIQUIDO": 1,
    "BP_DIVIDA_CP": -1, "BP_DIVIDA_LP": -1, "BP_EMPRESTIMOS_DEBENT_CP": -1, "BP_EMPRESTIMOS_DEBENT_LP": -1,
    "BP_ARRENDAMENTOS_CP": -1, "BP_ARRENDAMENTOS_LP": -1,
    "DFC_FCO": 1, "DFC_CAIXA_GERADO_OPER": 1,
    "DER_EBITDA": 1, "DER_FCL": 1,
    "DER_DIVIDA_BRUTA": -1, "DER_DIVIDA_BRUTA_C_ARREND": -1, "DER_DIVIDA_LIQUIDA": -1, "DER_DIVIDA_LIQUIDA_C_ARREND": -1,
}


def aplicar_de_para_setores(dim: pd.DataFrame) -> pd.DataFrame:
    """Padroniza o setor da CVM em subsetor (setor da CVM limpo) e setor (grupo amplo, à moda da B3).

    O de-para fica em referencias/de_para_setores.csv; exceções por empresa, em
    referencias/setor_por_empresa.csv (prevalecem sobre o de-para).
    """
    dim = dim.assign(setor_cvm=dim["setor_cvm"].fillna("Não informado"))
    de_para = pd.read_csv(PASTA_REFERENCIAS / "de_para_setores.csv", sep=";", dtype=str)
    dim = dim.merge(de_para, on="setor_cvm", how="left")
    sem_mapa = sorted(dim.loc[dim["setor"].isna(), "setor_cvm"].unique())
    if sem_mapa:
        raise ValueError(f"Setores da CVM sem linha em referencias/de_para_setores.csv: {sem_mapa}")

    excecoes = pd.read_csv(PASTA_REFERENCIAS / "setor_por_empresa.csv", sep=";", dtype=str)
    if len(excecoes):
        excecoes = excecoes.set_index("cnpj_cia")
        afetadas = dim["cnpj_cia"].isin(excecoes.index)
        for coluna in ("subsetor", "setor"):
            dim.loc[afetadas, coluna] = dim.loc[afetadas, "cnpj_cia"].map(excecoes[coluna])
    return dim


def dim_empresa(conn: sqlite3.Connection) -> pd.DataFrame:
    empresas = pd.read_sql(
        """
        SELECT cnpj_cia, MAX(dt_fim) AS ultimo_periodo, MIN(dt_fim) AS primeiro_periodo
        FROM fact_trimestral
        GROUP BY cnpj_cia
        """,
        conn,
        parse_dates=["ultimo_periodo", "primeiro_periodo"],
    )
    # Nome e plano de contas do documento mais recente de cada empresa.
    recentes = pd.read_sql(
        """
        SELECT f.cnpj_cia, f.denom_cia AS nome, f.cd_cvm, p.plano_contas
        FROM fact_demonstrativos_padrao f
        JOIN plano_contas_documento p
          ON p.tipo_doc = f.tipo_doc AND p.cnpj_cia = f.cnpj_cia AND p.dt_refer = f.dt_refer
        WHERE f.conta_padrao_id = 'BP_ATIVO_TOTAL'
        ORDER BY f.dt_refer
        """,
        conn,
    ).drop_duplicates("cnpj_cia", keep="last")
    # O cadastro pode ter várias linhas por CNPJ (registros cancelados, mudança de categoria):
    # prefere o registro ativo e, entre eles, o mais recente.
    cadastro = pd.read_sql(
        """
        SELECT CNPJ_CIA AS cnpj_cia, DENOM_COMERC AS nome_comercial, SETOR_ATIV AS setor,
               SIT AS situacao, TP_MERC AS tipo_mercado, CATEG_REG AS categoria_registro,
               CONTROLE_ACIONARIO AS controle_acionario, UF AS uf, DT_REG
        FROM cadastro_cias
        """,
        conn,
    )
    cadastro = (
        cadastro.assign(ativo=cadastro["situacao"].eq("ATIVO"))
        .sort_values(["ativo", "DT_REG"])
        .drop_duplicates("cnpj_cia", keep="last")
        .drop(columns=["ativo", "DT_REG"])
    )
    dim = empresas.merge(recentes, on="cnpj_cia", how="left").merge(cadastro, on="cnpj_cia", how="left")
    dim = aplicar_de_para_setores(dim.rename(columns={"setor": "setor_cvm"}))
    colunas = [
        "cnpj_cia", "nome", "nome_comercial", "cd_cvm", "setor", "subsetor", "setor_cvm", "situacao", "tipo_mercado",
        "categoria_registro", "controle_acionario", "uf", "plano_contas", "primeiro_periodo", "ultimo_periodo",
    ]
    return dim[colunas].assign(
        primeiro_periodo=lambda d: d["primeiro_periodo"].dt.date,
        ultimo_periodo=lambda d: d["ultimo_periodo"].dt.date,
    )


def dim_conta(conn: sqlite3.Connection) -> pd.DataFrame:
    dim = pd.read_sql(
        """
        SELECT conta_padrao_id, demonstrativo, grupo, nome_exibicao, ordem_exibicao
        FROM dim_conta_padrao
        """,
        conn,
    )
    saldo = dim["conta_padrao_id"].str.startswith(PREFIXOS_SALDO)
    ordem_demonstrativo = dim["demonstrativo"].map(ORDEM_DEMONSTRATIVO).fillna(99).astype(int)
    return dim.assign(
        ordem_demonstrativo=ordem_demonstrativo,
        # Ordem única entre demonstrativos: sem ela, BP e DRE se intercalam numa lista de contas.
        ordem_global=ordem_demonstrativo * 1000 + dim["ordem_exibicao"],
        polaridade=[
            POLARIDADE_CONTA.get(conta, POLARIDADE_POR_DEMONSTRATIVO.get(demo, 0))
            for conta, demo in zip(dim["conta_padrao_id"], dim["demonstrativo"])
        ],
        natureza=saldo.map({True: "SALDO", False: "FLUXO"}),
        # Análise vertical: saldos sobre o Ativo Total (= Passivo Total), fluxos sobre a Receita.
        conta_base_av=saldo.map({True: "BP_ATIVO_TOTAL", False: "DRE_RECEITA_LIQUIDA"}),
    ).sort_values(["ordem_demonstrativo", "ordem_exibicao"])


def dim_indicador(conn: sqlite3.Connection) -> pd.DataFrame:
    dim = pd.read_sql("SELECT * FROM dim_indicador ORDER BY ordem_exibicao", conn)
    return dim.assign(ordem_grupo=dim["grupo"].map(ORDEM_GRUPO_INDICADOR).fillna(99).astype(int))


def dim_calendario(fato_contas: pd.DataFrame) -> pd.DataFrame:
    datas = fato_contas["dt_fim"]
    dias = pd.date_range(f"{datas.min().year}-01-01", f"{datas.max().year}-12-31", freq="D")
    calendario = pd.DataFrame({"data": dias})
    data = calendario["data"].dt

    # Primeiro trimestre em que a maioria das empresas já tem TTM de receita. Antes dele (o
    # primeiro ano da base, sem o ano anterior), um agregado TTM reflete só as poucas empresas
    # com exercício deslocado: os gráficos de TTM filtram por periodo_com_ttm.
    receita = fato_contas[fato_contas["conta_padrao_id"] == "DRE_RECEITA_LIQUIDA"]
    cobertura = receita.groupby(receita["dt_fim"].dt.to_period("Q"))["vl_ttm"].apply(lambda s: s.notna().mean())
    inicio_ttm = cobertura[cobertura >= 0.5].index.min()

    return calendario.assign(
        ano=data.year,
        trimestre=data.quarter,
        mes=data.month,
        nome_mes=data.month.map(lambda m: NOMES_MES[m - 1]),
        ano_trimestre=data.year.astype(str) + "T" + data.quarter.astype(str),
        # Convenção do mercado brasileiro (1T21); ordenada por ano_trimestre no modelo.
        trimestre_rotulo=data.quarter.astype(str) + "T" + data.strftime("%y"),
        ano_mes=data.strftime("%Y-%m"),
        fim_de_trimestre=data.is_quarter_end,
        periodo_com_ttm=data.to_period("Q") >= inicio_ttm,
        data=lambda d: d["data"].dt.date,
    )


def gravar(df: pd.DataFrame, nome: str) -> tuple[str, int, float]:
    destino = PASTA_SAIDA / f"{nome}.parquet"
    temporario = destino.with_suffix(".parquet.tmp")
    df.to_parquet(temporario, index=False)
    os.replace(temporario, destino)  # troca atômica: o Power BI nunca lê um arquivo pela metade
    return nome, len(df), destino.stat().st_size / 1e6


def main() -> None:
    if not DB_PATH.exists():
        raise FileNotFoundError(f"Banco SQLite não encontrado em: {DB_PATH.resolve()}")
    PASTA_SAIDA.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True) as conn:
        fato_contas = pd.read_sql(
            """
            SELECT cnpj_cia, dt_fim, ano_fiscal, trimestre_fiscal, tipo_doc, conta_padrao_id,
                   vl_trimestre, vl_acumulado_ano, vl_ttm, origem_trimestre
            FROM fact_trimestral
            """,
            conn,
            parse_dates=["dt_fim"],
        )
        fato_indicadores = pd.read_sql(
            """
            SELECT cnpj_cia, dt_fim, ano_fiscal, trimestre_fiscal, indicador_id, valor
            FROM fact_indicadores
            """,
            conn,
            parse_dates=["dt_fim"],
        )
        tabelas = {
            "dim_empresa": dim_empresa(conn),
            "dim_conta": dim_conta(conn),
            "dim_indicador": dim_indicador(conn),
            "dim_indicador_componente": pd.read_sql(
                "SELECT * FROM dim_indicador_componente ORDER BY indicador_id, ordem", conn
            ),
            "dim_calendario": dim_calendario(fato_contas),
        }

    for fato in (fato_contas, fato_indicadores):
        fato["dt_fim"] = fato["dt_fim"].dt.date
        fato[["ano_fiscal", "trimestre_fiscal"]] = fato[["ano_fiscal", "trimestre_fiscal"]].astype("Int64")
    tabelas["fato_contas"] = fato_contas
    tabelas["fato_indicadores"] = fato_indicadores

    print(f"Exportado para {PASTA_SAIDA.resolve()}:")
    for nome, linhas, megabytes in (gravar(df, nome) for nome, df in tabelas.items()):
        print(f"  {nome + '.parquet':<26} {linhas:>8} linhas  {megabytes:6.2f} MB")


if __name__ == "__main__":
    main()
