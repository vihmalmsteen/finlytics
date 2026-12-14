"""Coleta as cotações da B3 (histórico oficial COTAHIST) para o valor de mercado das empresas.

Guarda, por papel e trimestre, o fechamento do último pregão do trimestre e o volume negociado no
trimestre (para escolher o papel mais líquido de cada classe). Entram só papéis do mercado à
vista (lote padrão e situações especiais, ver CODIGOS_BDI), cujas quatro primeiras letras são de empresas com ações em bolsa (códigos de
negociação do FCA, em valores_mobiliarios, mais referencias/tickers_complementares.csv para quem
tem código inválido no FCA, como o BTG). Os preços não são ajustados por proventos: valem para
o valor de mercado na data, com a quantidade de ações da mesma data.

Layout do COTAHIST (posições a partir de 1): tipo de registro 1-2, data 3-10, código BDI 11-12,
código de negociação 13-24, tipo de mercado 25-27, especificação 40-49, preço de fechamento
109-121 (2 decimais), volume 171-188 (2 decimais), fator de cotação 211-217, ISIN 231-242.

Uso:
    python src/1c_cotacoes_b3.py                  # últimos 6 anos
    python src/1c_cotacoes_b3.py --anos 2025 2026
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
URL = "https://bvmf.bmfbovespa.com.br/InstDados/SerHist/COTAHIST_A{ano}.ZIP"
TIPOS_ACAO = ("Ações Ordinárias", "Ações Preferenciais", "Units")
ARQUIVO_TICKERS = Path("referencias") / "tickers_complementares.csv"
# Códigos BDI das ações: lote padrão (02) e as situações especiais (05 sancionadas, 06 concordatárias,
# 07 recuperação extrajudicial, 08 recuperação judicial, 09 RAET), em que negociam, por exemplo,
# Americanas e Light.
CODIGOS_BDI = {b"02", b"05", b"06", b"07", b"08", b"09"}

DDL = """
CREATE TABLE IF NOT EXISTS cotacoes_trimestre (
    ticker         TEXT NOT NULL,
    raiz           TEXT NOT NULL,      -- 4 primeiras letras (emissor)
    dt_fim         TEXT NOT NULL,      -- fim do trimestre
    data_pregao    TEXT NOT NULL,      -- último pregão do trimestre com negócio
    preco          REAL NOT NULL,      -- fechamento por ação (preço / fator de cotação)
    volume         REAL NOT NULL,      -- volume financeiro no trimestre (R$)
    especificacao  TEXT,               -- ON, PN, PNA, UNT...
    isin           TEXT,
    PRIMARY KEY (ticker, dt_fim)
);
"""


def raizes_listadas(conn: sqlite3.Connection) -> set[bytes]:
    """Raízes dos códigos do FCA, mais os de ARQUIVO_TICKERS (empresas com código inválido no FCA)."""
    tickers = [r[0] for r in conn.execute(
        f"SELECT DISTINCT CODIGO_NEGOCIACAO FROM valores_mobiliarios WHERE MERCADO = 'Bolsa' "
        f"AND VALOR_MOBILIARIO IN ({', '.join('?' for _ in TIPOS_ACAO)})", TIPOS_ACAO)]
    if ARQUIVO_TICKERS.exists():
        tickers += pd.read_csv(ARQUIVO_TICKERS, sep=";", dtype=str)["ticker"].tolist()
    return {t.strip().upper()[:4].encode() for t in tickers if t and len(t.strip()) >= 5}


def fim_do_trimestre(aaaammdd: bytes) -> str:
    ano, mes = int(aaaammdd[:4]), int(aaaammdd[4:6])
    fim_mes = {3: 31, 6: 30, 9: 30, 12: 31}
    trimestre = (mes - 1) // 3 * 3 + 3
    return f"{ano}-{trimestre:02d}-{fim_mes[trimestre]}"


def ler_ano(conteudo: bytes, raizes: set[bytes]) -> pd.DataFrame:
    """Fechamento do último pregão e volume de cada papel em cada trimestre do arquivo."""
    acumulado: dict[tuple[str, str], list] = {}
    with zipfile.ZipFile(io.BytesIO(conteudo)) as zf, zf.open(zf.namelist()[0]) as f:
        for linha in f:
            if linha[:2] != b"01" or linha[24:27] != b"010" or linha[10:12] not in CODIGOS_BDI or linha[12:16] not in raizes:
                continue
            ticker = linha[12:24].strip().decode("latin1")
            data = linha[2:10]
            fator = int(linha[210:217]) or 1
            preco = int(linha[108:121]) / 100 / fator
            volume = int(linha[170:188]) / 100
            chave = (ticker, fim_do_trimestre(data))
            atual = acumulado.get(chave)
            if atual is None:
                acumulado[chave] = [data, preco, volume, linha[39:49].strip().decode("latin1"), linha[230:242].decode("latin1")]
            else:
                atual[2] += volume
                if data >= atual[0]:
                    atual[0], atual[1] = data, preco
    linhas = [(t, t[:4], fim, d.decode()[:4] + "-" + d.decode()[4:6] + "-" + d.decode()[6:], p, v, e, i)
              for (t, fim), (d, p, v, e, i) in acumulado.items()]
    return pd.DataFrame(linhas, columns=["ticker", "raiz", "dt_fim", "data_pregao", "preco", "volume", "especificacao", "isin"])


def main() -> None:
    ano_atual = date.today().year
    parser = argparse.ArgumentParser(description="Cotações da B3 (COTAHIST) por trimestre.")
    parser.add_argument("--anos", nargs="+", type=int, default=list(range(ano_atual - 5, ano_atual + 1)))
    args = parser.parse_args()
    if not DB_PATH.exists():
        raise FileNotFoundError(f"Banco SQLite não encontrado em: {DB_PATH.resolve()}")
    sessao = requests.Session()
    sessao.mount("https://", HTTPAdapter(max_retries=Retry(total=4, backoff_factor=2, status_forcelist=(429, 500, 502, 503, 504))))
    with sqlite3.connect(DB_PATH) as conn:
        conn.executescript(DDL)
        raizes = raizes_listadas(conn)
        for ano in sorted(args.anos):
            print(f"COTAHIST {ano}: baixando...", flush=True)
            resposta = sessao.get(URL.format(ano=ano), timeout=600)
            if resposta.status_code == 404:
                print("  arquivo não publicado pela B3, pulando.")
                continue
            resposta.raise_for_status()
            df = ler_ano(resposta.content, raizes)
            with conn:
                conn.execute("DELETE FROM cotacoes_trimestre WHERE dt_fim LIKE ?", (f"{ano}-%",))
                conn.executemany("INSERT INTO cotacoes_trimestre VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                 df.itertuples(index=False, name=None))
            print(f"  {len(df)} papel-trimestres de {df['raiz'].nunique()} emissores.")
    conn.close()


if __name__ == "__main__":
    main()
