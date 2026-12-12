# Pipeline de Demonstrativos Financeiros

Documentação de controle do projeto para coleta, padronização e análise de demonstrativos financeiros (BP, DRE e DFC) com persistência local em SQLite, foco inicial em dados da CVM e suporte a análise horizontal (ex.: janela de 3 períodos) e cálculo de TTM.

## 1. Visão Geral e Escopo Atual

O objetivo é construir um pipeline reprodutível e local para consolidar demonstrativos contábeis de empresas sem depender de chamadas repetidas à rede durante a modelagem e consulta.

- Demonstrativos no escopo: Balanço Patrimonial (BP — BPA e BPP), Demonstração do Resultado do Exercício (DRE), Demonstração do Fluxo de Caixa (DFC — DFC_MI / DFC_MD) e Demonstração do Valor Adicionado (DVA, usada como fonte da depreciação e amortização do EBITDA).

- Fora do escopo no momento: cotações de ações e indicadores de mercado ligados a preço/múltiplos.

- Persistência: banco local SQLite (demonstrativos_cvm.db), mantendo a base bruta/ajustada separada da camada padronizada.

### Como executar

```bash
python src/1_demonstrativos.py                         # ITR + DFP dos últimos 6 anos + cadastro (~5 min)
python src/1_demonstrativos.py --docs ITR --anos 2026  # recarrega só o ITR de 2026 (ex.: novo trimestre)
python src/2_padronizar_contas.py                      # reconstrói a camada padronizada (~1 min)
python src/3_trimestres_ttm.py                         # trimestres isolados, YTD, TTM e contas derivadas (~10 s)
python src/4_indicadores.py                            # índices financeiros (~5 s)
python src/5_exportar_powerbi.py                       # esquema estrela em Parquet para o Power BI (~3 s)
```

Os scripts ficam em `src/` e rodam a partir da raiz do repositório (o banco e as pastas são relativos a ela). Cada script lê só o banco produzido pelo anterior; depois de mudar um script, basta rodar ele e os seguintes.

### Tabelas no SQLite

| Tabela | Gravada por | Conteúdo |
|---|---|---|
| demonstrativos_brutos | 1_demonstrativos.py | BPA, BPP, DRE, DFC_MI, DFC_MD e DVA consolidados, exercício corrente (ORDEM_EXERC = ÚLTIMO), valores em R$ (VL_AJUSTADO). ST_CONTA_FIXA indica se a conta é do plano padrão da CVM (S) ou livre da empresa (N). Chave de carga: TIPO_DOC + ANO_ARQUIVO. |
| cadastro_cias | 1_demonstrativos.py | Retrato atual do cadastro de companhias da CVM (setor, situação, tipo de mercado). Pode ter mais de uma linha por CNPJ. |
| dim_conta_padrao | 2 e 3 | Catálogo de contas padronizadas (48 contas de BP, DRE, DFC e DVA, mais 6 contas derivadas gravadas pelo script 3). |
| map_conta_cvm | 2_padronizar_contas.py | Regras por código: CD_CONTA → conta padronizada (globais e exceções por empresa). |
| map_conta_descricao | 2_padronizar_contas.py | Regras por descrição (regex) para linhas sem código fixo: CapEx, arrendamentos e variação cambial dentro das despesas financeiras. |
| plano_contas_documento | 2_padronizar_contas.py | Plano de contas de cada documento: GERAL, BANCO, SEGURADORA ou OUTRO. Recriada a cada execução. |
| contas_livres_classificadas | 2_padronizar_contas.py | Trilha de auditoria das regras por descrição: quais contas livres de cada empresa viraram CapEx ou arrendamento. Recriada a cada execução. |
| fact_demonstrativos_padrao | 2_padronizar_contas.py | Valores por empresa, documento, período (como publicado: trimestre isolado, acumulado ou ano) e conta padronizada. Recriada a cada execução. |
| fact_trimestral | 3_trimestres_ttm.py | Uma linha por empresa × fim de trimestre × conta: trimestre isolado (ou saldo, no BP), acumulado no ano e TTM, mais as contas derivadas. É a base para índices e para o Power BI. Recriada a cada execução. |
| dim_indicador | 4_indicadores.py | Catálogo dos índices: grupo, nome, unidade ('x', '%' guardado como fração, 'dias'), fórmula e polaridade. Recriada a cada execução. |
| dim_indicador_componente | 4_indicadores.py | Contas que compõem cada índice: papel (numerador, denominador, prazos do ciclo), base (saldo, saldo médio, TTM) e sinal. Recriada a cada execução. |
| fact_indicadores | 4_indicadores.py | Uma linha por empresa × fim de trimestre × índice (só valores calculáveis). Recriada a cada execução. |

### Catálogo de contas padronizadas

