"""Coleta ITR e DFP e o cadastro de companhias abertas da CVM.

Usa o demonstrativo consolidado; empresas sem controladas só publicam o individual, que entra
no lugar (por documento: consolidado se existir com algum valor, senão individual). Há quem
entregue o consolidado todo zerado, com os números no individual (TIM em 2024 e 2025).

Uso:
    python src/1_demonstrativos.py                          # últimos 6 anos, ITR + DFP + cadastro
    python src/1_demonstrativos.py --anos 2025 2026         # só os anos indicados
    python src/1_demonstrativos.py --docs ITR --anos 2026   # só ITR de 2026 (ex.: novo trimestre)
    python src/1_demonstrativos.py --sem-cadastro           # sem cadastro nem valores mobiliários (FCA)

Idempotente: cada arquivo (TIPO_DOC, ANO_ARQUIVO) é apagado e regravado numa única
transação, então reexecutar substitui a carga anterior em vez de duplicá-la.
"""
from requests.sessions import Session
from typing import LiteralString
from pandas.core.series import Series
from pandas.core.frame import DataFrame
from typing import Any
from requests.models import Response
import argparse
import io
import sqlite3
import zipfile
from datetime import date
from pathlib import Path

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

DB_PATH = Path("demonstrativos_cvm.db")
TABELA_DESTINO = "demonstrativos_brutos"
TABELA_CADASTRO = "cadastro_cias"
TABELA_VALORES = "valores_mobiliarios"
TABELA_COMPOSICAO = "composicao_capital"
COLUNAS_COMPOSICAO: list[str] = ["QT_ACAO_ORDIN_CAP_INTEGR", "QT_ACAO_PREF_CAP_INTEGR", "QT_ACAO_TOTAL_CAP_INTEGR",
                                 "QT_ACAO_ORDIN_TESOURO", "QT_ACAO_PREF_TESOURO", "QT_ACAO_TOTAL_TESOURO"]

URL_BASE = "https://dados.cvm.gov.br/dados/CIA_ABERTA"
TIPOS_DOC = ("ITR", "DFP")
# DFC_MI (método indireto) e DFC_MD (método direto): cada empresa entrega um ou outro.
# DVA: fonte da depreciação e amortização (conta fixa 7.04.01) usada no EBITDA.
DEMONSTRATIVOS = ("BPA", "BPP", "DRE", "DFC_MI", "DFC_MD", "DVA")
# Ordem de preferência: consolidado (con) e, para quem não tem controladas, individual (ind).
ESCOPOS = ("con", "ind")
ESCALAS: dict[str, float] = {"UNIDADE": 1.0, "MIL": 1000.0}

COLUNAS: list[str] = [
    "TIPO_DOC", "ANO_ARQUIVO", "CNPJ_CIA", "DENOM_CIA", "CD_CVM", "DT_REFER",
    "DT_INI_EXERC", "DT_FIM_EXERC", "DEMONSTRATIVO", "CD_CONTA", "DS_CONTA",
    "ST_CONTA_FIXA", "VL_AJUSTADO", "VERSAO", "ESCOPO",
]
CHAVE_NATURAL: list[str] = [
    "TIPO_DOC", "CNPJ_CIA", "DT_REFER", "VERSAO", "DEMONSTRATIVO",
    "DT_INI_EXERC", "DT_FIM_EXERC", "CD_CONTA",
]

# Só dados da companhia; contatos pessoais (responsáveis, e-mails, telefones) ficam de fora.
COLUNAS_CADASTRO: list[str] = [
    "CNPJ_CIA", "DENOM_SOCIAL", "DENOM_COMERC", "CD_CVM", "SIT", "DT_REG", "DT_CANCEL",
    "SETOR_ATIV", "TP_MERC", "CATEG_REG", "SIT_EMISSOR", "CONTROLE_ACIONARIO", "UF",
]

