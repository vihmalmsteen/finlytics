# Desenvolvimento

Como montar o ambiente, rodar o pipeline, abrir e editar o Power BI e o que vem a seguir.

## Requisitos

- Python 3.14 (versão usada no desenvolvimento) e as dependências de `requirements.txt` (pandas, pyarrow, requests, entre outras).
- Power BI Desktop com suporte a projetos PBIP: relatório em PBIR e modelo em TMDL.
- Conexão com a internet só na coleta. O reprocessamento é todo local.
- Espaço em disco: o banco SQLite tem ~1,6 GB com 6 anos de dados.

## Ambiente

```bash
python -m venv .venv
.venv/Scripts/activate          # Windows (Git Bash); no Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
```

Sem banco nem Parquet no repositório (estão no `.gitignore`), a primeira execução precisa coletar os dados.

## Executar o pipeline

```bash
python main.py   # pipeline inteiro, com o Python do ambiente do projeto (.venv)
```

`main.py` pergunta se deve fazer nova captação de demonstrativos na CVM (padrão: não) e, se sim, de quantos anos, incluindo o atual (padrão: 6).

- **Sem captação**, reprocessa o banco existente em ~3 min.
- **Com captação**, baixa os anos pedidos das quatro fontes e atualiza os grupos econômicos pelo FRE dos mesmos anos. Leva mais ~16 min: demonstrativos ~3 min, cotações da B3 ~3 min, bancos no IF.data ~8 min, SUSEP ~1 min, grupos econômicos ~1 min.
- **Na primeira execução**, sem banco, a captação é obrigatória e só a quantidade de anos é perguntada.

