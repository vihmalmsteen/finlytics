"""Camada de seguros: coleta o SES (Sistema de Estatísticas da SUSEP) e calcula os indicadores de
seguradoras, entidades de previdência, sociedades de capitalização e resseguradores.

O SES traz, mês a mês, os números de todas as supervisionadas pela SUSEP no formulário padrão (FIP), o
que torna os índices comparáveis entre elas. Na CVM só estão as holdings listadas, e BB Seguridade e
Caixa Seguridade não consolidam as seguradoras (recebem equivalência). A base completa é um ZIP de
~580 MB: o script lê o índice do ZIP e baixa, por faixas de bytes, só os arquivos usados:
- Ses_seguros: prêmios emitidos e ganhos, sinistros ocorridos e despesas de comercialização, por
  seguradora, ramo e mês (seguros de danos e de pessoas);
- previdência: contribuições e benefícios (Ses_Contrib_Benef), resgates (Ses_vgbl_resgates,
  ses_pgbl_resgates, ses_prev_trad_resgates) e reservas, a provisão matemática de benefícios a conceder
  (Ses_vgbl_fundos, ses_pgbl_fundos), por produto e mês;
- capitalização: receitas, resgates e sorteios pagos (Ses_Dados_Cap), por mês;
- resseguro: cessões recebidas, recuperações e comissões por ressegurador (local, admitido ou
  eventual) e grupo de ramos (Ses_Cessoes_Recebidas, só resseguro: a retrocessão contaria duas vezes);
- SES_Balanco (campos de Ses_campos): demonstração de resultado do FIP (quadro 23, acumulada no ano),
  patrimônio líquido (22P) e ativo total (22A), só os campos de CAMPOS_FIP;
- Ses_pl_margem: patrimônio líquido ajustado e capital mínimo requerido (solvência);
- Ses_cias e Ses_grupos_economicos: nome e grupo econômico de cada entidade.
O CNPJ vem da lista de empresas do SES. Administradores, contatos e participações acionárias (dados
pessoais) não são baixados.

Grava as tabelas susep_* (dados como vieram, só os do período coletado) e fact_seguros,
fact_seguros_ramo, fact_resseguro_ramo, fact_previdencia, dim_seguradora e dim_metrica_seguro.

Uso:
    python src/1d_seguros_susep.py                  # últimos 6 anos (e o anterior, para o TTM)
    python src/1d_seguros_susep.py --anos 2025 2026
    python src/1d_seguros_susep.py --sem-coleta     # só recalcula os indicadores com o que já está no banco
"""
import argparse
import io
import sqlite3
import struct
import zlib
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

DB_PATH = Path("demonstrativos_cvm.db")
URL_ZIP = "https://www2.susep.gov.br/download/estatisticas/BaseCompleta.zip"
URL_EMPRESAS = "https://www2.susep.gov.br/menuestatistica/SES/download/LISTAEMPRESAS.csv"
ARQUIVO_GRUPOS = Path("referencias") / "grupos_seguros.csv"
# Grupos da SUSEP que não são grupo: cada entidade fica como o seu próprio.
GRUPOS_GENERICOS = {"INDEPENDENTE", "OUTROS GRUPOS", ""}

# Campos do FIP usados (código de Ses_campos -> conta). Resultado acumulado no ano; PL e ativo, saldo.
# Resseguradoras usam outra seção do quadro 23, com os mesmos conceitos: os dois códigos vão para a
# mesma conta (cada entidade preenche só uma das seções).
CAMPOS_FIP: dict[str, str] = {
    "4027": "PREMIOS_GANHOS", "6565": "PREMIOS_GANHOS",            # prêmios ganhos (e contribuições de risco)
    "11232": "SINISTROS", "11260": "SINISTROS",                    # (-) sinistros ocorridos
    "11237": "AQUISICAO", "11261": "AQUISICAO",                    # (-) custos de aquisição
    "6202": "OUTRAS_OPERACIONAIS", "6568": "OUTRAS_OPERACIONAIS",  # outras receitas e despesas operacionais
    "11238": "RESSEGURO", "11262": "RESSEGURO",                    # resultado com resseguro (resseguradoras: com retrocessão)
    "4069": "ADMINISTRATIVAS", "6569": "ADMINISTRATIVAS",          # (-) despesas administrativas
    "4070": "TRIBUTOS", "6570": "TRIBUTOS",                        # (-) despesas com tributos
    "6322": "RESULTADO_FINANCEIRO", "6571": "RESULTADO_FINANCEIRO",
    "4074": "RESULTADO_PATRIMONIAL", "6572": "RESULTADO_PATRIMONIAL",
    "4079": "LAIR", "6575": "LAIR",                                # (=) resultado antes dos impostos e participações
    "518": "LUCRO", "6579": "LUCRO",                               # (=) lucro líquido / prejuízo
    "6238": "TAXA_GESTAO",                                         # rendas com taxa de gestão e outras taxas (previdência)
    "3333": "PL",                                                  # patrimônio líquido (quadro 22P)
    "1039": "ATIVO",                                               # total do ativo (quadro 22A)
}
SALDOS = ("PL", "ATIVO")

# Grupos de ramos da SUSEP (dois primeiros dígitos do ramo) -> ramo da análise. Os demais grupos
# (patrimonial, riscos especiais, responsabilidades, cascos, transportes, marítimos, aeronáuticos,
# petróleo, nucleares, exterior) formam "Patrimonial e grandes riscos".
RAMOS: dict[str, str] = {
    "05": "Automóvel",
    "09": "Pessoas", "13": "Pessoas", "16": "Pessoas", "22": "Pessoas",
    "11": "Rural",
    "10": "Habitacional",
    "07": "Garantia e crédito", "08": "Garantia e crédito",
    "12": "Outros", "19": "Outros",
}
RAMO_PADRAO = "Patrimonial e grandes riscos"
PRODUTOS_PREVIDENCIA = {"VGBL": "VGBL", "PGBL": "PGBL", "PREVTRAD": "Tradicional"}
MERCADOS = ("Seguros", "Previdência", "Capitalização", "Resseguro")