Mapeado a partir do plano de contas geral da CVM. Salvo onde indicado, as contas são fixas (ST_CONTA_FIXA = 'S') e estão presentes em praticamente 100% dos documentos.

| Demonstrativo | Contas | Uso principal |
|---|---|---|
| BP (Ativo) | Ativo Total (1), Circulante (1.01), Caixa (1.01.01), Aplicações CP (1.01.02), Contas a Receber CP (1.01.03), Estoques (1.01.04), Não Circulante (1.02), Realizável LP (1.02.01), Investimentos (1.02.02), Imobilizado (1.02.03), Intangível (1.02.04) | Liquidez, prazo médio de recebimento e de estocagem, imobilização |
| BP (Passivo e PL) | Passivo Total (2), Circulante (2.01), Fornecedores (2.01.02), Empréstimos e Financ. CP (2.01.04), Não Circulante (2.02), Empréstimos e Financ. LP (2.02.01), PL Consolidado (2.03), Não Controladores (2.03.09) | Liquidez, estrutura de capital, prazo médio de pagamento |
| BP (Dívida) | Empréstimos e Debêntures CP/LP (2.01.04 − 2.01.04.03 / 2.02.01 − 2.02.01.03), Arrendamentos CP/LP (2.01.04.03 / 2.02.01.03 + contas livres de arrendamento em Outras Obrigações, por descrição) | Dívida bruta e líquida, com e sem arrendamentos |
| DRE | Receita (3.01), Custos (3.02), Lucro Bruto (3.03), Desp./Rec. Operacionais (3.04), Vendas (3.04.01), G&A (3.04.02), Equivalência (3.04.06), EBIT (3.05), Resultado Financeiro (3.06), Receitas Fin. (3.06.01), Despesas Fin. (3.06.02), Despesas Fin. ex-cambial (3.06.02 − subcontas de variação cambial, por descrição), LAIR (3.07), IR/CSLL (3.08), Lucro Consolidado (3.11), Lucro da Controladora (3.11.01) | Margens, ROE, ROA, giro, prazos médios, cobertura de juros |
| DFC | FCO (6.01), Caixa Gerado nas Operações (6.01.01), Variações nos Ativos e Passivos (6.01.02), Outros (6.01.03), FCI (6.02), CapEx (contas livres de 6.02, por descrição), FCF (6.03), Variação de Caixa (6.05) | Qualidade do lucro, geração de caixa, fluxo de caixa livre |
| DVA | Depreciação, Amortização e Exaustão (7.04.01) | EBITDA |
| Derivadas (script 3) | EBITDA (EBIT + D&A), Dívida Bruta, Dívida Bruta com Arrendamentos, Dívida Líquida, Dívida Líquida com Arrendamentos, Fluxo de Caixa Livre (FCO + CapEx) | Endividamento, alavancagem, geração de caixa |

As subcontas 6.01.01 a 6.01.03 só são mapeadas na DFC pelo método indireto; no método direto elas são contas livres. Dívida líquida = dívida bruta − caixa − aplicações financeiras de curto prazo.

### Índices (fact_indicadores)

As fórmulas completas ficam em dim_indicador. Índices só de balanço usam o saldo na data; os que combinam fluxo e saldo usam fluxo TTM sobre saldo médio (média entre o saldo na data e o de um ano antes).

| Grupo | Índices |
|---|---|
| Liquidez | Corrente, Seca, Imediata, Geral |
| Estrutura de Capital | Endividamento Geral, Capital de Terceiros / PL, Composição do Endividamento, Imobilização do PL, Dívida Líquida / PL, Dívida Líquida / EBITDA (com e sem arrendamentos), Cobertura de Juros |
| Rentabilidade e Lucratividade | Margens Bruta, EBITDA, EBIT e Líquida, ROE, ROA, ROIC, Giro do Ativo |
| Atividade | Prazos Médios de Recebimento, Estocagem e Pagamento, Ciclo Operacional, Ciclo Financeiro |

Medianas no fechamento de 2025 (conferência de sanidade, impressa a cada execução): liquidez corrente 1,52x, endividamento geral 67,9%, Dívida Líquida / EBITDA 1,90x (2,21x com arrendamentos), margem bruta 32,8%, margem EBITDA 21,1%, ROE 6,0%, ROIC 8,3%, prazo médio de recebimento 60 dias, ciclo financeiro 43 dias.

### Power BI

Projeto em `powerbi/finlytics.pbip` (formato PBIP: relatório em PBIR, modelo semântico em TMDL).

- Dados: `5_exportar_powerbi.py` grava o esquema estrela em `powerbi/dados/*.parquet` (fora do git; regenerável). Integridade conferida na exportação: chaves únicas nas dimensões e nenhuma chave das fatos sem correspondente.