# Valores mobiliários do Formulário Cadastral (FCA): tipo, código de negociação e mercado. Dá a
# listagem em bolsa e os tickers (o TP_MERC do cadastro vem vazio para várias companhias).
COLUNAS_VALORES: list[str] = ["CNPJ_CIA", "ANO_FCA", "VALOR_MOBILIARIO", "CODIGO_NEGOCIACAO", "MERCADO", "SEGMENTO"]

DDL_SQL: str = f"""
-- Quantidade de ações (integralizadas e em tesouraria, ON e PN) de cada documento, para o valor
-- de mercado. A unidade (ações ou milhares de ações) varia por empresa e não vem no arquivo: o
-- script 3 escolhe a escala.
CREATE TABLE IF NOT EXISTS {TABELA_COMPOSICAO} (
    TIPO_DOC TEXT NOT NULL,
    ANO_ARQUIVO INTEGER NOT NULL,
    CNPJ_CIA TEXT NOT NULL,
    DT_REFER TEXT NOT NULL,
    VERSAO INTEGER,
    QT_ACAO_ORDIN_CAP_INTEGR REAL,
    QT_ACAO_PREF_CAP_INTEGR REAL,
    QT_ACAO_TOTAL_CAP_INTEGR REAL,
    QT_ACAO_ORDIN_TESOURO REAL,
    QT_ACAO_PREF_TESOURO REAL,
    QT_ACAO_TOTAL_TESOURO REAL,
    PRIMARY KEY (TIPO_DOC, CNPJ_CIA, DT_REFER)
);
CREATE TABLE IF NOT EXISTS {TABELA_DESTINO} (
    TIPO_DOC       TEXT    NOT NULL,   -- 'ITR' | 'DFP'
    ANO_ARQUIVO    INTEGER NOT NULL,   -- ano do arquivo de origem na CVM
    CNPJ_CIA       TEXT    NOT NULL,
    DENOM_CIA      TEXT,
    CD_CVM         TEXT,
    DT_REFER       TEXT    NOT NULL,
    DT_INI_EXERC   TEXT,               -- NULL no BP (posição em data, não fluxo)
    DT_FIM_EXERC   TEXT,
    DEMONSTRATIVO  TEXT    NOT NULL,   -- 'BPA', 'BPP', 'DRE', 'DFC_MI', 'DFC_MD', 'DVA'
    CD_CONTA       TEXT    NOT NULL,
    DS_CONTA       TEXT,
    ST_CONTA_FIXA  TEXT,               -- 'S' = conta do plano padrão da CVM; 'N' = conta livre da empresa
    VL_AJUSTADO    REAL,               -- VL_CONTA já convertido para unidades de R$
    VERSAO         INTEGER NOT NULL,
    ESCOPO         TEXT                -- 'CON' (consolidado) | 'IND' (individual, sem consolidado)
);
CREATE INDEX IF NOT EXISTS idx_{TABELA_DESTINO}_carga
    ON {TABELA_DESTINO} (TIPO_DOC, ANO_ARQUIVO);

CREATE TABLE IF NOT EXISTS {TABELA_CADASTRO} (
    {", ".join(f"{c} TEXT" for c in COLUNAS_CADASTRO)}
);

CREATE TABLE IF NOT EXISTS {TABELA_VALORES} (
    {", ".join(f"{c} TEXT" for c in COLUNAS_VALORES)}
);
"""


def criar_sessao() -> requests.Session:
    sessao = requests.Session()
    retry = Retry(total=4, backoff_factor=2, status_forcelist=(429, 500, 502, 503, 504))
    sessao.mount("https://", HTTPAdapter(max_retries=retry))
    return sessao


def baixar_zip(sessao: requests.Session, tipo_doc: str, ano: int) -> zipfile.ZipFile | None:
    url: str = f"{URL_BASE}/DOC/{tipo_doc}/DADOS/{tipo_doc.lower()}_cia_aberta_{ano}.zip"
    resp: Response = sessao.get(url, timeout=(30, 300))
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return zipfile.ZipFile(io.BytesIO(resp.content))


