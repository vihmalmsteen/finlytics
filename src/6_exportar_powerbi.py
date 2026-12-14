"""Exporta o esquema estrela para o Power BI em Parquet (pasta powerbi/dados).

Tabelas:
- dim_empresa: uma linha por companhia com dados na base (cadastro da CVM + plano de contas).
- dim_conta: catálogo de contas padronizadas e derivadas, com a natureza (SALDO ou FLUXO) e a
  conta-base da análise vertical (Ativo Total para saldos, Receita Líquida para fluxos).
- dim_indicador: catálogo dos índices (grupo, unidade, fórmula, polaridade).
- dim_indicador_componente: contas que compõem cada índice (papel, base de cálculo, sinal).
- dim_subsetor: um subsetor por linha, com o setor. Filtra dim_empresa (snowflake): gráficos com
  eixo de setor ou subsetor vindo daqui não encolhem quando há uma empresa selecionada.
- dim_calendario: um dia por linha, do início do primeiro ano ao fim do último ano da base.
- fato_contas: fact_trimestral (trimestre isolado ou saldo, acumulado no ano, TTM), com a marca
  entra_no_agregado: 0 quando a controladora da empresa (referencias/grupos_economicos.csv)
  também tem valor na mesma conta e data, para os agregados de mercado contarem cada grupo uma vez.
- fato_indicadores: fact_indicadores.

Relacionamentos esperados no modelo: as dimensões filtram as duas fatos por cnpj_cia,
conta_padrao_id / indicador_id e data (dim_calendario[data] -> dt_fim).

Uso:
    python src/6_exportar_powerbi.py
"""
from pandas.core.indexes.datetimes import DatetimeIndex
from pandas.core.series import Series
from pandas.core.indexes.multi import MultiIndex
from typing import Hashable
from typing import Any
from pandas.core.frame import DataFrame
import os
import sqlite3
from pathlib import Path

import pandas as pd

DB_PATH = Path("demonstrativos_cvm.db")
PASTA_SAIDA: Path = Path("powerbi") / "dados"
PASTA_REFERENCIAS = Path("referencias")
PREFIXOS_SALDO = ("BP_", "DER_DIVIDA", "DER_VALOR_MERCADO")
NOMES_MES: list[str] = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
# Ordem de exibição no Power BI (sem ela, os nomes sairiam em ordem alfabética).
ORDEM_DEMONSTRATIVO: dict[str, int] = {"BP": 1, "DRE": 2, "DFC": 3, "DVA": 4, "DERIVADA": 5}
ORDEM_GRUPO_INDICADOR: dict[str, int] = {"Liquidez": 1, "Estrutura de Capital": 2, "Rentabilidade e Lucratividade": 3, "Atividade": 4,
                                         "Múltiplos": 5, "Bancos": 6, "Seguros": 7}

# Polaridade das contas (1 = maior é melhor, -1 = menor é melhor, 0 = neutro), para colorir a
# variação no relatório. Na DRE, custos e despesas vêm negativos, então "maior" (menos negativo)
# é melhor em todas as linhas. Ativos, passivos operacionais e fluxos de investimento e
# financiamento ficam neutros: subir não é bom nem ruim por si só.
POLARIDADE_POR_DEMONSTRATIVO: dict[str, int] = {"DRE": 1}
POLARIDADE_CONTA: dict[str, int] = {
    "BP_PATRIMONIO_LIQUIDO": 1,
    "BP_DIVIDA_CP": -1, "BP_DIVIDA_LP": -1, "BP_EMPRESTIMOS_DEBENT_CP": -1, "BP_EMPRESTIMOS_DEBENT_LP": -1,
    "BP_ARRENDAMENTOS_CP": -1, "BP_ARRENDAMENTOS_LP": -1,
    "DFC_FCO": 1, "DFC_CAIXA_GERADO_OPER": 1,
    "DER_EBITDA": 1, "DER_FCL": 1, "DER_BANCO_MARGEM_FINANCEIRA": 1, "DER_BANCO_RESULTADO_ANTES_PDD": 1,
    "DER_SEG_RECEITAS_OPERACIONAIS": 1,
    "DER_DIVIDA_BRUTA": -1, "DER_DIVIDA_BRUTA_C_ARREND": -1, "DER_DIVIDA_LIQUIDA": -1, "DER_DIVIDA_LIQUIDA_C_ARREND": -1,
}