- Modelo semântico (`finlytics.SemanticModel/definition`, TMDL): as 6 tabelas importam os Parquet pelo parâmetro **PastaDados** (caminho absoluto da pasta `powerbi/dados`; ajuste em Transformar dados > Parâmetros se o projeto mudar de lugar). Relacionamentos, todos muitos-para-um e ativos:

  | Dimensão (chave) | Fato (coluna) |
  |---|---|
  | dim_empresa (cnpj_cia) | fato_contas, fato_indicadores (cnpj_cia) |
  | dim_conta (conta_padrao_id) | fato_contas (conta_padrao_id) |
  | dim_indicador (indicador_id) | fato_indicadores (indicador_id) |
  | dim_calendario (data) | fato_contas, fato_indicadores (dt_fim) |

  dim_calendario está marcada como tabela de datas e a data/hora automática do Power BI está desligada (evita uma tabela de datas oculta por coluna de data). Demonstrativos, contas, grupos de índices e meses têm coluna de ordenação. Colunas técnicas e de valores das fatos ficam ocultas: o uso é pelas medidas.

- Medidas (pastas de exibição em fato_contas e fato_indicadores):

  | Pasta | Medidas |
  |---|---|
  | Valores | Valor Trimestre, Valor TTM, Valor Acumulado no Ano |
  | Análise Vertical | AV % Trimestre, AV % TTM |
  | Análise Horizontal | Valor Ano Anterior, AH % vs Ano Anterior, AH Var. vs Ano Anterior, Valor Trimestre Anterior, AH % vs Trimestre Anterior, Valor TTM Ano Anterior, AH % TTM vs Ano Anterior |
  | Indicadores | Indicador, Indicador Ano Anterior, Indicador Var. vs Ano Anterior, Empresas com Indicador |
  | KPIs | Receita Líquida TTM, EBITDA TTM, Lucro Líquido TTM, FCO TTM, CapEx TTM, FCL TTM, Dívida Líquida c/ Arrend., Margem EBITDA, ROE, Dív. Líq. c/ Arrend. / EBITDA |
  | Componentes | Componente Valor (na base do índice: saldo, saldo médio ou TTM), Componente AH %, Fórmula do Índice |
  | Destaques (ocultas) | Cor AH, Cor Var. Indicador, Cor Componente AH: cor de texto pela polaridade |
  | Benchmark | Mediana do Subsetor, Mediana do Mercado (ignoram o filtro de empresa), Posição no Subsetor ("3º de 12", 1º = melhor pela polaridade), Subsetor da Empresa; ocultas: Cor vs Subsetor, Cor vs Mercado |
  | Contagens | Empresas |

  Regras embutidas nas medidas:

  - Saldos (dim_conta[natureza] = SALDO) nunca se somam no tempo: num ano ou trimestre, vale o saldo da última data com dados de cada empresa. Fluxos somam os trimestres isolados do contexto (um ano = soma dos 4 trimestres). TTM e acumulado também pegam a última data.

  - As medidas de valor exigem uma única conta no contexto (somar contas diferentes não tem significado); totais de matriz sobre várias contas ficam em branco.

  - Análise vertical divide pela conta-base de dim_conta[conta_base_av] (Ativo Total para saldos, Receita Líquida para fluxos), no mesmo contexto de empresa e data.

  - Análise horizontal usa o calendário (SAMEPERIODLASTYEAR, DATEADD trimestral). O "ano anterior" vai só até o mesmo ponto do calendário da última data com dados: com o ano corrente incompleto (ex.: 2026 até setembro), compara 9 meses com 9 meses e saldo de setembro com setembro, em vez de 9 meses com o ano cheio. Variação percentual divide pela base em módulo: com base negativa (custo, prejuízo), o sinal continua indicando melhora ou piora.

  - KPIs: atalhos para uma conta ou índice fixo (ex.: Receita Líquida TTM), para usar em cartões e gráficos sem filtro de visual.

  - Indicador: valor da última data por empresa; com várias empresas no contexto (ex.: um setor), a mediana entre elas, mais robusta que a média a valores extremos. O formato segue a unidade (%, x, dias).

- Análise vertical e horizontal: feitas como medidas DAX. Se ficarem lentas, passam a ser calculadas em Python e persistidas como colunas.