def ler_demonstrativos(zf: zipfile.ZipFile, tipo_doc: str, ano: int) -> pd.DataFrame:
    dfs: list[Any] = []
    for escopo in ESCOPOS:
        for demo in DEMONSTRATIVOS:
            nome_arquivo = f"{tipo_doc.lower()}_cia_aberta_{demo}_{escopo}_{ano}.csv"
            if nome_arquivo not in zf.namelist():
                continue
            with zf.open(nome_arquivo) as f:
                df: DataFrame = pd.read_csv(f, sep=";", encoding="latin1", dtype=str)
            # O nome vem da lista, não do split do nome do arquivo: "DFC_MI" tem um "_" a mais.
            df["DEMONSTRATIVO"] = demo
            df["ESCOPO"] = escopo.upper()
            dfs.append(df)

    if not dfs:
        return pd.DataFrame(columns=COLUNAS)

    df = pd.concat(dfs, ignore_index=True)
    # ÚLTIMO = exercício corrente do documento; PENÚLTIMO é só a coluna comparativa.
    df = df[df["ORDEM_EXERC"] == "ÚLTIMO"]

    # Quem consolida também publica o individual (que somaria em dobro com o consolidado):
    # o individual só fica nos documentos sem consolidado, ou com o consolidado todo zerado.
    documento: list[str] = ["CNPJ_CIA", "DT_REFER", "VERSAO"]
    preenchido = pd.to_numeric(df["VL_CONTA"], errors="coerce").fillna(0) != 0
    com_consolidado = df.loc[(df["ESCOPO"] == "CON") & preenchido, documento].drop_duplicates().assign(_tem_con=True)
    df = df.merge(com_consolidado, on=documento, how="left")
    usa_con = df["_tem_con"].notna()
    df = df[(df["ESCOPO"] == "CON") == usa_con].drop(columns="_tem_con").copy()

    escalas_desconhecidas: set[Any] = set(df["ESCALA_MOEDA"].dropna().unique()) - ESCALAS.keys()
    if escalas_desconhecidas:
        raise ValueError(f"ESCALA_MOEDA desconhecida em {tipo_doc} {ano}: {escalas_desconhecidas}")

    df["VL_AJUSTADO"] = pd.to_numeric(df["VL_CONTA"], errors="coerce") * df["ESCALA_MOEDA"].map(ESCALAS)
    df["VERSAO"] = df["VERSAO"].astype(int)
    df["TIPO_DOC"] = tipo_doc
    df["ANO_ARQUIVO"] = ano
    df = df.reindex(columns=COLUNAS)

    # Repetições com o mesmo valor (mesmo que a descrição mude) são cópias: fica uma.
    df = df.drop_duplicates(subset=CHAVE_NATURAL + ["VL_AJUSTADO"])

    # Mesma conta/período com valores diferentes é conflito na origem. Escolher um seria
    # arbitrário e manter ambos somaria em dobro na padronização: descarta a chave inteira.
    conflito: Series = df.duplicated(subset=CHAVE_NATURAL, keep=False)
    if conflito.any():
        docs = df.loc[conflito, ["CNPJ_CIA", "DT_REFER"]].drop_duplicates()
        lista: str = ", ".join(f"{c} em {d}" for c, d in docs.itertuples(index=False))
        print(f"  aviso: {conflito.sum()} linhas descartadas por valores conflitantes ({lista})")
        df = df[~conflito]
    return df


def ler_composicao(zf: zipfile.ZipFile, tipo_doc: str, ano: int) -> pd.DataFrame:
    """Composição do capital do arquivo (versão mais recente de cada documento)."""
    nome_arquivo = f"{tipo_doc.lower()}_cia_aberta_composicao_capital_{ano}.csv"
    if nome_arquivo not in zf.namelist():
        return pd.DataFrame()
    with zf.open(nome_arquivo) as f:
        df: DataFrame = pd.read_csv(f, sep=";", encoding="latin1", dtype=str)
    df["VERSAO"] = pd.to_numeric(df["VERSAO"], errors="coerce")
    df = df.sort_values("VERSAO").drop_duplicates(["CNPJ_CIA", "DT_REFER"], keep="last")
    for coluna in COLUNAS_COMPOSICAO:
        df[coluna] = pd.to_numeric(df[coluna], errors="coerce")
    return df.assign(TIPO_DOC=tipo_doc, ANO_ARQUIVO=ano)[["TIPO_DOC", "ANO_ARQUIVO", "CNPJ_CIA", "DT_REFER", "VERSAO", *COLUNAS_COMPOSICAO]]


