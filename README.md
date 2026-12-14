# Finlytics: demonstrativos financeiros do mercado brasileiro

**[Abrir o relatório publicado no Power BI](https://app.powerbi.com/view?r=eyJrIjoiODBkMTA3NzAtZThmNy00MjQ0LWIwNzctNjRmYjY4NDhlYjVlIiwidCI6IjNhMjEzMDVlLTk2ZjktNDEzMS1iYWMyLWQxYzlhN2ZiNTRlNSJ9)**

![Página Mercado do relatório](assets/1_mercado.png)

## Sumário

1. [Apresentação](#1-apresentação)
2. [Visão geral](#2-visão-geral)
3. [O relatório Power BI](#3-o-relatório-power-bi)
4. [Dados e fontes](#4-dados-e-fontes)
5. [Como explorar o projeto](#5-como-explorar-o-projeto)
6. [Limitações e considerações](#6-limitações-e-considerações)
7. [Documentação complementar](#7-documentação-complementar)

## 1. Apresentação

### O que é

O Finlytics tem duas partes:

- um pipeline em Python que coleta os dados públicos de companhias abertas, bancos e seguradoras do Brasil, padroniza os demonstrativos financeiros e calcula índices;
- um relatório Power BI de 11 páginas para analisar o resultado.

Tudo roda localmente: os dados ficam num banco SQLite e o relatório lê um esquema estrela em Parquet.

### O problema

Os demonstrativos das companhias abertas são públicos (CVM), mas não chegam prontos para comparar:

- Cada empresa preenche parte das linhas à sua maneira.
- Os trimestres vêm acumulados no ano.
- Holding e controlada publicam a mesma operação duas vezes.
- Bancos e seguradoras usam planos de contas próprios.
- Faltam dados de mercado, como o valor de mercado.

Somar ou comparar esses números sem tratamento leva a conclusões erradas. Por exemplo, a mesma JBS aparecia três vezes na receita do mercado, por J&F, JBS N.V. e JBS S.A.

O projeto mostra o caminho do dado aberto bruto até uma análise confiável:

- o tamanho e a concentração do mercado brasileiro;
- o desempenho de cada empresa contra os seus pares;
- bancos e seguradoras avaliados com os dados padronizados pelos próprios reguladores (Banco Central e SUSEP).

### Objetivos e motivação

- Construir um pipeline reprodutível de ponta a ponta, só com fontes públicas e gratuitas, sem depender de bases pagas.
- Tornar os números comparáveis entre empresas: contas padronizadas, trimestres isolados, últimos 12 meses (TTM) e índices com definição única.
- Separar as duas leituras do mercado: a empresa típica (medianas) e o peso de cada setor na economia (somas, contando cada grupo econômico uma vez).
- Documentar cada decisão de tratamento, com o motivo e o efeito nos números.

### Escopo

Dentro do escopo:

- Mais de 880 companhias abertas: balanço, DRE, fluxo de caixa e DVA, de 2021 a set/2026.
- Valor de mercado e múltiplos, pelas cotações da B3.
- 42 índices financeiros, em sete grupos: liquidez, estrutura de capital, rentabilidade, atividade, múltiplos, bancos e seguros.
- Sistema bancário pelo IF.data do Banco Central: 560 instituições, de grandes bancos a cooperativas.
- Seguros, previdência, capitalização e resseguro pelo SES da SUSEP: cerca de 350 entidades.

Fora do escopo:

- recomendações de investimento, projeções e valuation;
- empresas de capital fechado sem registro na CVM (exceto bancos e seguradoras, que entram pelos reguladores);
- mercados estrangeiros;
- fundos de investimento.

## 2. Visão geral

### O pipeline em resumo

1. **Coleta.** Baixa das fontes públicas os demonstrativos, as cotações e os dados de bancos e seguradoras dos anos pedidos.
2. **Padronização.** Mapeia as contas de cada empresa para um catálogo único de 79 contas. Usa regras por código, por descrição e exceções por empresa, e confere as identidades contábeis a cada execução.
3. **Períodos.** Calcula trimestre isolado, acumulado no ano e TTM, mais contas derivadas: EBITDA, dívida líquida, fluxo de caixa livre e valor de mercado.
4. **Índices.** Calcula os índices de empresas, bancos e seguradoras.
5. **Exportação.** Monta o esquema estrela em Parquet, com setores padronizados e a marca de grupo econômico, para o Power BI.

### Principais componentes

| Componente | Onde | Função |
|---|---|---|
| Orquestrador | `main.py` | Roda as etapas em ordem e para na primeira falha |
| Scripts do pipeline | `src/` | Um script por etapa: coleta, padronização, períodos, índices, camadas de bancos e SUSEP, grupos econômicos, exportação |
| Banco local | `demonstrativos_cvm.db` (SQLite) | Dados brutos e camadas calculadas |
| Referências | `referencias/` | De-para de setores, grupos econômicos e tickers, revisados à mão |
| Projeto Power BI | `powerbi/` | Modelo semântico (TMDL), relatório (PBIR) e tema |

### Fluxo de dados

```mermaid
flowchart LR
    subgraph fontes["Fontes públicas"]
        CVM["CVM<br/>demonstrativos, cadastro,<br/>FCA e FRE"]
        B3["B3<br/>cotações"]
        BCB["Banco Central<br/>IF.data"]
        SUSEP["SUSEP<br/>SES"]
    end
    subgraph pipeline["Pipeline Python"]
        COL["Coleta"]
        DB[("SQLite")]
        PAD["Padronização<br/>de contas"]
        TTM["Trimestres<br/>e TTM"]
        IND["Índices"]
        EXP["Exportação"]
    end
    REF[/"Referências<br/>setores, grupos"/]
    PQ[("Parquet<br/>esquema estrela")]
    PBI["Relatório<br/>Power BI"]

    CVM & B3 & BCB & SUSEP --> COL --> DB
    DB --> PAD --> TTM --> IND --> EXP
    REF --> EXP
    EXP --> PQ --> PBI
```

Detalhes de cada etapa: [docs/data-pipeline.md](docs/data-pipeline.md). Componentes, tabelas e modelo: [docs/architecture.md](docs/architecture.md).

## 3. O relatório Power BI

### O que o relatório apresenta

São 11 páginas em três blocos, do geral para o particular:

| Bloco | Páginas | Pergunta que responde |
|---|---|---|
| Mercado e empresas (CVM + B3) | Mercado, Empresa vs. Mercado, Visão geral, Demonstrativos, Indicadores | Qual o tamanho de cada setor? Como uma empresa se compara aos pares? O que dizem os demonstrativos dela? |
| Bancos (Banco Central) | Bancos, Banco vs. pares | Como está o sistema bancário? Como um banco se compara ao seu segmento? |
| Seguros (SUSEP) | Seguros, Seguradora vs. pares, Previdência e capitalização, Resseguro | Quem lidera cada ramo, com que rentabilidade e solvência? |

### Como navegar

- **Páginas.** Mude de página pela lista de páginas do Power BI, na lateral ou no rodapé, conforme o modo de exibição. A ordem segue a tabela acima.
- **Filtros.** Ficam numa faixa no topo de cada página. A segmentação Empresa é sincronizada entre as páginas de empresas: escolha a empresa uma vez e ela segue para a Visão geral, os Demonstrativos e os Indicadores.
- **Celular.** Todas as páginas têm layout próprio para celular, em coluna única.

### Páginas

#### Mercado

![Mercado](assets/1_mercado.png)

O mercado como um todo: empresas, grupos econômicos, receita e margem EBITDA agregadas e a concentração nos 10 maiores grupos.

- Gráficos: peso de cada setor na receita, maiores grupos e margem EBITDA da seleção contra a do mercado.
- Matriz de setores e subsetores com receita, participação, crescimento, margens (agregada e mediana), alavancagem, ROE, valor de mercado e P/L.
- Filtros: Setor, Subsetor, Listagem (grupos com ou sem ações em bolsa), Ano.
- Clicar num setor filtra os maiores grupos, o gráfico e os cartões.

#### Empresa vs. Mercado

![Empresa vs. Mercado](assets/2_empresa_x_mercado.png)

Uma empresa contra o seu subsetor, o seu setor e o mercado.

- Tabela com todos os índices do grupo escolhido. O valor da empresa fica em verde ou vermelho contra a mediana do subsetor, com a posição ("6º de 17").
- Ao lado, a evolução trimestral do índice em foco contra as três medianas.
- Embaixo, rankings de setores, subsetores e das 15 maiores empresas da seleção. A empresa escolhida aparece em azul.
- Filtros: Grupo de índices, Setor, Subsetor, Empresa (em cascata), Ano.
- Clicar num índice da tabela muda o índice em foco de toda a página.

#### Visão geral

![Visão geral](assets/3_empresa_visao_geral.png)

O resumo de uma empresa em 6 KPIs e 4 tendências:

- KPIs: receita, EBITDA, margem EBITDA, lucro, alavancagem e ROE;
- tendências: receita e EBITDA, margens, geração de caixa e alavancagem.

Para bancos e seguradoras, os mesmos visuais trocam para os conceitos do setor:

- bancos: margem financeira, resultado antes da PDD, eficiência;
- seguradoras: receitas de seguros, índice combinado, peso do resultado financeiro.

Filtros: Setor, Subsetor, Empresa, Ano (o ano afeta só os KPIs).

#### Demonstrativos

![Demonstrativos](assets/4_empresa_demonstrativos.png)

Balanço, DRE, fluxo de caixa e DVA padronizados, conta por ano, com análise vertical (AV %, o peso de cada linha) e horizontal (AH %, a variação contra o ano anterior). Clicar numa conta mostra a evolução trimestral e a variação contra o mesmo trimestre do ano anterior.

Filtros: Empresa, Demonstrativo, Ano.

#### Indicadores

![Indicadores](assets/5_empresa_indicadores.png)

Todos os índices da empresa por ano, com a variação anual. Clicar num índice abre, ao lado, o painel de componentes: as contas que formam o índice, com valor, variação e minigráfico. Abaixo, a evolução trimestral do índice e dos componentes.

Filtros: Empresa, Grupo de índices, Ano.

#### Bancos

![Bancos](assets/6_bancos.png)

O sistema bancário pelo IF.data do Banco Central: número de bancos, ativo, carteira de crédito, lucro, e Basileia, ROE e inadimplência medianos.

- Gráficos: maiores bancos pela participação no ativo, peso dos segmentos (S1 a S4) e mediana por segmento ao longo do tempo.
- Matriz segmento › banco com índices e P/VP dos listados.
- Filtros: Segmento, Tipo, Controle, Listagem, Métrica, Ano.

#### Banco vs. pares

![Banco vs. pares](assets/7_bancos_x_pares.png)

Um banco contra a mediana do seu segmento e do sistema.

- Tabela com todas as métricas, em verde ou vermelho contra o segmento, e evolução trimestral.
- Ranking dos 15 maiores do segmento, com o banco escolhido em azul.
- Filtros: Segmento, Banco, Grupo de métricas, Métrica, Ano.

#### Seguros

![Seguros](assets/8_seguros.png)

O mercado de seguros pelo SES da SUSEP: prêmios, lucro, sinistralidade e comissionamento agregados, e índice combinado e ROE medianos.

- Gráficos: 15 maiores grupos, peso dos ramos e mediana por ramo ao longo do tempo.
- Matriz ramo › seguradora.
- Filtros: Ramo, Grupo, Listagem, Métrica, Ano.

#### Seguradora vs. pares

![Seguradora vs. pares](assets/9_seguradoras_x_pares.png)

Uma seguradora, entidade de previdência, sociedade de capitalização ou resseguradora contra a mediana do seu grupo de comparação e de todas, com tabela de métricas, evolução e ranking.

Filtros: Ramo principal, Seguradora, Grupo de métricas, Métrica, Ano.

#### Previdência e capitalização

![Previdência e capitalização](assets/10_prev_e_capitalizacao.png)

Previdência aberta e capitalização:

- reservas de VGBL e PGBL;
- contribuições, resgates e captação líquida dos últimos 12 meses;
- taxa de resgate;
- receitas de capitalização;
- maiores grupos e a matriz grupo › entidade.

Filtros: Atuação, Grupo, Listagem, Ano.

#### Resseguro

![Resseguro](assets/11_resseguro.png)

O mercado de resseguro:

- cessões recebidas, com a fatia dos resseguradores locais;
- recuperações e comissões sobre cessões;
- combinado e ROE dos locais;
- maiores resseguradores e cessões por ramo.

Filtros: Tipo de ressegurador, Métrica, Ano.

### Indicadores disponíveis

Empresas (CVM), 42 índices:

| Grupo | Índices |
|---|---|
| Liquidez | Corrente, Seca, Imediata, Geral |
| Estrutura de capital | Endividamento Geral, Capital de Terceiros / PL, Composição do Endividamento, Imobilização do PL, Dívida Líquida / PL, Dívida Líquida / EBITDA (com e sem arrendamentos), Cobertura de Juros |
| Rentabilidade e lucratividade | Margens Bruta, EBITDA, EBIT e Líquida, ROE, ROA, ROIC, Giro do Ativo, Payout |
| Atividade | Prazos Médios de Recebimento, Estocagem e Pagamento, Ciclo Operacional, Ciclo Financeiro |
| Múltiplos | P/L, P/VP, Dividend Yield, EV/EBITDA |
| Bancos (pela CVM) | Margem Financeira, Custo do Crédito, Eficiência, Serviços / Despesas, Alavancagem, Carteira / Depósitos |
| Seguros (pela CVM) | Sinistralidade, Comissionamento, Despesas Administrativas, Índice Combinado, Resultado Financeiro / LAIR, Equivalência / LAIR |

Bancos (IF.data), 21 métricas:

| Grupo | Métricas |
|---|---|
| Capital | Basileia, capital principal, nível I, razão de alavancagem |
| Rentabilidade | ROE, ROA, margem financeira (NIM), eficiência, cobertura de despesas por serviços |
| Crédito | Custo do crédito, inadimplência, ativos problemáticos, carteira E–H |
| Porte e mercado | Ativo, carteira, captações, PL, lucro; P/L, P/VP e dividend yield dos listados |

SUSEP, 27 métricas:

| Grupo | Métricas |
|---|---|
| Operação de seguros | Sinistralidade, comissionamento, despesas administrativas, índice combinado e combinado ampliado |
| Previdência e capitalização | Reservas, contribuições, resgates, captação líquida, taxa de resgate, taxa de gestão; receitas e resgates de capitalização |
| Resseguro | Cessões recebidas, recuperações / cessões, comissões / cessões |
| Rentabilidade, capital e porte | ROE, solvência, prêmios, lucro, PL, ativo |

As fórmulas aparecem no próprio relatório (subtítulo do painel de componentes) e estão em [docs/data-pipeline.md](docs/data-pipeline.md#4-índices).

### Como interpretar os principais indicadores

Conceitos que valem para todo o relatório:

- **TTM** (últimos 12 meses): soma dos quatro últimos trimestres. É a base de receita, EBITDA, lucro e dos índices de rentabilidade, e tira a sazonalidade.
- **Mediana contra agregado.** A mediana mostra a empresa típica e serve para comparar. O agregado (soma) mostra o peso na economia. Quando os dois divergem muito, o resultado do setor vem de poucos gigantes: em 2025, os 10 maiores grupos tinham 47% da receita do mercado.
- **Cores e setas.** Verde é melhor e vermelho é pior, conforme o sentido do índice. Na margem, mais é melhor; no endividamento, menos é melhor. As variações sempre trazem seta ▲/▼, então a cor nunca é a única pista.
- **Posição.** "3º de 12" significa terceiro melhor entre 12 pares, pelo sentido do índice.

Índices de cada setor:

| Indicador | Como ler |
|---|---|
| Margem EBITDA | Quanto da receita vira resultado operacional antes de depreciação. Compare dentro do subsetor: varejo e energia têm margens estruturalmente diferentes. |
| Dívida Líquida / EBITDA | Quantos anos de geração operacional pagariam a dívida líquida. Acima de 3x costuma indicar alavancagem alta. |
| ROE | Lucro sobre o patrimônio dos acionistas. Em branco quando o PL é negativo. |
| P/L e P/VP | Quanto o mercado paga por real de lucro e de patrimônio. Os bancos costumam negociar perto de 1x o patrimônio. |
| Eficiência (bancos) | Despesas de pessoal e administrativas sobre a receita do banco (resultado antes da PDD mais essas despesas). Menor é melhor. |
| Índice de Basileia (bancos) | Capital sobre ativos ponderados pelo risco. Mais alto significa mais folga de capital. |
| Índice combinado (seguros) | Custos da operação de seguro sobre os prêmios. Abaixo de 100%, a operação dá lucro antes do resultado financeiro. |
| Sinistralidade (seguros) | Sinistros sobre prêmios ganhos. Varia muito por ramo: em set/2026, 61% em Automóvel contra 28% em Pessoas. |
| Captação líquida (previdência) | Contribuições menos resgates. Negativa quando saem mais recursos do que entram. |
| Solvência (seguros) | Patrimônio ajustado sobre o capital mínimo exigido pela SUSEP. Acima de 100%, a entidade cumpre a exigência. |

### Filtros e interações

- **Segmentações em cascata.** Setor, Subsetor e Empresa limitam umas às outras.
- **Clique para filtrar.** Clicar numa linha de tabela ou matriz filtra os gráficos da página. Nas páginas "vs. pares", o clique muda o índice em foco. Nos rankings, clicar num setor filtra os subsetores e as empresas. O Power BI guarda um clique por vez por página.
- **Índice ou métrica em foco.** Gráficos e rankings acompanham o índice clicado. Sem clique, valem os padrões: Margem EBITDA nas empresas, ROE nos bancos e índice combinado nas seguradoras.
- **Sem empresa escolhida.** Os índices mostram a mediana de todas. Nas páginas "vs. pares", a posição aparece como "–".
- **Dicas.** Passe o mouse sobre barras e linhas para ver valores complementares, como valor de mercado e P/L no peso dos setores.
- **Matrizes expansíveis.** Use o "+" para abrir setor › subsetor › empresa, segmento › banco ou ramo › seguradora.
- **Filtros fixos.** Algumas páginas têm filtros de página travados. Os bancos ficam fora da Mercado e da Empresa vs. Mercado, porque são analisados na camada própria. A página Seguros mostra só quem opera seguros.

## 4. Dados e fontes

### Fontes

| Fonte | Dados | Uso |
|---|---|---|
| [CVM](https://dados.cvm.gov.br/) (dados abertos) | Demonstrativos trimestrais (ITR) e anuais (DFP), cadastro, Formulário Cadastral e Formulário de Referência | Contas, índices, setores, listagem, grupos econômicos |
| [B3](https://www.b3.com.br/) (série histórica COTAHIST) | Cotações diárias de todas as ações | Valor de mercado e múltiplos |
| [Banco Central](https://www.bcb.gov.br/) (IF.data) | Dados contábeis e prudenciais por conglomerado | Camada de bancos |
| [SUSEP](https://www.gov.br/susep/) (SES) | Prêmios, sinistros, previdência, capitalização, resseguro, resultado e capital, por entidade e mês | Camada de seguros |

Todas são públicas e gratuitas. Dados pessoais (responsáveis, contatos, CPFs, administradores) não são coletados. Detalhes: [docs/data-sources.md](docs/data-sources.md).

### Período abrangido

- De 2021 ao 3º trimestre de 2026 (set/2026), em base trimestral.
- Índices que dependem de 12 meses (TTM, ROE, giro) começam no 4T21, porque o primeiro ano serve de base.
- A coleta padrão cobre os últimos 6 anos. Na CVM, pode ser ampliada até 2010 (DFP) e 2011 (ITR).

### Frequência de atualização

As fontes publicam em ritmos diferentes:

- empresas: ITR até 45 dias após cada trimestre, DFP até 3 meses após o exercício;
- B3: diária;
- IF.data: trimestral, com alguns meses de defasagem;
- SUSEP: mensal.

O projeto não tem atualização automática. A base é atualizada rodando o pipeline com nova coleta, de preferência a cada trimestre, depois do prazo dos ITRs. O relatório publicado traz dados até set/2026.

### Ressalvas sobre os dados

- Os números são os publicados, com eventuais erros de origem. Linhas repetidas com valores conflitantes são descartadas, não escolhidas.
- Reapresentações de exercícios anteriores ainda não substituem os valores originais.
- Bancos e seguradoras aparecem em duas bases, o balanço IFRS da CVM e o regulatório do Banco Central e da SUSEP, com pequenas diferenças entre elas.

## 5. Como explorar o projeto

### Estrutura de diretórios

```
finlytics/
├── main.py                       # roda o pipeline inteiro, em ordem
├── requirements.txt              # dependências Python
├── src/                          # scripts do pipeline, numerados pela etapa
│   ├── 1_demonstrativos.py       #   coleta CVM: ITR, DFP, cadastro, FCA
│   ├── 1b_bancos_ifdata.py       #   camada de bancos (Banco Central)
│   ├── 1c_cotacoes_b3.py         #   cotações da B3
│   ├── 1d_seguros_susep.py       #   camada de seguros (SUSEP)
│   ├── 2_padronizar_contas.py    #   catálogo único de contas
│   ├── 3_trimestres_ttm.py       #   trimestres, TTM, contas derivadas, valor de mercado
│   ├── 4_indicadores.py          #   índices financeiros
│   ├── 5_grupos_economicos.py    #   quem consolida quem (Formulário de Referência)
│   └── 6_exportar_powerbi.py     #   esquema estrela em Parquet
├── referencias/                  # tabelas de apoio revisadas à mão (CSV)
├── powerbi/
│   ├── finlytics.pbip            # projeto Power BI (abrir no Desktop)
│   ├── finlytics.Report/         # relatório (PBIR)
│   ├── finlytics.SemanticModel/  # modelo semântico e medidas DAX (TMDL)
│   ├── temas/                    # tema escuro
│   └── dados/                    # Parquet exportados (gerado; fora do git)
├── assets/                       # capturas das páginas do relatório
├── docs/                         # documentação técnica
└── demonstrativos_cvm.db         # banco SQLite (gerado; fora do git, ~1,6 GB)
```

### Onde encontrar

| O quê | Onde |
|---|---|
| Relatório publicado | [Power BI na web](https://app.powerbi.com/view?r=eyJrIjoiODBkMTA3NzAtZThmNy00MjQ0LWIwNzctNjRmYjY4NDhlYjVlIiwidCI6IjNhMjEzMDVlLTk2ZjktNDEzMS1iYWMyLWQxYzlhN2ZiNTRlNSJ9) |
| Projeto do relatório | `powerbi/finlytics.pbip`; medidas DAX em `powerbi/finlytics.SemanticModel/definition/tables/` |
| Dados processados | `demonstrativos_cvm.db` e `powerbi/dados/*.parquet`, gerados pelo pipeline e fora do git, que só guarda o código e as referências |
| Referências editáveis | `referencias/*.csv` |
| Documentação técnica | [docs/](docs/) (ver a [tabela abaixo](#7-documentação-complementar)) |

### Rodar localmente

```bash
python -m venv .venv
.venv/Scripts/activate            # Windows; no Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python main.py                    # na primeira vez, coleta 6 anos (~20 min)
```

Depois, abra `powerbi/finlytics.pbip` no Power BI Desktop e clique em Atualizar. Mais opções em [docs/development.md](docs/development.md).

## 6. Limitações e considerações

### Natureza demonstrativa

É um projeto de portfólio, para demonstrar engenharia e análise de dados financeiros. Não é recomendação de investimento nem substitui os demonstrativos oficiais. Os índices seguem definições únicas para todas as empresas, então podem diferir dos divulgados por cada companhia, que usam bases gerenciais próprias. Exemplo: a eficiência do Itaú pela CVM fica em 50%, contra ~39% divulgados; pelo IF.data, 37%.

### Limitações conhecidas

- **Grupos econômicos.** Quem consolida quem é inferido do Formulário de Referência por heurística, com revisão manual dos casos maiores. A vigência tem precisão de cerca de um ano.
- **Bancos e seguradoras pela CVM.** Cada um distribui as linhas do balanço de um jeito. Para comparar entre eles, use as camadas do Banco Central e da SUSEP.
- **Valor de mercado.** A CVM não informa se a quantidade de ações está em unidades ou em milhares; a escala é inferida. Empresas com exercício fora de dezembro ficam sem múltiplos.
- **Seguros.** O índice combinado das seguradoras que também vendem previdência inclui as despesas dessa operação. O ramo principal de cada seguradora é o dos últimos 12 meses, aplicado a toda a série.
- **Agregados sensíveis a extremos.** No P/L agregado, um prejuízo grande domina o setor. Nas medianas de holdings, índices como liquidez podem ficar extremos.

A lista completa, com números e exemplos, está em [docs/decisions.md](docs/decisions.md#limitações-conhecidas).

### Ressalvas sobre os resultados

- Valores do ano corrente são parciais: a comparação anual usa o mesmo ponto do ano anterior (9 meses contra 9 meses).
- Sem empresa selecionada, os valores das páginas de empresa são medianas ou somas simples. Só a página Mercado conta cada grupo econômico uma vez.
- Os números mudam quando as fontes reapresentam dados ou quando as referências (setores, grupos) são revisadas.

## 7. Documentação complementar

| Documento | Conteúdo |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Componentes, tabelas do SQLite (diagrama ER), esquema estrela, modelo semântico, medidas DAX e construção do relatório (destaques, layout móvel, tema) |
| [docs/data-pipeline.md](docs/data-pipeline.md) | Cada etapa do pipeline, catálogo de contas padronizadas, índices e fórmulas, camadas de bancos e da SUSEP, exportação |
| [docs/data-sources.md](docs/data-sources.md) | Fontes e arquivos usados, referências próprias, período coberto, frequência de atualização |
| [docs/scraping.md](docs/scraping.md) | Como cada fonte é baixada: URLs, filtros, leitura parcial do ZIP da SUSEP por faixas de bytes, tratamento de erros |
| [docs/decisions.md](docs/decisions.md) | Decisões de tratamento e seus motivos, hipóteses, questões em aberto, limitações conhecidas |
| [docs/development.md](docs/development.md) | Ambiente, execução, scripts avulsos, conferências, edição do Power BI e das referências, próximos passos |
