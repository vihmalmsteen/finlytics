"""Coleta ITR e DFP (consolidados) e o cadastro de companhias abertas da CVM.

Uso:
    python 1_demonstrativos.py                          # últimos 6 anos, ITR + DFP + cadastro
    python 1_demonstrativos.py --anos 2025 2026         # só os anos indicados
    python 1_demonstrativos.py --docs ITR --anos 2026   # só ITR de 2026 (ex.: novo trimestre)
    python 1_demonstrativos.py --sem-cadastro

Idempotente: cada arquivo (TIPO_DOC, ANO_ARQUIVO) é apagado e regravado numa única
transação, então reexecutar substitui a carga anterior em vez de duplicá-la.
"""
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

URL_BASE = "https://dados.cvm.gov.br/dados/CIA_ABERTA"
TIPOS_DOC = ("ITR", "DFP")
# DFC_MI (método indireto) e DFC_MD (método direto): cada empresa entrega um ou outro.
# DVA: fonte da depreciação e amortização (conta fixa 7.04.01) usada no EBITDA.
DEMONSTRATIVOS = ("BPA", "BPP", "DRE", "DFC_MI", "DFC_MD", "DVA")
ESCALAS = {"UNIDADE": 1.0, "MIL": 1000.0}

COLUNAS = [
    "TIPO_DOC", "ANO_ARQUIVO", "CNPJ_CIA", "DENOM_CIA", "CD_CVM", "DT_REFER",
    "DT_INI_EXERC", "DT_FIM_EXERC", "DEMONSTRATIVO", "CD_CONTA", "DS_CONTA",
    "ST_CONTA_FIXA", "VL_AJUSTADO", "VERSAO",
]
CHAVE_NATURAL = [
    "TIPO_DOC", "CNPJ_CIA", "DT_REFER", "VERSAO", "DEMONSTRATIVO",
    "DT_INI_EXERC", "DT_FIM_EXERC", "CD_CONTA",
]

# Só dados da companhia; contatos pessoais (responsáveis, e-mails, telefones) ficam de fora.
COLUNAS_CADASTRO = [
    "CNPJ_CIA", "DENOM_SOCIAL", "DENOM_COMERC", "CD_CVM", "SIT", "DT_REG", "DT_CANCEL",
    "SETOR_ATIV", "TP_MERC", "CATEG_REG", "SIT_EMISSOR", "CONTROLE_ACIONARIO", "UF",
]

DDL_SQL = f"""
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
    VERSAO         INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_{TABELA_DESTINO}_carga
    ON {TABELA_DESTINO} (TIPO_DOC, ANO_ARQUIVO);

CREATE TABLE IF NOT EXISTS {TABELA_CADASTRO} (
    {", ".join(f"{c} TEXT" for c in COLUNAS_CADASTRO)}
);
"""


def criar_sessao() -> requests.Session:
    sessao = requests.Session()
    retry = Retry(total=4, backoff_factor=2, status_forcelist=(429, 500, 502, 503, 504))
    sessao.mount("https://", HTTPAdapter(max_retries=retry))
    return sessao


def baixar_zip(sessao: requests.Session, tipo_doc: str, ano: int) -> zipfile.ZipFile | None:
    url = f"{URL_BASE}/DOC/{tipo_doc}/DADOS/{tipo_doc.lower()}_cia_aberta_{ano}.zip"
    resp = sessao.get(url, timeout=(30, 300))
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return zipfile.ZipFile(io.BytesIO(resp.content))