def gravar_composicao(conn: sqlite3.Connection, df: pd.DataFrame, tipo_doc: str, ano: int) -> None:
    with conn:
        conn.execute(f"DELETE FROM {TABELA_COMPOSICAO} WHERE TIPO_DOC = ? AND ANO_ARQUIVO = ?", (tipo_doc, ano))
        if len(df):
            conn.executemany(
                f"INSERT OR REPLACE INTO {TABELA_COMPOSICAO} VALUES ({', '.join('?' for _ in df.columns)})",
                df.astype(object).where(df.notna(), None).itertuples(index=False, name=None),
            )


def para_linhas(df: pd.DataFrame) -> list[tuple]:
    """Converte para tuplas de tipos Python, com NaN -> None (NULL no SQLite)."""
    obj: DataFrame = df.astype(object)
    return list(obj.where(obj.notna(), None).itertuples(index=False, name=None))


def gravar_carga(conn: sqlite3.Connection, df: pd.DataFrame, tipo_doc: str, ano: int) -> None:
    placeholders: LiteralString = ", ".join("?" for _ in COLUNAS)
    with conn:  # transação única: se algo falhar, a carga anterior permanece intacta
        conn.execute(
            f"DELETE FROM {TABELA_DESTINO} WHERE TIPO_DOC = ? AND ANO_ARQUIVO = ?",
            (tipo_doc, ano),
        )
        conn.executemany(
            f"INSERT INTO {TABELA_DESTINO} ({', '.join(COLUNAS)}) VALUES ({placeholders})",
            para_linhas(df),
        )


def coletar_cadastro(sessao: requests.Session, conn: sqlite3.Connection) -> None:
    resp: Response = sessao.get(f"{URL_BASE}/CAD/DADOS/cad_cia_aberta.csv", timeout=(30, 120))
    resp.raise_for_status()
    cad: DataFrame = pd.read_csv(io.BytesIO(resp.content), sep=";", encoding="latin1", dtype=str)
    cad = cad.reindex(columns=COLUNAS_CADASTRO).drop_duplicates()

    placeholders: LiteralString = ", ".join("?" for _ in COLUNAS_CADASTRO)
    with conn:  # o cadastro é um retrato atual: substitui por completo
        conn.execute(f"DELETE FROM {TABELA_CADASTRO}")
        conn.executemany(
            f"INSERT INTO {TABELA_CADASTRO} ({', '.join(COLUNAS_CADASTRO)}) VALUES ({placeholders})",
            para_linhas(cad),
        )
    print(f"Cadastro: {len(cad)} linhas ({cad['CNPJ_CIA'].nunique()} CNPJs).")


