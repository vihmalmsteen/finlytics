"""Sugere os grupos econômicos da base (quem consolida quem) a partir do Formulário de Referência.

Holding e controlada que publicam demonstrativos consolidam a mesma operação: somadas, a receita
do grupo entra duas ou três vezes nos agregados de mercado (ex.: J&F, JBS N.V. e JBS S.A.). Este
script lista os pares controladora → controlada entre empresas da base e grava
referencias/grupos_economicos.csv, que a exportação usa para contar cada grupo uma vez.

Fontes (FRE da CVM, um arquivo por ano):
- participações em sociedades: participação do emissor acima de 50% -> evidência forte; sociedade
  marcada como "Controlada" (o tipo só vem preenchido até 2022) -> evidência fraca, porque inclui
  controladas em conjunto (Norte Energia, MRS);
- posição acionária: acionistas pessoa jurídica marcados como controladores (inclui a cadeia de
  controle indireto) -> evidência fraca, porque membros de bloco de controle compartilhado também
  aparecem como controladores e não consolidam (equivalência patrimonial).

Regras: um par consolida se a receita da controladora for ao menos 80% da receita da controlada
(ou o ativo, quando falta receita) e, quando só há evidência fraca, se a controlada não tiver na
base outro controlador sem relação com este (sinal de controle compartilhado: MRS, Norte Energia).

Uso:
    python src/5_grupos_economicos.py                  # FRE dos últimos 6 anos
    python src/5_grupos_economicos.py --anos 2025 2026

Linhas com origem "manual" são preservadas como estão: para corrigir uma sugestão, troque a
origem para manual e ajuste "consolida" (S/N). Só dados de empresas: CPFs não são lidos.
"""
from typing import Hashable
from requests.models import Response
from pandas.core.series import Series
from pandas.core.frame import DataFrame
from typing import Any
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
ARQUIVO: Path = Path("referencias") / "grupos_economicos.csv"
URL_FRE = "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/FRE/DADOS/fre_cia_aberta_{ano}.zip"
PROPORCAO_MINIMA = 0.8  # tamanho mínimo da controladora em relação à controlada para consolidar
COLUNAS: list[str] = ["cnpj_controladora", "controladora", "cnpj_controlada", "controlada", "desde", "ate",
           "consolida", "origem", "evidencia", "observacao"]


def formatar_cnpj(serie: pd.Series) -> pd.Series:
    digitos: Series[str] = serie.fillna("").astype(str).str.replace(r"\D", "", regex=True).str.zfill(14)
    return digitos.str[:2] + "." + digitos.str[2:5] + "." + digitos.str[5:8] + "/" + digitos.str[8:12] + "-" + digitos.str[12:]


def ultima_versao(df: pd.DataFrame) -> pd.DataFrame:
    df = df.assign(Versao=pd.to_numeric(df["Versao"], errors="coerce"))
    return df[df["Versao"] == df.groupby("CNPJ_Companhia")["Versao"].transform("max")]


def ler_csv(zf: zipfile.ZipFile, nome: str, colunas: list[str]) -> pd.DataFrame:
    with zf.open(nome) as f:
        return pd.read_csv(f, sep=";", encoding="latin1", dtype=str, usecols=colunas)