Sem terminal interativo, vale a resposta padrão. Cada etapa roda como um processo separado; se uma falha, as seguintes não rodam e o tempo de cada uma é impresso. A ordem e o papel de cada etapa estão em [data-pipeline.md](data-pipeline.md#etapas).

### Scripts avulsos

Os scripts também rodam sozinhos, a partir da raiz do repositório, porque o banco e as pastas são relativos a ela. Cada um aceita os próprios parâmetros:

```bash
python src/1_demonstrativos.py --docs ITR --anos 2026  # recarrega só o ITR de 2026 (ex.: novo trimestre)
python src/1_demonstrativos.py --sem-cadastro          # sem cadastro nem FCA
python src/1c_cotacoes_b3.py --anos 2025 2026          # cotações só desses anos
python src/1b_bancos_ifdata.py --sem-coleta            # só recalcula os índices dos bancos
python src/1d_seguros_susep.py --sem-coleta            # só recalcula os índices da SUSEP
python src/5_grupos_economicos.py --anos 2025 2026     # grupos econômicos só com o FRE desses anos
python src/6_exportar_powerbi.py                       # só reexporta (ex.: depois de editar um CSV de referencias/)
```

Sem `--anos`, cada coletor usa os últimos 6 anos. Cada script lê só o banco produzido pelos anteriores: depois de mudar um script, basta rodar ele e os seguintes. `5_grupos_economicos.py` atualiza `referencias/grupos_economicos.csv` preservando as linhas manuais.

Na saída do Windows, defina `PYTHONIOENCODING=utf-8` se redirecionar a saída para arquivo ou pipe, porque alguns caracteres (−, ▲) não existem em cp1252.

### Novo trimestre

Depois do prazo de entrega dos ITRs (45 dias após o fim do trimestre), rode `python main.py` com captação. Se só a CVM interessar, rode `src/1_demonstrativos.py --docs ITR --anos <ano>` e os scripts de 2 a 6.

## Conferências a cada execução

Os scripts imprimem conferências que ajudam a pegar regressões:

- `2_padronizar_contas.py`:
  - taxa de fechamento das identidades contábeis por plano de contas;
  - cobertura de CapEx, D&A e das contas de bancos e seguradoras;
  - contas não mapeadas.

  Ver [Checagens de consistência](decisions.md#checagens-de-consistência).
- `4_indicadores.py`: medianas dos principais índices no último exercício quase completo. Uma mudança brusca indica erro de fórmula ou de mapeamento.
- `1b_bancos_ifdata.py` e `1d_seguros_susep.py`: tamanho do universo (bancos ou entidades, métricas, linhas) e a mediana de cada métrica na última data.
- `6_exportar_powerbi.py`: linhas e tamanho de cada Parquet e quantas empresa-trimestres ficaram fora dos agregados por grupo econômico.

## Power BI

### Abrir o projeto

1. Abra `powerbi/finlytics.pbip` no Power BI Desktop.
2. Na primeira vez, use Página Inicial > Atualizar para carregar os Parquet. O Power BI pode pedir para confirmar o acesso a arquivos locais.
3. O parâmetro **PastaDados** guarda o caminho absoluto de `powerbi/dados`. Se o projeto mudar de lugar, ajuste em Transformar dados > Parâmetros.

Depois de rodar o pipeline, basta clicar em Atualizar.

### Editar o relatório

A primeira versão das páginas foi gerada por script. Desde então o layout é ajustado no Desktop (posições, fontes, filtros sincronizados entre páginas), e os arquivos em `finlytics.Report/definition` são a referência. Mudanças por fora do Desktop seguem estas regras:

- Devem ser pontuais, no visual afetado, com o Desktop fechado.
- Nunca regenerar uma página existente. Páginas novas podem ser geradas.
- Preservar a formatação que o Desktop grava (fim de linha CRLF, sem quebra de linha no final, números com todos os decimais), para o diff mostrar só a mudança.
- Abrir no Desktop em seguida e conferir se o relatório carrega sem erro.

O modelo semântico (`finlytics.SemanticModel/definition/*.tmdl`) também pode ser editado como texto. Regras e armadilhas conhecidas:

- Uma tabela calculada não pode ser ponta de relacionamento: o Desktop recusa ao abrir o projeto. Use uma tabela do Power Query.
- Medidas de minigráfico não podem usar `HASONEVALUE`.

Ver [Destaques nas tabelas](architecture.md#destaques-nas-tabelas).

### Editar as referências

Os CSVs de `referencias/` usam `;` como separador e não devem ter `;` dentro dos textos. Depois de editar:

- setores, grupos econômicos ou grupos de seguros: rode `python src/6_exportar_powerbi.py` (e `1d_seguros_susep.py --sem-coleta`, no caso de `grupos_seguros.csv`) e atualize o Power BI;
- tickers complementares ou units: rode a coleta de cotações (`1c_cotacoes_b3.py`) e os scripts de 3 a 6.

Para cadastrar uma exceção de mapeamento de conta por empresa, insira em map_conta_cvm com cnpj_cia preenchido. As exceções ficam no banco e são preservadas entre execuções. Para anular uma regra global numa empresa, use fator_multiplicacao = 0 (ver [Semântica do mapeamento](decisions.md#semântica-do-mapeamento)).

## Convenções

- Scripts numerados pela etapa. Os sufixos b, c e d são coletores de outras fontes que entraram depois.
- Tabelas do SQLite:
  - dados brutos com o nome da fonte (demonstrativos_brutos, ifdata_*, susep_*);
  - fatos com prefixo fact_;
  - dimensões com prefixo dim_.

  No Parquet e no modelo, as fatos usam o prefixo fato_.
- Percentuais guardados como fração (0,25 = 25%); valores em reais.
- Banco, Parquet e arquivos locais do PBIP ficam fora do git (ver `.gitignore`). Tudo é regenerável a partir das fontes.
- A documentação descreve o estado atual. As decisões e o motivo de cada uma ficam em [decisions.md](decisions.md).

## Próximos passos

- Revisar a primeira versão do relatório no Desktop e evoluir:
  - layout, formatação e desempenho das medidas de AV/AH (se ficarem lentas, calcular em Python e persistir);
  - comparação da empresa com a mediana do seu setor;
  - seleção padrão de empresa.

- Revisar as referências: o de-para de setores, as exceções por empresa (`setor_por_empresa.csv`, hoje as maiores empresas de comércio) e os grupos econômicos (`grupos_economicos.csv`, começando pelas linhas "só controlador"). Depois de editar, rodar `python src/6_exportar_powerbi.py` e atualizar o Power BI.

- SUSEP:
  - conferir no Desktop os grupos econômicos (ex.: Zurich Santander fica sem grupo, como "OUTROS GRUPOS" na SUSEP) e o mercado principal das maiores entidades;
  - avaliar a previdência por produto (fato_previdencia está no modelo, sem visual) e a portabilidade entre entidades.

- Bancos: conferir no Desktop as linhas e os índices dos principais bancos. Na camada CVM, se algum banco destoar, ajustar as regras por descrição (contas_banco_classificadas mostra o que casou).

- Quando necessário, cadastrar exceções por cnpj_cia. As checagens de consistência, o relatório de contas não mapeadas e contas_livres_classificadas ajudam a achar os casos.

- Questões em aberto (fontes além da CVM, reapresentações entre exercícios): ver [decisions.md](decisions.md#questões-em-aberto).