- Relatório, 6 páginas com filtros numa faixa no topo:

  | Página | Filtros | Conteúdo |
  |---|---|---|
  | Visão geral | Empresa, Ano | 6 KPIs (receita, EBITDA, margem EBITDA, lucro, dívida líquida c/ arrend. / EBITDA, ROE) e 4 tendências: receita e EBITDA, margens, geração de caixa (FCO, CapEx, FCL), alavancagem com e sem arrendamentos. O filtro de ano afeta só os KPIs; as tendências mostram a série inteira. |
  | Demonstrativos | Empresa, Demonstrativo, Anos | Matriz conta × ano com valor (R$ mi), AV % e AH % a/a. Clicar numa conta mostra a evolução trimestral e a variação contra o mesmo trimestre do ano anterior. |
  | Indicadores | Empresa, Grupo, Anos | Matriz índice × ano com valor e variação a/a. Clicar num índice mostra, ao lado, o painel de componentes (papel, conta, base, valor, AH a/a com seta e minigráfico; subtítulo com a fórmula) e, abaixo, a evolução trimestral do índice e dos componentes. |
  | Comparação | Subsetor, Indicador, Ano | Mediana e número de empresas, ranking das empresas no indicador escolhido e matriz empresas × 6 índices-chave (com um indicador escolhido, mostra só ele, se for um dos seis). |
  | Setores | Indicador (abre em Margem EBITDA), Setor, Ano | Ranking dos subsetores pela mediana (só subsetores com 5 ou mais empresas; nº de empresas na dica), evolução da seleção (subsetor ou setor clicado) contra a mediana do mercado, e matriz setor/subsetor × 6 índices-chave com cor pela comparação com o mercado. |
  | Empresa vs. Setor | Empresa, Ano | Tabela com todos os índices: empresa (verde/vermelho contra a mediana do subsetor), mediana do subsetor, mediana do mercado e posição no subsetor. Clicar num índice mostra, nos cartões e no gráfico, a empresa contra o subsetor e o mercado ao longo do tempo. |

  Sem empresa selecionada, os valores somam todas as empresas e os índices mostram a mediana entre elas.

  Destaques nas tabelas:

  - Variações (AH a/a nos demonstrativos e nos componentes, Var. a/a nos índices) com seta ▲/▼ no formato e cor pela polaridade: verde se melhorou, vermelho se piorou, cinza se a conta é neutra. A seta indica a direção do valor com sinal; como custos são negativos, um custo que aumenta aparece como ▼ vermelho. A cor nunca aparece sem a seta. Cores de texto com contraste ≥ 5:1 sobre o fundo (`#53c556`, `#eb6263`, `#9c9c9c`).

  - Polaridade (1 maior é melhor, -1 menor é melhor, 0 neutro): índices em 4_indicadores.py (POLARIDADE), contas em 5_exportar_powerbi.py (POLARIDADE_CONTA). Maior é melhor: linhas da DRE, EBITDA, FCO, FCL, PL, liquidez, cobertura de juros, margens, ROE/ROA/ROIC, giro, prazo médio de pagamento. Menor é melhor: dívidas, endividamento, dívida/EBITDA e /PL, capital de terceiros/PL, composição do endividamento, imobilização do PL, prazos de recebimento e estocagem, ciclos. Neutro: ativos e passivos operacionais, CapEx, FCI, FCF, variação de caixa, D&A.

  - AV % com barras de dados de uma cor: AV é composição, não variação, por isso sem seta.

  - Minigráficos só no painel de componentes: numa matriz com anos nas colunas o Power BI repetiria o minigráfico dentro de cada ano. O minigráfico usa a medida Componente Tendência (mesmo valor de Componente Valor), porque dentro do cálculo do minigráfico `HASONEVALUE` não reconhece o filtro da linha e a série fica vazia; isolado em teste no Desktop: a mesma soma desenha sem `HASONEVALUE` e some com ele. Regra para medidas de minigráfico: não usar `HASONEVALUE`; iterar as linhas da tabela (`AVERAGEX`/`SUMX`). Eixo: dim_calendario[ano_trimestre].

  - Componentes do índice na própria página, e não em dica de ferramenta: segue o padrão "clique na linha, detalhe ao lado" das outras páginas, aproveita o espaço livre e não esconde informação atrás do mouse (dica não funciona em toque nem em PDF). A tabela de componentes reproduz 100% dos valores dos 25 índices (conferido em todas as empresas e datas).

  Detalhes de construção: trimestres rotulados no padrão do mercado (1T21, coluna dim_calendario[trimestre_rotulo], ordenada por ano_trimestre); os gráficos de TTM da visão geral e os dois gráficos de evolução da página de Indicadores começam no primeiro trimestre em que a maioria das empresas tem TTM (dim_calendario[periodo_com_ttm], hoje 4T21), porque antes disso o agregado refletiria só as poucas empresas com exercício deslocado (nos gráficos de Indicadores o corte vale também para índices só de balanço, que perdem 1T21 a 3T21); o painel de componentes só mostra linhas com valor (filtro "Componente Valor não está em branco") e não tem linha de total; nas matrizes, os totais estão desligados (somar contas ou anos não tem significado) e o clique numa linha filtra os gráficos abaixo (gráficos de colunas, por padrão, só realçariam).