def pares_do_ano(sessao: requests.Session, ano: int, base: set[str]) -> pd.DataFrame:
    resp: Response = sessao.get(URL_FRE.format(ano=ano), timeout=(30, 300))
    if resp.status_code == 404:
        print(f"  FRE {ano}: não publicado, pulando.")
        return pd.DataFrame()
    resp.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        posicao: DataFrame = ler_csv(zf, f"fre_cia_aberta_posicao_acionaria_{ano}.csv",
                          ["CNPJ_Companhia", "Versao", "Tipo_Pessoa_Acionista", "CPF_CNPJ_Acionista",
                           "Acionista_Controlador"])
        participacao: DataFrame = ler_csv(zf, f"fre_cia_aberta_participacao_sociedade_{ano}.csv",
                               ["CNPJ_Companhia", "Versao", "CNPJ", "Participacao_Emissor", "Tipo_Sociedade"])

    # Só acionistas pessoa jurídica: CPFs ficam de fora antes de qualquer outro uso.
    posicao = ultima_versao(posicao[posicao["Tipo_Pessoa_Acionista"] == "PJ"])
    posicao = posicao[posicao["Acionista_Controlador"] == "S"]
    controle = pd.DataFrame({"cnpj_controladora": formatar_cnpj(posicao["CPF_CNPJ_Acionista"]),
                             "cnpj_controlada": posicao["CNPJ_Companhia"], "evidencia": "controlador"})

    participacao = ultima_versao(participacao)
    percentual: float = pd.to_numeric(participacao["Participacao_Emissor"].str.replace(",", "."), errors="coerce")
    controlada = participacao["Tipo_Sociedade"].fillna("").str.strip().str.lower().eq("controlada")
    fortes: list[Any] = []
    for mascara, rotulo in ((percentual > 50, "participação > 50%"), (controlada, "controlada no FRE")):
        fortes.append(pd.DataFrame({"cnpj_controladora": participacao.loc[mascara, "CNPJ_Companhia"],
                                    "cnpj_controlada": formatar_cnpj(participacao.loc[mascara, "CNPJ"]),
                                    "evidencia": rotulo}))

    pares: DataFrame = pd.concat([controle, *fortes])
    pares = pares[pares["cnpj_controladora"].isin(base) & pares["cnpj_controlada"].isin(base)
                  & (pares["cnpj_controladora"] != pares["cnpj_controlada"])]
    print(f"  FRE {ano}: {pares[['cnpj_controladora', 'cnpj_controlada']].drop_duplicates().shape[0]} pares na base")
    return pares.assign(ano=ano)


def tamanhos(conn: sqlite3.Connection) -> pd.DataFrame:
    """Receita TTM e ativo total no último trimestre de cada ano, por empresa."""
    df: DataFrame = pd.read_sql(
        """
        SELECT cnpj_cia, dt_fim, conta_padrao_id,
               CASE WHEN conta_padrao_id = 'DRE_RECEITA_LIQUIDA' THEN vl_ttm ELSE vl_trimestre END AS valor
        FROM fact_trimestral
        WHERE conta_padrao_id IN ('DRE_RECEITA_LIQUIDA', 'BP_ATIVO_TOTAL')
        """,
        conn,
    )
    df["ano"] = df["dt_fim"].str[:4].astype(int)
    df = df[df["dt_fim"] == df.groupby(["cnpj_cia", "ano"])["dt_fim"].transform("max")]
    return df.pivot_table(index=["cnpj_cia", "ano"], columns="conta_padrao_id", values="valor").rename(
        columns={"DRE_RECEITA_LIQUIDA": "receita", "BP_ATIVO_TOTAL": "ativo"})


def consolida(linha: pd.Series) -> bool:
    for medida in ("receita", "ativo"):
        pai, filha = linha.get(f"{medida}_pai"), linha.get(f"{medida}_filha")
        if pd.notna(pai) and pd.notna(filha) and pai > 0 and filha > 0:
            return pai >= PROPORCAO_MINIMA * filha
    return True  # sem dados para comparar: fica a evidência do FRE


EVIDENCIAS_FORTES: set[str] = {"participação > 50%"}


def controle_compartilhado(pares: pd.DataFrame, aceitos: pd.DataFrame) -> set[tuple[str, str]]:
    """Pares (controladora, controlada) em que a controlada tem outro controlador na base sem
    relação de controle com este: nenhum dos dois controla o outro, direta ou indiretamente, por
    pares aceitos no teste de tamanho (ex.: Itaúsa e Motiva nas concessões da Motiva)."""
    arestas: DataFrame = pares[["cnpj_controladora", "cnpj_controlada"]].drop_duplicates()
    filhos: dict[Any, Any] = aceitos.groupby("cnpj_controladora")["cnpj_controlada"].apply(set).to_dict()

    def descendentes(origem: str, excluir: str) -> set[str]:
        vistos, pendentes = set(), list(filhos.get(origem, ()))
        while pendentes:
            no = pendentes.pop()
            if no != excluir and no not in vistos:
                vistos.add(no)
                pendentes.extend(filhos.get(no, ()))
        return vistos

    compartilhados: set[Any] = set()
    for filha, grupo in arestas.groupby("cnpj_controlada"):
        controladores: set[Hashable] = set(grupo["cnpj_controladora"])
        for pai in controladores:
            abaixo: set[str] = descendentes(pai, excluir=filha)
            for outro in controladores - {pai}:
                if outro not in abaixo and pai not in descendentes(outro, excluir=filha):
                    compartilhados.add((pai, filha))
                    break
    return compartilhados


