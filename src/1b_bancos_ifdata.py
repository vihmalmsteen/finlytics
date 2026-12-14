"""Camada de bancos: coleta o IF.data do Banco Central e calcula os indicadores bancários.

O IF.data traz os números de todos os bancos num plano de contas único do Banco Central (por
conglomerado prudencial), o que torna os índices comparáveis entre eles. Aqui entram os
conglomerados dos segmentos S1 a S4 e os bancos listados na CVM, mesmo de outro segmento.

Relatórios usados (conglomerados prudenciais e instituições independentes, tipo 1):
- 1 Resumo: ativo total, carteira de crédito, captações, patrimônio líquido;
- 4 Demonstração de Resultado: resultado de intermediação, perdas com crédito (PDD), serviços,
  despesas de pessoal, administrativas e tributárias, resultado antes dos tributos, lucro. O
  layout mudou em 2025 (Res. CMN 4.966); as regras de MAPA_COLUNAS cobrem os dois. Os valores vêm
  acumulados no semestre (março e setembro = trimestre; junho e dezembro = semestre);
- 5 Informações de Capital: índices de Basileia, capital principal e nível I, razão de
  alavancagem, ativos ponderados pelo risco (RWA);
- 16 Carteira por instrumentos financeiros (desde 2025): inadimplência e ativos problemáticos;
- 8 Carteira por nível de risco (até 2024, só por conglomerado financeiro): parcela E a H.

Grava ifdata_instituicao e ifdata_valores (dados como vieram, só do universo) e
fact_bancos / dim_banco / dim_metrica_banco (indicadores por banco e trimestre).

Uso:
    python src/1b_bancos_ifdata.py                  # últimos 6 anos
    python src/1b_bancos_ifdata.py --anos 2025 2026
    python src/1b_bancos_ifdata.py --sem-coleta     # só recalcula os indicadores com o que já está no banco
"""
import argparse
import re
import sqlite3
import unicodedata
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

DB_PATH = Path("demonstrativos_cvm.db")
URL = "https://olinda.bcb.gov.br/olinda/servico/IFDATA/versao/v1/odata"
SEGMENTOS = ("S1", "S2", "S3", "S4")
RELATORIOS_PRUDENCIAL = ("1", "4", "5", "16")   # tipo 1: conglomerado prudencial / instituição independente
RELATORIO_RISCO_FINANCEIRO = "8"                # tipo 2: conglomerado financeiro (carteira AA–H, até 2024)
CONTROLE = {1: "Público", 2: "Privado nacional", 3: "Privado estrangeiro"}
TIPO_CONSOLIDADO = {"B1": "Banco comercial/múltiplo", "B2": "Banco de investimento/múltiplo sem carteira comercial",
                    "B3S": "Cooperativa singular", "B3C": "Cooperativa central", "B4": "Banco de desenvolvimento",
                    "N1": "Não bancário de crédito", "N2": "Não bancário de mercado de capitais", "N4": "Instituição de pagamento"}

DDL = """
CREATE TABLE IF NOT EXISTS ifdata_instituicao (
    ano_mes        TEXT NOT NULL,
    cod_inst       TEXT NOT NULL,      -- conglomerado prudencial (C00...) ou instituição independente
    nome           TEXT,
    segmento       TEXT,               -- S1 a S5
    cnpj_lider     TEXT,               -- raiz (8 dígitos) do CNPJ da instituição líder
    controle       TEXT,
    tipo           TEXT,
    cod_financeiro TEXT,               -- conglomerado financeiro (relatório de risco até 2024)
    PRIMARY KEY (ano_mes, cod_inst)
);
CREATE TABLE IF NOT EXISTS ifdata_valores (
    ano_mes        TEXT NOT NULL,
    cod_inst       TEXT NOT NULL,
    relatorio      TEXT NOT NULL,
    grupo          TEXT NOT NULL,
    coluna         TEXT NOT NULL,
    saldo          REAL,
    PRIMARY KEY (ano_mes, cod_inst, relatorio, grupo, coluna)
);
"""