def aplicar_de_para_setores(dim: pd.DataFrame) -> pd.DataFrame:
    """Padroniza o setor da CVM em subsetor (setor da CVM limpo) e setor (grupo amplo, à moda da B3).

    O de-para fica em referencias/de_para_setores.csv; exceções por empresa, em
    referencias/setor_por_empresa.csv (prevalecem sobre o de-para).
    """
    dim = dim.assign(setor_cvm=dim["setor_cvm"].fillna("Não informado"))
    de_para: DataFrame = pd.read_csv(PASTA_REFERENCIAS / "de_para_setores.csv", sep=";", dtype=str)
    dim = dim.merge(de_para, on="setor_cvm", how="left")
    sem_mapa: list[Any] = sorted(dim.loc[dim["setor"].isna(), "setor_cvm"].unique())
    if sem_mapa:
        raise ValueError(f"Setores da CVM sem linha em referencias/de_para_setores.csv: {sem_mapa}")

    excecoes: DataFrame = pd.read_csv(PASTA_REFERENCIAS / "setor_por_empresa.csv", sep=";", dtype=str)
    if len(excecoes):
        excecoes = excecoes.set_index("cnpj_cia")
        afetadas: DataFrame = dim["cnpj_cia"].isin(excecoes.index)
        for coluna in ("subsetor", "setor"):
            dim.loc[afetadas, coluna] = dim.loc[afetadas, "cnpj_cia"].map(excecoes[coluna])
    return dim


def carregar_grupos() -> pd.DataFrame:
    """Pares controladora → controlada que consolidam (referencias/grupos_economicos.csv), com vigência."""
    arquivo: Path = PASTA_REFERENCIAS / "grupos_economicos.csv"
    if not arquivo.exists():
        return pd.DataFrame(columns=["pai", "filha", "desde", "ate"])
    grupos: DataFrame = pd.read_csv(arquivo, sep=";", dtype=str, keep_default_na=False)
    grupos = grupos[grupos["consolida"].str.strip().str.upper() == "S"]
    return pd.DataFrame({
        "pai": grupos["cnpj_controladora"],
        "filha": grupos["cnpj_controlada"],
        "desde": pd.to_numeric(grupos["desde"], errors="coerce").fillna(0).astype(int),
        "ate": pd.to_numeric(grupos["ate"], errors="coerce").fillna(9999).astype(int),  # vazio = vigente
    })


def ancestrais(grupos: pd.DataFrame, ano: int) -> dict[str, set[str]]:
    """Controladoras diretas e indiretas de cada empresa, com os pares vigentes no ano."""
    vigentes: DataFrame = grupos[(grupos["desde"] <= ano) & (grupos["ate"] >= ano)]
    pais: dict[Any, Any] = vigentes.groupby("filha")["pai"].apply(set).to_dict()
    resultado: dict[Any, Any] = {}
    for filha in pais:
        vistos, pendentes = set(), list(pais[filha])
        while pendentes:
            pai = pendentes.pop()
            if pai not in vistos and pai != filha:
                vistos.add(pai)
                pendentes.extend(pais.get(pai, ()))
        resultado[filha] = vistos
    return resultado