- Layout móvel: cada visual tem um `mobile.json` (posição no canvas do celular, de 324 px de largura numa grade de 18 colunas de 18 px), separado do layout de computador. Coluna única em ordem de leitura: título, filtros em linha inteira, KPIs dois a dois, depois gráficos e tabelas na largura toda. Matrizes com muitos anos rolam na horizontal. Ver/ajustar no Desktop em Exibir > Layout móvel.

- Edição do relatório: a primeira versão das páginas foi gerada por script; desde então o layout é ajustado no Desktop (posições, fontes, filtros sincronizados entre páginas), e os arquivos em `finlytics.Report/definition` são a referência. Mudanças por fora do Desktop devem ser pontuais, no visual afetado, com o Desktop fechado.

- Ao abrir o projeto pela primeira vez: Página Inicial > Atualizar para carregar os Parquet (o Power BI pode pedir para confirmar o acesso a arquivos locais).

- Tema escuro: `powerbi/temas/finlytics_escuro.json`, já registrado no relatório (StaticResources/RegisteredResources). Para usar em outro relatório: Exibir > Temas > Procurar temas. Cores:

  - Séries (dataColors, nesta ordem): azul `#338ced`, laranja `#e76624`, água `#00a888`, amarelo `#d28e05`, magenta `#e24d8b`, verde `#0aac23`, violeta `#9887ef`, vermelho `#eb6263`. A ordem é a que garante distinção para daltonismo entre séries vizinhas (validada: pior par ΔE 10,1 com meta ≥ 8; contraste ≥ 3:1 sobre o fundo). Até 8 séries por gráfico; acima disso o Power BI repete cores, então agrupe o excedente em "Outros". Em dispersão e mapas, até 3 séries.

  - Status (good/neutral/bad): `#0aac23`, `#fbb315`, `#dc3c3d`. Divergente (mínimo/centro/máximo, para formatação condicional de variações): vermelho `#eb6263`, cinza `#383838`, azul `#338ced`.

  - Superfícies e textos: página `#0b0b0b`, visuais `#191919`, linhas de grade `#303030`, texto `#efefef` (15:1), texto secundário `#9c9c9c` (6,4:1).

  - Linhas retas (2 px) em gráficos de linha e área: a suavização padrão do Power BI desenha valores inexistentes entre os trimestres.

## 2. Decisões Tomadas

- Separação de scripts (coleta vs. padronização vs. períodos): manter a padronização e limpeza de contas em um segundo script (2_padronizar_contas.py) evita bater na CVM novamente, reduz risco de rate limit ou timeout e permite iterar no mapeamento apenas sobre os dados já persistidos no SQLite. O tratamento de períodos (trimestres, TTM) fica num terceiro script, sobre a camada já padronizada.

- Fontes ITR + DFP, vários anos: o ITR traz só 1T, 2T e 3T. O 4º trimestre e o fechamento anual do BP existem apenas na DFP. A coleta padrão cobre os últimos 6 anos, o que dá margem para análise horizontal de 3 anos, saldos médios e TTM.

- Apenas demonstrativos consolidados (_con). Empresas que só publicam o individual (_ind) ficam de fora por enquanto (ver Questões em Aberto).

- DFC_MI e DFC_MD: cada empresa entrega a DFC por um dos dois métodos; ambos são coletados e mapeados para as mesmas contas padronizadas (6.01, 6.02, 6.03, 6.05).

- Cadastro sem dados pessoais: do cadastro da CVM só são gravadas colunas da companhia; responsáveis, e-mails e telefones ficam de fora.

- Setores padronizados (de-para em `referencias/de_para_setores.csv`, aplicado por src/5_exportar_powerbi.py): a CVM tem 70 setores no cadastro (52 na base, 24 deles com menos de 5 empresas), com holdings separadas do setor de origem ("Emp. Adm. Part. – Energia Elétrica", 28 empresas, fora de "Energia Elétrica", 36) e grafias diferentes para o mesmo setor. Dois níveis em dim_empresa: subsetor (setor da CVM limpo, holdings no setor de origem; 31 na base, 7 com menos de 5 empresas) e setor (10 grupos amplos inspirados na classificação setorial da B3; construção civil fica em Consumo Cíclico, como na B3). O original fica em setor_cvm. Exceções por empresa em `referencias/setor_por_empresa.csv` prevalecem sobre o de-para. Um setor novo da CVM sem linha no de-para faz a exportação falhar com o nome do setor, em vez de deixar empresas sem setor.

- Comparação com pares: o grupo de comparação de uma empresa é o seu subsetor (mais homogêneo que o setor amplo). Setores e subsetores são representados pela mediana das empresas (empresa típica), não pelo agregado (soma de numeradores e denominadores, que seria dominado pelas maiores empresas).