def sugerir(pares: pd.DataFrame, tam: pd.DataFrame, nomes: dict[str, str], ultimo_ano: int) -> pd.DataFrame:
    por_ano = pares.groupby(["cnpj_controladora", "cnpj_controlada", "ano"])["evidencia"].agg(
        lambda s: " + ".join(sorted(set(s)))).reset_index()
    for papel, chave in (("pai", "cnpj_controladora"), ("filha", "cnpj_controlada")):
        por_ano: DataFrame = por_ano.merge(tam.add_suffix(f"_{papel}"), left_on=[chave, "ano"], right_index=True, how="left")
    por_ano["consolida"] = por_ano.apply(consolida, axis=1)
    aceitos = por_ano.loc[por_ano["consolida"], ["cnpj_controladora", "cnpj_controlada"]].drop_duplicates()
    compartilhados: set[tuple[str, str]] = controle_compartilhado(pares, aceitos)

    linhas: list[Any] = []
    for (pai, filha), grupo in por_ano.groupby(["cnpj_controladora", "cnpj_controlada"]):
        evidencias: list[Any] = sorted(set(" + ".join(grupo["evidencia"]).split(" + ")))
        forte = bool(EVIDENCIAS_FORTES & set(evidencias))
        validos: DataFrame = grupo[grupo["consolida"]] if forte or (pai, filha) not in compartilhados else grupo.iloc[0:0]
        anos: DataFrame = validos["ano"] if len(validos) else grupo["ano"]
        observacao = ""
        if not grupo["consolida"].any():
            observacao = "controladora menor que a controlada: controle compartilhado ou equivalência"
        elif not len(validos):
            observacao = "controle compartilhado: a controlada tem outros controladores na base"
        elif not forte:
            observacao = "só controlador no FRE (sem participação > 50%): confira se consolida"
        linhas.append({
            "cnpj_controladora": pai, "controladora": nomes.get(pai, ""),
            "cnpj_controlada": filha, "controlada": nomes.get(filha, ""),
            "desde": int(anos.min()), "ate": "" if anos.max() >= ultimo_ano else int(anos.max()),
            "consolida": "S" if len(validos) else "N", "origem": "FRE",
            "evidencia": " + ".join(evidencias), "observacao": observacao,
        })
    return pd.DataFrame(linhas, columns=COLUNAS)


def parse_args() -> argparse.Namespace:
    ano_atual: int = date.today().year
    parser = argparse.ArgumentParser(description="Sugere grupos econômicos a partir do FRE da CVM.")
    parser.add_argument("--anos", nargs="+", type=int, default=list(range(ano_atual - 5, ano_atual + 1)))
    return parser.parse_args()


def main() -> None:
    args: argparse.Namespace = parse_args()
    sessao = requests.Session()
    sessao.mount("https://", HTTPAdapter(max_retries=Retry(total=4, backoff_factor=2,
                                                            status_forcelist=(429, 500, 502, 503, 504))))
    with sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True) as conn:
        nomes: dict[Any, Any] = dict(pd.read_sql(
            "SELECT cnpj_cia, denom_cia FROM fact_trimestral GROUP BY cnpj_cia HAVING dt_fim = MAX(dt_fim)", conn
        ).itertuples(index=False))
        tam: DataFrame = tamanhos(conn)

    pares: DataFrame = pd.concat([pares_do_ano(sessao, ano, set(nomes)) for ano in sorted(args.anos)])
    anos_lidos: list[Any] = sorted(pares["ano"].unique()) if len(pares) else [max(args.anos)]
    sugestao: DataFrame = sugerir(pares, tam, nomes, ultimo_ano=max(anos_lidos))

    manuais = pd.DataFrame(columns=COLUNAS)
    if ARQUIVO.exists():
        atual: DataFrame = pd.read_csv(ARQUIVO, sep=";", dtype=str, keep_default_na=False)
        manuais: DataFrame = atual[atual["origem"] == "manual"]
    chave: list[str] = ["cnpj_controladora", "cnpj_controlada"]
    sugestao = sugestao.merge(manuais[chave], on=chave, how="left", indicator=True)
    sugestao = sugestao[sugestao["_merge"] == "left_only"].drop(columns="_merge")
    final: DataFrame = pd.concat([manuais, sugestao.astype(str)]).sort_values(["controladora", "controlada"])
    ARQUIVO.parent.mkdir(exist_ok=True)
    final.to_csv(ARQUIVO, sep=";", index=False, encoding="utf-8")

    print(f"\n{ARQUIVO}: {len(final)} pares ({len(manuais)} manuais preservados)")
    print(final.groupby(["origem", "consolida"]).size().to_string())


if __name__ == "__main__":
    main()
