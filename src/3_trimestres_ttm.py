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
- Valor de mercado (DER_VALOR_MERCADO, saldo na data): ações em circulação da composição do capital
  (CVM) vezes o fechamento do último pregão do trimestre (B3, 1c_cotacoes_b3.py). Ver valor_de_mercado().

Tudo é feito por datas, não pelo número do trimestre: funciona para exercícios que não
terminam em dezembro.

Uso:
    python 3_trimestres_ttm.py
"""
from typing import Iterator
from pandas._libs.tslibs.timestamps import Timestamp
from typing import Any, Callable
from pandas.core.series import Series
from pandas.core.groupby.generic import DataFrameGroupBy
from typing import Never
from pandas.core.frame import DataFrame
from typing import LiteralString
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

DB_PATH = Path("demonstrativos_cvm.db")
TABELA_SAIDA = "fact_trimestral"

DEMONSTRATIVOS_FLUXO: list[str] = ["DRE", "DFC", "DVA"]
DOCUMENTO: list[str] = ["tipo_doc", "cnpj_cia", "dt_refer"]
# Um trimestre tem de 90 a 92 dias e um ano de 365 ou 366: a folga absorve calendários
# fiscais irregulares, mas recusa períodos de 1 ou 6 meses tomados por trimestre.
DIAS_TRIMESTRE = (85, 95)
DIAS_ANO = (360, 370)
TOLERANCIA = (5000, 0.005)  # R$ 5 mil ou 0,5% do valor, como nas checagens do script 2

# Contas derivadas: (id, grupo, nome, ordem, parcelas). Cada parcela é
# (conta, coeficiente, usar_valor_absoluto, obrigatoria). Parcela opcional ausente conta como
# zero; obrigatória ausente deixa a derivada nula (lacuna visível em vez de valor subestimado).
CONTAS_DERIVADAS: list[tuple[str, str, str, int, list[tuple[str, int, bool, bool]]]] = [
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
    # Bancos: só existem com as contas do plano BANCO (todas obrigatórias).
    ("DER_BANCO_MARGEM_FINANCEIRA", "Resultado", "Margem Financeira (Receitas − Despesas da Intermediação)", 70, [
        ("DRE_BANCO_RECEITA_INTERMEDIACAO", 1, False, True),
        ("DRE_BANCO_DESPESA_INTERMEDIACAO", 1, False, True),  # despesas vêm negativas
    ]),
    ("DER_BANCO_RESULTADO_ANTES_PDD", "Resultado", "Resultado antes da PDD e dos Tributos", 80, [
        ("DRE_LAIR", 1, False, True),
        ("DRE_BANCO_PDD", -1, False, True),  # PDD vem negativa: somá-la de volta
    ]),
    # Seguradoras: a receita das operações (prêmios ou receita de seguro) mais as comissões das
    # corretoras do grupo (a BB Seguridade, holding, vive de comissões e equivalência).
    ("DER_SEG_RECEITAS_OPERACIONAIS", "Resultado", "Receitas de Seguros e Comissões", 85, [
        ("DRE_SEG_RECEITAS", 1, False, True),
        ("DRE_SEG_RECEITA_COMISSOES", 1, False, False),
    ]),
]

VALOR_MERCADO = ("DER_VALOR_MERCADO", "Mercado", "Valor de Mercado", 90)
ARQUIVO_UNITS = Path("referencias") / "units_b3.csv"
ARQUIVO_TICKERS = Path("referencias") / "tickers_complementares.csv"  # códigos que faltam ou vêm inválidos no FCA
TIPOS_ACAO = ("Ações Ordinárias", "Ações Preferenciais", "Units")
SALTO_UNIDADE = 200   # valor bruto (ações × preço) que muda mais que isso de um trimestre ao outro: troca de unidade
PICO_ISOLADO = 5      # valor de mercado tantas vezes acima (ou abaixo) dos dois trimestres vizinhos: descartado

COLUNAS_VALOR: list[str] = ["vl_trimestre", "vl_acumulado_ano", "vl_ttm"]
COLUNAS_SAIDA: list[str] = [
    "cnpj_cia", "denom_cia", "dt_fim", "ano_fiscal", "trimestre_fiscal", "tipo_doc",
    "demonstrativo_padrao", "conta_padrao_id", *COLUNAS_VALOR, "origem_trimestre",
]

DDL_SAIDA: LiteralString = f"""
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
    df: DataFrame = pd.read_sql(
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
    fluxos: DataFrame = df[df["demonstrativo_padrao"].isin(DEMONSTRATIVOS_FLUXO)]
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
    fluxos: DataFrame = df[df["demonstrativo_padrao"].isin(DEMONSTRATIVOS_FLUXO)].join(ini_doc, on=DOCUMENTO)
    duracao = (fluxos["dt_fim_exerc"] - fluxos["dt_ini_exerc"]).dt.days + 1
    eh_acumulado: DataFrame = fluxos["dt_ini_exerc"] == fluxos["ini_exercicio"]
    periodo: list[str] = ["cnpj_cia", "conta_padrao_id", "dt_fim_exerc"]

    # Só com ~3 meses: há ITRs com "trimestre" de um mês preenchido por engano.
    informados = (
        fluxos[~eh_acumulado & duracao.between(*DIAS_TRIMESTRE)]
        .sort_values("tipo_doc")
        .drop_duplicates(periodo)[periodo + ["vl_padrao"]]
        .rename(columns={"vl_padrao": "vl_informado"})
    )

    # Mesmo período em dois documentos: prefere a DFP (anual, auditada). 'DFP' < 'ITR'.
    ytd: DataFrame = (
        fluxos[eh_acumulado]
        .sort_values("tipo_doc")
        .drop_duplicates(["cnpj_cia", "conta_padrao_id", "dt_ini_exerc", "dt_fim_exerc"])
        .sort_values(["cnpj_cia", "conta_padrao_id", "dt_ini_exerc", "dt_fim_exerc"])
    )
    por_exercicio: DataFrameGroupBy = ytd.groupby(["cnpj_cia", "conta_padrao_id", "dt_ini_exerc"])
    fim_anterior: Series = por_exercicio["dt_fim_exerc"].shift()
    inicio_trimestre: Never = (fim_anterior + pd.Timedelta(days=1)).fillna(ytd["dt_ini_exerc"])
    dias: Never = (ytd["dt_fim_exerc"] - inicio_trimestre).dt.days + 1
    # Sem o acumulado anterior (ex.: ITR faltando), a diferença cobriria mais de um trimestre:
    # fica nula em vez de errada.
    diferenca: DataFrame = (ytd["vl_padrao"] - por_exercicio["vl_padrao"].shift().fillna(0)).where(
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
    mes: Callable[[Any], Any] = lambda serie: serie.dt.to_period("M")  # noqa: E731
    ytd = ytd.assign(
        mes_ini=mes(ytd["dt_ini_exerc"]),
        mes_fim=mes(ytd["dt_fim_exerc"]),
        mes_ini_ant=mes(ytd["dt_ini_exerc"] - pd.DateOffset(years=1)),
        mes_fim_ant=mes(ytd["dt_fim_exerc"] - pd.DateOffset(years=1)),
        ano_completo=((ytd["dt_fim_exerc"] - ytd["dt_ini_exerc"]).dt.days + 1).between(*DIAS_ANO),
    )
    chave_conta: list[str] = ["cnpj_cia", "conta_padrao_id"]
    acumulado_ant: DataFrame = ytd[chave_conta + ["mes_ini", "mes_fim", "vl_acumulado_ano"]].rename(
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
    bp: DataFrame = df[df["demonstrativo_padrao"] == "BP"].join(ini_doc, on=DOCUMENTO)
    bp = bp.sort_values("tipo_doc").drop_duplicates(["cnpj_cia", "conta_padrao_id", "dt_fim_exerc"])
    return bp.assign(vl_trimestre=bp["vl_padrao"], vl_acumulado_ano=np.nan, vl_ttm=np.nan, origem_trimestre="SALDO")


def rotular_periodo(base: pd.DataFrame) -> pd.DataFrame:
    """Ano fiscal (ano em que o exercício termina) e trimestre fiscal (1 a 4)."""
    dias_no_exercicio = (base["dt_fim_exerc"] - base["ini_exercicio"]).dt.days + 1
    trimestre = (dias_no_exercicio / 91.3).round().clip(1, 4)
    ano = (base["ini_exercicio"] + pd.Timedelta(days=364)).dt.year
    return base.assign(trimestre_fiscal=trimestre.astype("Int64"), ano_fiscal=ano.astype("Int64"))


def calcular_derivadas(base: pd.DataFrame) -> pd.DataFrame:
    chave: list[str] = ["cnpj_cia", "dt_fim"]
    rotulos: DataFrame = base.drop_duplicates(chave)[chave + ["denom_cia", "ano_fiscal", "trimestre_fiscal"]]
    largas: dict[str, DataFrame] = {
        coluna: base.pivot_table(index=chave, columns="conta_padrao_id", values=coluna, aggfunc="first")
        for coluna in COLUNAS_VALOR
    }
    resultados: list[Any] = []
    for conta_id, _grupo, _nome, _ordem, parcelas in CONTAS_DERIVADAS:
        colunas: dict[Any, Any] = {}
        for coluna, larga in largas.items():
            total: Series[Timestamp] = pd.Series(0.0, index=larga.index)
            for conta, coeficiente, usar_abs, obrigatoria in parcelas:
                valores: DataFrame | Series[Timestamp] = larga[conta] if conta in larga else pd.Series(np.nan, index=larga.index)
                valores = valores.abs() if usar_abs else valores
                total = total + coeficiente * (valores if obrigatoria else valores.fillna(0))
            colunas[coluna] = total
        derivada: DataFrame = pd.DataFrame(colunas).dropna(how="all").reset_index()
        resultados.append(derivada.assign(conta_padrao_id=conta_id))
    derivadas = pd.concat(resultados, ignore_index=True).merge(rotulos, on=chave, how="left")
    return derivadas.assign(demonstrativo_padrao="DERIVADA", tipo_doc=None, origem_trimestre=None)


def valor_de_mercado(conn: sqlite3.Connection, base: pd.DataFrame) -> pd.DataFrame:
    """Valor de mercado por empresa e fim de trimestre (calendário), em linhas de fact_trimestral.

    Ações em circulação (integralizadas − tesouraria, ON e PN) do documento da data vezes o preço de
    cada classe: o fechamento do papel mais líquido da classe no trimestre, ou a unit dividida pelas
    ações por unit (referencias/units_b3.csv) quando ela negocia mais que o papel da classe (a ON
    avulsa do BTG, rara, sai pelo dobro da parte dela na unit); sem nenhum dos dois, o preço da
    outra classe.
    A CVM publica a quantidade em ações ou em milhares de ações, sem dizer qual, e a mesma empresa
    troca de unidade entre formulários. Cada data vota na escala (1 ou 1.000) que deixa o P/VP (sem
    PL positivo, o preço sobre a receita) mais perto de 1; a escala vale para o trecho inteiro de
    datas seguidas sem salto de SALTO_UNIDADE vezes no valor bruto, que só a troca de unidade
    explica (desdobramento e grupamento mexem no preço na direção oposta). A maioria do trecho
    decide, então um PL quase nulo ou uma margem fina numa data não vira a escala. Depois, um
    trimestre PICO_ISOLADO vezes acima ou abaixo dos dois vizinhos sai: quantidade digitada errada
    na CVM ou grupamento que já está nas ações mas não no preço. Sem as tabelas de cotações e
    composição, não calcula nada.
    """
    existentes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if not {"cotacoes_trimestre", "composicao_capital", "valores_mobiliarios"} <= existentes:
        return pd.DataFrame(columns=COLUNAS_SAIDA)
    tickers = pd.read_sql(
        f"SELECT DISTINCT CNPJ_CIA AS cnpj_cia, UPPER(TRIM(CODIGO_NEGOCIACAO)) AS ticker FROM valores_mobiliarios "
        f"WHERE MERCADO = 'Bolsa' AND VALOR_MOBILIARIO IN ({', '.join('?' for _ in TIPOS_ACAO)})", conn, params=TIPOS_ACAO)
    if ARQUIVO_TICKERS.exists():
        complementares = pd.read_csv(ARQUIVO_TICKERS, sep=";", dtype=str)[["cnpj_cia", "ticker"]]
        tickers = pd.concat([complementares.assign(ticker=complementares["ticker"].str.strip().str.upper()), tickers], ignore_index=True)
    raizes = tickers.assign(raiz=tickers["ticker"].str[:4]).drop_duplicates(["raiz"])[["raiz", "cnpj_cia"]]
    cot = pd.read_sql("SELECT ticker, raiz, dt_fim, preco, volume FROM cotacoes_trimestre", conn, parse_dates=["dt_fim"]).merge(raizes, on="raiz")
    sufixo = cot["ticker"].str[4:]
    cot["classe"] = sufixo.map(lambda s: "ON" if s == "3" else "PN" if s in ("4", "5", "6", "7", "8") else "UNIT" if s == "11" else None)
    units = pd.read_csv(ARQUIVO_UNITS, sep=";", dtype={"acoes_por_unit": float}) if ARQUIVO_UNITS.exists() else pd.DataFrame(columns=["ticker", "acoes_por_unit"])
    cot = cot.merge(units[["ticker", "acoes_por_unit"]], on="ticker", how="left")
    cot = cot[cot["classe"].notna() & ((cot["classe"] != "UNIT") | cot["acoes_por_unit"].notna())]
    cot.loc[cot["classe"] == "UNIT", "preco"] = cot["preco"] / cot["acoes_por_unit"]
    mais_liquido = cot.sort_values("volume").drop_duplicates(["cnpj_cia", "dt_fim", "classe"], keep="last")
    precos = mais_liquido.pivot_table(index=["cnpj_cia", "dt_fim"], columns="classe", values=["preco", "volume"], aggfunc="first")
    volumes = precos["volume"].reindex(columns=["ON", "PN", "UNIT"]).fillna(0).add_prefix("vol_")
    precos = precos["preco"].reindex(columns=["ON", "PN", "UNIT"]).join(volumes)

    comp = pd.read_sql("SELECT * FROM composicao_capital", conn, parse_dates=["DT_REFER"])
    comp = comp.sort_values(["TIPO_DOC", "VERSAO"]).drop_duplicates(["CNPJ_CIA", "DT_REFER"], keep="last")  # DFP vence ITR
    comp = comp.rename(columns={"CNPJ_CIA": "cnpj_cia", "DT_REFER": "dt_fim"}).set_index(["cnpj_cia", "dt_fim"])
    on = (comp["QT_ACAO_ORDIN_CAP_INTEGR"].fillna(0) - comp["QT_ACAO_ORDIN_TESOURO"].fillna(0)).clip(lower=0)
    pn = (comp["QT_ACAO_PREF_CAP_INTEGR"].fillna(0) - comp["QT_ACAO_PREF_TESOURO"].fillna(0)).clip(lower=0)
    m = pd.DataFrame({"on": on, "pn": pn}).join(precos, how="inner")
    pela_unit = lambda classe: m["UNIT"].where(m["vol_UNIT"] > m[f"vol_{classe}"])
    preco_on = pela_unit("ON").fillna(m["ON"]).fillna(m["UNIT"]).fillna(m["PN"])
    preco_pn = pela_unit("PN").fillna(m["PN"]).fillna(m["UNIT"]).fillna(m["ON"])
    bruto = m["on"] * preco_on.fillna(0) + m["pn"] * preco_pn.fillna(0)
    bruto = bruto[bruto > 0].sort_index()

    valores = base.pivot_table(index=["cnpj_cia", "dt_fim"], columns="conta_padrao_id", values="vl_trimestre", aggfunc="first")
    ttm = base.pivot_table(index=["cnpj_cia", "dt_fim"], columns="conta_padrao_id", values="vl_ttm", aggfunc="first")
    pl = (valores.get("BP_PATRIMONIO_LIQUIDO") - valores.get("BP_PL_NAO_CONTROLADORES", 0).fillna(0)).reindex(bruto.index)
    receita = ttm.get("DRE_RECEITA_LIQUIDA").reindex(bruto.index) if "DRE_RECEITA_LIQUIDA" in ttm else pd.Series(np.nan, index=bruto.index)
    referencia = pl.where(pl > 0, receita.where(receita > 0))
    distancia = lambda escala: (np.log10(bruto * escala / referencia)).abs()
    voto = pd.Series(np.where(distancia(1000) < distancia(1), 1000.0, 1.0), index=bruto.index).where(referencia.notna())
    salto = np.log10(bruto).groupby(level="cnpj_cia").diff().abs() > np.log10(SALTO_UNIDADE)
    trecho = [bruto.index.get_level_values("cnpj_cia"), salto.groupby(level="cnpj_cia").cumsum()]
    fatia_mil = (voto == 1000).groupby(trecho).transform("sum") / voto.notna().groupby(trecho).transform("sum")
    escala = pd.Series(np.select([fatia_mil > 0.5, fatia_mil < 0.5], [1000.0, 1.0], np.nan), index=bruto.index)
    valor = bruto * escala.fillna(voto).fillna(1.0)  # empate: o voto da própria data; sem referência: 1

    log_valor = np.log10(valor)
    antes = log_valor - log_valor.groupby(level="cnpj_cia").shift(1)
    depois = log_valor - log_valor.groupby(level="cnpj_cia").shift(-1)
    pico = (antes.abs() > np.log10(PICO_ISOLADO)) & (depois.abs() > np.log10(PICO_ISOLADO)) & (np.sign(antes) == np.sign(depois))
    print(f"Valor de mercado: {int(salto.sum())} trocas de unidade nas ações; {int(pico.sum())} trimestres isolados descartados")
    valor = valor[~pico].rename("vl_trimestre").reset_index()

    rotulos = base.drop_duplicates(["cnpj_cia", "dt_fim"])[["cnpj_cia", "dt_fim", "denom_cia", "ano_fiscal", "trimestre_fiscal"]]
    valor = valor.merge(rotulos, on=["cnpj_cia", "dt_fim"], how="inner")
    return valor.assign(conta_padrao_id=VALOR_MERCADO[0], demonstrativo_padrao="DERIVADA", tipo_doc=None,
                        vl_acumulado_ano=np.nan, vl_ttm=np.nan, origem_trimestre=None)[COLUNAS_SAIDA]


def taxa_reapresentacao(fluxos: pd.DataFrame) -> tuple[int, int]:
    """Onde há trimestre informado e diferença de acumulados, quantos não batem.

    Não bater indica que a empresa reapresentou um trimestre anterior do mesmo ano: é por
    isso que o informado tem preferência.
    """
    ambos: DataFrame = fluxos.dropna(subset=["vl_informado", "vl_diferenca"])
    diferenca: DataFrame = (ambos["vl_informado"] - ambos["vl_diferenca"]).abs()
    limite: DataFrame = (ambos["vl_informado"].abs() * TOLERANCIA[1]).clip(lower=TOLERANCIA[0])
    return len(ambos), int((diferenca > limite).sum())


def main() -> None:
    if not DB_PATH.exists():
        raise FileNotFoundError(f"Banco SQLite não encontrado em: {DB_PATH.resolve()}")

    with sqlite3.connect(DB_PATH, autocommit=False) as conn:
        df: DataFrame = carregar(conn)
        ini_doc: Series = inicio_exercicio(df)
        fluxos: DataFrame = isolar_trimestres(df, ini_doc)
        saldos: DataFrame = saldos_balanco(df, ini_doc)

        base: DataFrame = rotular_periodo(pd.concat([fluxos, saldos], ignore_index=True))
        nomes_atuais: Series = df.sort_values("dt_refer").groupby("cnpj_cia")["denom_cia"].last()
        base = base.assign(dt_fim=base["dt_fim_exerc"], denom_cia=base["cnpj_cia"].map(nomes_atuais))
        derivadas: DataFrame = calcular_derivadas(base)
        mercado: DataFrame = valor_de_mercado(conn, base)
        saida: DataFrame = pd.concat([base[COLUNAS_SAIDA], derivadas[COLUNAS_SAIDA], mercado], ignore_index=True)
        saida["dt_fim"] = saida["dt_fim"].dt.strftime("%Y-%m-%d")

        conn.executescript(DDL_SAIDA)
        linhas: Iterator[tuple[Any, ...]] = saida.astype(object).where(saida.notna(), None).itertuples(index=False, name=None)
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
            [(conta_id, grupo, nome, ordem) for conta_id, grupo, nome, ordem, _ in CONTAS_DERIVADAS] + [VALOR_MERCADO],
        )
        conn.commit()

    comparados, reapresentados = taxa_reapresentacao(fluxos)
    origem: Never = fluxos["origem_trimestre"].value_counts() / len(fluxos)
    print(f"{TABELA_SAIDA}: {len(saida)} linhas, {saida['cnpj_cia'].nunique()} empresas.")
    print(f"\nContas de fluxo (DRE, DFC, DVA): {len(fluxos)} períodos acumulados lidos")
    print(f"  trimestre isolado informado pela empresa:   {origem.get('INFORMADO', 0):7.2%}")
    print(f"  trimestre isolado por diferença de YTD:     {origem.get('DIFERENCA_YTD', 0):7.2%}")
    print(f"  sem trimestre isolado (ITR anterior falta): {fluxos['origem_trimestre'].isna().mean():7.2%}")
    print(f"  com TTM:                                    {fluxos['vl_ttm'].notna().mean():7.2%}")
    taxa: float = reapresentados / comparados if comparados else 0.0
    print(f"  trimestres afetados por reapresentação de trimestre anterior: {taxa:.2%} de {comparados}")
    print(f"\nValor de mercado: {len(mercado)} empresa-trimestres de {mercado['cnpj_cia'].nunique()} empresas.")
    print("\nContas derivadas (linhas com algum valor):")
    for conta_id, *_ in CONTAS_DERIVADAS:
        print(f"  {conta_id:<28} {int((derivadas['conta_padrao_id'] == conta_id).sum()):>6}")


if __name__ == "__main__":
    main()