- Conflitos na origem: os arquivos da CVM têm alguns casos (poucas dezenas de linhas por ano, de 1 a 3 companhias) com a mesma conta e período repetidos com valores diferentes. Repetições com o mesmo valor viram uma linha só; com valores diferentes, a chave inteira é descartada e o documento aparece no log da coleta. Uma lacuna visível é preferível a um valor escolhido arbitrariamente.

- Plano de contas por documento: bancos e seguradoras usam os mesmos códigos com outro significado (em bancos 1.01 é Caixa e 2.03 são Provisões; em seguradoras o EBIT é 3.07 e o lucro 3.13). Cada documento é classificado pela descrição de 1.01 e 3.01, e as regras globais só valem para o plano GERAL; os demais só entram por exceção por empresa. A classificação é por documento porque a empresa pode trocar de plano (ex.: a Alper usou o de seguradoras até 2021). Situação atual: 533 empresas no GERAL, 30 bancos, 4 seguradoras e 1 documento OUTRO (ITR da Tegra de 2021-06-30, sem a conta 3.01).

- Sinais conforme a CVM (fator_natureza = 1): custos e despesas ficam negativos, então as linhas somam como na DRE (Lucro Bruto = Receita + Custos). O mesmo vale para CapEx (saída de caixa) e para a D&A da DVA (retenção). Índices que usam custo ou despesa como base (ex.: prazo médio de estocagem) devem usar o valor absoluto.

- EBITDA pela DVA: a depreciação e amortização tem conta fixa na DVA (7.04.01, presente em 100% dos documentos do plano geral). Na DFC ela fica em contas livres com descrições heterogêneas, que misturam itens que não são D&A operacional (ex.: amortização de custo de captação, que é financeira). EBITDA = EBIT + D&A, como na Resolução CVM 156/2022, sem ajustes por itens não recorrentes.

- Regras por descrição para CapEx, arrendamentos e variação cambial nas despesas financeiras: não existe código fixo para eles, então map_conta_descricao aplica regex sobre a descrição normalizada (minúsculas, sem acentos) das contas livres abaixo de uma conta-pai, só no plano geral. Se uma conta e uma subconta dela casam com a mesma regra, só a mais rasa entra. O resultado fica em contas_livres_classificadas para auditoria. As regras foram conferidas nos dados (descrições incluídas e excluídas, sinal, cobertura):

  - CapEx: aquisições/adições de imobilizado, intangível, propriedades para investimento e ativos biológicos, excluindo vendas, baixas e recebimentos. Encontrado em 91,7% dos documentos com DFC; os que ficam sem CapEx são sobretudo holdings, cujo fluxo de investimento é de dividendos e aportes em controladas.

  - Arrendamentos: além da conta fixa 2.01.04.03 / 2.02.01.03, cerca de 280 empresas lançam o passivo de arrendamento em contas livres de Outras Obrigações (2.01.05 / 2.02.02). Essas contas respondem por ~40% do total de arrendamentos; sem elas, a dívida dessas empresas não seria comparável à das demais.

- Duas definições de dívida: Dívida Bruta (empréstimos e debêntures) e Dívida Bruta com Arrendamentos, cada uma também na versão líquida, para usar a que fizer sentido na análise. Empréstimos e Debêntures = 2.01.04 − 2.01.04.03 (e não .01 + .02) porque ~5,5% dos documentos preenchem só o total 2.01.04 e deixam as subcontas zeradas.

- Semântica do mapeamento: uma conta de origem pode alimentar várias contas padronizadas (ex.: 2.01.04.03 entra com +1 em Arrendamentos e −1 em Empréstimos e Debêntures). Para cada par conta de origem × conta padronizada vale a regra mais específica: exceção da empresa > regra por descrição > regra global. Para anular uma regra global numa empresa, cadastre uma exceção com fator_multiplicacao = 0.

- Checagens de consistência: a cada execução, 2_padronizar_contas.py confere identidades contábeis (Ativo = AC + ANC, Ativo = Passivo Total, Lucro Bruto = Receita + Custos, EBIT, LAIR, FCO etc.) e mostra a taxa de períodos que fecham, além da cobertura de CapEx e D&A. Hoje todas as identidades ficam acima de 99,8%, exceto Resultado Financeiro = Receitas + Despesas Financeiras (97,9%), por preenchimento inconsistente de algumas empresas. Uma queda nessas taxas indica mapeamento errado ou exceção mal cadastrada.

- Trimestres isolados (3_trimestres_ttm.py): usa o trimestre informado pela empresa quando o ITR traz (DRE do 2T e do 3T); nos demais casos (DFC, DVA, 1T, 4T), a diferença entre acumulados consecutivos, com o 4T = DFP anual − ITR de 9 meses. O informado tem preferência porque, quando a empresa reapresenta um trimestre anterior dentro do ano (~6% dos trimestres), o novo acumulado já vem ajustado e a diferença jogaria o ajuste inteiro no trimestre atual (ex.: AXIA, 2T22: 8.856 informado vs. 7.836 pela diferença). Um "trimestre" só é aceito com 85 a 95 dias; sem o acumulado anterior (ITR faltando) ou com período de 1 mês preenchido por engano, fica nulo. A coluna origem_trimestre diz de onde veio cada valor.