DDL = """
CREATE TABLE IF NOT EXISTS susep_seguradora (
    coenti         TEXT PRIMARY KEY,   -- código FIP da entidade
    nome           TEXT,
    cnpj           TEXT,
    cogrupo        TEXT,
    grupo_susep    TEXT                -- grupo econômico no mês mais recente
);
CREATE TABLE IF NOT EXISTS susep_seguros (
    damesano          INTEGER NOT NULL,   -- AAAAMM
    coenti            TEXT NOT NULL,
    grupo_ramo        TEXT NOT NULL,      -- dois primeiros dígitos do ramo
    premio_emitido    REAL,
    premio_ganho      REAL,
    sinistro_ocorrido REAL,
    despesa_comercial REAL,
    PRIMARY KEY (damesano, coenti, grupo_ramo)
);
CREATE TABLE IF NOT EXISTS susep_previdencia (
    damesano       INTEGER NOT NULL,
    coenti         TEXT NOT NULL,
    produto        TEXT NOT NULL,         -- VGBL, PGBL ou Tradicional
    contribuicoes  REAL,
    beneficios     REAL,
    resgates       REAL,
    reservas       REAL,                  -- provisão matemática de benefícios a conceder (VGBL e PGBL; saldo)
    PRIMARY KEY (damesano, coenti, produto)
);
CREATE TABLE IF NOT EXISTS susep_capitalizacao (
    damesano       INTEGER NOT NULL,
    coenti         TEXT NOT NULL,
    receitas       REAL,
    resgates       REAL,
    sorteios       REAL,
    PRIMARY KEY (damesano, coenti)
);
CREATE TABLE IF NOT EXISTS susep_resseguro (
    damesano       INTEGER NOT NULL,
    coenti         TEXT NOT NULL,         -- ressegurador (cessionária)
    grupo_ramo     TEXT NOT NULL,
    cessoes        REAL,
    recuperacoes   REAL,
    comissoes      REAL,
    PRIMARY KEY (damesano, coenti, grupo_ramo)
);
CREATE TABLE IF NOT EXISTS susep_resultado (
    damesano       INTEGER NOT NULL,
    coenti         TEXT NOT NULL,
    conta          TEXT NOT NULL,         -- ver CAMPOS_FIP
    valor          REAL,
    PRIMARY KEY (damesano, coenti, conta)
);
CREATE TABLE IF NOT EXISTS susep_capital (
    damesano       INTEGER NOT NULL,
    coenti         TEXT NOT NULL,
    pl_ajustado    REAL,
    capital_minimo REAL,
    PRIMARY KEY (damesano, coenti)
);
"""

DDL_DERIVADAS = """
DROP TABLE IF EXISTS fact_seguros;
DROP TABLE IF EXISTS fact_seguros_ramo;
DROP TABLE IF EXISTS fact_resseguro_ramo;
DROP TABLE IF EXISTS fact_previdencia;
DROP TABLE IF EXISTS dim_seguradora;
DROP TABLE IF EXISTS dim_metrica_seguro;
CREATE TABLE dim_seguradora (
    cod_seguradora   TEXT PRIMARY KEY,
    nome             TEXT,
    grupo            TEXT,                -- grupo econômico (nome de referencias/grupos_seguros.csv)
    mercado_principal TEXT,               -- Seguros, Previdência, Capitalização ou Resseguro (maior receita)
    ramo_principal   TEXT,                -- grupo de comparação: o ramo de seguros, ou o mercado principal
    ramo_seguros     TEXT,                -- ramo com mais prêmios ganhos (só quem tem seguros)
    atuacao_prev_cap TEXT,                -- Previdência, Capitalização ou as duas (vazio: nenhuma)
    tipo_resseguro   TEXT,                -- Local ou Admitido ou eventual (vazio: não é ressegurador)
    cnpj             TEXT,
    cnpj_cia         TEXT,                -- holding do grupo listada na CVM
    listado          TEXT NOT NULL        -- 'Grupo listado' ou 'Não listado'
);
CREATE TABLE dim_metrica_seguro (
    metrica_id   TEXT PRIMARY KEY,
    grupo        TEXT NOT NULL,
    nome         TEXT NOT NULL,
    unidade      TEXT NOT NULL,           -- 'R$', '%' (fração) ou 'x'
    formula      TEXT NOT NULL,
    polaridade   INTEGER NOT NULL,
    ordem        INTEGER NOT NULL
);
CREATE TABLE fact_seguros (
    cod_seguradora TEXT NOT NULL,
    dt_fim         TEXT NOT NULL,
    metrica_id     TEXT NOT NULL,
    valor          REAL NOT NULL,
    PRIMARY KEY (cod_seguradora, dt_fim, metrica_id)
);
CREATE TABLE fact_seguros_ramo (
    cod_seguradora    TEXT NOT NULL,
    dt_fim            TEXT NOT NULL,
    ramo              TEXT NOT NULL,
    premios_emitidos  REAL,                -- todos em TTM
    premios_ganhos    REAL,
    sinistros         REAL,
    comissoes         REAL,
    PRIMARY KEY (cod_seguradora, dt_fim, ramo)
);
CREATE TABLE fact_resseguro_ramo (
    cod_seguradora    TEXT NOT NULL,       -- ressegurador
    dt_fim            TEXT NOT NULL,
    ramo              TEXT NOT NULL,
    cessoes           REAL,                -- todos em TTM
    recuperacoes      REAL,
    comissoes         REAL,
    PRIMARY KEY (cod_seguradora, dt_fim, ramo)
);
CREATE TABLE fact_previdencia (
    cod_seguradora    TEXT NOT NULL,
    dt_fim            TEXT NOT NULL,
    produto           TEXT NOT NULL,
    contribuicoes     REAL,                -- TTM
    resgates          REAL,                -- TTM
    reservas          REAL,                -- saldo na data (VGBL e PGBL)
    PRIMARY KEY (cod_seguradora, dt_fim, produto)
);
"""