def marcar_agregado(fato: pd.DataFrame, grupos: pd.DataFrame, natureza: pd.Series) -> pd.Series:
    """1 se a linha entra nos agregados de mercado; 0 se uma controladora da empresa (que já a
    consolida) tem valor na mesma conta e data: TTM nos fluxos, saldo nos saldos, como somam os
    agregados. Sem a controladora naquela data, ou com ela sem aquele valor, a controlada conta: a
    J&F só publica desde o DFP 2025 e não tem TTM em 2026, então a receita do grupo vem da JBS N.V.
    e a dívida, da J&F (por empresa e data, o grupo inteiro sumia)."""
    fluxo: Series = fato["conta_padrao_id"].map(natureza).eq("FLUXO")
    com_valor: DataFrame = fato.loc[fato["vl_ttm"].where(fluxo, fato["vl_trimestre"]).notna(), ["cnpj_cia", "dt_fim", "conta_padrao_id"]]
    presentes: set[tuple[Hashable, Hashable, Hashable]] = set(zip(com_valor["cnpj_cia"], com_valor["dt_fim"], com_valor["conta_padrao_id"]))
    por_ano: dict[Any, dict[str, set[str]]] = {ano: ancestrais(grupos, ano) for ano in fato["dt_fim"].dt.year.unique()}
    controladas: DataFrame = fato.loc[fato["cnpj_cia"].isin(grupos["filha"]), ["cnpj_cia", "dt_fim", "conta_padrao_id"]].drop_duplicates()
    fora: set[tuple[Hashable, Hashable, Hashable]] = {
        (cnpj, data, conta) for cnpj, data, conta in zip(controladas["cnpj_cia"], controladas["dt_fim"], controladas["conta_padrao_id"])
        if any((pai, data, conta) in presentes for pai in por_ano[data.year].get(cnpj, ()))
    }
    chave: MultiIndex = pd.MultiIndex.from_frame(fato[["cnpj_cia", "dt_fim", "conta_padrao_id"]])
    return pd.Series((~chave.isin(list(fora))).astype(int), index=fato.index)


def aplicar_grupos(dim: pd.DataFrame, grupos: pd.DataFrame) -> pd.DataFrame:
    """Grupo econômico (nome da controladora de topo na base) e listagem do grupo: 'Com ações em bolsa'
    se alguma empresa do grupo tem ações em bolsa (assim o filtro não separa J&F de JBS)."""
    # Grupo na composição do último ano com dados da empresa.
    por_ano: dict[Any, dict[str, set[str]]] = {ano: ancestrais(grupos, ano) for ano in dim["ultimo_periodo"].dt.year.unique()}
    raiz: dict[Any, Any] = {}
    for cnpj, ultimo in zip(dim["cnpj_cia"], dim["ultimo_periodo"]):
        mapa: dict[str, set[str]] = por_ano[ultimo.year]
        topo: list[Any] = sorted(a for a in mapa.get(cnpj, set()) if not mapa.get(a))
        raiz[cnpj] = topo[0] if topo else cnpj
    nomes: DataFrame = dim.set_index("cnpj_cia")["nome"]
    dim = dim.assign(raiz=dim["cnpj_cia"].map(raiz))
    em_bolsa: Series[bool] = dim.groupby("raiz")["acoes_em_bolsa"].any()
    return dim.assign(
        grupo_economico=dim["raiz"].map(nomes).fillna(dim["nome"]),
        listagem_grupo=dim["raiz"].map(em_bolsa).map({True: "Com ações em bolsa", False: "Sem ações em bolsa"}),
    ).drop(columns="raiz")