def coletar_valores_mobiliarios(sessao: requests.Session, conn: sqlite3.Connection, anos: list[int]) -> None:
    """FCA de cada ano: fica o documento mais recente de cada companhia (empresas canceladas
    mantêm o último FCA entregue)."""
    partes: list[Any] = []
    for ano in sorted(anos):
        resp: Response = sessao.get(f"{URL_BASE}/DOC/FCA/DADOS/fca_cia_aberta_{ano}.zip", timeout=(30, 120))
        if resp.status_code == 404:
            continue
        resp.raise_for_status()
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf, \
                zf.open(f"fca_cia_aberta_valor_mobiliario_{ano}.csv") as f:
            df: DataFrame = pd.read_csv(f, sep=";", encoding="latin1", dtype=str)
        df["Versao"] = pd.to_numeric(df["Versao"], errors="coerce")
        df = df[df["Versao"] == df.groupby("CNPJ_Companhia")["Versao"].transform("max")]
        partes.append(pd.DataFrame({
            "CNPJ_CIA": df["CNPJ_Companhia"], "ANO_FCA": str(ano), "VALOR_MOBILIARIO": df["Valor_Mobiliario"],
            "CODIGO_NEGOCIACAO": df["Codigo_Negociacao"], "MERCADO": df["Mercado"], "SEGMENTO": df["Segmento"],
        }))
    if not partes:
        return
    valores = pd.concat(partes)
    valores = valores[valores["ANO_FCA"] == valores.groupby("CNPJ_CIA")["ANO_FCA"].transform("max")].drop_duplicates()

    placeholders: LiteralString = ", ".join("?" for _ in COLUNAS_VALORES)
    with conn:
        conn.execute(f"DELETE FROM {TABELA_VALORES}")
        conn.executemany(
            f"INSERT INTO {TABELA_VALORES} ({', '.join(COLUNAS_VALORES)}) VALUES ({placeholders})",
            para_linhas(valores),
        )
    print(f"Valores mobiliários (FCA): {len(valores)} linhas ({valores['CNPJ_CIA'].nunique()} CNPJs).")


def parse_args() -> argparse.Namespace:
    ano_atual: int = date.today().year
    parser = argparse.ArgumentParser(description="Coleta demonstrativos da CVM para o SQLite local.")
    parser.add_argument(
        "--anos", nargs="+", type=int, default=list(range(ano_atual - 5, ano_atual + 1)),
        help="anos dos arquivos a baixar (padrão: últimos 6 anos, incluindo o atual)",
    )
    parser.add_argument("--docs", nargs="+", choices=TIPOS_DOC, default=list(TIPOS_DOC))
    parser.add_argument("--sem-cadastro", action="store_true", help="não atualiza o cadastro de companhias")
    return parser.parse_args()


def migrar_tabela(conn: sqlite3.Connection) -> None:
    """Bancos criados antes da coluna ESCOPO: adiciona a coluna (as cargas antigas eram só consolidadas)."""
    colunas: set[Any] = {linha[1] for linha in conn.execute(f"PRAGMA table_info({TABELA_DESTINO})")}
    if "ESCOPO" not in colunas:
        with conn:
            conn.execute(f"ALTER TABLE {TABELA_DESTINO} ADD COLUMN ESCOPO TEXT")
            conn.execute(f"UPDATE {TABELA_DESTINO} SET ESCOPO = 'CON'")


def main() -> None:
    args: argparse.Namespace = parse_args()
    sessao: Session = criar_sessao()

    with sqlite3.connect(DB_PATH) as conn:
        conn.executescript(DDL_SQL)
        migrar_tabela(conn)

        for tipo_doc in args.docs:
            for ano in sorted(args.anos):
                print(f"{tipo_doc} {ano}: baixando...", flush=True)
                zf: zipfile.ZipFile | None = baixar_zip(sessao, tipo_doc, ano)
                if zf is None:
                    print("  arquivo não publicado pela CVM, pulando.")
                    continue
                with zf:
                    df: DataFrame = ler_demonstrativos(zf, tipo_doc, ano)
                    composicao: DataFrame = ler_composicao(zf, tipo_doc, ano)
                gravar_composicao(conn, composicao, tipo_doc, ano)
                gravar_carga(conn, df, tipo_doc, ano)
                por_escopo: dict[Any, int] = df.groupby("ESCOPO")["CNPJ_CIA"].nunique().to_dict()
                print(f"  {len(df)} linhas gravadas ({df['CNPJ_CIA'].nunique()} companhias: "
                      f"{por_escopo.get('CON', 0)} consolidadas, {por_escopo.get('IND', 0)} só individual).")

        if not args.sem_cadastro:
            coletar_cadastro(sessao, conn)
            coletar_valores_mobiliarios(sessao, conn, args.anos)

    conn.close()


if __name__ == "__main__":
    main()