# (id, grupo, nome, unidade, fórmula, polaridade). A ordem é a de exibição.
METRICAS: list[tuple[str, str, str, str, str, int]] = [
    ("SINISTRALIDADE", "Operação", "Sinistralidade", "%", "Sinistros ocorridos TTM / prêmios ganhos TTM (seguros)", -1),
    ("COMISSIONAMENTO", "Operação", "Comissionamento", "%", "Despesas de comercialização TTM / prêmios ganhos TTM (seguros)", -1),
    ("DESP_ADMINISTRATIVAS", "Operação", "Despesas Administrativas / Prêmios", "%",
     "|Despesas administrativas| TTM / prêmios ganhos TTM (demonstração de resultado do FIP; seguradoras e resseguradores locais)", -1),
    ("COMBINADO", "Operação", "Índice Combinado", "%",
     "|Sinistros + custos de aquisição + outras despesas operacionais + resultado com resseguro (retrocessão, nos resseguradores) + "
     "administrativas + tributos| TTM / prêmios ganhos TTM (abaixo de 100%: a operação dá lucro antes do financeiro)", -1),
    ("COMBINADO_AMPLIADO", "Operação", "Índice Combinado Ampliado", "%",
     "Mesmas despesas TTM / (prêmios ganhos + resultado financeiro) TTM", -1),
    ("RESERVAS_PREV", "Previdência", "Reservas de Previdência", "R$",
     "Provisão matemática de benefícios a conceder de VGBL e PGBL (saldo)", 0),
    ("CONTRIBUICOES_PREV", "Previdência", "Contribuições (TTM)", "R$", "Contribuições de VGBL, PGBL e previdência tradicional nos últimos 12 meses", 0),
    ("RESGATES_PREV", "Previdência", "Resgates (TTM)", "R$", "Resgates totais, parciais e programados de VGBL, PGBL e tradicional nos últimos 12 meses", 0),
    ("CAPTACAO_LIQUIDA_PREV", "Previdência", "Captação Líquida (TTM)", "R$", "Contribuições − resgates, nos últimos 12 meses", 1),
    ("TAXA_RESGATE", "Previdência", "Taxa de Resgate", "%", "Resgates TTM / reservas médias (VGBL e PGBL)", -1),
    ("CAPTACAO_SOBRE_RESERVAS", "Previdência", "Captação Líquida / Reservas", "%", "Captação líquida TTM / reservas médias", 1),
    ("CRESCIMENTO_RESERVAS", "Previdência", "Crescimento das Reservas", "%", "Reservas na data / reservas 12 meses antes − 1 (captação e rendimento)", 1),
    ("TAXA_GESTAO", "Previdência", "Taxa de Gestão / Reservas", "%",
     "Rendas com taxa de gestão e outras taxas TTM (FIP) / reservas médias", 0),
    ("RECEITAS_CAP", "Capitalização", "Receitas de Capitalização (TTM)", "R$", "Receitas com títulos de capitalização nos últimos 12 meses", 0),
    ("RESGATES_CAP", "Capitalização", "Resgates de Capitalização (TTM)", "R$", "Resgates de títulos nos últimos 12 meses", 0),
    ("RESGATES_SOBRE_RECEITAS_CAP", "Capitalização", "Resgates / Receitas (capitalização)", "%", "Resgates TTM / receitas TTM", 0),
    ("CESSOES_RESSEGURO", "Resseguro", "Cessões de Resseguro Recebidas (TTM)", "R$",
     "Prêmios de resseguro recebidos das cedentes nos últimos 12 meses (sem retrocessão)", 0),
    ("SINISTRALIDADE_RESSEGURO", "Resseguro", "Recuperações / Cessões (resseguro)", "%",
     "Recuperações de sinistros pagas às cedentes TTM / cessões recebidas TTM", -1),
    ("COMISSAO_RESSEGURO", "Resseguro", "Comissões / Cessões (resseguro)", "%", "Comissões pagas às cedentes TTM / cessões recebidas TTM", -1),
    ("ROE", "Rentabilidade", "ROE", "%", "Lucro líquido TTM / PL médio", 1),
    ("SOLVENCIA", "Capital", "Solvência (PLA / CMR)", "%", "Patrimônio líquido ajustado / capital mínimo requerido", 1),
    ("PREMIOS_EMITIDOS", "Porte", "Prêmios Emitidos (TTM)", "R$", "Prêmios emitidos de seguros nos últimos 12 meses", 0),
    ("PREMIOS_GANHOS", "Porte", "Prêmios Ganhos (TTM)", "R$", "Prêmios ganhos de seguros nos últimos 12 meses", 0),
    ("RECEITA_OPERACIONAL", "Porte", "Receita Operacional (TTM)", "R$",
     "Prêmios ganhos de seguros + contribuições de previdência + receitas de capitalização + cessões de resseguro recebidas, TTM", 0),
    ("LUCRO_TTM", "Porte", "Lucro Líquido (TTM)", "R$", "Lucro líquido dos últimos 12 meses", 1),
    ("PL", "Porte", "Patrimônio Líquido", "R$", "Patrimônio líquido", 1),
    ("ATIVO", "Porte", "Ativo Total", "R$", "Ativo total", 0),
]


# ---------------------------------------------------------------------------------------------
# Coleta: o ZIP completo do SES é lido por faixas de bytes (o servidor aceita Range).

def criar_sessao() -> requests.Session:
    sessao = requests.Session()
    sessao.headers["User-Agent"] = "Mozilla/5.0"
    sessao.mount("https://", HTTPAdapter(max_retries=Retry(total=4, backoff_factor=2,
                                                            status_forcelist=(429, 500, 502, 503, 504))))
    return sessao


def faixa(sessao: requests.Session, inicio: int, fim: int) -> bytes:
    resposta = sessao.get(URL_ZIP, headers={"Range": f"bytes={inicio}-{fim}"}, timeout=300)
    resposta.raise_for_status()
    if resposta.status_code != 206:
        raise RuntimeError("O servidor da SUSEP não devolveu a faixa de bytes pedida.")
    return resposta.content