def dim_empresa(conn: sqlite3.Connection, grupos: pd.DataFrame) -> pd.DataFrame:
    empresas: DataFrame = pd.read_sql(
        """
        SELECT cnpj_cia, MAX(dt_fim) AS ultimo_periodo, MIN(dt_fim) AS primeiro_periodo
        FROM fact_trimestral
        GROUP BY cnpj_cia
        """,
        conn,
        parse_dates=["ultimo_periodo", "primeiro_periodo"],
    )
    # Nome e plano de contas do documento mais recente de cada empresa.
    recentes: DataFrame = pd.read_sql(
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
    cadastro: DataFrame = pd.read_sql(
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
    # Consolidado ou individual (empresas sem controladas) no documento mais recente.
    escopo: DataFrame = pd.read_sql(
        """
        SELECT CNPJ_CIA AS cnpj_cia, MAX(DT_REFER) AS dt_refer, ESCOPO AS escopo
        FROM demonstrativos_brutos
        WHERE DEMONSTRATIVO = 'BPA' AND CD_CONTA = '1'
        GROUP BY CNPJ_CIA
        """,
        conn,
    )
    escopo["demonstrativo_base"] = escopo["escopo"].map({"CON": "Consolidado", "IND": "Individual"})
    # Ações (ou units, BDRs) negociadas em bolsa, pelo FCA mais recente da empresa.
    acoes: DataFrame = pd.read_sql(
        """
        SELECT CNPJ_CIA AS cnpj_cia, CODIGO_NEGOCIACAO AS ticker
        FROM valores_mobiliarios
        WHERE MERCADO = 'Bolsa'
          AND VALOR_MOBILIARIO IN ('Ações Ordinárias', 'Ações Preferenciais', 'Units',
                                   'Certificados de depósito de valores mobiliários')
        """,
        conn,
    )
    # Tickers só no padrão da B3 (ex.: PETR4, B3SA3, IGTI11): o FCA traz alguns códigos internos.
    # A listagem não depende do código: ação com mercado "Bolsa" basta.
    acoes["ticker"] = acoes["ticker"].fillna("").str.strip().str.upper()
    validos: Series = acoes[acoes["ticker"].str.fullmatch(r"[A-Z][A-Z0-9]{3}\d{1,2}")].drop_duplicates()
    tickers = validos.sort_values("ticker").groupby("cnpj_cia")["ticker"].agg(", ".join).rename("tickers")
    dim: DataFrame = (
        empresas.merge(recentes, on="cnpj_cia", how="left")
        .merge(cadastro, on="cnpj_cia", how="left")
        .merge(escopo[["cnpj_cia", "demonstrativo_base"]], on="cnpj_cia", how="left")
        .merge(tickers, left_on="cnpj_cia", right_index=True, how="left")
    )
    # Sem FCA, vale o tipo de mercado do cadastro.
    com_fca: set[Hashable] = set(pd.read_sql("SELECT DISTINCT CNPJ_CIA FROM valores_mobiliarios", conn)["CNPJ_CIA"])
    dim["acoes_em_bolsa"] = dim["cnpj_cia"].isin(set(acoes["cnpj_cia"])) | (
        ~dim["cnpj_cia"].isin(com_fca) & dim["tipo_mercado"].eq("BOLSA"))
    dim = aplicar_de_para_setores(dim.rename(columns={"setor": "setor_cvm"}))
    dim = aplicar_grupos(dim, grupos)
    colunas: list[str] = [
        "cnpj_cia", "nome", "nome_comercial", "cd_cvm", "tickers", "setor", "subsetor", "setor_cvm", "grupo_economico",
        "listagem_grupo", "demonstrativo_base", "situacao", "tipo_mercado", "categoria_registro",
        "controle_acionario", "uf", "plano_contas", "primeiro_periodo", "ultimo_periodo",
    ]
    return dim[colunas].assign(
        primeiro_periodo=lambda d: d["primeiro_periodo"].dt.date,
        ultimo_periodo=lambda d: d["ultimo_periodo"].dt.date,
    )


def dim_subsetor(empresas: pd.DataFrame) -> pd.DataFrame:
    dim: DataFrame = empresas[["subsetor", "setor"]].drop_duplicates().sort_values(["setor", "subsetor"])
    duplicados: Series = dim[dim["subsetor"].duplicated(keep=False)]
    if len(duplicados):
        raise ValueError(f"Subsetor em mais de um setor (confira referencias/setor_por_empresa.csv):\n{duplicados}")
    return dim.reset_index(drop=True)


def dim_conta(conn: sqlite3.Connection) -> pd.DataFrame:
    dim: DataFrame = pd.read_sql(
        """
        SELECT conta_padrao_id, demonstrativo, grupo, nome_exibicao, ordem_exibicao
        FROM dim_conta_padrao
        """,
        conn,
    )
    saldo = dim["conta_padrao_id"].str.startswith(PREFIXOS_SALDO)
    ordem_demonstrativo: DataFrame = dim["demonstrativo"].map(ORDEM_DEMONSTRATIVO).fillna(99).astype(int)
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
    dim: DataFrame = pd.read_sql("SELECT * FROM dim_indicador ORDER BY ordem_exibicao", conn)
    return dim.assign(ordem_grupo=dim["grupo"].map(ORDEM_GRUPO_INDICADOR).fillna(99).astype(int))


ORDEM_GRUPO_METRICA_BANCO: dict[str, int] = {"Capital": 1, "Rentabilidade": 2, "Crédito": 3, "Porte": 4, "Mercado": 5}
ORDEM_GRUPO_METRICA_SEGURO: dict[str, int] = {"Operação": 1, "Previdência": 2, "Capitalização": 3, "Resseguro": 4,
                                              "Rentabilidade": 5, "Capital": 6, "Porte": 7}
# Parquet -> tabela no SQLite (gravadas por 1b_bancos_ifdata.py e 1d_seguros_susep.py; fatos com prefixo
# fact_, como as demais) e colunas exportadas.
CAMADA_BANCOS: dict[str, tuple[str, list[str]]] = {
    "dim_banco": ("dim_banco", ["cod_inst", "nome", "segmento", "controle", "tipo", "cnpj_lider", "cnpj_cia", "listado"]),
    "dim_metrica_banco": ("dim_metrica_banco", ["metrica_id", "grupo", "nome", "unidade", "formula", "polaridade", "ordem"]),
    "fato_bancos": ("fact_bancos", ["cod_inst", "dt_fim", "metrica_id", "valor"]),
}
CAMADA_SEGUROS: dict[str, tuple[str, list[str]]] = {
    "dim_seguradora": ("dim_seguradora", ["cod_seguradora", "nome", "grupo", "mercado_principal", "ramo_principal", "ramo_seguros",
                                          "atuacao_prev_cap", "tipo_resseguro", "cnpj", "cnpj_cia", "listado"]),
    "dim_metrica_seguro": ("dim_metrica_seguro", ["metrica_id", "grupo", "nome", "unidade", "formula", "polaridade", "ordem"]),
    "fato_seguros": ("fact_seguros", ["cod_seguradora", "dt_fim", "metrica_id", "valor"]),
    "fato_seguros_ramo": ("fact_seguros_ramo", ["cod_seguradora", "dt_fim", "ramo", "premios_emitidos", "premios_ganhos",
                                                "sinistros", "comissoes"]),
    "fato_resseguro_ramo": ("fact_resseguro_ramo", ["cod_seguradora", "dt_fim", "ramo", "cessoes", "recuperacoes", "comissoes"]),
    "fato_previdencia": ("fact_previdencia", ["cod_seguradora", "dt_fim", "produto", "contribuicoes", "resgates", "reservas"]),
}


def camada_propria(conn: sqlite3.Connection, camada: dict[str, tuple[str, list[str]]], ordem_grupo: dict[str, int],
                   dim: str, dim_metrica: str, fato: str, chave: str, segmento: str, metrica_porte: str,
                   posicao: str, posicao_segmento: str) -> dict[str, pd.DataFrame]:
    """Tabelas de uma camada própria (bancos pelo IF.data, seguradoras pela SUSEP). Sem a coleta feita,
    tabelas vazias com as colunas, para o Power BI atualizar sem erro. O nome é o eixo dos gráficos:
    nomes repetidos (cooperativas homônimas) ganham o código. Posição pelo porte (metrica_porte) na
    última data da camada, no total e no segmento, para o ranking da página "vs. pares"; quem não
    tem o valor nessa data (parou de reportar) fica sem posição."""
    existentes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    saida: dict[str, pd.DataFrame] = {}
    for nome, (origem, colunas) in camada.items():
        df = pd.read_sql(f"SELECT {', '.join(colunas)} FROM {origem}", conn) if origem in existentes else pd.DataFrame(columns=colunas)
        saida[nome] = df.assign(dt_fim=pd.to_datetime(df["dt_fim"]).dt.date) if "dt_fim" in df else df
    entidades = saida[dim]
    entidades[segmento] = entidades[segmento].fillna("Sem segmento")
    repetido = entidades["nome"].duplicated(keep=False)
    entidades.loc[repetido, "nome"] = entidades.loc[repetido, "nome"] + " (" + entidades.loc[repetido, chave] + ")"
    metricas = saida[dim_metrica]
    saida[dim_metrica] = metricas.assign(ordem_grupo=metricas["grupo"].map(ordem_grupo).fillna(99).astype(int)).sort_values("ordem")
    valores = saida[fato] = saida[fato].assign(valor=saida[fato]["valor"].astype(float))
    porte = valores[valores["metrica_id"] == metrica_porte]
    recente: Series = porte[porte["dt_fim"] == porte["dt_fim"].max()].set_index(chave)["valor"]
    grupos: Series = entidades.set_index(chave)[segmento].reindex(recente.index)
    saida[dim] = entidades.sort_values("nome").assign(**{
        posicao: entidades[chave].map(recente.rank(ascending=False, method="first")).astype("Int64"),
        posicao_segmento: entidades[chave].map(recente.groupby(grupos).rank(ascending=False, method="first")).astype("Int64"),
    })
    return saida


def tabelas_bancos(conn: sqlite3.Connection) -> dict[str, pd.DataFrame]:
    """Camada de bancos (1b_bancos_ifdata.py): posição pelo ativo, no sistema e no segmento."""
    return camada_propria(conn, CAMADA_BANCOS, ORDEM_GRUPO_METRICA_BANCO, "dim_banco", "dim_metrica_banco", "fato_bancos",
                          "cod_inst", "segmento", "ATIVO", "posicao_ativo", "posicao_ativo_segmento")


def tabelas_seguros(conn: sqlite3.Connection) -> dict[str, pd.DataFrame]:
    """Camada de seguros, previdência, capitalização e resseguro (1d_seguros_susep.py): posição pela receita
    operacional (prêmios, contribuições, receitas de capitalização ou cessões), no total e no grupo de comparação."""
    return camada_propria(conn, CAMADA_SEGUROS, ORDEM_GRUPO_METRICA_SEGURO, "dim_seguradora", "dim_metrica_seguro",
                          "fato_seguros", "cod_seguradora", "ramo_principal", "RECEITA_OPERACIONAL",
                          "posicao_porte", "posicao_porte_ramo")


def dim_calendario(fato_contas: pd.DataFrame) -> pd.DataFrame:
    datas: DataFrame = fato_contas["dt_fim"]
    dias: DatetimeIndex = pd.date_range(f"{datas.min().year}-01-01", f"{datas.max().year}-12-31", freq="D")
    calendario = pd.DataFrame({"data": dias})
    data: Series = calendario["data"].dt

    # Primeiro trimestre em que a maioria das empresas já tem TTM de receita. Antes dele (o
    # primeiro ano da base, sem o ano anterior), um agregado TTM reflete só as poucas empresas
    # com exercício deslocado: os gráficos de TTM filtram por periodo_com_ttm.
    receita: DataFrame = fato_contas[fato_contas["conta_padrao_id"] == "DRE_RECEITA_LIQUIDA"]
    cobertura: Series = receita.groupby(receita["dt_fim"].dt.to_period("Q"))["vl_ttm"].apply(lambda s: s.notna().mean())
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
    destino: Path = PASTA_SAIDA / f"{nome}.parquet"
    temporario: Path = destino.with_suffix(".parquet.tmp")
    df.to_parquet(temporario, index=False)
    os.replace(temporario, destino)  # troca atômica: o Power BI nunca lê um arquivo pela metade
    return nome, len(df), destino.stat().st_size / 1e6


def main() -> None:
    if not DB_PATH.exists():
        raise FileNotFoundError(f"Banco SQLite não encontrado em: {DB_PATH.resolve()}")
    PASTA_SAIDA.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True) as conn:
        fato_contas: DataFrame = pd.read_sql(
            """
            SELECT cnpj_cia, dt_fim, ano_fiscal, trimestre_fiscal, tipo_doc, conta_padrao_id,
                   vl_trimestre, vl_acumulado_ano, vl_ttm, origem_trimestre
            FROM fact_trimestral
            """,
            conn,
            parse_dates=["dt_fim"],
        )
        fato_indicadores: DataFrame = pd.read_sql(
            """
            SELECT cnpj_cia, dt_fim, ano_fiscal, trimestre_fiscal, indicador_id, valor
            FROM fact_indicadores
            """,
            conn,
            parse_dates=["dt_fim"],
        )
        grupos: DataFrame = carregar_grupos()
        contas: DataFrame = dim_conta(conn)
        fato_contas["entra_no_agregado"] = marcar_agregado(fato_contas, grupos, contas.set_index("conta_padrao_id")["natureza"])
        tabelas: dict[str, DataFrame] = {
            "dim_empresa": dim_empresa(conn, grupos),
            "dim_conta": contas,
            "dim_indicador": dim_indicador(conn),
            "dim_indicador_componente": pd.read_sql(
                "SELECT * FROM dim_indicador_componente ORDER BY indicador_id, ordem", conn
            ),
            "dim_calendario": dim_calendario(fato_contas),
        }
        tabelas["dim_subsetor"] = dim_subsetor(tabelas["dim_empresa"])
        tabelas.update(tabelas_bancos(conn))
        tabelas.update(tabelas_seguros(conn))
        # As camadas próprias podem ter datas antes do calendário (a da SUSEP baixa o ano anterior ao
        # primeiro, só para o TTM): fora dele, as linhas ficariam sem trimestre nos gráficos.
        inicio = pd.Timestamp(tabelas["dim_calendario"]["data"].min()).date()
        for nome in ("fato_bancos", "fato_seguros", "fato_seguros_ramo", "fato_resseguro_ramo", "fato_previdencia"):
            tabelas[nome] = tabelas[nome][tabelas[nome]["dt_fim"] >= inicio]

    for fato in (fato_contas, fato_indicadores):
        fato["dt_fim"] = fato["dt_fim"].dt.date
        fato[["ano_fiscal", "trimestre_fiscal"]] = fato[["ano_fiscal", "trimestre_fiscal"]].astype("Int64")
    tabelas["fato_contas"] = fato_contas
    tabelas["fato_indicadores"] = fato_indicadores

    por_trimestre: DataFrame = fato_contas.groupby(["cnpj_cia", "dt_fim"])["entra_no_agregado"].agg(["min", "max"])
    fora: int = int((por_trimestre["max"] == 0).sum())
    parcial: int = int(((por_trimestre["min"] == 0) & (por_trimestre["max"] == 1)).sum())
    print(f"Grupos econômicos: {len(grupos)} pares que consolidam; {fora} empresa-trimestres fora dos agregados "
          f"(controladora com os mesmos valores na data) e {parcial} com parte das contas fora.")
    print(f"Exportado para {PASTA_SAIDA.resolve()}:")
    for nome, linhas, megabytes in (gravar(df, nome) for nome, df in tabelas.items()):
        print(f"  {nome + '.parquet':<26} {linhas:>8} linhas  {megabytes:6.2f} MB")


if __name__ == "__main__":
    main()
