# Pipeline de dados

O que cada etapa faz, das fontes públicas ao Parquet lido pelo Power BI. O porquê das escolhas fica em [decisions.md](decisions.md), a coleta em [scraping.md](scraping.md) e as tabelas resultantes em [architecture.md](architecture.md).

- [Etapas](#etapas)
- [1. Coleta](#1-coleta)
- [2. Padronização de contas](#2-padronização-de-contas)
- [3. Trimestres, TTM e contas derivadas](#3-trimestres-ttm-e-contas-derivadas)
- [4. Índices](#4-índices)
- [Camada de bancos (IF.data)](#camada-de-bancos-ifdata)
- [Camada SUSEP: seguros, previdência, capitalização e resseguro](#camada-susep-seguros-previdência-capitalização-e-resseguro)
- [5. Grupos econômicos](#5-grupos-econômicos)
- [6. Exportação para o Power BI](#6-exportação-para-o-power-bi)

## Etapas

`main.py` roda as etapas em ordem; cada uma é um processo separado e, se uma falha, as seguintes não rodam. Como executar: [development.md](development.md#executar-o-pipeline).

| Etapa | Quando | O que faz |
|---|---|---|
| src/1_demonstrativos.py | só com captação | ITR + DFP dos anos pedidos, cadastro e FCA (~3 min para 6 anos) |
| src/1c_cotacoes_b3.py | só com captação | Cotações da B3 (histórico oficial COTAHIST, ~89 MB por ano): fechamento do último pregão e volume de cada papel por trimestre (~3 min para 6 anos) |
| src/2_padronizar_contas.py | sempre | Reconstrói a camada padronizada (~1,5 min) |
| src/3_trimestres_ttm.py | sempre | Trimestres isolados, YTD, TTM e contas derivadas (~10 s) |
| src/4_indicadores.py | sempre | Índices financeiros (~5 s) |
| src/1b_bancos_ifdata.py | sempre | Camada de bancos pelo IF.data do Banco Central. Com captação, baixa os mesmos anos (~8 min para 6 anos); sem captação, só recalcula os índices (~5 s). Roda depois do 4 porque lê a classificação de planos de contas e as empresas da CVM. |
| src/1d_seguros_susep.py | sempre | Camada SUSEP (seguros, previdência, capitalização e resseguro) pelo SES. Com captação, baixa do ZIP da base completa (~580 MB) só os arquivos usados, por faixas de bytes, dos mesmos anos e do anterior (~20 s a 1 min); sem captação, só recalcula os índices (~5 s). |
| src/5_grupos_economicos.py | só com captação | Sugere grupos econômicos pelo FRE (~1 min). Lê fact_trimestral e roda antes da exportação, que lê o CSV que ele grava. |
| src/6_exportar_powerbi.py | sempre | Esquema estrela em Parquet para o Power BI (~5 s) |

Cada script lê só o banco produzido pelos anteriores: depois de mudar um script, basta rodar ele e os seguintes.

```mermaid
flowchart LR
    subgraph coleta["Coleta (com captação)"]
        S1["1_demonstrativos"]
        S1c["1c_cotacoes_b3"]
        S5["5_grupos_economicos"]
    end
    subgraph calculo["Cálculo (sempre)"]
        S2["2_padronizar_contas"]
        S3["3_trimestres_ttm"]
        S4["4_indicadores"]
        S1b["1b_bancos_ifdata"]
        S1d["1d_seguros_susep"]
    end
    S6["6_exportar_powerbi"]
    S1 --> S2 --> S3 --> S4 --> S1b --> S1d --> S6
    S1c --> S3
    S3 --> S5 --> S6
    REF[/"referencias/*.csv"/] --> S6
    S6 --> PQ[("powerbi/dados/*.parquet")]
```

## 1. Coleta

`1_demonstrativos.py` grava em demonstrativos_brutos os demonstrativos BPA, BPP, DRE, DFC_MI, DFC_MD e DVA do ITR e da DFP, só o exercício corrente de cada documento (ORDEM_EXERC = ÚLTIMO), com os valores em reais (VL_AJUSTADO). O consolidado é preferido; o individual só entra em documentos sem consolidado ou com o consolidado todo zerado (ver [decisão](decisions.md#consolidado-quando-existe-individual-quando-não)). Também grava a composição do capital, o cadastro e os valores mobiliários do FCA.

`1c_cotacoes_b3.py` grava, por papel e trimestre, o fechamento do último pregão e o volume, base do [valor de mercado](decisions.md#valor-de-mercado).

Detalhes de download, filtros e tratamento de erros: [scraping.md](scraping.md).

## 2. Padronização de contas

`2_padronizar_contas.py` classifica o plano de contas de cada documento (GERAL, BANCO, SEGURADORA ou OUTRO; ver [decisão](decisions.md#plano-de-contas-por-documento)) e aplica três tipos de regra, nesta ordem de precedência: exceção por empresa > regra por descrição > regra global por código ([semântica](decisions.md#semântica-do-mapeamento)). O resultado é fact_demonstrativos_padrao, mais as trilhas de auditoria contas_livres_classificadas, contas_banco_classificadas e contas_seguradora_classificadas. No fim, imprime as [checagens de consistência](decisions.md#checagens-de-consistência).

### Catálogo de contas padronizadas

Mapeado a partir do plano de contas geral da CVM. Salvo onde indicado, as contas são fixas (ST_CONTA_FIXA = 'S') e estão presentes em praticamente 100% dos documentos.

| Demonstrativo | Contas | Uso principal |
|---|---|---|
| BP (Ativo) | Ativo Total (1), Circulante (1.01), Caixa (1.01.01), Aplicações CP (1.01.02), Contas a Receber CP (1.01.03), Estoques (1.01.04), Não Circulante (1.02), Realizável LP (1.02.01), Investimentos (1.02.02), Imobilizado (1.02.03), Intangível (1.02.04) | Liquidez, prazo médio de recebimento e de estocagem, imobilização |
| BP (Passivo e PL) | Passivo Total (2), Circulante (2.01), Fornecedores (2.01.02), Empréstimos e Financ. CP (2.01.04), Não Circulante (2.02), Empréstimos e Financ. LP (2.02.01), PL Consolidado (2.03), Não Controladores (2.03.09) | Liquidez, estrutura de capital, prazo médio de pagamento |
| BP (Dívida) | Empréstimos e Debêntures CP/LP (2.01.04 − 2.01.04.03 / 2.02.01 − 2.02.01.03), Arrendamentos CP/LP (2.01.04.03 / 2.02.01.03 + contas livres de arrendamento em Outras Obrigações, por descrição) | Dívida bruta e líquida, com e sem arrendamentos |
| DRE | Receita (3.01), Custos (3.02), Lucro Bruto (3.03), Desp./Rec. Operacionais (3.04), Vendas (3.04.01), G&A (3.04.02), Equivalência (3.04.06), EBIT (3.05), Resultado Financeiro (3.06), Receitas Fin. (3.06.01), Despesas Fin. (3.06.02), Despesas Fin. ex-cambial (3.06.02 − subcontas de variação cambial, por descrição), LAIR (3.07), IR/CSLL (3.08), Lucro Consolidado (3.11), Lucro da Controladora (3.11.01; vazia ou zerada: 3.11 − 3.11.02), Lucro de Não Controladores (3.11.02) | Margens, ROE, ROA, giro, prazos médios, cobertura de juros |
| DFC | FCO (6.01), Caixa Gerado nas Operações (6.01.01), Variações nos Ativos e Passivos (6.01.02), Outros (6.01.03), FCI (6.02), CapEx (contas livres de 6.02, por descrição), FCF (6.03), Dividendos e JCP Pagos (contas livres de 6.03, por descrição; também nos bancos), Variação de Caixa (6.05) | Qualidade do lucro, geração de caixa, fluxo de caixa livre, payout |
| DVA | Depreciação, Amortização e Exaustão (7.04.01) | EBITDA |
| Derivadas (script 3) | EBITDA (EBIT + D&A), Dívida Bruta, Dívida Bruta com Arrendamentos, Dívida Líquida, Dívida Líquida com Arrendamentos, Fluxo de Caixa Livre (FCO + CapEx), Valor de Mercado (saldo na data) | Endividamento, alavancagem, geração de caixa, múltiplos |
| Bancos (plano BANCO, por descrição) | Receitas e Despesas da Intermediação Financeira, Perdas com Crédito (PDD), Receitas de Serviços e Tarifas, Resultado de Seguros e Previdência, Despesas de Pessoal, Administrativas e Tributárias, Carteira de Crédito bruta, Provisão para Perdas com Crédito, Depósitos; e, nas contas comuns, Ativo e Passivo Total, PL, Não Controladores, Equivalência, LAIR, IR/CSLL, Lucro Consolidado, da Controladora e de Não Controladores. Derivadas: Margem Financeira (receitas + despesas da intermediação) e Resultado antes da PDD e dos Tributos (LAIR − PDD) | ROE, ROA e índices de bancos |
| Seguradoras (plano SEGURADORA, por descrição) | Receitas de Seguros e Resseguros (3.01), Despesas de Seguros e Resseguros (3.02), Resultado das Operações de Seguro (3.03), Despesas Administrativas (3.04), Receitas de Comissões (corretoras do grupo, 3.05.01) e, até 2022 (antes da IFRS 17), Prêmios Ganhos, Sinistros Retidos e Despesas de Comercialização; e, nas contas comuns, Ativo e Passivo Total, PL, Equivalência, Resultado Financeiro, LAIR, IR/CSLL, Lucro Consolidado, da Controladora e de Não Controladores, totais da DFC, CapEx e dividendos pagos. Derivada: Receitas de Seguros e Comissões (3.01 + comissões) | ROE, ROA, payout, múltiplos e índices de seguros |

São 69 contas de BP, DRE, DFC e DVA (11 só do plano dos bancos, 8 só do das seguradoras) e 10 derivadas gravadas pelo script 3 (2 de bancos, 1 de seguradoras e o valor de mercado).

As subcontas 6.01.01 a 6.01.03 só são mapeadas na DFC pelo método indireto; no método direto elas são contas livres. Dívida líquida = dívida bruta − caixa − aplicações financeiras de curto prazo.

Nos documentos de bancos, as contas são encontradas pela descrição (ver [Bancos na CVM](decisions.md#bancos-na-cvm)), em 746 documentos de 52 empresas:

| Conta | Cobertura dos documentos |
|---|---|
| LAIR | 99,7% |
| Lucro | 99,2% |
| PL | 97,6% |
| Despesas administrativas | 96,4% |
| Receitas da intermediação | 94,4% |
| Receitas de serviços | 79,5% |
| Pessoal | 79,1% |
| Carteira de crédito | 73,5% |
| Depósitos | 72,1% |
| PDD | 71,2% |
| Dividendos e JCP pagos | 66,1% |

Da DFC dos bancos só entram os dividendos pagos. O fluxo operacional de um banco mede a variação de empréstimos, captações e títulos (ex.: Bradesco 2025, −R$ 62,5 bi com lucro de 23,9 bi), não geração de caixa, e distorceria os agregados.

## 3. Trimestres, TTM e contas derivadas

`3_trimestres_ttm.py` transforma os valores como publicados (trimestre, acumulado no ano ou ano) em uma linha por empresa × fim de trimestre × conta em fact_trimestral, com três colunas:

- vl_trimestre: trimestre isolado (ou saldo, no BP). Regras em [Trimestres isolados](decisions.md#trimestres-isolados).
- vl_acumulado_ano: acumulado no exercício (YTD).
- vl_ttm: últimos 12 meses. Regras em [TTM](decisions.md#ttm).

Também calcula as [contas derivadas](decisions.md#contas-derivadas) e o [valor de mercado](decisions.md#valor-de-mercado) (ações em circulação × cotação da B3).

## 4. Índices

`4_indicadores.py` grava fact_indicadores. As fórmulas completas ficam em dim_indicador e os componentes de cada índice em dim_indicador_componente. Índices só de balanço usam o saldo na data. Os que combinam fluxo e saldo usam fluxo TTM sobre saldo médio (média entre o saldo na data e o de um ano antes). Regras de cálculo: [Índices](decisions.md#índices).

| Grupo | Índices |
|---|---|
| Liquidez | Corrente, Seca, Imediata, Geral |
| Estrutura de Capital | Endividamento Geral, Capital de Terceiros / PL, Composição do Endividamento, Imobilização do PL, Dívida Líquida / PL, Dívida Líquida / EBITDA (com e sem arrendamentos), Cobertura de Juros |
| Rentabilidade e Lucratividade | Margens Bruta, EBITDA, EBIT e Líquida, ROE, ROA, ROIC, Giro do Ativo, Payout (dividendos e JCP pagos / lucro da controladora, TTM) |
| Atividade | Prazos Médios de Recebimento, Estocagem e Pagamento, Ciclo Operacional, Ciclo Financeiro |
| Múltiplos | P/L (valor de mercado / lucro da controladora TTM), P/VP (valor de mercado / PL dos controladores), Dividend Yield (dividendos e JCP pagos TTM / valor de mercado), EV/EBITDA ((valor de mercado + dívida líquida com arrendamentos + não controladores) / EBITDA TTM, só não financeiras) |
| Bancos | Margem Financeira (NIM: margem financeira TTM / ativo médio), Custo do Crédito (PDD TTM / carteira bruta média), Índice de Eficiência (pessoal + administrativas / (resultado antes da PDD + pessoal + administrativas), TTM), Receitas de Serviços / Despesas de Pessoal e Adm., Alavancagem (ativo / PL), Carteira de Crédito / Depósitos |
| Seguros | Sinistralidade (sinistros retidos / prêmios ganhos) e Comissionamento (comercialização / prêmios ganhos), só até 2022; Despesas Administrativas / Receitas; Índice Combinado ((despesas de seguro + administrativas) / receitas de seguro, TTM; abaixo de 100% a operação de seguro dá lucro antes do financeiro); Resultado Financeiro / LAIR; Equivalência Patrimonial / LAIR (peso das participadas, nas holdings) |

São 42 índices. Cada grupo só sai para documentos do seu plano de contas:

- os índices de empresas não financeiras, para o plano geral;
- os do grupo Bancos, para o plano dos bancos;
- os do grupo Seguros, para o das seguradoras.

ROE, ROA, Payout, P/L, P/VP e Dividend Yield valem para os três planos, com a mesma fórmula, e comparam bancos e seguradoras com o resto do mercado.

O script imprime uma conferência de sanidade a cada execução: as medianas no último exercício com ao menos 90% das empresas do maior exercício. Hoje esse é o fechamento de 2024; o de 2025 tem 89%.

| Índice | Mediana em 2024 |
|---|---|
| Liquidez corrente | 1,47x |
| Endividamento geral | 66,7% |
| Dívida Líquida / EBITDA | 1,67x (2,15x com arrendamentos) |
| Margem bruta | 33,5% |
| Margem EBITDA | 23,0% |
| ROE | 10,0% |
| ROIC | 8,7% |
| Payout | 34,0% |
| P/L | 7,8x |
| P/VP | 1,03x |
| Dividend yield | 2,9% |
| EV/EBITDA | 5,5x |
| Prazo médio de recebimento | 52 dias |
| Ciclo financeiro | 27 dias |

Entre os 29 bancos:

| Índice | Mediana em 2024 |
|---|---|
| Margem financeira | 4,8% |
| Custo do crédito | 2,9% |
| Eficiência | 46,2% |
| Alavancagem | 8,6x |
| Carteira / depósitos | 108% |

## Camada de bancos (IF.data)

`1b_bancos_ifdata.py` monta uma camada própria para os bancos com o IF.data do Banco Central (API pública OData). Nele, os números de todos os bancos seguem o mesmo plano de contas, por conglomerado prudencial. Isso traz duas vantagens:

- os índices bancários ficam comparáveis entre bancos, o que a CVM não permite, porque cada banco distribui as linhas do seu DFP de um jeito (ver [Bancos na CVM](decisions.md#bancos-na-cvm));
- entram também os bancos sem ações em bolsa (Caixa, BNDES, cooperativas), que mostram o peso real do sistema.

### Universo e relatórios

O universo são os conglomerados prudenciais dos segmentos S1 a S4 e os bancos listados na CVM, ligados pela raiz do CNPJ da instituição líder. Em 2025:

| Grupo | Instituições |
|---|---|
| S1 | 6 |
| S2 | 10 |
| S3 | 65 |
| S4 (cooperativas, financeiras e instituições não bancárias) | cerca de 380 |
| Listados na CVM | 23 |

Relatórios usados:

| Relatório | Tipo | Período | Conteúdo |
|---|---|---|---|
| 1 Resumo | 1 (conglomerado prudencial) | toda a série | ativo, carteira de crédito, captações, PL |
| 4 Demonstração de Resultado | 1 | toda a série | resultado de intermediação, PDD, serviços, despesas, lucro |
| 5 Informações de Capital | 1 | toda a série | Basileia, capital principal, nível I, razão de alavancagem, RWA |
| 16 Carteira por instrumentos | 1 | desde 2025 | inadimplência e ativos problemáticos |
| 8 Carteira por nível de risco | 2 (conglomerado financeiro) | até 2024 | carteira de risco AA a H |

### Mapeamento e períodos

O mapeamento é por nome de coluna (MAPA_COLUNAS), sem a fórmula "(x) = …". A DRE mudou de layout em 2025 (Res. CMN 4.966):

- a PDD era "Resultado de Provisão para Créditos de Difícil Liquidação" e virou o total "Resultado com Perda Esperada";
- os serviços de pagamento (cartões) ganharam um grupo próprio, que é somado aos serviços para a série não quebrar;
- a carteira do Resumo era "Carteira de Crédito Classificada".

A DRE vem acumulada no semestre: março e setembro trazem o trimestre, junho e dezembro o semestre. O trimestre isolado de junho e de dezembro é a diferença para o trimestre anterior, e o TTM soma os quatro últimos trimestres consecutivos.

### Métricas

São 21 métricas: 18 do IF.data e 3 múltiplos de mercado.

| Grupo | Métricas |
|---|---|
| Capital | Basileia, capital principal, nível I, razão de alavancagem |
| Rentabilidade | ROE e ROA (lucro TTM sobre PL e ativo médios); margem financeira (resultado de intermediação antes da PDD TTM / ativo médio); eficiência (pessoal + administrativas sobre resultado antes dos tributos, participações e PDD mais essas despesas, a mesma definição da camada CVM); receitas de serviços sobre despesas |
| Crédito | Custo do crédito (PDD TTM / carteira média); inadimplência e ativos problemáticos (desde 2025); carteira E–H (até 2024) |
| Porte | Ativo, carteira, captações, PL, lucro TTM |
| Mercado | P/L, P/VP, Dividend Yield dos bancos listados |

Regras:

- Os múltiplos vêm da empresa da CVM ligada ao banco (valor de mercado na B3 sobre o balanço IFRS publicado), não do conglomerado prudencial. Em dez/2025, 15 bancos tinham P/L (mediana 6,9x) e P/VP (0,87x).
- Índices de capital iguais a zero contam como não informados. Em set/2026 o IF.data trouxe a razão de alavancagem zerada para 140 instituições, entre elas Itaú, Bradesco, BB e Santander; o último valor válido de cada banco passa a ser o de jun/2026.
- Há uma quebra de série no crédito. Até 2024, a qualidade da carteira é a parcela de risco E a H (classificação por rating, só por conglomerado financeiro). Desde 2025, é a inadimplência do relatório 16 (regra nova). Não são o mesmo conceito e ficam como métricas separadas.

### Conferência

Valores de dez/2025:

| Banco | ROE | Eficiência |
|---|---|---|
| Itaú | 21,3% | 37,4% |
| Bradesco | 14,5% | 48,0% |
| Santander | 15,8% | 36,3% |
| BB | 9,9% | 36,9% |
| BTG | 23,0% | 37,2% |
| Caixa | 13,5% | 59,7% |

O Itaú também tem Basileia de 15,2% e inadimplência de 2,2%.

A eficiência fica perto da que os bancos divulgam (Itaú ~39%), ao contrário da calculada pela CVM (50%). Os valores são do conglomerado prudencial, pelas regras do Banco Central, e diferem um pouco do balanço IFRS consolidado da CVM. Exemplo: o lucro do Itaú em 2025 é R$ 46,7 bi aqui e 45,8 bi na CVM.

## Camada SUSEP: seguros, previdência, capitalização e resseguro

`1d_seguros_susep.py` monta uma camada própria para as seguradoras com o SES (Sistema de Estatísticas da SUSEP). Nele, todas as seguradoras supervisionadas reportam, mês a mês, no mesmo formulário (FIP). A análise de seguros não sai da CVM: lá só estão as holdings listadas, e BB Seguridade e Caixa Seguridade não consolidam as seguradoras, porque recebem equivalência (ver [Seguradoras na CVM](decisions.md#seguradoras-na-cvm)). A coleta, por faixas de bytes do ZIP da base completa, está em [scraping.md](scraping.md#susep-ses).

### Universo

Entram as entidades com pelo menos uma destas atividades (contagens de set/2026):

| Atividade | Entidades |
|---|---|
| Prêmios de seguros de danos e pessoas | 134 |
| Contribuições ou reservas de previdência | 44 |
| Receitas de capitalização | 17 |
| Cessões de resseguro recebidas | 126 resseguradores |

Dos resseguradores:

- 15 são locais e entregam o FIP; um deles está em run-off. Local é quem já entregou o FIP no período, e não só na última data.
- Os demais são admitidos e eventuais, sediados no exterior, que só aparecem nas cessões.

A retrocessão (cessão de ressegurador para ressegurador) fica fora, para não contar duas vezes.

### Períodos

Prêmios, sinistros e comissões vêm mensais por ramo (Ses_seguros) e viram TTM pela soma de 12 meses. A demonstração de resultado do FIP vem acumulada no ano: TTM = acumulado + exercício anterior − mesmo ponto do ano anterior, como na CVM. Conferência: os prêmios ganhos de 2025 da Porto Seguro Cia. (R$ 19.464 mi) somam igual nas duas fontes.

### Métricas

São 27 métricas, em sete grupos: Operação, Previdência, Capitalização, Resseguro, Rentabilidade, Capital e Porte.

Seguros:

| Métrica | Fórmula ou fonte |
|---|---|
| Sinistralidade | sinistros ocorridos / prêmios ganhos (Ses_seguros) |
| Comissionamento | despesas de comercialização / prêmios ganhos (Ses_seguros) |
| Despesas administrativas | despesas administrativas / prêmios (demonstração de resultado) |
| Índice combinado | (sinistros + custos de aquisição + outras despesas operacionais + resultado com resseguro + administrativas + tributos) / prêmios ganhos |
| Combinado ampliado | o mesmo, sobre prêmios ganhos + resultado financeiro |
| ROE | lucro TTM / PL médio |
| Solvência | PL ajustado / capital mínimo requerido |
| Porte | prêmios emitidos e ganhos, lucro, PL, ativo |

Previdência:

- Reservas: provisão matemática de benefícios a conceder de VGBL e PGBL. A da tradicional não vem separada.
- Contribuições e resgates: VGBL, PGBL e tradicional; resgates totais, parciais e programados.
- Captação líquida: contribuições − resgates.
- Taxa de resgate e captação sobre reservas médias.
- Crescimento das reservas em 12 meses (captação e rendimento).
- Taxa de gestão: rendas com taxa de gestão do FIP / reservas médias.

Capitalização: receitas, resgates e resgates / receitas.

Resseguro:

- Para todos: cessões recebidas, recuperações / cessões e comissões / cessões.
- Só para os locais:
  - índice combinado, pela seção de resseguradores do FIP (prêmios ganhos, sinistros, aquisição, resultado com retrocessão, administrativas e tributos);
  - ROE e solvência.

### Mercado principal e grupo de comparação

O mercado principal é o de maior receita na última data:

- prêmios ganhos de seguros;
- contribuições de previdência;
- receitas de capitalização;
- cessões recebidas.

A receita operacional é a soma das quatro e serve para a posição no ranking da Seguradora vs. pares.

O grupo de comparação (ramo_principal) depende da entidade:

- quem vive de seguros é comparado no ramo de seguros;
- os demais são comparados no mercado principal.

Bradesco Vida e Previdência, Caixa Vida e Previdência, Itaú Vida e Previdência e Zurich Santander são comparadas em Previdência. Os seguros delas continuam na página Seguros, que agrupa pelo ramo de seguros (ramo_seguros).

O ramo de seguros é aquele com mais prêmios ganhos nos últimos 12 meses: Automóvel, Pessoas, Patrimonial e grandes riscos, Garantia e crédito, Rural ou Habitacional. São os grupos de ramos da SUSEP, agrupados em RAMOS.

### Grupo econômico

É o grupo da SUSEP, com nome legível e a holding listada em `referencias/grupos_seguros.csv`. Exemplos:

- BB Seguros: os grupos BBMAPFRE e BRASIL, da BB Seguridade;
- Caixa Seguridade;
- Porto Seguro;
- seguradoras de Bradesco, Itaú, BTG e Santander;
- SulAmérica, hoje da Rede D'Or.

"INDEPENDENTE" e "OUTROS GRUPOS" não são grupos: cada seguradora fica como o seu próprio grupo.

### Conferência

Valores de set/2026.

Seguros:

- Prêmios emitidos de R$ 213 bi.
- Participação: Porto Seguro 11,3%, HDI e Yelum 7,3%, Tokio Marine 7,1%, BB Seguros 7,0%, Bradesco Seguros 7,0%.
- Sinistralidade agregada de 61% em Automóvel e 28% em Pessoas.
- Porto Seguro Cia.: sinistralidade 51%, comissionamento 24%, combinado 90,5% (mediana de Automóvel: 101%), ROE 30%, solvência 107%.
- As seguradoras de bancos, de vida e prestamista, têm combinado bem abaixo de 100%: Itaú 56%, Brasilseg 67%, Caixa Vida e Previdência 73%.

Previdência:

- R$ 1.863 bi em reservas (VGBL 1.561, PGBL 301).
- Contribuições de R$ 153 bi e resgates de 147 bi nos 12 meses: captação de só R$ 6 bi. Bradesco e Itaú tiveram captação negativa.
- Brasilprev: R$ 496 bi em reservas.

Capitalização: R$ 31,8 bi de receitas; Brasilcap 6,6 bi.

Resseguro:

- R$ 37,1 bi de cessões, 52,5% com os locais.
- IRB: 12,5% das cessões, com combinado de 96%.
- Recuperações de 44,5% das cessões.

## 5. Grupos econômicos

`5_grupos_economicos.py` lê o Formulário de Referência (FRE) dos anos pedidos e sugere os pares controladora → controlada entre empresas da base. O resultado vai para `referencias/grupos_economicos.csv`. Linhas com origem "manual" são preservadas como estão. Para corrigir uma sugestão, troque a origem para manual e ajuste "consolida" (S/N). Regras e motivação: [Grupos econômicos](decisions.md#grupos-econômicos).

## 6. Exportação para o Power BI

`6_exportar_powerbi.py` lê o SQLite em modo somente leitura e grava o esquema estrela em `powerbi/dados/*.parquet`. Cada arquivo é gravado num temporário e trocado de uma vez, para o Power BI nunca ler um arquivo pela metade. O que a exportação acrescenta ao que já está no banco:

- dim_empresa:
  - cadastro;
  - setor e subsetor padronizados (`de_para_setores.csv` e `setor_por_empresa.csv`; ver [Setores padronizados](decisions.md#setores-padronizados));
  - grupo econômico e listagem do grupo;
  - tickers;
  - consolidado ou individual;
  - plano de contas;
  - primeiro e último período com dados.
- dim_conta: natureza (SALDO para BP, dívidas e valor de mercado; FLUXO para o resto), conta-base da análise vertical, polaridade (POLARIDADE_CONTA) e ordem de exibição.
- fato_contas: a marca entra_no_agregado de cada linha (ver [Grupos econômicos](decisions.md#grupos-econômicos)). O script imprime quantas empresa-trimestres ficaram fora dos agregados, inteiras ou em parte.
- dim_calendario: um dia por linha, do início do primeiro ano ao fim do último ano da base. Traz rótulos de trimestre no padrão do mercado (1T21) e periodo_com_ttm, o primeiro trimestre em que a maioria das empresas tem TTM de receita (hoje 4T21).
- Camadas de bancos e da SUSEP:
  - nomes repetidos (cooperativas homônimas) ganham o código;
  - a posição pelo porte na última data da camada fica no total e no grupo de comparação. Bancos usam o ativo (posicao_ativo, posicao_ativo_segmento); a SUSEP usa a receita operacional (posicao_porte, posicao_porte_ramo);
  - as linhas anteriores ao calendário são cortadas, porque a SUSEP baixa um ano a mais só para o TTM;
  - sem a coleta feita, as tabelas saem vazias com as colunas, para o Power BI atualizar sem erro.

As tabelas e o modelo semântico estão em [architecture.md](architecture.md#esquema-estrela-parquet).