def indice_zip(sessao: requests.Session) -> dict[str, tuple[int, int, int]]:
    """Nome (minúsculo) -> (método, tamanho compactado, posição do cabeçalho local), do diretório central."""
    tamanho = int(sessao.head(URL_ZIP, timeout=60, allow_redirects=True).headers["Content-Length"])
    fim = faixa(sessao, max(0, tamanho - 65536), tamanho - 1)
    i = fim.rfind(b"PK\x05\x06")
    _, tam_cd, ofs_cd = struct.unpack("<HII", fim[i + 10:i + 20])
    cd = faixa(sessao, ofs_cd, ofs_cd + tam_cd - 1)
    arquivos: dict[str, tuple[int, int, int]] = {}
    p = 0
    while cd[p:p + 4] == b"PK\x01\x02":
        metodo, = struct.unpack("<H", cd[p + 10:p + 12])
        compactado, = struct.unpack("<I", cd[p + 20:p + 24])
        ln, le, lc = struct.unpack("<HHH", cd[p + 28:p + 34])
        ofs, = struct.unpack("<I", cd[p + 42:p + 46])
        arquivos[cd[p + 46:p + 46 + ln].decode("cp437").lower()] = (metodo, compactado, ofs)
        p += 46 + ln + le + lc
    return arquivos


def ler_csv(sessao: requests.Session, arquivos: dict, nome: str, coluna_data: str | None = None,
            desde: int = 0, coluna_filtro: str | None = None, valores: set[str] | None = None) -> pd.DataFrame:
    """Baixa um CSV do ZIP em fluxo e devolve só as linhas do período (e com o filtro, se houver).
    Colunas em minúsculas, textos sem espaços nas pontas."""
    metodo, compactado, ofs = arquivos[nome.lower()]
    cabecalho = faixa(sessao, ofs, ofs + 29)
    ln, le = struct.unpack("<HH", cabecalho[26:30])
    inicio = ofs + 30 + ln + le
    descompactar = zlib.decompressobj(-15) if metodo == 8 else None
    resposta = sessao.get(URL_ZIP, headers={"Range": f"bytes={inicio}-{inicio + compactado - 1}"}, stream=True, timeout=600)
    resposta.raise_for_status()
    linhas: list[str] = []
    resto = b""
    i_data = i_filtro = None

    def aceitar(linha: str) -> None:
        nonlocal i_data, i_filtro
        if not linhas:
            campos = [c.strip().lower() for c in linha.split(";")]
            i_data = campos.index(coluna_data.lower()) if coluna_data else None
            i_filtro = campos.index(coluna_filtro.lower()) if coluna_filtro else None
            linhas.append(linha)
            return
        campos = linha.split(";")
        if i_data is not None and int(campos[i_data].strip() or 0) < desde:
            return
        if i_filtro is not None and campos[i_filtro].strip() not in valores:
            return
        linhas.append(linha)

    for parte in resposta.iter_content(chunk_size=8 << 20):
        dados = resto + (descompactar.decompress(parte) if descompactar else parte)
        *completas, resto = dados.split(b"\n")
        for bruta in completas:
            linha = bruta.decode("latin1").rstrip("\r")
            if linha:
                aceitar(linha)
    if descompactar:
        resto += descompactar.flush()
    if resto.strip():
        aceitar(resto.decode("latin1").rstrip("\r"))
    df = pd.read_csv(io.StringIO("\n".join(linhas)), sep=";", dtype=str)
    df.columns = [c.strip().lower() for c in df.columns]
    return df.apply(lambda c: c.str.strip())


def numero(serie: pd.Series) -> pd.Series:
    return pd.to_numeric(serie.str.replace(",", ".", regex=False), errors="coerce")