DDL_DERIVADAS = """
DROP TABLE IF EXISTS fact_bancos;
DROP TABLE IF EXISTS dim_banco;
DROP TABLE IF EXISTS dim_metrica_banco;
CREATE TABLE dim_banco (
    cod_inst     TEXT PRIMARY KEY,
    nome         TEXT,
    segmento     TEXT,
    controle     TEXT,
    tipo         TEXT,
    cnpj_lider   TEXT,
    cnpj_cia     TEXT,                 -- empresa da CVM do mesmo CNPJ (bancos listados)
    listado      TEXT NOT NULL         -- 'Listado' ou 'Não listado'
);
CREATE TABLE dim_metrica_banco (
    metrica_id   TEXT PRIMARY KEY,
    grupo        TEXT NOT NULL,
    nome         TEXT NOT NULL,
    unidade      TEXT NOT NULL,        -- 'R$', '%' (fração) ou 'x'
    formula      TEXT NOT NULL,
    polaridade   INTEGER NOT NULL,
    ordem        INTEGER NOT NULL
);
CREATE TABLE fact_bancos (
    cod_inst     TEXT NOT NULL,
    dt_fim       TEXT NOT NULL,
    metrica_id   TEXT NOT NULL,
    valor        REAL NOT NULL,
    PRIMARY KEY (cod_inst, dt_fim, metrica_id)
);
"""

# Coluna do IF.data (nome sem a fórmula "(x) = ...", minúsculo, sem acentos) -> conta. Contas de
# resultado (FLUXOS) vêm acumuladas no semestre; várias linhas da mesma conta somam.
MAPA_COLUNAS: list[tuple[str, str, str]] = [
    ("1", r"ativo total", "ATIVO"),
    ("1", r"carteira de credito(?: classificada)?", "CARTEIRA"),   # "Classificada" até 2024
    ("1", r"captacoes", "CAPTACOES"),
    ("1", r"patrimonio liquido", "PL"),
    ("5", r"indice de basileia", "BASILEIA"),
    ("5", r"indice de capital principal", "CAPITAL_PRINCIPAL"),
    ("5", r"indice de capital nivel i", "NIVEL1"),
    ("5", r"razao de alavancagem", "RAZAO_ALAVANCAGEM"),
    ("5", r"ativos ponderados pelo risco", "RWA"),
    ("4", r"lucro liquido", "LUCRO"),
    ("4", r"resultado antes da tributacao.*", "LAIR"),
    ("4", r"resultado de intermediacao financeira", "RIF"),        # já descontada a PDD
    # PDD: até 2024 "Resultado de Provisão para Créditos de Difícil Liquidação"; desde 2025 o
    # total "Resultado com Perda Esperada" (as subcontas "... de TVM", "... de Operações de
    # Crédito" etc. não casam com o nome exato).
    ("4", r"resultado de provisao para creditos de dificil liquidacao|resultado com perda esperada", "PDD"),
    # Serviços: tarifas e prestação de serviços; desde 2025 os serviços de pagamento (cartões)
    # saem num grupo próprio, que entra aqui para a série não quebrar.
    ("4", r"rendas de prestacao de servicos|rendas de tarifas bancarias|outras rendas de prestacao de servicos"
          r"|resultado com transacoes de pagamento", "SERVICOS"),
    ("4", r"despesas de pessoal", "PESSOAL"),
    ("4", r"despesas administrativas", "ADMINISTRATIVAS"),
    ("4", r"despesas tributarias", "TRIBUTARIAS"),
    ("16", r"inadimplencia", "INADIMPLENTE"),
    ("16", r"ativos problematicos", "PROBLEMATICOS"),
    ("16", r"total geral", "CARTEIRA_CLASSIFICADA"),
    ("8", r"[efgh]", "CARTEIRA_E_H"),
    ("8", r"total geral", "CARTEIRA_RISCO_TOTAL"),
]
FLUXOS = ("LUCRO", "LAIR", "RIF", "PDD", "SERVICOS", "PESSOAL", "ADMINISTRATIVAS", "TRIBUTARIAS")