def ler_demonstrativos(zf: zipfile.ZipFile, tipo_doc: str, ano: int) -> pd.DataFrame:
    dfs = []
    for demo in DEMONSTRATIVOS:
        nome_arquivo = f"{tipo_doc.lower()}_cia_aberta_{demo}_con_{ano}.csv"
        if nome_arquivo not in zf.namelist():
            continue
        with zf.open(nome_arquivo) as f:
            df = pd.read_csv(f, sep=";", encoding="latin1", dtype=str)
        # O nome vem da lista, não do split do nome do arquivo: "DFC_MI" tem um "_" a mais.
        df["DEMONSTRATIVO"] = demo
        dfs.append(df)

    if not dfs:
        return pd.DataFrame(columns=COLUNAS)

    df = pd.concat(dfs, ignore_index=True)
    # ÚLTIMO = exercício corrente do documento; PENÚLTIMO é só a coluna comparativa.
    df = df[df["ORDEM_EXERC"] == "ÚLTIMO"].copy()

    escalas_desconhecidas = set(df["ESCALA_MOEDA"].dropna().unique()) - ESCALAS.keys()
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
    conflito = df.duplicated(subset=CHAVE_NATURAL, keep=False)
    if conflito.any():
        docs = df.loc[conflito, ["CNPJ_CIA", "DT_REFER"]].drop_duplicates()
        lista = ", ".join(f"{c} em {d}" for c, d in docs.itertuples(index=False))
        print(f"  aviso: {conflito.sum()} linhas descartadas por valores conflitantes ({lista})")
        df = df[~conflito]
    return df


def para_linhas(df: pd.DataFrame) -> list[tuple]:
    """Converte para tuplas de tipos Python, com NaN -> None (NULL no SQLite)."""
    obj = df.astype(object)
    return list(obj.where(obj.notna(), None).itertuples(index=False, name=None))


def gravar_carga(conn: sqlite3.Connection, df: pd.DataFrame, tipo_doc: str, ano: int) -> None:
    placeholders = ", ".join("?" for _ in COLUNAS)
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
    resp = sessao.get(f"{URL_BASE}/CAD/DADOS/cad_cia_aberta.csv", timeout=(30, 120))
    resp.raise_for_status()
    cad = pd.read_csv(io.BytesIO(resp.content), sep=";", encoding="latin1", dtype=str)
    cad = cad.reindex(columns=COLUNAS_CADASTRO).drop_duplicates()

    placeholders = ", ".join("?" for _ in COLUNAS_CADASTRO)
    with conn:  # o cadastro é um retrato atual: substitui por completo
        conn.execute(f"DELETE FROM {TABELA_CADASTRO}")
        conn.executemany(
            f"INSERT INTO {TABELA_CADASTRO} ({', '.join(COLUNAS_CADASTRO)}) VALUES ({placeholders})",
            para_linhas(cad),
        )
    print(f"Cadastro: {len(cad)} linhas ({cad['CNPJ_CIA'].nunique()} CNPJs).")


def parse_args() -> argparse.Namespace:
    ano_atual = date.today().year
    parser = argparse.ArgumentParser(description="Coleta demonstrativos da CVM para o SQLite local.")
    parser.add_argument(
        "--anos", nargs="+", type=int, default=list(range(ano_atual - 5, ano_atual + 1)),
        help="anos dos arquivos a baixar (padrão: últimos 6 anos, incluindo o atual)",
    )
    parser.add_argument("--docs", nargs="+", choices=TIPOS_DOC, default=list(TIPOS_DOC))
    parser.add_argument("--sem-cadastro", action="store_true", help="não atualiza o cadastro de companhias")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    sessao = criar_sessao()

    with sqlite3.connect(DB_PATH) as conn:
        conn.executescript(DDL_SQL)

        for tipo_doc in args.docs:
            for ano in sorted(args.anos):
                print(f"{tipo_doc} {ano}: baixando...", flush=True)
                zf = baixar_zip(sessao, tipo_doc, ano)
                if zf is None:
                    print("  arquivo não publicado pela CVM, pulando.")
                    continue
                with zf:
                    df = ler_demonstrativos(zf, tipo_doc, ano)
                gravar_carga(conn, df, tipo_doc, ano)
                print(f"  {len(df)} linhas gravadas ({df['CNPJ_CIA'].nunique()} companhias).")

        if not args.sem_cadastro:
            coletar_cadastro(sessao, conn)

    conn.close()


if __name__ == "__main__":
    main()