def coletar(conn: sqlite3.Connection, anos: list[int]) -> None:
    desde = (min(anos) - 1) * 100   # o ano anterior entra para o TTM do primeiro ano
    sessao = criar_sessao()
    arquivos = indice_zip(sessao)
    print(f"SES: base completa com {len(arquivos)} arquivos; baixando os usados desde {desde // 100}...")
    ler = lambda nome, filtro=None, valores=None: ler_csv(sessao, arquivos, nome, "damesano", desde, filtro, valores)

    seguros = ler("Ses_seguros.csv")
    seguros = seguros.assign(
        damesano=seguros["damesano"].astype(int), grupo_ramo=seguros["coramo"].str[:2],
        premio_emitido=numero(seguros["premio_emitido2"]), premio_ganho=numero(seguros["premio_ganho"]),
        sinistro_ocorrido=numero(seguros["sinistro_ocorrido"]), despesa_comercial=numero(seguros["desp_com"]),
    ).groupby(["damesano", "coenti", "grupo_ramo"], as_index=False)[
        ["premio_emitido", "premio_ganho", "sinistro_ocorrido", "despesa_comercial"]].sum()

    # Previdência: uma linha por entidade x mês x produto.
    contrib = ler("Ses_Contrib_Benef.csv")
    contrib = contrib.assign(damesano=contrib["damesano"].astype(int), produto=contrib["tipoprod"].str.upper().map(PRODUTOS_PREVIDENCIA),
                             contribuicoes=numero(contrib["contrib"]), beneficios=numero(contrib["benef"]))
    partes = [contrib.groupby(["damesano", "coenti", "produto"])[["contribuicoes", "beneficios"]].sum()]
    for nome, produto, colunas in (("Ses_vgbl_resgates.csv", "VGBL", ("resg_total", "resg_parcial", "resg_pag_programado")),
                                   ("ses_pgbl_resgates.csv", "PGBL", ("resg_total", "resg_parcial", "resg_pag_programado")),
                                   ("ses_prev_trad_resgates.csv", "Tradicional", ("resg_total", "resg_parcial"))):
        r = ler(nome)
        r = r.assign(damesano=r["damesano"].astype(int), produto=produto,
                     resgates=sum(numero(r[c]).fillna(0) for c in colunas if c in r))
        partes.append(r.groupby(["damesano", "coenti", "produto"])[["resgates"]].sum())
    for nome, produto in (("Ses_vgbl_fundos.csv", "VGBL"), ("ses_pgbl_fundos.csv", "PGBL")):
        f = ler(nome)
        f = f.assign(damesano=f["damesano"].astype(int), produto=produto, reservas=numero(f["fundos"]))
        partes.append(f.groupby(["damesano", "coenti", "produto"])[["reservas"]].sum())
    # Empilhadas (cada parte tem as colunas de um tipo de valor, por produto) e somadas por chave.
    previdencia = pd.concat([p.reset_index() for p in partes], ignore_index=True).groupby(
        ["damesano", "coenti", "produto"], as_index=False)[["contribuicoes", "beneficios", "resgates", "reservas"]].sum(min_count=1)

    cap = ler("Ses_Dados_Cap.csv")
    cap = cap.assign(damesano=cap["damesano"].astype(int), receitas=numero(cap["receitascap"]),
                     resgates=numero(cap["valorresg"]), sorteios=numero(cap["sorteiospagos"]))
    cap = cap.groupby(["damesano", "coenti"], as_index=False)[["receitas", "resgates", "sorteios"]].sum()

    ress = ler("Ses_Cessoes_Recebidas.csv")
    ress = ress[ress["tipo_cessao"].str.lower() == "resseguro"]
    ress = ress.assign(damesano=ress["damesano"].astype(int), grupo_ramo=ress["gracodigo"].str.zfill(2),
                       cessoes=numero(ress["cessao"]), recuperacoes=numero(ress["recuperacao"]), comissoes=numero(ress["comissao"]))
    ress = ress.groupby(["damesano", "coenti", "grupo_ramo"], as_index=False)[["cessoes", "recuperacoes", "comissoes"]].sum()

    resultado = ler("SES_Balanco.csv", "cmpid", set(CAMPOS_FIP))
    resultado = resultado.assign(damesano=resultado["damesano"].astype(int), conta=resultado["cmpid"].map(CAMPOS_FIP),
                                 valor=numero(resultado["valor"]))
    resultado = resultado.groupby(["damesano", "coenti", "conta"], as_index=False)["valor"].sum()

    capital = ler("Ses_pl_margem.csv")
    capital = capital.assign(damesano=capital["damesano"].astype(int), pl_ajustado=numero(capital["novopla"]),
                             capital_minimo=numero(capital["cmr"]))[["damesano", "coenti", "pl_ajustado", "capital_minimo"]]
    capital = capital.drop_duplicates(["damesano", "coenti"], keep="last")

    cias = ler_csv(sessao, arquivos, "Ses_cias.csv")
    grupos = ler_csv(sessao, arquivos, "Ses_grupos_economicos.csv")
    grupos = grupos.assign(damesano=pd.to_numeric(grupos["damesano"], errors="coerce")).dropna(subset=["damesano", "coenti"])
    grupos = grupos.sort_values("damesano").drop_duplicates("coenti", keep="last")
    empresas = pd.read_csv(io.BytesIO(sessao.get(URL_EMPRESAS, timeout=120).content), sep=";", dtype=str, encoding="latin1")
    empresas = empresas.apply(lambda c: c.str.strip()).rename(columns={"CodigoFIP": "coenti", "CNPJ": "cnpj"})
    entidades = cias.rename(columns={"noenti": "nome"})[["coenti", "nome"]].drop_duplicates("coenti").merge(
        grupos[["coenti", "cogrupo", "nogrupo"]], on="coenti", how="left").merge(
        empresas[["coenti", "cnpj"]].drop_duplicates("coenti"), on="coenti", how="left")

    tabelas = [("susep_seguros", seguros), ("susep_previdencia", previdencia), ("susep_capitalizacao", cap),
               ("susep_resseguro", ress), ("susep_resultado", resultado), ("susep_capital", capital)]
    with conn:
        for nome, df in tabelas:
            conn.execute(f"DELETE FROM {nome} WHERE damesano >= ?", (desde,))
            conn.executemany(f"INSERT INTO {nome} ({', '.join(df.columns)}) VALUES ({', '.join('?' for _ in df.columns)})",
                             df.astype(object).where(df.notna(), None).itertuples(index=False, name=None))
        conn.execute("DELETE FROM susep_seguradora")
        conn.executemany("INSERT INTO susep_seguradora VALUES (?, ?, ?, ?, ?)",
                         entidades[["coenti", "nome", "cnpj", "cogrupo", "nogrupo"]].astype(object)
                         .where(entidades.notna(), None).itertuples(index=False, name=None))
    print("  " + "; ".join(f"{nome.removeprefix('susep_')}: {len(df)} linhas" for nome, df in tabelas)
          + f"; {len(entidades)} entidades no cadastro; dados até {seguros['damesano'].max()}.")


# ---------------------------------------------------------------------------------------------
# Indicadores por entidade e fim de trimestre.

def razao(numerador: pd.Series, denominador: pd.Series) -> pd.Series:
    return numerador / denominador.where(denominador > 0)


def mes_para_data(damesano: pd.Series) -> pd.Series:
    return pd.to_datetime(damesano.astype(str) + "01", format="%Y%m%d") + pd.offsets.MonthEnd(0)


def ttm_mensal(df: pd.DataFrame, chave: str, valores: list[str]) -> pd.DataFrame:
    """Fluxos mensais por entidade x chave -> soma dos últimos 12 meses nos fins de trimestre. A janela
    só vale se a entidade já reportava 11 meses antes (sem isso, o TTM seria parcial)."""
    df = df.assign(mes=pd.PeriodIndex(df["damesano"].astype(str), freq="M"))
    mensal = df.groupby(["mes", "coenti", chave])[valores].sum()
    meses = pd.period_range(mensal.index.get_level_values("mes").min(), mensal.index.get_level_values("mes").max(), freq="M")
    largo = mensal.unstack(["coenti", chave]).reindex(meses).fillna(0.0)
    largo.index.name = "mes"
    ttm = largo.rolling(12, min_periods=12).sum()
    primeiro = df.groupby("coenti")["mes"].min()
    fins = [m for m in meses if m.month in (3, 6, 9, 12)]
    longo = ttm.loc[fins].stack(["coenti", chave], future_stack=True).reset_index()
    longo = longo[longo["mes"] >= longo["coenti"].map(primeiro) + 11]
    longo = longo[(longo[valores] != 0).any(axis=1)]
    longo["dt_fim"] = longo["mes"].dt.to_timestamp(how="end").dt.normalize()
    return longo.drop(columns="mes")