# (id, grupo, nome, unidade, fórmula, polaridade). A ordem é a de exibição.
METRICAS: list[tuple[str, str, str, str, str, int]] = [
    ("BASILEIA", "Capital", "Índice de Basileia", "%", "Patrimônio de referência / ativos ponderados pelo risco (RWA)", 1),
    ("CAPITAL_PRINCIPAL", "Capital", "Índice de Capital Principal", "%", "Capital principal / RWA", 1),
    ("NIVEL1", "Capital", "Índice de Capital Nível I", "%", "Patrimônio de referência nível I / RWA", 1),
    ("RAZAO_ALAVANCAGEM", "Capital", "Razão de Alavancagem", "%", "Nível I / exposição total, sem ponderação de risco", 1),
    ("ROE", "Rentabilidade", "ROE", "%", "Lucro líquido TTM / PL médio", 1),
    ("ROA", "Rentabilidade", "ROA", "%", "Lucro líquido TTM / ativo total médio", 1),
    ("NIM", "Rentabilidade", "Margem Financeira (NIM)", "%",
     "Resultado de intermediação antes da PDD TTM / ativo total médio", 1),
    ("EFICIENCIA", "Rentabilidade", "Índice de Eficiência", "%",
     "|Pessoal + administrativas| / (resultado antes dos tributos e participações + |PDD| + |pessoal + administrativas|), TTM", -1),
    ("COBERTURA_SERVICOS", "Rentabilidade", "Receitas de Serviços / Despesas de Pessoal e Adm.", "%",
     "Tarifas, serviços e pagamentos TTM / |pessoal + administrativas| TTM", 1),
    ("CUSTO_CREDITO", "Crédito", "Custo do Crédito", "%", "|PDD TTM| / carteira de crédito média", -1),
    ("INADIMPLENCIA", "Crédito", "Inadimplência (desde 2025)", "%", "Carteira inadimplente / carteira classificada (relatório 16)", -1),
    ("ATIVOS_PROBLEMATICOS", "Crédito", "Ativos Problemáticos (desde 2025)", "%", "Ativos problemáticos / carteira classificada (relatório 16)", -1),
    ("CARTEIRA_E_H", "Crédito", "Carteira E–H (até 2024)", "%", "Carteira de risco E a H / carteira classificada (conglomerado financeiro)", -1),
    ("ATIVO", "Porte", "Ativo Total", "R$", "Ativo total", 0),
    ("CARTEIRA", "Porte", "Carteira de Crédito", "R$", "Carteira de crédito", 0),
    ("CAPTACOES", "Porte", "Captações", "R$", "Captações", 0),
    ("PL", "Porte", "Patrimônio Líquido", "R$", "Patrimônio líquido", 1),
    ("LUCRO_TTM", "Porte", "Lucro Líquido (TTM)", "R$", "Lucro líquido dos últimos 12 meses", 1),
    # Múltiplos dos bancos listados: vêm da empresa da CVM do mesmo CNPJ (valor de mercado na B3 sobre
    # o balanço IFRS publicado), não do conglomerado prudencial.
    ("P_L", "Mercado", "P/L", "x", "Valor de mercado / lucro da controladora TTM (empresa listada, balanço da CVM)", 0),
    ("P_VP", "Mercado", "P/VP", "x", "Valor de mercado / PL dos controladores (empresa listada, balanço da CVM)", 0),
    ("DY", "Mercado", "Dividend Yield", "%", "Dividendos e JCP pagos TTM / valor de mercado (empresa listada)", 0),
]
MULTIPLOS_CVM = {"MULT_PL": "P_L", "MULT_PVP": "P_VP", "MULT_DY": "DY"}


def normalizar(texto: str | None) -> str:
    sem_acento = "".join(ch for ch in unicodedata.normalize("NFKD", texto or "") if not unicodedata.combining(ch))
    return " ".join(sem_acento.lower().split())


def nome_coluna(coluna: str) -> str:
    """'Índice de Basileia  (n) = (e) / (j)' -> 'indice de basileia'."""
    return normalizar(re.sub(r"\s*\(.*$", "", coluna.replace("\n", " ")))


