"""Roda o pipeline do finlytics em ordem, da coleta na CVM à exportação para o Power BI.

Pergunta no terminal se deve baixar demonstrativos novos da CVM (padrão: não) e, se sim, de quantos
anos (padrão: 6, incluindo o atual). Sem coleta, reprocessa o banco que já existe.

Etapas (scripts em src/, cada um também roda sozinho com os próprios parâmetros):
    1_demonstrativos.py      só com coleta: ITR, DFP, cadastro e FCA da CVM
    2_padronizar_contas.py   camada padronizada
    3_trimestres_ttm.py      trimestres isolados, acumulado no ano e TTM
    4_indicadores.py         índices financeiros
    1c_cotacoes_b3.py        só com coleta: cotações da B3 (COTAHIST) por trimestre, para o valor de mercado
    1b_bancos_ifdata.py      camada de bancos pelo IF.data do Banco Central: com coleta, baixa os mesmos
                             anos; sem coleta, só recalcula os índices (lê a classificação de planos de
                             contas e as empresas da CVM, por isso roda depois do 4)
    1d_seguros_susep.py      camada de seguros pelo SES da SUSEP: com coleta, baixa os mesmos anos (e o
                             anterior, para o TTM); sem coleta, só recalcula os índices
    5_grupos_economicos.py   só com coleta: grupos econômicos pelo FRE (lê fact_trimestral; roda antes
                             da exportação, que lê o CSV que ele grava)
    6_exportar_powerbi.py    esquema estrela em Parquet para o Power BI

Uso:
    python main.py
"""
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

RAIZ: Path = Path(__file__).resolve().parent
SRC: Path = RAIZ / "src"
BANCO: Path = RAIZ / "demonstrativos_cvm.db"
ANOS_PADRAO = 6
PRIMEIRO_ANO_CVM = 2010  # primeiro ano dos arquivos de DFP e FRE nos dados abertos da CVM (ITR: 2011)

SIM: set[str] = {"s", "sim", "y", "yes"}
NAO: set[str] = {"n", "nao", "não", "no"}


def ler(pergunta: str) -> str:
    """Lê uma resposta do terminal; sem terminal (entrada encerrada), responde vazio, ou seja, o padrão."""
    try:
        return input(pergunta).strip().lower()
    except EOFError:
        print()
        return ""


def perguntar_sim_nao(pergunta: str, padrao: bool) -> bool:
    opcoes: str = "S/n" if padrao else "s/N"
    while True:
        resposta: str = ler(f"{pergunta} [{opcoes}] ")
        if not resposta:
            return padrao
        if resposta in SIM:
            return True
        if resposta in NAO:
            return False
        print("  Responda s (sim) ou n (não).")


def perguntar_anos(padrao: int, maximo: int) -> int:
    while True:
        resposta: str = ler(f"Quantos anos baixar, incluindo o atual? (1 a {maximo}) [{padrao}] ")
        if not resposta:
            return padrao
        if resposta.isdigit() and 1 <= int(resposta) <= maximo:
            return int(resposta)
        print(f"  Informe um número inteiro de 1 a {maximo}.")


def rodar(script: str, *argumentos: str) -> None:
    """Roda um script de src/ com o mesmo Python deste processo, a partir da raiz; para tudo se ele falhar."""
    print(f"\n=== {script} {' '.join(argumentos)}".rstrip(), flush=True)
    inicio: float = time.perf_counter()
    resultado = subprocess.run([sys.executable, str(SRC / script), *argumentos], cwd=RAIZ)
    duracao: float = time.perf_counter() - inicio
    if resultado.returncode != 0:
        print(f"\n{script} falhou (código {resultado.returncode}) depois de {duracao:.0f} s; as etapas seguintes não rodaram.")
        sys.exit(resultado.returncode)
    print(f"--- {script}: {duracao:.0f} s", flush=True)


def main() -> None:
    ano_atual: int = date.today().year
    if BANCO.exists():
        coletar: bool = perguntar_sim_nao("Fazer nova captação de demonstrativos na CVM?", padrao=False)
    else:
        print(f"{BANCO.name} não existe: a primeira execução precisa baixar os demonstrativos da CVM.")
        coletar = True

    anos: list[str] = []
    if coletar:
        quantidade: int = perguntar_anos(ANOS_PADRAO, maximo=ano_atual - PRIMEIRO_ANO_CVM + 1)
        anos = [str(ano) for ano in range(ano_atual - quantidade + 1, ano_atual + 1)]
        print(f"Coleta de {anos[0]} a {anos[-1]} (demonstrativos ~3 min, cotações da B3 ~3 min, bancos no IF.data ~8 min, seguros na SUSEP ~1 min, grupos econômicos ~1 min).")
    else:
        print("Sem coleta: reprocessando o banco existente.")

    inicio: float = time.perf_counter()
    if coletar:
        rodar("1_demonstrativos.py", "--anos", *anos)
        rodar("1c_cotacoes_b3.py", "--anos", *anos)
    rodar("2_padronizar_contas.py")
    rodar("3_trimestres_ttm.py")
    rodar("4_indicadores.py")
    rodar("1b_bancos_ifdata.py", *(["--anos", *anos] if coletar else ["--sem-coleta"]))
    rodar("1d_seguros_susep.py", *(["--anos", *anos] if coletar else ["--sem-coleta"]))
    if coletar:
        rodar("5_grupos_economicos.py", "--anos", *anos)
    rodar("6_exportar_powerbi.py")
    print(f"\nPipeline concluído em {time.perf_counter() - inicio:.0f} s. No Power BI, clique em Atualizar.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nInterrompido.")
        sys.exit(130)