def resultado_ttm(conn: sqlite3.Connection) -> pd.DataFrame:
    """Contas do FIP nos fins de trimestre: resultado em TTM (acumulado do ano + exercício anterior − mesmo
    ponto do ano anterior) e saldos na data (PL também médio de 12 meses)."""
    r = pd.read_sql("SELECT * FROM susep_resultado", conn)
    largo = r.pivot_table(index=["coenti", "damesano"], columns="conta", values="valor", aggfunc="sum")
    largo = largo.reindex(columns=list(dict.fromkeys(CAMPOS_FIP.values())))
    chave = pd.DataFrame(largo.index.to_list(), columns=["coenti", "damesano"], index=largo.index)
    ano, mes = chave["damesano"] // 100, chave["damesano"] % 100

    def em(deslocado: pd.Series) -> pd.MultiIndex:
        return pd.MultiIndex.from_arrays([chave["coenti"], deslocado])

    saida = pd.DataFrame(index=largo.index)
    for conta in largo.columns:
        if conta in SALDOS:
            saida[conta] = largo[conta]
            continue
        dezembro_anterior = largo[conta].reindex(em((ano - 1) * 100 + 12)).to_numpy()
        mesmo_ponto = largo[conta].reindex(em((ano - 1) * 100 + mes)).to_numpy()
        saida[conta] = np.where(mes == 12, largo[conta], largo[conta] + dezembro_anterior - mesmo_ponto)
    saida["PL_MEDIO"] = (largo["PL"] + largo["PL"].reindex(em(chave["damesano"] - 100)).to_numpy()) / 2
    saida = saida[mes.isin((3, 6, 9, 12)).to_numpy()].reset_index()
    saida["dt_fim"] = mes_para_data(saida["damesano"])
    return saida.drop(columns="damesano")


def reservas_trimestre(conn: sqlite3.Connection) -> pd.DataFrame:
    """Reservas de VGBL e PGBL por entidade x produto nos fins de trimestre (saldo) e 12 meses antes."""
    p = pd.read_sql("SELECT damesano, coenti, produto, reservas FROM susep_previdencia WHERE reservas IS NOT NULL", conn)
    p = p[p["damesano"] % 100 % 3 == 0]
    p["dt_fim"] = mes_para_data(p["damesano"])
    atual = p.set_index(["coenti", "produto", "dt_fim"])["reservas"]
    antes = p.assign(dt_fim=mes_para_data(p["damesano"] + 100)).set_index(["coenti", "produto", "dt_fim"])["reservas"]
    return pd.DataFrame({"reservas": atual, "reservas_ano_antes": antes.reindex(atual.index)}).reset_index()


def calcular(conn: sqlite3.Connection) -> dict[str, pd.DataFrame]:
    s = pd.read_sql("SELECT * FROM susep_seguros", conn)
    ramo = ttm_mensal(s.assign(ramo=s["grupo_ramo"].map(RAMOS).fillna(RAMO_PADRAO)), "ramo",
                      ["premio_emitido", "premio_ganho", "sinistro_ocorrido", "despesa_comercial"])
    rs = pd.read_sql("SELECT * FROM susep_resseguro", conn)
    ress_ramo = ttm_mensal(rs.assign(ramo=rs["grupo_ramo"].map(RAMOS).fillna(RAMO_PADRAO)), "ramo",
                           ["cessoes", "recuperacoes", "comissoes"])
    pv = pd.read_sql("SELECT damesano, coenti, produto, contribuicoes, beneficios, resgates FROM susep_previdencia", conn)
    prev_prod = ttm_mensal(pv.fillna({"contribuicoes": 0, "beneficios": 0, "resgates": 0}), "produto",
                           ["contribuicoes", "beneficios", "resgates"])
    prev_prod = prev_prod.merge(reservas_trimestre(conn), on=["coenti", "produto", "dt_fim"], how="outer")
    cp = pd.read_sql("SELECT * FROM susep_capitalizacao", conn).assign(tudo="")
    cap = ttm_mensal(cp, "tudo", ["receitas", "resgates", "sorteios"]).set_index(["coenti", "dt_fim"]).drop(columns="tudo")

    chave = ["coenti", "dt_fim"]
    seg = ramo.groupby(chave)[["premio_emitido", "premio_ganho", "sinistro_ocorrido", "despesa_comercial"]].sum()
    seg = seg[seg["premio_ganho"] > 0]
    res = ress_ramo.groupby(chave)[["cessoes", "recuperacoes", "comissoes"]].sum()
    res = res[res["cessoes"] > 0]
    prev = prev_prod.groupby(chave)[["contribuicoes", "resgates", "reservas", "reservas_ano_antes"]].sum(min_count=1)
    prev = prev[(prev["reservas"] > 0) | (prev["contribuicoes"] > 0)]
    cap = cap[cap["receitas"] > 0]
    universo = seg.index.union(res.index).union(prev.index).union(cap.index)
    seg, res, prev, cap = (df.reindex(universo) for df in (seg, res, prev, cap))
    fip = resultado_ttm(conn).set_index(chave).reindex(universo)
    capital = pd.read_sql("SELECT * FROM susep_capital", conn)
    capital["dt_fim"] = mes_para_data(capital["damesano"])
    capital = capital.set_index(chave)[["pl_ajustado", "capital_minimo"]].reindex(universo)

    # Índice combinado: seguradoras (com prêmios de seguro) e resseguradores locais (com o FIP).
    com_operacao = (seg["premio_ganho"] > 0) | ((res["cessoes"] > 0) & fip["PREMIOS_GANHOS"].notna())
    despesas = -(fip["SINISTROS"] + fip["AQUISICAO"].fillna(0) + fip["OUTRAS_OPERACIONAIS"].fillna(0)
                 + fip["RESSEGURO"].fillna(0) + fip["ADMINISTRATIVAS"] + fip["TRIBUTOS"].fillna(0))
    reservas_medias = (prev["reservas"] + prev["reservas_ano_antes"]) / 2
    captacao = prev["contribuicoes"].fillna(0) - prev["resgates"].fillna(0)
    m = pd.DataFrame(index=universo)
    m["SINISTRALIDADE"] = razao(seg["sinistro_ocorrido"], seg["premio_ganho"])
    m["COMISSIONAMENTO"] = razao(seg["despesa_comercial"], seg["premio_ganho"])
    m["DESP_ADMINISTRATIVAS"] = razao(-fip["ADMINISTRATIVAS"], fip["PREMIOS_GANHOS"]).where(com_operacao)
    m["COMBINADO"] = razao(despesas, fip["PREMIOS_GANHOS"]).where(com_operacao)
    m["COMBINADO_AMPLIADO"] = razao(despesas, fip["PREMIOS_GANHOS"] + fip["RESULTADO_FINANCEIRO"].fillna(0)).where(com_operacao)
    m["RESERVAS_PREV"] = prev["reservas"].where(prev["reservas"] > 0)
    tem_prev = prev["contribuicoes"].notna() | prev["resgates"].notna()
    m["CONTRIBUICOES_PREV"] = prev["contribuicoes"].where(tem_prev)
    m["RESGATES_PREV"] = prev["resgates"].where(tem_prev)
    m["CAPTACAO_LIQUIDA_PREV"] = captacao.where(tem_prev)
    m["TAXA_RESGATE"] = razao(prev["resgates"], reservas_medias)
    m["CAPTACAO_SOBRE_RESERVAS"] = razao(captacao, reservas_medias).where(tem_prev)
    m["CRESCIMENTO_RESERVAS"] = razao(prev["reservas"], prev["reservas_ano_antes"]) - 1
    m["TAXA_GESTAO"] = razao(fip["TAXA_GESTAO"], reservas_medias)
    m["RECEITAS_CAP"] = cap["receitas"]
    m["RESGATES_CAP"] = cap["resgates"].where(cap["receitas"].notna())
    m["RESGATES_SOBRE_RECEITAS_CAP"] = razao(cap["resgates"], cap["receitas"])
    m["CESSOES_RESSEGURO"] = res["cessoes"]
    m["SINISTRALIDADE_RESSEGURO"] = razao(res["recuperacoes"], res["cessoes"])
    m["COMISSAO_RESSEGURO"] = razao(res["comissoes"], res["cessoes"])
    m["ROE"] = razao(fip["LUCRO"], fip["PL_MEDIO"])
    m["SOLVENCIA"] = razao(capital["pl_ajustado"], capital["capital_minimo"])
    m["PREMIOS_EMITIDOS"] = seg["premio_emitido"]
    m["PREMIOS_GANHOS"] = seg["premio_ganho"]
    receitas = pd.concat([seg["premio_ganho"], prev["contribuicoes"], cap["receitas"], res["cessoes"]], axis=1)
    receitas.columns = list(MERCADOS)
    m["RECEITA_OPERACIONAL"] = receitas.sum(axis=1, min_count=1)
    m["LUCRO_TTM"] = fip["LUCRO"]
    m["PL"] = fip["PL"]
    m["ATIVO"] = fip["ATIVO"]
    fato = m.replace([np.inf, -np.inf], np.nan).stack().dropna().rename("valor").reset_index()
    fato = fato.rename(columns={"coenti": "cod_seguradora", "level_2": "metrica_id"})

    renomear = {"coenti": "cod_seguradora"}
    return {
        "fato": fato,
        "receitas": receitas.reset_index(),
        "ramo": ramo.rename(columns={**renomear, "premio_emitido": "premios_emitidos", "premio_ganho": "premios_ganhos",
                                     "sinistro_ocorrido": "sinistros", "despesa_comercial": "comissoes"}),
        "resseguro": ress_ramo.rename(columns=renomear),
        "previdencia": prev_prod.rename(columns=renomear)[["cod_seguradora", "dt_fim", "produto", "contribuicoes", "resgates", "reservas"]],
        "fip": fip.reset_index().rename(columns=renomear),
    }