def criar_sessao() -> requests.Session:
    sessao = requests.Session()
    sessao.mount("https://", HTTPAdapter(max_retries=Retry(total=4, backoff_factor=2,
                                                            status_forcelist=(429, 500, 502, 503, 504))))
    return sessao


def obter(sessao: requests.Session, recurso: str, params: dict) -> list[dict]:
    resposta = sessao.get(f"{URL}/{recurso}", params={**params, "$format": "json"}, timeout=300)
    resposta.raise_for_status()
    return resposta.json()["value"]


def cadastro(sessao: requests.Session, ano_mes: str) -> pd.DataFrame:
    return pd.DataFrame(obter(sessao, "IfDataCadastro(AnoMes=@AnoMes)", {"@AnoMes": ano_mes}))


def valores(sessao: requests.Session, ano_mes: str, tipo: int, relatorio: str) -> pd.DataFrame:
    linhas = obter(
        sessao,
        "IfDataValores(AnoMes=@AnoMes,TipoInstituicao=@TipoInstituicao,Relatorio=@Relatorio)",
        {"@AnoMes": ano_mes, "@TipoInstituicao": tipo, "@Relatorio": f"'{relatorio}'",
         "$select": "CodInst,Grupo,NomeColuna,Saldo"},
    )
    df = pd.DataFrame(linhas, columns=["CodInst", "Grupo", "NomeColuna", "Saldo"])
    # A API repete cada linha (uma por coluna do relatório na tela): fica uma.
    return df.assign(Grupo=df["Grupo"].fillna("")).drop_duplicates(["CodInst", "Grupo", "NomeColuna"])


def raizes_listadas(conn: sqlite3.Connection) -> set[str]:
    """Raízes de CNPJ (8 dígitos) das empresas da CVM com documentos do plano dos bancos."""
    cnpjs = [r[0] for r in conn.execute("SELECT DISTINCT cnpj_cia FROM plano_contas_documento WHERE plano_contas = 'BANCO'")]
    return {re.sub(r"\D", "", c)[:8] for c in cnpjs}


def conglomerados(cad: pd.DataFrame) -> pd.DataFrame:
    """Uma linha por conglomerado prudencial (ou instituição independente), como no relatório tipo 1."""
    cad = cad.assign(cod=cad["CodConglomeradoPrudencial"].fillna(cad["CodInst"]))
    lider = cad[cad["CodInst"] == cad["CnpjInstituicaoLider"]].drop_duplicates("cod").set_index("cod")
    primeiro = cad.drop_duplicates("cod").set_index("cod")
    base = primeiro.copy()
    for coluna in ("NomeInstituicao", "Tc", "Tcb"):
        base[coluna] = lider[coluna].reindex(base.index).fillna(primeiro[coluna])
    base["Sr"] = cad.dropna(subset=["Sr"]).groupby("cod")["Sr"].min().reindex(base.index)
    base["cod_financeiro"] = cad.dropna(subset=["CodConglomeradoFinanceiro"]).groupby("cod")["CodConglomeradoFinanceiro"].first().reindex(base.index)
    return pd.DataFrame({
        "cod_inst": base.index,
        "nome": base["NomeInstituicao"].values,
        "segmento": base["Sr"].values,
        "cnpj_lider": base["CnpjInstituicaoLider"].fillna(base["CodInst"]).str[:8].values,
        "controle": pd.to_numeric(base["Tc"], errors="coerce").map(CONTROLE).values,
        "tipo": base["Tcb"].map(TIPO_CONSOLIDADO).fillna(base["Tcb"]).values,
        "cod_financeiro": base["cod_financeiro"].values,
    })


def trimestres(anos: list[int]) -> list[str]:
    hoje = date.today()
    return [f"{a}{m:02d}" for a in sorted(anos) for m in (3, 6, 9, 12) if date(a, m, 28) < hoje]