- TTM = acumulado atual + último exercício completo − acumulado do mesmo ponto no exercício anterior. Usa só números acumulados publicados e não depende dos ITRs intermediários. Bate com a soma dos 4 trimestres em ~94,5% dos casos; a diferença restante são as reapresentações dentro do ano. Tudo é calculado por datas, então funciona para exercícios que não terminam em dezembro.

- Contas derivadas no script 3: calculadas nas três colunas (trimestre, acumulado, TTM). Parcela obrigatória ausente deixa a derivada nula (ex.: Fluxo de Caixa Livre sem CapEx encontrado); parcela opcional ausente (arrendamentos, aplicações) conta como zero.

- Índices (4_indicadores.py):

  - Fluxo TTM sobre saldo médio de 12 meses em ROE, ROA, ROIC, giro e prazos médios, para que numerador e denominador cubram o mesmo intervalo. Sem o saldo de um ano antes, esses índices ficam nulos (por isso o primeiro ano da base só tem liquidez e estrutura).

  - Denominador zero ou negativo deixa o índice nulo, em vez de um número sem interpretação: ROE com PL negativo, Dívida Líquida / EBITDA com EBITDA negativo, margens sem receita. Por isso a cobertura de cada índice fica entre ~87% e 100% das empresas (fechamento de 2025).

  - ROE usa o lucro e o PL dos controladores (PL − Não Controladores); ROA usa o lucro consolidado. ROIC = EBIT × (1 − 34%) / (PL + Dívida Líquida com Arrendamentos) médio, com a alíquota nominal de IR + CSLL como premissa simplificadora.

  - Prazo médio de pagamento usa o custo dos produtos vendidos no lugar das compras, que não são publicadas (aproximação usual).

  - Cobertura de juros usa as despesas financeiras sem a variação cambial: ~13% das empresas lançam o câmbio dentro de 3.06.02, às vezes como ganho, o que distorce o índice (Petrobras 2025: 43,9x com câmbio, 6,1x sem). A variação monetária (inflação sobre dívida indexada) permanece, porque é custo da dívida.

  - Percentuais são guardados como fração (0,25 = 25%), para formatar no Power BI.

- Controle de versões (VERSAO): priorizar a versão mais recente de cada documento/período ao montar as visões/tabelas padronizadas, evitando que reapresentações antigas contaminem séries temporais ou análises horizontais.

- Mapeamento canônico:

  - dim_conta_padrao: define o catálogo alvo de linhas padronizadas (ex.: BP_ATIVO_TOTAL, DRE_RECEITA_LIQUIDA, DFC_FCO), com ordem de exibição e fator de natureza.

  - map_conta_cvm: mapeia CD_CONTA (e demonstrativo) para conta_padrao_id, suportando regras globais (cnpj_cia IS NULL), exceções por empresa (cnpj_cia preenchido) com prioridade, multiplicadores (fator_multiplicacao) e soma (SUM) de contas compostas.

  - map_conta_descricao: regras por descrição para contas livres (ver acima).

- Escrita idempotente:

  - Coleta: cada arquivo (TIPO_DOC, ANO_ARQUIVO) é apagado e regravado numa única transação; se o download ou a gravação falhar, a carga anterior permanece.

  - Padronização e períodos: as tabelas derivadas são apagadas e recriadas a cada execução, numa única transação; mudanças no schema delas não exigem migração e uma falha não deixa o banco pela metade.

  - Regras: as globais (map_conta_cvm com cnpj_cia nulo) e as por descrição vêm do código e são sincronizadas a cada execução (remover uma regra do código remove do banco). As exceções por empresa ficam no banco e são preservadas. O catálogo (dim_conta_padrao) entra por upsert. Em map_conta_cvm a unicidade usa COALESCE(cnpj_cia, ''), porque no SQLite um UNIQUE comum não impede duplicatas quando cnpj_cia é NULL.

## 3. Hipóteses e Pontos Pensados

- Granularidade temporal por demonstrativo (BP anual vs. DRE/DFC trimestral):

  - BP representa posição ("fotografia") em uma data (DT_REFER). Usar fechamentos anuais (ex.: 3 anos) funciona bem para análise horizontal estrutural; manter ou consultar datas específicas também ajuda quando se quer alinhar saldo a um corte trimestral.

  - DRE e DFC representam fluxo entre DT_INI_EXERC e DT_FIM_EXERC. Usar trimestres é útil para observar sazonalidade e ritmo operacional, mas exige atenção ao fato de entregas trimestrais da CVM incluírem tanto o trimestre isolado quanto o acumulado no ano (YTD).