def ultima_linha(df: pd.DataFrame, chave: str = "cod_seguradora") -> pd.DataFrame:
    return df.sort_values("dt_fim").drop_duplicates(chave, keep="last").set_index(chave)


def dim_seguradora(conn: sqlite3.Connection, calculado: dict[str, pd.DataFrame]) -> pd.DataFrame:
    fato = calculado["fato"]
    codigos = set(fato["cod_seguradora"])
    cad = pd.read_sql("SELECT * FROM susep_seguradora", conn).rename(columns={"coenti": "cod_seguradora"})
    cad = pd.DataFrame({"cod_seguradora": sorted(codigos)}).merge(cad, on="cod_seguradora", how="left")
    # O cadastro da SUSEP põe notas no fim do nome: "(dados a partir de Junho/2002)", "(ATUAL DENOMINAÇÃO DE ...)".
    cad["nome"] = cad["nome"].str.replace(r"\s*\(\s*(?:dados|atual denomina|nova denomina|antiga|ex-|inativa|cancelada).*$", "", regex=True, case=False).str.strip()
    cad["nome"] = cad["nome"].fillna("Entidade " + cad["cod_seguradora"])
    nomes_grupo = pd.read_csv(ARQUIVO_GRUPOS, sep=";", dtype=str).fillna("") if ARQUIVO_GRUPOS.exists() \
        else pd.DataFrame(columns=["grupo_susep", "grupo", "cnpj_cia"])
    mapa = nomes_grupo.set_index("grupo_susep")
    grupo_susep = cad["grupo_susep"].fillna("")
    generico = grupo_susep.isin(GRUPOS_GENERICOS)
    cad["grupo"] = np.where(generico, cad["nome"], grupo_susep.map(mapa["grupo"]).replace("", np.nan).fillna(grupo_susep.str.title()))
    cad["cnpj_cia"] = grupo_susep.map(mapa["cnpj_cia"]).replace("", np.nan).where(~generico)
    cad["listado"] = np.where(cad["cnpj_cia"].notna(), "Grupo listado", "Não listado")
    cad = cad.set_index("cod_seguradora")

    # Mercado principal: o de maior receita na última data da entidade.
    receitas = calculado["receitas"].rename(columns={"coenti": "cod_seguradora"})
    ultima = ultima_linha(receitas)[list(MERCADOS)]
    cad["mercado_principal"] = ultima.fillna(0).idxmax(axis=1).where(ultima.notna().any(axis=1)).reindex(cad.index).fillna("Seguros")
    ramo = calculado["ramo"]
    recente = ramo[ramo["dt_fim"] == ramo["cod_seguradora"].map(ramo.groupby("cod_seguradora")["dt_fim"].max())]
    cad["ramo_seguros"] = recente.sort_values("premios_ganhos").drop_duplicates("cod_seguradora", keep="last") \
        .set_index("cod_seguradora")["ramo"].reindex(cad.index)
    cad["ramo_principal"] = np.where(cad["mercado_principal"] == "Seguros", cad["ramo_seguros"].fillna("Outros"), cad["mercado_principal"])
    # Atuação em previdência e capitalização, e tipo de ressegurador, na última data de cada entidade.
    largo = fato.pivot_table(index=["cod_seguradora", "dt_fim"], columns="metrica_id", values="valor").reset_index()
    ult = ultima_linha(largo).reindex(cad.index)
    prev = ult.get("RESERVAS_PREV", pd.Series(index=cad.index)).notna() | ult.get("CONTRIBUICOES_PREV", pd.Series(index=cad.index)).notna()
    capz = ult.get("RECEITAS_CAP", pd.Series(index=cad.index)).notna()
    cad["atuacao_prev_cap"] = np.select([prev & capz, prev, capz], ["Previdência e capitalização", "Previdência", "Capitalização"], None)
    # Local é quem entrega o FIP (tem PL em alguma data); admitidos e eventuais, no exterior, nunca. Pela
    # última data, um local que entrou em run-off (só cessões residuais, sem FIP) viraria admitido.
    ress = ult.get("CESSOES_RESSEGURO", pd.Series(index=cad.index)).notna()
    com_fip = cad.index.isin(fato.loc[fato["metrica_id"] == "PL", "cod_seguradora"].unique())
    cad["tipo_resseguro"] = np.select([ress & com_fip, ress], ["Local", "Admitido ou eventual"], None)
    cad["cnpj"] = cad["cnpj"].str.replace(r"\D", "", regex=True).str.zfill(14).where(cad["cnpj"].notna())
    return cad.reset_index()[["cod_seguradora", "nome", "grupo", "mercado_principal", "ramo_principal", "ramo_seguros",
                              "atuacao_prev_cap", "tipo_resseguro", "cnpj", "cnpj_cia", "listado"]]