def coletar(conn: sqlite3.Connection, anos: list[int]) -> None:
    sessao = criar_sessao()
    listados = raizes_listadas(conn)
    for ano_mes in trimestres(anos):
        cad = cadastro(sessao, ano_mes)
        if cad.empty:
            print(f"{ano_mes}: sem cadastro publicado, pulando.")
            continue
        insts = conglomerados(cad)
        universo = insts[insts["segmento"].isin(SEGMENTOS) | insts["cnpj_lider"].isin(listados)]
        partes = []
        for relatorio in RELATORIOS_PRUDENCIAL:
            v = valores(sessao, ano_mes, 1, relatorio)
            partes.append(v[v["CodInst"].isin(universo["cod_inst"])].assign(relatorio=relatorio))
        v = valores(sessao, ano_mes, 2, RELATORIO_RISCO_FINANCEIRO)
        mapa_fin = universo.dropna(subset=["cod_financeiro"]).drop_duplicates("cod_financeiro").set_index("cod_financeiro")["cod_inst"]
        v = v[v["CodInst"].isin(mapa_fin.index)].assign(CodInst=lambda d: d["CodInst"].map(mapa_fin), relatorio="8")
        partes.append(v.drop_duplicates(["CodInst", "Grupo", "NomeColuna"]))
        dados = pd.concat(partes, ignore_index=True)
        with conn:
            conn.execute("DELETE FROM ifdata_valores WHERE ano_mes = ?", (ano_mes,))
            conn.execute("DELETE FROM ifdata_instituicao WHERE ano_mes = ?", (ano_mes,))
            conn.executemany(
                "INSERT INTO ifdata_instituicao VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [(ano_mes, *r) for r in universo.astype(object).where(universo.notna(), None).itertuples(index=False)],
            )
            conn.executemany(
                "INSERT OR REPLACE INTO ifdata_valores VALUES (?, ?, ?, ?, ?, ?)",
                [(ano_mes, r.CodInst, r.relatorio, r.Grupo, r.NomeColuna, None if pd.isna(r.Saldo) else float(r.Saldo))
                 for r in dados.itertuples(index=False)],
            )
        print(f"{ano_mes}: {len(universo)} instituições, {len(dados)} valores "
              f"({(universo['segmento'] == 'S1').sum()} S1, {universo['cnpj_lider'].isin(listados).sum()} listadas).")


def contas(conn: sqlite3.Connection) -> pd.DataFrame:
    """Valores do IF.data mapeados para as contas de MAPA_COLUNAS: uma linha por banco x data x conta."""
    v = pd.read_sql("SELECT ano_mes, cod_inst, relatorio, coluna, saldo FROM ifdata_valores", conn)
    v["nome"] = v["coluna"].map(nome_coluna)
    partes = []
    for relatorio, regex, conta in MAPA_COLUNAS:
        casa = (v["relatorio"] == relatorio) & v["nome"].str.fullmatch(regex)
        partes.append(v[casa].groupby(["cod_inst", "ano_mes"])["saldo"].sum(min_count=1).rename(conta))
    largo = pd.concat(partes, axis=1).reset_index()
    largo["dt_fim"] = pd.to_datetime(largo["ano_mes"] + "01") + pd.offsets.MonthEnd(0)
    return largo.drop(columns="ano_mes").sort_values(["cod_inst", "dt_fim"])


def trimestralizar(largo: pd.DataFrame) -> pd.DataFrame:
    """Resultados acumulados no semestre -> trimestre isolado e TTM (soma dos 4 últimos trimestres)."""
    largo = largo.set_index(["cod_inst", "dt_fim"]).sort_index()
    mes = largo.index.get_level_values("dt_fim").month
    for conta in FLUXOS:
        acumulado = largo[conta]
        anterior = acumulado.groupby(level="cod_inst").shift(1)
        datas_anteriores = pd.Series(largo.index.get_level_values("dt_fim"), index=largo.index).groupby(level="cod_inst").shift(1)
        consecutivo = (pd.Series(largo.index.get_level_values("dt_fim"), index=largo.index) - datas_anteriores).dt.days.between(85, 95)
        segundo_trimestre = pd.Series(np.isin(mes, (6, 12)), index=largo.index)
        isolado = acumulado.where(~segundo_trimestre, (acumulado - anterior).where(consecutivo))
        largo[f"{conta}_TRI"] = isolado
        janela = isolado.groupby(level="cod_inst").rolling(4, min_periods=4).sum().droplevel(0)
        datas = pd.Series(largo.index.get_level_values("dt_fim"), index=largo.index)
        tres_atras = datas.groupby(level="cod_inst").shift(3)
        largo[f"{conta}_TTM"] = janela.where((datas - tres_atras).dt.days.between(270, 280))
    return largo