- Janela de análise horizontal: trabalhar com cerca de 3 períodos para acompanhar evolução/variação de linhas-chave ao longo do tempo.

- Índices que combinam fluxo e saldo (ROE, ROA, giro, prazos médios) devem usar fluxo TTM e saldo médio do BP no mesmo intervalo (ex.: média entre o saldo atual e o de 4 trimestres antes).

## 4. Questões em Aberto

- Cobertura de fontes além da CVM: definir se haverá coleta posterior de dados de outros mercados/fontes (ex.: EUA via SEC EDGAR ou APIs/wrappers específicos) e como isso se encaixará no schema.

- Critério exato da janela de 3 períodos: definir se a análise horizontal de 3 períodos será feita sobre 3 fechamentos anuais, 3 trimestres consecutivos ou 3 datas de TTM.

- Empresas sem demonstrativo consolidado: decidir se a coleta deve usar o individual (_ind) como alternativa para quem não publica _con.

- Reapresentações entre exercícios: a coleta usa a coluna ÚLTIMO de cada documento (valor conforme publicado naquele ano). A coluna PENÚLTIMO do documento seguinte pode trazer o mesmo período reapresentado. Decidir se a série deve preferir o valor reapresentado. (As reapresentações dentro do mesmo ano já são tratadas no script 3.)

- Limitações conhecidas:

  - Em 3 empresas há arrendamento em subconta livre dentro de Empréstimos e Financiamentos (2.01.04.01.xx), que fica em Empréstimos e Debêntures. Peso: 0,03% da dívida total; não tratado.

  - A variação cambial só sai das despesas financeiras quando a empresa a separa numa subconta (86 empresas). Quem lança tudo numa linha só continua com o câmbio dentro da cobertura de juros.

  - Índices extremos (ex.: liquidez de holdings sem passivo relevante) ficam como calculados; filtrar ou limitar no painel, se for o caso.

### Respondidas

- Tabela de origem: os dados brutos ficavam em demonstrativos_itr (só ITR 2025, já removida); agora ficam em demonstrativos_brutos (ITR + DFP, vários anos).

- YTD vs. trimestre isolado (verificado nos dados):

  - DRE do ITR: no 1T há uma linha (trimestre = acumulado); no 2T e no 3T há duas linhas por conta, o trimestre isolado (DT_INI_EXERC no início do trimestre) e o acumulado do ano (DT_INI_EXERC no início do exercício).

  - DFC e DVA do ITR: só o acumulado do ano. O trimestre isolado sai da diferença entre acumulados consecutivos.

  - 4º trimestre: não existe no ITR. Sai de DFP anual − ITR acumulado de 9 meses.

  - Exercício fiscal: algumas empresas não fecham em dezembro (há DT_REFER em 05-31, 08-31, 11-30). O TTM é calculado sobre as datas, não sobre o número do trimestre.

- Versões: cada arquivo da CVM traz só a versão mais recente de cada documento, mas a regra de usar a maior VERSAO continua válida como proteção.

- Arrendamentos (IFRS 16): parte das empresas usa a conta fixa dentro de Empréstimos e Financiamentos (2.01.04.03 / 2.02.01.03) e parte lança em Outras Obrigações. Os dois casos são somados em Arrendamentos, e a dívida tem versões com e sem arrendamentos.

- EBITDA e CapEx: EBITDA usa a D&A da DVA (conta fixa 7.04.01); CapEx usa regra por descrição na DFC. Ambos têm código próprio no catálogo (DVA_DEPREC_AMORT, DFC_CAPEX, DER_EBITDA, DER_FCL).

## 5. Próximos Passos

- Revisar a primeira versão do relatório no Desktop (layout, formatação, desempenho das medidas de AV/AH; se ficarem lentas, calcular em Python e persistir) e evoluir: comparação da empresa com a mediana do seu setor, seleção padrão de empresa, página de bancos e seguradoras quando houver catálogo próprio.

- Revisar o de-para de setores (`referencias/de_para_setores.csv`) e cadastrar exceções por empresa quando a classificação da CVM não refletir a atividade principal.

- Avaliar uma visão agregada por setor (soma de numeradores e denominadores via dim_indicador_componente) ao lado da mediana.

- Bancos e seguradoras: incluir no painel como caso à parte, com catálogo de contas e índices próprios (ex.: margem financeira, índice de eficiência, sinistralidade), já que os índices de empresas não financeiras não se aplicam. A classificação por plano de contas (plano_contas_documento) já identifica os documentos.

- Quando necessário, cadastrar exceções por cnpj_cia (as checagens de consistência, o relatório de contas não mapeadas e contas_livres_classificadas ajudam a achar os casos).