def gravar(conn: sqlite3.Connection, tabela: str, df: pd.DataFrame) -> None:
    conn.executemany(f"INSERT INTO {tabela} ({', '.join(df.columns)}) VALUES ({', '.join('?' for _ in df.columns)})",
                     df.astype(object).where(df.notna(), None).itertuples(index=False, name=None))


def calcular_e_gravar(conn: sqlite3.Connection) -> tuple[pd.DataFrame, pd.DataFrame]:
    calculado = calcular(conn)
    fato = calculado["fato"]
    entidades = dim_seguradora(conn, calculado)
    saidas = {"fact_seguros": fato[["cod_seguradora", "dt_fim", "metrica_id", "valor"]],
              "fact_seguros_ramo": calculado["ramo"][["cod_seguradora", "dt_fim", "ramo", "premios_emitidos", "premios_ganhos", "sinistros", "comissoes"]],
              "fact_resseguro_ramo": calculado["resseguro"][["cod_seguradora", "dt_fim", "ramo", "cessoes", "recuperacoes", "comissoes"]],
              "fact_previdencia": calculado["previdencia"]}
    for nome, df in saidas.items():
        df = df[df["cod_seguradora"].isin(entidades["cod_seguradora"])].copy()
        df["dt_fim"] = df["dt_fim"].dt.strftime("%Y-%m-%d")
        saidas[nome] = df
    with conn:
        conn.executescript(DDL_DERIVADAS)
        gravar(conn, "dim_seguradora", entidades)
        conn.executemany("INSERT INTO dim_metrica_seguro VALUES (?, ?, ?, ?, ?, ?, ?)",
                         [(*m, ordem) for ordem, m in enumerate(METRICAS, start=1)])
        for nome, df in saidas.items():
            gravar(conn, nome, df)
    return saidas["fact_seguros"], entidades


def main() -> None:
    ano_atual = date.today().year
    parser = argparse.ArgumentParser(description="Camada de seguros, previdência, capitalização e resseguro pelo SES da SUSEP.")
    parser.add_argument("--anos", nargs="+", type=int, default=list(range(ano_atual - 5, ano_atual + 1)))
    parser.add_argument("--sem-coleta", action="store_true", help="não baixa; recalcula com o que já está no banco")
    args = parser.parse_args()
    if not DB_PATH.exists():
        raise FileNotFoundError(f"Banco SQLite não encontrado em: {DB_PATH.resolve()}")
    with sqlite3.connect(DB_PATH) as conn:
        conn.executescript(DDL)
        if not args.sem_coleta:
            coletar(conn, args.anos)
        vazias = [t for t in ("susep_seguros", "susep_previdencia", "susep_capitalizacao", "susep_resseguro")
                  if not conn.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone()]
        if vazias:
            print(f"Sem dados da SUSEP em {', '.join(vazias)}: rode com coleta (sem --sem-coleta) para criar a camada de seguros.")
            return
        fato, entidades = calcular_e_gravar(conn)
    conn.close()

    print(f"\nfact_seguros: {len(fato)} linhas, {fato['cod_seguradora'].nunique()} entidades, {fato['metrica_id'].nunique()} métricas. "
          f"Mercado principal: " + ", ".join(f"{k} {v}" for k, v in entidades["mercado_principal"].value_counts().items())
          + f"; resseguradores: " + ", ".join(f"{k} {v}" for k, v in entidades["tipo_resseguro"].value_counts().items()) + ".")
    ultima = fato["dt_fim"].max()
    ref = fato[fato["dt_fim"] == ultima]
    print(f"Medianas em {ultima} (entidades com o índice):")
    for metrica_id, _grupo, nome, unidade, *_ in METRICAS:
        v = ref.loc[ref["metrica_id"] == metrica_id, "valor"]
        if v.empty:
            continue
        mediana = f"{v.median() / 1e9:,.2f} bi" if unidade == "R$" else (f"{v.median():.1%}" if unidade == "%" else f"{v.median():.2f}x")
        print(f"  {nome:<38} | {mediana:>10} | {len(v)} entidades")


if __name__ == "__main__":
    main()