def razao(numerador: pd.Series, denominador: pd.Series) -> pd.Series:
    return numerador / denominador.where(denominador > 0)


def calcular(largo: pd.DataFrame) -> pd.DataFrame:
    def medio(conta: str) -> pd.Series:
        um_ano = largo[conta].groupby(level="cod_inst").shift(4)
        datas = pd.Series(largo.index.get_level_values("dt_fim"), index=largo.index)
        ok = (datas - datas.groupby(level="cod_inst").shift(4)).dt.days.between(360, 370)
        return ((largo[conta] + um_ano) / 2).where(ok)

    custos = -(largo["PESSOAL_TTM"].fillna(0) + largo["ADMINISTRATIVAS_TTM"])
    custos = custos.where(custos > 0)
    m = pd.DataFrame(index=largo.index)
    # Índices de capital iguais a zero são "não informado" (em set/2026 o IF.data trouxe a razão de
    # alavancagem zerada para 140 instituições, entre elas Itaú, Bradesco, BB e Santander).
    for conta in ("BASILEIA", "CAPITAL_PRINCIPAL", "NIVEL1", "RAZAO_ALAVANCAGEM"):
        m[conta] = largo[conta].where(largo[conta] > 0)
    for conta in ("ATIVO", "CARTEIRA", "CAPTACOES", "PL"):
        m[conta] = largo[conta]
    m["LUCRO_TTM"] = largo["LUCRO_TTM"]
    m["ROE"] = razao(largo["LUCRO_TTM"], medio("PL"))
    m["ROA"] = razao(largo["LUCRO_TTM"], medio("ATIVO"))
    m["NIM"] = razao(largo["RIF_TTM"] - largo["PDD_TTM"], medio("ATIVO"))
    m["CUSTO_CREDITO"] = razao(-largo["PDD_TTM"], medio("CARTEIRA"))
    m["EFICIENCIA"] = razao(custos, largo["LAIR_TTM"] - largo["PDD_TTM"] + custos)
    m["COBERTURA_SERVICOS"] = razao(largo["SERVICOS_TTM"], custos)
    m["INADIMPLENCIA"] = razao(largo["INADIMPLENTE"], largo["CARTEIRA_CLASSIFICADA"])
    m["ATIVOS_PROBLEMATICOS"] = razao(largo["PROBLEMATICOS"], largo["CARTEIRA_CLASSIFICADA"])
    m["CARTEIRA_E_H"] = razao(largo["CARTEIRA_E_H"], largo["CARTEIRA_RISCO_TOTAL"])
    longo = m.replace([np.inf, -np.inf], np.nan).stack().dropna().rename("valor").reset_index()
    return longo.rename(columns={"level_2": "metrica_id"})


def dim_banco(conn: sqlite3.Connection) -> pd.DataFrame:
    inst = pd.read_sql("SELECT * FROM ifdata_instituicao ORDER BY ano_mes", conn).drop_duplicates("cod_inst", keep="last")
    cvm = pd.read_sql("SELECT DISTINCT cnpj_cia FROM fact_trimestral", conn)
    cvm["raiz"] = cvm["cnpj_cia"].str.replace(r"\D", "", regex=True).str[:8]
    listados = pd.read_sql("SELECT DISTINCT cnpj_cia FROM plano_contas_documento WHERE plano_contas = 'BANCO'", conn)
    listados["raiz"] = listados["cnpj_cia"].str.replace(r"\D", "", regex=True).str[:8]
    inst = inst.merge(cvm.drop_duplicates("raiz"), left_on="cnpj_lider", right_on="raiz", how="left")
    inst["listado"] = np.where(inst["cnpj_lider"].isin(set(listados["raiz"])), "Listado", "Não listado")
    return inst[["cod_inst", "nome", "segmento", "controle", "tipo", "cnpj_lider", "cnpj_cia", "listado"]]


def multiplos_listados(conn: sqlite3.Connection, bancos: pd.DataFrame) -> pd.DataFrame:
    """P/L, P/VP e dividend yield dos bancos listados, da empresa da CVM ligada a cada banco."""
    existe = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'fact_indicadores'").fetchone()
    ligados = bancos.dropna(subset=["cnpj_cia"])
    if not existe or ligados.empty:
        return pd.DataFrame(columns=["cod_inst", "dt_fim", "metrica_id", "valor"])
    ind = pd.read_sql(
        f"SELECT cnpj_cia, dt_fim, indicador_id, valor FROM fact_indicadores WHERE indicador_id IN ({', '.join('?' for _ in MULTIPLOS_CVM)})",
        conn, params=list(MULTIPLOS_CVM))
    ind = ind.merge(ligados[["cod_inst", "cnpj_cia"]], on="cnpj_cia")
    return ind.assign(metrica_id=ind["indicador_id"].map(MULTIPLOS_CVM))[["cod_inst", "dt_fim", "metrica_id", "valor"]]


def calcular_e_gravar(conn: sqlite3.Connection) -> pd.DataFrame:
    largo = trimestralizar(contas(conn))
    fato = calcular(largo)
    fato["dt_fim"] = fato["dt_fim"].dt.strftime("%Y-%m-%d")
    bancos = dim_banco(conn)
    fato = pd.concat([fato, multiplos_listados(conn, bancos)], ignore_index=True)
    with conn:
        conn.executescript(DDL_DERIVADAS)
        conn.executemany("INSERT INTO dim_banco VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         bancos.astype(object).where(bancos.notna(), None).itertuples(index=False, name=None))
        conn.executemany("INSERT INTO dim_metrica_banco VALUES (?, ?, ?, ?, ?, ?, ?)",
                         [(*m, ordem) for ordem, m in enumerate(METRICAS, start=1)])
        conn.executemany("INSERT INTO fact_bancos VALUES (?, ?, ?, ?)",
                         fato[["cod_inst", "dt_fim", "metrica_id", "valor"]].itertuples(index=False, name=None))
    return fato


def main() -> None:
    ano_atual = date.today().year
    parser = argparse.ArgumentParser(description="Camada de bancos pelo IF.data do Banco Central.")
    parser.add_argument("--anos", nargs="+", type=int, default=list(range(ano_atual - 5, ano_atual + 1)))
    parser.add_argument("--sem-coleta", action="store_true", help="não baixa; recalcula com o que já está no banco")
    args = parser.parse_args()
    if not DB_PATH.exists():
        raise FileNotFoundError(f"Banco SQLite não encontrado em: {DB_PATH.resolve()}")
    with sqlite3.connect(DB_PATH) as conn:
        conn.executescript(DDL)
        if not args.sem_coleta:
            coletar(conn, args.anos)
        if not conn.execute("SELECT 1 FROM ifdata_valores LIMIT 1").fetchone():
            print("Sem dados do IF.data no banco: rode com coleta (sem --sem-coleta) para criar a camada de bancos.")
            return
        fato = calcular_e_gravar(conn)
        bancos = pd.read_sql("SELECT * FROM dim_banco", conn)
    conn.close()

    print(f"\nfact_bancos: {len(fato)} linhas, {fato['cod_inst'].nunique()} bancos "
          f"({(bancos['listado'] == 'Listado').sum()} listados), {fato['metrica_id'].nunique()} métricas.")
    ultima = fato["dt_fim"].max()
    ref = fato[fato["dt_fim"] == ultima]
    print(f"Medianas em {ultima} (bancos com o índice):")
    for metrica_id, _grupo, nome, unidade, *_ in METRICAS:
        v = ref.loc[ref["metrica_id"] == metrica_id, "valor"]
        if v.empty:
            continue
        mediana = f"{v.median() / 1e9:,.1f} bi" if unidade == "R$" else (f"{v.median():.1%}" if unidade == "%" else f"{v.median():.2f}x")
        print(f"  {nome:<50} | {mediana:>12} | {len(v)} bancos")


if __name__ == "__main__":
    main()
