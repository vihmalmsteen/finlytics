# [Pipeline de Demonstrativos Financeiros](https://app.powerbi.com/view?r=eyJrIjoiODBkMTA3NzAtZThmNy00MjQ0LWIwNzctNjRmYjY4NDhlYjVlIiwidCI6IjNhMjEzMDVlLTk2ZjktNDEzMS1iYWMyLWQxYzlhN2ZiNTRlNSJ9)

Documentação de controle do projeto para coleta, padronização e análise de demonstrativos financeiros (BP, DRE e DFC) com persistência local em SQLite, foco inicial em dados da CVM e suporte a análise horizontal (cada ano contra o anterior, em todos os anos captados) e cálculo de TTM.

## 1. Visão Geral e Escopo Atual

O objetivo é construir um pipeline reprodutível e local para consolidar demonstrativos contábeis de empresas sem depender de chamadas repetidas à rede durante a modelagem e consulta.

- Demonstrativos no escopo: Balanço Patrimonial (BP — BPA e BPP), Demonstração do Resultado do Exercício (DRE), Demonstração do Fluxo de Caixa (DFC — DFC_MI / DFC_MD) e Demonstração do Valor Adicionado (DVA, usada como fonte da depreciação e amortização do EBITDA).

- Fora do escopo no momento: cotações de ações e indicadores de mercado ligados a preço/múltiplos.

- Persistência: banco local SQLite (demonstrativos_cvm.db), mantendo a base bruta/ajustada separada da camada padronizada.

### Como executar

```bash
python main.py   # pipeline inteiro, com o Python do ambiente do projeto (.venv)
```

`main.py` pergunta se deve fazer nova captação de demonstrativos na CVM (padrão: não) e, se sim, de quantos anos, incluindo o atual (padrão: 6). Sem captação, reprocessa o banco existente (~2 min). Com captação, baixa os anos pedidos e atualiza os grupos econômicos pelo FRE dos mesmos anos (+~4 min). Na primeira execução, sem banco, a captação é obrigatória e só a quantidade de anos é perguntada. Cada etapa roda como um processo separado; se uma falha, as seguintes não rodam. Ordem:

| Etapa | Quando | O que faz |
|---|---|---|
| src/1_demonstrativos.py | só com captação | ITR + DFP dos anos pedidos, cadastro e FCA (~3 min para 6 anos) |
| src/1c_cotacoes_b3.py | só com captação | cotações da B3 (histórico oficial COTAHIST, ~89 MB por ano): fechamento do último pregão e volume de cada papel por trimestre (~3 min para 6 anos) |
| src/2_padronizar_contas.py | sempre | reconstrói a camada padronizada (~1,5 min) |
| src/3_trimestres_ttm.py | sempre | trimestres isolados, YTD, TTM e contas derivadas (~10 s) |
| src/4_indicadores.py | sempre | índices financeiros (~5 s) |
| src/1b_bancos_ifdata.py | sempre | camada de bancos pelo IF.data do Banco Central: com captação, baixa os mesmos anos (~8 min para 6 anos); sem captação, só recalcula os índices (~5 s). Roda depois do 4 porque lê a classificação de planos de contas e as empresas da CVM |
| src/5_grupos_economicos.py | só com captação | sugere grupos econômicos pelo FRE (~1 min); lê fact_trimestral e roda antes da exportação, que lê o CSV que ele grava |
| src/6_exportar_powerbi.py | sempre | esquema estrela em Parquet para o Power BI (~5 s) |

Os scripts também rodam sozinhos, a partir da raiz do repositório (o banco e as pastas são relativos a ela), com os próprios parâmetros:

```bash
python src/1_demonstrativos.py --docs ITR --anos 2026  # recarrega só o ITR de 2026 (ex.: novo trimestre)
python src/5_grupos_economicos.py --anos 2025 2026     # grupos econômicos só com o FRE desses anos
python src/6_exportar_powerbi.py                       # só reexporta (ex.: depois de editar um CSV de referencias/)
```

Cada script lê só o banco produzido pelo anterior; depois de mudar um script, basta rodar ele e os seguintes. `5_grupos_economicos.py` atualiza `referencias/grupos_economicos.csv` preservando as linhas manuais.

### Tabelas no SQLite

```mermaid
erDiagram
    cadastro_cias {
        TEXT CNPJ_CIA
        TEXT DENOM_SOCIAL
        TEXT DENOM_COMERC
        TEXT CD_CVM
        TEXT SIT
        TEXT DT_REG
        TEXT DT_CANCEL
        TEXT SETOR_ATIV
        TEXT TP_MERC
        TEXT CATEG_REG
        TEXT SIT_EMISSOR
        TEXT CONTROLE_ACIONARIO
        TEXT UF
    }
    contas_banco_classificadas {
        TEXT tipo_doc PK
        TEXT plano_contas
        TEXT cnpj_cia PK
        TEXT denom_cia
        TEXT cd_cvm
        TEXT dt_refer PK
        TEXT dt_ini_exerc PK
        TEXT dt_fim_exerc PK
        INTEGER versao
        TEXT demonstrativo PK
        TEXT cd_conta PK
        TEXT ds_conta
        REAL vl_ajustado
        TEXT regra_id
        TEXT conta_padrao_id PK
        REAL fator_multiplicacao
    }
    contas_livres_classificadas {
        TEXT tipo_doc PK
        TEXT plano_contas
        TEXT cnpj_cia PK
        TEXT denom_cia
        TEXT cd_cvm
        TEXT dt_refer PK
        TEXT dt_ini_exerc PK
        TEXT dt_fim_exerc PK
        INTEGER versao
        TEXT demonstrativo PK
        TEXT cd_conta PK
        TEXT ds_conta
        REAL vl_ajustado
        TEXT regra_id
        TEXT conta_padrao_id
        REAL fator_multiplicacao
    }
    demonstrativos_brutos {
        TEXT TIPO_DOC
        INTEGER ANO_ARQUIVO
        TEXT CNPJ_CIA
        TEXT DENOM_CIA
        TEXT CD_CVM
        TEXT DT_REFER
        TEXT DT_INI_EXERC
        TEXT DT_FIM_EXERC
        TEXT DEMONSTRATIVO
        TEXT CD_CONTA
        TEXT DS_CONTA
        TEXT ST_CONTA_FIXA
        REAL VL_AJUSTADO
        INTEGER VERSAO
        TEXT ESCOPO
    }
    dim_conta_padrao {
        TEXT conta_padrao_id PK
        TEXT demonstrativo
        TEXT grupo
        TEXT nome_exibicao
        INTEGER ordem_exibicao
        REAL fator_natureza
    }
    dim_indicador {
        TEXT indicador_id PK
        TEXT grupo
        TEXT nome
        TEXT unidade
        TEXT formula
        INTEGER ordem_exibicao
        INTEGER polaridade
    }
    dim_indicador_componente {
        TEXT indicador_id PK,FK
        INTEGER ordem PK
        TEXT papel
        INTEGER papel_ordem
        TEXT componente
        TEXT conta_padrao_id
        TEXT base
        INTEGER sinal
    }
    fact_demonstrativos_padrao {
        TEXT tipo_doc PK
        TEXT plano_contas
        TEXT cnpj_cia PK
        TEXT denom_cia
        TEXT cd_cvm
        TEXT dt_refer PK
        TEXT dt_ini_exerc PK
        TEXT dt_fim_exerc PK
        INTEGER versao
        TEXT demonstrativo_padrao
        TEXT conta_padrao_id PK,FK
        TEXT nome_exibicao
        INTEGER ordem_exibicao
        REAL vl_padrao
        INTEGER qtd_contas_origem
    }
    fact_indicadores {
        TEXT cnpj_cia PK
        TEXT denom_cia
        TEXT dt_fim PK
        INTEGER ano_fiscal
        INTEGER trimestre_fiscal
        TEXT indicador_id PK,FK
        REAL valor
    }
    fact_trimestral {
        TEXT cnpj_cia PK
        TEXT denom_cia
        TEXT dt_fim PK
        INTEGER ano_fiscal
        INTEGER trimestre_fiscal
        TEXT tipo_doc
        TEXT demonstrativo_padrao
        TEXT conta_padrao_id PK
        REAL vl_trimestre
        REAL vl_acumulado_ano
        REAL vl_ttm
        TEXT origem_trimestre
    }
    map_conta_cvm {
        INTEGER map_id PK
        TEXT cnpj_cia
        TEXT demonstrativo
        TEXT cd_conta
        TEXT conta_padrao_id FK
        REAL fator_multiplicacao
        INTEGER prioridade
    }
    map_conta_descricao {
        TEXT regra_id PK
        TEXT demonstrativo
        TEXT cd_conta_pai
        TEXT regex_incluir
        TEXT regex_excluir
        TEXT conta_padrao_id FK
        REAL fator_multiplicacao
    }
    plano_contas_documento {
        TEXT tipo_doc PK
        TEXT cnpj_cia PK
        TEXT dt_refer PK
        TEXT plano_contas
    }
    valores_mobiliarios {
        TEXT CNPJ_CIA
        TEXT ANO_FCA
        TEXT VALOR_MOBILIARIO
        TEXT CODIGO_NEGOCIACAO
        TEXT MERCADO
        TEXT SEGMENTO
    }
    dim_indicador ||--o{ dim_indicador_componente : "fk_dim_indicador_0"
    dim_conta_padrao ||--o{ fact_demonstrativos_padrao : "fk_dim_conta_padrao_0"
    dim_indicador ||--o{ fact_indicadores : "fk_dim_indicador_0"
    dim_conta_padrao ||..o{ map_conta_cvm : "fk_dim_conta_padrao_0"
    dim_conta_padrao ||..o{ map_conta_descricao : "fk_dim_conta_padrao_0"
```

| Tabela | Gravada por | Conteúdo |
|---|---|---|
| demonstrativos_brutos | 1_demonstrativos.py | BPA, BPP, DRE, DFC_MI, DFC_MD e DVA, exercício corrente (ORDEM_EXERC = ÚLTIMO), valores em R$ (VL_AJUSTADO). ESCOPO: CON (consolidado) ou IND (individual, só em documentos sem consolidado). ST_CONTA_FIXA indica se a conta é do plano padrão da CVM (S) ou livre da empresa (N). Chave de carga: TIPO_DOC + ANO_ARQUIVO. |
| cadastro_cias | 1_demonstrativos.py | Retrato atual do cadastro de companhias da CVM (setor, situação, tipo de mercado). Pode ter mais de uma linha por CNPJ. |
| valores_mobiliarios | 1_demonstrativos.py | Valores mobiliários do Formulário Cadastral (FCA) mais recente de cada companhia: tipo (ações, units, debêntures...), código de negociação, mercado (Bolsa, Balcão) e segmento. Dá a listagem em bolsa e os tickers. |
| composicao_capital | 1_demonstrativos.py | Quantidade de ações ON e PN, integralizadas e em tesouraria, de cada ITR/DFP (versão mais recente). A unidade (ações ou milhares) varia por empresa e não vem no arquivo. Chave de carga: TIPO_DOC + ANO_ARQUIVO. |
| cotacoes_trimestre | 1c_cotacoes_b3.py | Por papel e trimestre: fechamento do último pregão (por ação, sem ajuste por proventos), volume do trimestre, especificação (ON, PN, UNT) e ISIN. Só ações à vista das empresas com ações em bolsa. |
| dim_conta_padrao | 2 e 3 | Catálogo de contas padronizadas: 61 contas de BP, DRE, DFC e DVA (11 só do plano dos bancos) e 9 contas derivadas gravadas pelo script 3 (2 de bancos e o valor de mercado). |
| map_conta_cvm | 2_padronizar_contas.py | Regras por código: CD_CONTA → conta padronizada (globais e exceções por empresa). |
| map_conta_descricao | 2_padronizar_contas.py | Regras por descrição (regex) para linhas sem código fixo: CapEx, arrendamentos, variação cambial dentro das despesas financeiras e dividendos e JCP pagos. |
| plano_contas_documento | 2_padronizar_contas.py | Plano de contas de cada documento: GERAL, BANCO, SEGURADORA ou OUTRO. Recriada a cada execução. |
| contas_livres_classificadas | 2_padronizar_contas.py | Trilha de auditoria das regras por descrição: quais contas livres de cada empresa viraram CapEx, arrendamento, câmbio ou dividendos pagos (estes também nos bancos). Recriada a cada execução. |
| contas_banco_classificadas | 2_padronizar_contas.py | Trilha de auditoria das regras dos bancos (SEED_REGRAS_BANCO): que linha de cada documento virou qual conta, e os recortes (linha de uma conta lançada dentro de outra, que sai dela com fator −1, regra_id terminado em _RECORTE). Recriada a cada execução. |
| fact_demonstrativos_padrao | 2_padronizar_contas.py | Valores por empresa, documento, período (como publicado: trimestre isolado, acumulado ou ano) e conta padronizada. Recriada a cada execução. |
| fact_trimestral | 3_trimestres_ttm.py | Uma linha por empresa × fim de trimestre × conta: trimestre isolado (ou saldo, no BP), acumulado no ano e TTM, mais as contas derivadas. É a base para índices e para o Power BI. Recriada a cada execução. |
| dim_indicador | 4_indicadores.py | Catálogo dos índices: grupo, nome, unidade ('x', '%' guardado como fração, 'dias'), fórmula e polaridade. Recriada a cada execução. |
| dim_indicador_componente | 4_indicadores.py | Contas que compõem cada índice: papel (numerador, denominador, prazos do ciclo), base (saldo, saldo médio, TTM) e sinal. Recriada a cada execução. |
| fact_indicadores | 4_indicadores.py | Uma linha por empresa × fim de trimestre × índice (só valores calculáveis). Recriada a cada execução. |
| ifdata_instituicao | 1b_bancos_ifdata.py | Instituições do universo da camada de bancos por trimestre (conglomerados prudenciais S1 a S4 e bancos listados na CVM): nome, segmento, CNPJ da líder, controle, tipo e conglomerado financeiro. Chave de carga: ano_mes. |
| ifdata_valores | 1b_bancos_ifdata.py | Valores do IF.data como vieram (relatórios 1, 4, 5, 16 e 8), só do universo: instituição, trimestre, relatório, grupo, coluna, saldo. |
| dim_banco, dim_metrica_banco, fact_bancos | 1b_bancos_ifdata.py | Bancos (com a empresa da CVM do mesmo CNPJ, quando listados), catálogo das 18 métricas e valor por banco × trimestre × métrica. Recriadas a cada execução. |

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

As subcontas 6.01.01 a 6.01.03 só são mapeadas na DFC pelo método indireto; no método direto elas são contas livres. Dívida líquida = dívida bruta − caixa − aplicações financeiras de curto prazo.

Nos documentos de bancos, as contas são encontradas pela descrição (ver Decisões: bancos), em 746 documentos de 52 empresas: PL 97,6%, lucro 99,2%, LAIR 99,7%, receitas da intermediação 94,4%, despesas administrativas 96,4%, receitas de serviços 79,5%, pessoal 79,1%, carteira de crédito 73,5%, depósitos 72,1%, PDD 71,2% e dividendos e JCP pagos 66,1% dos documentos. Da DFC dos bancos só entram os dividendos pagos: o fluxo operacional de um banco mede a variação de empréstimos, captações e títulos (ex.: Bradesco 2025, −R$ 62,5 bi com lucro de 23,9 bi), não geração de caixa, e distorceria os agregados.

### Índices (fact_indicadores)

As fórmulas completas ficam em dim_indicador. Índices só de balanço usam o saldo na data; os que combinam fluxo e saldo usam fluxo TTM sobre saldo médio (média entre o saldo na data e o de um ano antes).

| Grupo | Índices |
|---|---|
| Liquidez | Corrente, Seca, Imediata, Geral |
| Estrutura de Capital | Endividamento Geral, Capital de Terceiros / PL, Composição do Endividamento, Imobilização do PL, Dívida Líquida / PL, Dívida Líquida / EBITDA (com e sem arrendamentos), Cobertura de Juros |
| Rentabilidade e Lucratividade | Margens Bruta, EBITDA, EBIT e Líquida, ROE, ROA, ROIC, Giro do Ativo, Payout (dividendos e JCP pagos / lucro da controladora, TTM) |
| Atividade | Prazos Médios de Recebimento, Estocagem e Pagamento, Ciclo Operacional, Ciclo Financeiro |
| Múltiplos | P/L (valor de mercado / lucro da controladora TTM), P/VP (valor de mercado / PL dos controladores), Dividend Yield (dividendos e JCP pagos TTM / valor de mercado), EV/EBITDA ((valor de mercado + dívida líquida com arrendamentos + não controladores) / EBITDA TTM, só não financeiras) |
| Bancos | Margem Financeira (NIM: margem financeira TTM / ativo médio), Custo do Crédito (PDD TTM / carteira bruta média), Índice de Eficiência (pessoal + administrativas / (resultado antes da PDD + pessoal + administrativas), TTM), Receitas de Serviços / Despesas de Pessoal e Adm., Alavancagem (ativo / PL), Carteira de Crédito / Depósitos |

Os índices de empresas não financeiras só saem para documentos do plano geral, e os do grupo Bancos só para o plano dos bancos; ROE, ROA, Payout, P/L, P/VP e Dividend Yield valem para os dois, com a mesma fórmula, e comparam bancos com o resto do mercado.

Medianas no fechamento de 2024 (conferência de sanidade, impressa a cada execução, no último exercício com ao menos 90% das empresas do maior; o de 2025 tem 89%): liquidez corrente 1,48x, endividamento geral 66,8%, Dívida Líquida / EBITDA 1,68x (2,15x com arrendamentos), margem bruta 33,5%, margem EBITDA 22,5%, ROE 10,0%, ROIC 8,7%, payout 33,9%, P/L 7,9x, P/VP 1,02x, dividend yield 2,8%, EV/EBITDA 5,5x, prazo médio de recebimento 52 dias, ciclo financeiro 27 dias. Entre os 29 bancos: margem financeira 4,8%, custo do crédito 2,9%, eficiência 46,2%, alavancagem 8,6x, carteira / depósitos 108%.

### Camada de bancos (IF.data)

`1b_bancos_ifdata.py` monta uma camada própria para os bancos com o IF.data do Banco Central (API pública OData), em que os números de todos os bancos seguem o mesmo plano de contas, por conglomerado prudencial. Assim os índices bancários ficam comparáveis entre bancos, o que a CVM não permite (cada banco distribui as linhas do seu DFP de um jeito; ver Decisões: bancos), e entram também os bancos sem ações em bolsa (Caixa, BNDES, cooperativas), que mostram o peso real do sistema.

- Universo: conglomerados prudenciais dos segmentos S1 a S4 e os bancos listados na CVM, ligados pela raiz do CNPJ da instituição líder. Em 2025: 6 no S1, 10 no S2, 65 no S3 e cerca de 380 no S4 (cooperativas, financeiras e instituições não bancárias), 23 listados.
- Relatórios (tipo 1, conglomerado prudencial): 1 Resumo (ativo, carteira de crédito, captações, PL), 4 Demonstração de Resultado, 5 Informações de Capital (Basileia, capital principal, nível I, razão de alavancagem, RWA) e 16 Carteira por instrumentos (inadimplência e ativos problemáticos, desde 2025); do tipo 2 (conglomerado financeiro), o 8, carteira por nível de risco AA a H, até 2024.
- Mapeamento por nome de coluna (MAPA_COLUNAS), sem a fórmula "(x) = …". A DRE mudou de layout em 2025 (Res. CMN 4.966): a PDD era "Resultado de Provisão para Créditos de Difícil Liquidação" e virou o total "Resultado com Perda Esperada"; os serviços de pagamento (cartões) ganharam um grupo próprio, somado aos serviços para a série não quebrar; a carteira do Resumo era "Carteira de Crédito Classificada".
- A DRE vem acumulada no semestre (março e setembro = trimestre; junho e dezembro = semestre): o trimestre isolado de junho e dezembro é a diferença para o trimestre anterior, e o TTM soma os quatro últimos trimestres consecutivos.
- Métricas: Basileia, capital principal, nível I, razão de alavancagem; ROE e ROA (lucro TTM sobre PL e ativo médios); margem financeira (resultado de intermediação antes da PDD TTM / ativo médio); eficiência (pessoal + administrativas sobre resultado antes dos tributos, participações e PDD mais essas despesas, a mesma definição da camada CVM); receitas de serviços sobre despesas; custo do crédito (PDD TTM / carteira média); inadimplência e ativos problemáticos (desde 2025) e carteira E–H (até 2024); porte (ativo, carteira, captações, PL, lucro TTM).
- Múltiplos dos bancos listados (grupo Mercado: P/L, P/VP, Dividend Yield) vêm da empresa da CVM ligada ao banco (valor de mercado na B3 sobre o balanço IFRS publicado), não do conglomerado prudencial; em dez/2025, 13 bancos com P/L (mediana 6,5x) e P/VP (0,89x).
- Índices de capital iguais a zero contam como não informados: em set/2026 o IF.data trouxe a razão de alavancagem zerada para 140 instituições (entre elas Itaú, Bradesco, BB e Santander), e o último valor válido de cada banco passa a ser o de jun/2026.
- Quebra de série no crédito: até 2024 a qualidade da carteira é a parcela de risco E a H (classificação por rating, só por conglomerado financeiro); desde 2025, a inadimplência do relatório 16 (regra nova). Não são o mesmo conceito e ficam como métricas separadas.
- Conferência em dez/2025: Itaú ROE 21,3%, eficiência 37,4%, Basileia 15,2%, inadimplência 2,2%; Bradesco 14,5% / 48,0%; Santander 15,8% / 36,3%; BB 9,9% / 36,9%; BTG 23,0% / 37,2%; Caixa 13,5% / 59,7%. A eficiência fica perto da que os bancos divulgam (Itaú ~39%), ao contrário da calculada pela CVM (50%). Os valores são do conglomerado prudencial pelas regras do Banco Central e diferem um pouco do balanço IFRS consolidado da CVM (lucro do Itaú em 2025: R$ 46,7 bi aqui, 45,8 bi na CVM).

### Power BI

Projeto em `powerbi/finlytics.pbip` (formato PBIP: relatório em PBIR, modelo semântico em TMDL).

- Dados: `6_exportar_powerbi.py` grava o esquema estrela em `powerbi/dados/*.parquet` (fora do git; regenerável). Integridade conferida na exportação: chaves únicas nas dimensões e nenhuma chave das fatos sem correspondente.

- Modelo semântico (`finlytics.SemanticModel/definition`, TMDL): as 13 tabelas importam os Parquet pelo parâmetro **PastaDados** (caminho absoluto da pasta `powerbi/dados`; ajuste em Transformar dados > Parâmetros se o projeto mudar de lugar). Relacionamentos, todos muitos-para-um e ativos:

  | Dimensão (chave) | Fato (coluna) |
  |---|---|
  | dim_empresa (cnpj_cia) | fato_contas, fato_indicadores (cnpj_cia) |
  | dim_conta (conta_padrao_id) | fato_contas (conta_padrao_id) |
  | dim_indicador (indicador_id) | fato_indicadores (indicador_id) |
  | dim_subsetor (subsetor) | dim_empresa (subsetor) |
  | dim_empresa_ranking (nome) | dim_empresa (nome) |
  | dim_banco (cod_inst), dim_metrica_banco (metrica_id), dim_calendario (data) | fato_bancos (cod_inst, metrica_id, dt_fim) |
  | dim_banco_ranking (cod_inst) | dim_banco (cod_inst) |
  | dim_calendario (data) | fato_contas, fato_indicadores (dt_fim) |

  dim_subsetor (subsetor e setor) filtra dim_empresa: gráficos com eixo de setor ou subsetor vindo dela continuam mostrando todos os grupos quando há uma empresa selecionada (com o eixo em dim_empresa, a seleção da empresa deixaria só o grupo dela), o que permite destacar o grupo da empresa no ranking. Pelo mesmo motivo, dim_empresa_ranking (nomes distintos das empresas, lidos pelo Power Query do mesmo Parquet de dim_empresa; não é tabela calculada porque o Desktop recusa, ao abrir o projeto, relacionamento com coluna de tabela calculada) é o eixo do ranking de empresas: a segmentação Empresa filtra dim_empresa e não encolhe esse eixo.

  dim_empresa traz, além do cadastro, setor e subsetor padronizados, grupo econômico (controladora de topo na base), listagem do grupo (com ou sem ações em bolsa), tickers e se o demonstrativo é consolidado ou individual. fato_contas tem a coluna oculta entra_no_agregado (ver Decisões: grupos econômicos).

  dim_calendario está marcada como tabela de datas e a data/hora automática do Power BI está desligada (evita uma tabela de datas oculta por coluna de data). Demonstrativos, contas, grupos de índices e meses têm coluna de ordenação. Colunas técnicas e de valores das fatos ficam ocultas: o uso é pelas medidas.

- Medidas (pastas de exibição em fato_contas e fato_indicadores):

  | Pasta | Medidas |
  |---|---|
  | Valores | Valor Trimestre, Valor TTM, Valor Acumulado no Ano, Valor no Ano (anual publicado, para a matriz anual) |
  | Análise Vertical | AV % Trimestre, AV % TTM, AV % no Ano |
  | Análise Horizontal | Valor no Ano Anterior, AH % no Ano vs Ano Anterior, Valor Ano Anterior, AH % vs Ano Anterior, AH Var. vs Ano Anterior, Valor Trimestre Anterior, AH % vs Trimestre Anterior, Valor TTM Ano Anterior, AH % TTM vs Ano Anterior |
  | Indicadores | Indicador, Indicador Ano Anterior, Indicador Var. vs Ano Anterior, Empresas com Indicador |
  | KPIs | Receita Líquida TTM, EBITDA TTM, Lucro Líquido TTM, FCO TTM, CapEx TTM, FCL TTM, Dívida Líquida c/ Arrend., Margem EBITDA, ROE, Dív. Líq. c/ Arrend. / EBITDA |
  | Componentes | Componente Valor (na base do índice: saldo, saldo médio ou TTM), Componente AH %, Fórmula do Índice |
  | Destaques (ocultas) | Cor AH, Cor AH no Ano, Cor Var. Indicador, Cor Componente AH: cor de texto pela polaridade |
  | Benchmark | Mediana do Subsetor, Mediana do Setor, Mediana do Mercado (ignoram o filtro de empresa), Posição no Subsetor ("3º de 12", 1º = melhor pela polaridade), Subsetor da Empresa; ocultas: Cor vs Subsetor, Cor vs Mercado |
  | Mercado | Somas na data de referência, cada grupo econômico uma vez: Receita, EBITDA e Lucro Líquido Agregados (TTM; também em R$ bi), Dívida Líquida Agregada; Margem EBITDA e Margem Líquida Agregadas, Dív. Líq. / EBITDA Agregado, Margem EBITDA Agregada do Mercado; Participação na Receita e no EBITDA; Receita Agregada Var. a/a (amostra constante); Empresas, Grupos Econômicos, Setores e Subsetores na Data; Participação dos 10 Maiores Grupos; ocultas: Agregado na Data, Posição na Receita, Cor Var. Agregada |
  | Foco | Índice em Foco (único índice no contexto, por clique na tabela ou pelo filtro Índice; senão Margem EBITDA, ou ROE se a empresa escolhida for um banco, ou o primeiro do grupo filtrado), Indicador, Mediana do Subsetor, do Setor e do Mercado, Posição e Empresas com Indicador no índice em foco; Mediana do Grupo em Foco e Empresas do Grupo em Foco (para os rankings: setor ou subsetor do eixo, ignorando a empresa); ocultas: ID em Foco, medidas do ranking de empresas (Indicador, Subsetor e Participação no EBITDA no Ranking, que ignoram a segmentação Empresa; Receita para Ranking, Posição por Receita em Foco e Mostrar no Ranking de Empresas, o corte das 15 maiores mais a escolhida), Cor do Grupo da Empresa, títulos dinâmicos |
  | Visão Geral | Receita ou Margem Financeira TTM, EBITDA ou Resultado antes da PDD TTM, Margem EBITDA ou Eficiência, Alavancagem Visão Geral (dívida líquida c/ arrend. / EBITDA ou ativo / PL): trocam para a versão bancária quando as empresas em contexto são bancos; ocultas: Empresa É Banco, Valor TTM e Indicador Visão Geral (só as contas e índices do tipo de empresa em contexto), títulos e subtítulos dinâmicos |
  | Bancos (fato_bancos) | Métrica Banco (último valor de cada banco; com vários, a mediana), Mediana do Segmento e do Sistema, Posição no Segmento, Segmento do Banco; somas na data de referência (Ativo Total, Carteira de Crédito e Lucro TTM Bancos, Ativo em R$ bi), Participação no Ativo e na Carteira, Bancos na Data; atalhos por métrica (Basileia, Capital Principal, ROE, NIM, Eficiência, Custo do Crédito, Inadimplência "(bancos)"); métrica em foco (padrão ROE) com valor, medianas, posição, ranking do segmento e títulos dinâmicos; ocultas: ID Métrica Banco em Foco, Posição no Ativo, cores e filtro do ranking |
  | Contagens | Empresas |

  Regras embutidas nas medidas:

  - Saldos (dim_conta[natureza] = SALDO) nunca se somam no tempo: num ano ou trimestre, vale o saldo da última data com dados de cada empresa. Fluxos somam os trimestres isolados do contexto (um ano = soma dos 4 trimestres). TTM e acumulado também pegam a última data.

  - A matriz anual dos Demonstrativos não soma trimestres: usa Valor no Ano, o anual como publicado (TTM quando a última data do ano é dezembro, que é o anual do DFP e, nas 12 empresas com exercício fora de dezembro, o ano-calendário; no ano corrente incompleto, o acumulado até o último trimestre), com AV e AH na mesma base. A soma dos trimestres isolados diverge do anual em 5,2% das combinações empresa-ano-conta, quando um ITR vem com erro (Hapvida 2T24: receita de 2024 somava R$ 16,9 bi contra 28,9 bi publicados; JBS N.V. começou a publicar no 2T25 com o 1T25 zerado; Itaú mudou em 2021 a linha das despesas administrativas). Os gráficos trimestrais seguem com o trimestre isolado.

  - As medidas de valor exigem uma única conta no contexto (somar contas diferentes não tem significado); totais de matriz sobre várias contas ficam em branco.

  - Análise vertical divide pela conta-base de dim_conta[conta_base_av] (Ativo Total para saldos, Receita Líquida para fluxos), no mesmo contexto de empresa e data. Bancos não têm receita líquida: os fluxos deles dividem pelas Receitas da Intermediação Financeira.

  - Análise horizontal usa o calendário (SAMEPERIODLASTYEAR, DATEADD trimestral). O "ano anterior" vai só até o mesmo ponto do calendário da última data com dados: com o ano corrente incompleto (ex.: 2026 até setembro), compara 9 meses com 9 meses e saldo de setembro com setembro, em vez de 9 meses com o ano cheio. Variação percentual divide pela base em módulo: com base negativa (custo, prejuízo), o sinal continua indicando melhora ou piora.

  - KPIs: atalhos para uma conta ou índice fixo (ex.: Receita Líquida TTM), para usar em cartões e gráficos sem filtro de visual.

  - Indicador: valor da última data por empresa; com várias empresas no contexto (ex.: um setor), a mediana entre elas, mais robusta que a média a valores extremos. O formato segue a unidade (%, x, dias).

  - Medidas de mercado: somam todas as empresas do contexto numa única data de referência (a última data do contexto), só com as linhas que entram no agregado (cada grupo econômico uma vez). Margens agregadas = soma dos numeradores / soma dos denominadores, ponderadas pelo tamanho. As participações dividem pelo mercado inteiro, mantendo só o filtro de listagem. A variação a/a compara só empresas presentes nas duas datas, para que entradas e saídas da base não pareçam crescimento.

- Análise vertical e horizontal: feitas como medidas DAX. Se ficarem lentas, passam a ser calculadas em Python e persistidas como colunas.

- Relatório, 7 páginas: do macro ao micro (mercado → setor → empresa) e a camada de bancos, com filtros numa faixa no topo:

  | Página | Filtros | Conteúdo |
  |---|---|---|
  | Mercado | Listagem do grupo, Ano | Cartões (empresas, grupos econômicos, setores, subsetores, receita agregada, margem EBITDA agregada, fatia dos 10 maiores grupos), peso dos setores na receita (sem bancos, que não têm receita líquida), 10 maiores grupos econômicos, margem EBITDA agregada da seleção contra a do mercado e matriz setor/subsetor (total = mercado) com grupos, receita, participação, variação a/a, margem EBITDA agregada e mediana, alavancagem agregada e ROE mediano. Clicar num setor filtra os maiores grupos, o gráfico e os cartões. |
  | Empresa vs. Mercado | Setor, Subsetor e Empresa (em cascata; Empresa sincronizada com as outras páginas), Grupo do índice, Índice, Ano | Tabela com os índices do grupo (valor em verde/vermelho contra a mediana do subsetor, medianas do subsetor e do mercado, posição), cartões e evolução contra as medianas do subsetor, do setor e do mercado. Três rankings que acompanham o índice em foco: setores e subsetores pela mediana (azul = grupo da empresa escolhida; clique filtra os rankings seguintes) e as 15 maiores empresas da seleção por receita (bancos, sem receita líquida: receitas da intermediação + serviços), ordenadas pelo índice (o corte evita que empresas pequenas com valores extremos dominem o eixo). A segmentação Empresa não filtra o ranking de empresas: as demais continuam visíveis, com a escolhida em azul (incluída mesmo fora das 15). A participação no EBITDA do mercado fica na dica. Índice em foco: o clicado na tabela ou o escolhido no filtro Índice; sem nenhum, Margem EBITDA (ROE quando a empresa é um banco) ou o primeiro do grupo filtrado. O Power BI guarda um clique por vez na página: clicar num ranking desfaz o clique na tabela. Sem empresa escolhida, os valores são medianas de todas as empresas. |
  | Visão geral | Setor, Subsetor, Empresa, Ano | 6 KPIs (receita, EBITDA, margem EBITDA, lucro, dívida líquida c/ arrend. / EBITDA, ROE) e 4 tendências: receita e EBITDA, margens, geração de caixa (FCO, CapEx, FCL), alavancagem com e sem arrendamentos. Para bancos, os mesmos visuais mostram margem financeira, resultado antes da PDD, eficiência, lucro, alavancagem (ativo / PL) e ROE, com tendências de margem financeira e resultado antes da PDD, de margem financeira e custo do crédito (a eficiência, de outra escala, fica no cartão) e de alavancagem; a geração de caixa não se aplica. Os títulos trocam junto. O filtro de ano afeta só os KPIs; as tendências mostram a série inteira. |
  | Demonstrativos | Empresa, Demonstrativo, Anos | Matriz conta × ano com valor (R$ mi; fluxos pelo anual publicado e, no ano corrente, o acumulado), AV % e AH % a/a (bancos: as linhas do catálogo de bancos, com AV dos fluxos sobre as receitas da intermediação). Clicar numa conta mostra a evolução trimestral e a variação contra o mesmo trimestre do ano anterior. |
  | Indicadores | Empresa, Grupo, Anos | Matriz índice × ano com valor e variação a/a (grupo Bancos para bancos). Clicar num índice mostra, ao lado, o painel de componentes (papel, conta, base, valor, AH a/a com seta e minigráfico; subtítulo com a fórmula) e, abaixo, a evolução trimestral do índice e dos componentes. |
  | Bancos | Segmento, Tipo, Controle, Listagem, Métrica, Ano | Sistema bancário pelo IF.data: cartões (bancos, ativo, carteira, lucro TTM, Basileia, ROE e inadimplência medianos), 15 maiores pela participação no ativo, peso dos segmentos, mediana por segmento ao longo do tempo na métrica escolhida (padrão ROE) e matriz segmento › banco com ativo, participação e índices (subtotais = mediana do segmento). |
  | Banco vs. pares | Banco, Grupo de métricas, Métrica, Ano | Banco contra a mediana do seu segmento e do sistema: cartões (segmento, valor, medianas, posição), tabela com todas as métricas (verde/vermelho contra o segmento; clique muda a métrica em foco), evolução trimestral e ranking dos bancos do mesmo segmento, com o escolhido em azul. |

  Mercado e Empresa vs. Mercado têm um filtro de página travado (plano de contas diferente de BANCO; a Empresa vs. Mercado também tira o grupo de índices Bancos, que sobrava em empresas com documentos no plano bancário só em alguns trimestres): os bancos ficam só na camada própria, inclusive nas medianas, que mantêm esse filtro (ALLEXCEPT no plano de contas em vez de REMOVEFILTERS em dim_empresa). Visão geral, Demonstrativos e Indicadores continuam mostrando os bancos pelo balanço publicado na CVM; com um banco escolhido na segmentação sincronizada, a página Empresa vs. Mercado fica vazia.

  Sem empresa selecionada, os valores das páginas de empresa somam todas as empresas (soma simples, que repete holdings e controladas) e os índices mostram a mediana entre elas. Para totais de mercado, a página Mercado conta cada grupo econômico uma vez.

  Destaques nas tabelas:

  - Variações (AH a/a nos demonstrativos e nos componentes, Var. a/a nos índices) com seta ▲/▼ no formato e cor pela polaridade: verde se melhorou, vermelho se piorou, cinza se a conta é neutra. A seta indica a direção do valor com sinal; como custos são negativos, um custo que aumenta aparece como ▼ vermelho. A cor nunca aparece sem a seta. Cores de texto com contraste ≥ 5:1 sobre o fundo (`#53c556`, `#eb6263`, `#9c9c9c`).

  - Polaridade (1 maior é melhor, -1 menor é melhor, 0 neutro): índices em 4_indicadores.py (POLARIDADE), contas em 6_exportar_powerbi.py (POLARIDADE_CONTA). Maior é melhor: linhas da DRE, EBITDA, FCO, FCL, PL, liquidez, cobertura de juros, margens, ROE/ROA/ROIC, giro, prazo médio de pagamento. Menor é melhor: dívidas, endividamento, dívida/EBITDA e /PL, capital de terceiros/PL, composição do endividamento, imobilização do PL, prazos de recebimento e estocagem, ciclos. Neutro: ativos e passivos operacionais, CapEx, FCI, FCF, variação de caixa, D&A.

  - AV % com barras de dados de uma cor: AV é composição, não variação, por isso sem seta.

  - Minigráficos só no painel de componentes: numa matriz com anos nas colunas o Power BI repetiria o minigráfico dentro de cada ano. O minigráfico usa a medida Componente Tendência (mesmo valor de Componente Valor), porque dentro do cálculo do minigráfico `HASONEVALUE` não reconhece o filtro da linha e a série fica vazia; isolado em teste no Desktop: a mesma soma desenha sem `HASONEVALUE` e some com ele. Regra para medidas de minigráfico: não usar `HASONEVALUE`; iterar as linhas da tabela (`AVERAGEX`/`SUMX`). Eixo: dim_calendario[ano_trimestre].

  - Componentes do índice na própria página, e não em dica de ferramenta: segue o padrão "clique na linha, detalhe ao lado" das outras páginas, aproveita o espaço livre e não esconde informação atrás do mouse (dica não funciona em toque nem em PDF). A tabela de componentes reproduz 100% dos valores dos 25 índices (conferido em todas as empresas e datas).

  Detalhes de construção: trimestres rotulados no padrão do mercado (1T21, coluna dim_calendario[trimestre_rotulo], ordenada por ano_trimestre); os gráficos de TTM da visão geral e os dois gráficos de evolução da página de Indicadores começam no primeiro trimestre em que a maioria das empresas tem TTM (dim_calendario[periodo_com_ttm], hoje 4T21), porque antes disso o agregado refletiria só as poucas empresas com exercício deslocado (nos gráficos de Indicadores o corte vale também para índices só de balanço, que perdem 1T21 a 3T21); o painel de componentes só mostra linhas com valor (filtro "Componente Valor não está em branco") e não tem linha de total; nas matrizes, os totais estão desligados (somar contas ou anos não tem significado) e o clique numa linha filtra os gráficos abaixo (gráficos de colunas, por padrão, só realçariam). O clique num gráfico não filtra a lista de uma segmentação (testado: nem com interação explícita "Filtrar", numa segmentação sincronizada entre páginas); por isso a página Empresa vs. Mercado escolhe setor, subsetor e empresa por segmentações em cascata, e o clique nos rankings filtra os outros gráficos, mas não as listas das segmentações.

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

- Fontes ITR + DFP, vários anos: o ITR traz só 1T, 2T e 3T. O 4º trimestre e o fechamento anual do BP existem apenas na DFP. A coleta cobre os anos pedidos no `main.py` (padrão: últimos 6). A análise horizontal compara cada ano com o anterior em todos eles; só o primeiro ano captado fica sem AH, e é dele que saem o TTM e os saldos médios do ano seguinte.

- Consolidado quando existe, individual quando não: empresas sem controladas só publicam o demonstrativo individual (_ind). Usar só o consolidado deixava de fora ~230 empresas por ano (R$ 571 bi de receita em 2025), entre elas Assaí, Sanepar, Comgás e as distribuidoras de energia. A escolha é por documento (CNPJ, data, versão): o individual só entra se o documento não tem nenhuma linha consolidada, porque quem consolida também publica o individual, que somaria em dobro. Com isso a base passou de 533 para 844 empresas no plano geral. Boa parte das novas são controladas de grupos já presentes, por isso os agregados de mercado dependem do tratamento de grupos econômicos (abaixo).

- DFC_MI e DFC_MD: cada empresa entrega a DFC por um dos dois métodos; ambos são coletados e mapeados para as mesmas contas padronizadas (6.01, 6.02, 6.03, 6.05).

- Cadastro sem dados pessoais: do cadastro da CVM só são gravadas colunas da companhia; responsáveis, e-mails e telefones ficam de fora.

- Setores padronizados (de-para em `referencias/de_para_setores.csv`, aplicado por src/6_exportar_powerbi.py): a CVM tem 70 setores no cadastro, com holdings separadas do setor de origem ("Emp. Adm. Part. – Energia Elétrica" fora de "Energia Elétrica") e grafias diferentes para o mesmo setor. Dois níveis em dim_empresa: subsetor (setor da CVM limpo, holdings no setor de origem) e setor (10 grupos amplos inspirados na classificação setorial da B3; construção civil fica em Consumo Cíclico, como na B3). O original fica em setor_cvm. Um setor novo da CVM sem linha no de-para faz a exportação falhar com o nome do setor, em vez de deixar empresas sem setor.

  Exceções por empresa (`referencias/setor_por_empresa.csv`, com o motivo) prevalecem sobre o de-para. Servem para empresas grandes em que o setor da CVM distorce o peso dos setores. "Comércio (Atacado e Varejo)" junta varejo de moda, supermercados, farmácias e distribuidoras de combustível; Raízen e Vibra sozinhas somam ~9% da receita do mercado. Hoje são 24 exceções, que criam 4 subsetores: Distribuição de combustíveis (Raízen, Vibra, Ultrapar, separadas da Petrobras nas medianas), Comércio de alimentos (Consumo não Cíclico), Comércio de medicamentos (Saúde) e Higiene pessoal e limpeza (Natura, Bombril; Consumo não Cíclico). Também entram as estrangeiras sem cadastro na CVM (JBS N.V., Aura, Inter & Co, Wilson Sons) e duas empresas que a CVM põe em Bancos mas publicam no plano geral (BR Partners e Banrisul Soluções em Pagamentos, movidas para Intermediação Financeira), para o subsetor Bancos ter só os bancos do plano bancário, analisados na camada própria. Hoje são 26 exceções. Resultado: 10 setores e 37 subsetores.

- Duas lentes, cada uma no seu lugar: medianas (empresa típica) para comparar empresas e setores, porque a soma seria dominada pelas maiores; somas (agregados) para o peso de cada segmento na economia, na página Mercado. As duas divergem muito porque o mercado é concentrado: em 2025 os 10 maiores grupos têm 47% da receita agregada. Mostrar a margem agregada ao lado da mediana revela se o desempenho de um setor vem de poucos gigantes. O grupo de comparação de uma empresa é o seu subsetor (mais homogêneo que o setor amplo).

- Grupos econômicos (`referencias/grupos_economicos.csv`, sugerido por src/5_grupos_economicos.py): holding e controlada que publicam demonstrativos consolidam a mesma operação. J&F, JBS N.V. e JBS S.A. reportam cada uma ~R$ 480–500 bi de receita, a mesma JBS três vezes; somadas sem tratamento, as repetições eram ~19% da receita do mercado. Na exportação, uma linha de empresa × data fica fora dos agregados (entra_no_agregado = 0) quando uma controladora sua, direta ou indireta e vigente naquele ano, tem demonstrativo na mesma data. Sem a controladora naquela data, a controlada conta. As medianas não usam essa marca: cada empresa é um balanço real.

  Os pares vêm do Formulário de Referência da CVM (2021 em diante). A evidência forte é a participação do emissor acima de 50%. As fracas são "controlador" na posição acionária e "Controlada" no tipo de sociedade, que também marcam controle compartilhado (Norte Energia, MRS, CTC). Regras de consolidação:

  - a controladora precisa ter receita de pelo menos 80% da receita da controlada (ou ativo, sem receita), o que descarta holdings por equivalência (ex.: Itaúsa → Motiva);
  - com evidência só fraca, a controlada não pode ter outro controlador na base sem relação de controle com o primeiro;
  - linhas com origem "manual" prevalecem e são preservadas ao rodar o script de novo. Hoje são 34: Cemig → Taesa, Cyrela → Cury/Lavvi/Plano & Plano, Petrobras → Braskem, Cosan → Raízen, Itaúsa → Alpargatas/NTS, BNDESPAR e NCF, entre outras; nos bancos, BB → Banco Votorantim, Itaú → Porto Seguro e afiliadas, Santander → Banco RCI e NCF → Bradesco não consolidam, e Itaú → Dibens Leasing e Investimentos Bemge consolidam (a regra do controle compartilhado as marcava como não, porque o Itaúsa também aparece como controlador).

  Resultado em 2025-12-31: 671 empresas com demonstrativo (25 bancos) em 502 grupos, receita agregada de R$ 4,65 tri (bancos não têm receita líquida e ficam fora dela; entram no lucro agregado).

- Listagem em bolsa pelo FCA: o TP_MERC do cadastro vem vazio para ~90 companhias ativas de categoria A, entre elas a Raízen (RAIZ4). A listagem usa os valores mobiliários do Formulário Cadastral: ações, units ou BDRs com mercado "Bolsa". Sem FCA, vale o TP_MERC. O filtro do relatório é pela listagem do grupo econômico ("Com ações em bolsa" se alguma empresa do grupo tem ações em bolsa), para não separar J&F de JBS. Tickers só no padrão da B3; o FCA traz alguns códigos internos.

- Conflitos na origem: os arquivos da CVM têm alguns casos (poucas dezenas de linhas por ano, de 1 a 3 companhias) com a mesma conta e período repetidos com valores diferentes. Repetições com o mesmo valor viram uma linha só; com valores diferentes, a chave inteira é descartada e o documento aparece no log da coleta. Uma lacuna visível é preferível a um valor escolhido arbitrariamente.

- Plano de contas por documento: bancos e seguradoras usam os mesmos códigos com outro significado (em bancos 1.01 é Caixa e 2.03 são Provisões; em seguradoras o EBIT é 3.07 e o lucro 3.13). Cada documento é classificado pela descrição de 1.01 e 3.01, e as regras globais só valem para o plano GERAL; os demais só entram por exceção por empresa. A classificação é por documento porque a empresa pode trocar de plano (ex.: a Alper usou o de seguradoras até 2021). Situação atual: 844 empresas no GERAL, 52 bancos (37 deles só com documentos de banco), 4 seguradoras e 5 documentos OUTRO (sem a conta 3.01). Os bancos têm regras próprias (abaixo); seguradoras e OUTRO ficam fora.

- Bancos (plano BANCO): convivem três variantes do modelo de instituição financeira da CVM (PL em 2.05, 2.07 ou 2.08; lucro em 3.09, 3.11 ou 3.13), e cada banco preenche as linhas a seu modo (PDD em 3.02.02 no Itaú, 3.04.01 no Bradesco e no BB, dentro das despesas administrativas no Santander; receita de serviços dentro de 3.01 no Itaú). Por isso o mapeamento é pela descrição, em qualquer conta (fixa ou livre), com o nível permitido de cada regra (SEED_REGRAS_BANCO em 2_padronizar_contas.py). Regras:

  - a primeira regra que casa vence; a subconta de uma conta já casada pela mesma regra sai (está somada na mãe); o lucro da controladora e o PL de não controladores só valem como filhos do lucro e do PL;

  - recorte: quando uma linha de uma conta (ex.: PDD) está dentro de outra (ex.: despesas da intermediação), sai dela, para os conceitos não se sobreporem. Assim a margem financeira fica sem PDD, serviços e seguros em todos os bancos, e a carteira de crédito fica bruta (a provisão sai quando vem dentro da linha da carteira);

  - ativo, passivo, PL, LAIR, IR, lucro e equivalência usam as contas comuns, então ROE e ROA saem com a fórmula das demais empresas;

  - eficiência e cobertura de serviços só saem com o TTM das despesas coerente (quatro trimestres com despesa e soma a até 10% do TTM): o Itaú lançava pessoal e administrativas em outra linha até 2021 e zerou o 1T22, o que misturaria os dois jeitos até 2023; carteira e depósitos zerados contam como não informados (o Santander não os abre em quase todos os balanços).

  Conferência em 2025 (lucro da controladora no DFP consolidado): Itaú R$ 44,9 bi, Bradesco 23,7 bi, BTG 16,0 bi, BB 13,7 bi, Santander 12,8 bi; o lucro gerencial ou recorrente que os bancos divulgam pode diferir. Os índices seguem definições únicas para todos e não reproduzem os divulgados por cada banco, que usam bases gerenciais próprias (ex.: eficiência do Itaú de 50% aqui). Para comparar bancos entre si, o relatório usa a camada do IF.data (seção Camada de bancos), padronizada pelo Banco Central; o catálogo da CVM continua nos Demonstrativos, Indicadores e Visão geral, que mostram o balanço publicado.

- Valor de mercado (3_trimestres_ttm.py, conta derivada DER_VALOR_MERCADO): ações em circulação (integralizadas − tesouraria, por classe) do ITR/DFP da data vezes o fechamento do último pregão do trimestre na B3. O preço de cada classe é o do papel mais líquido dela no trimestre; sem cotação própria, a unit dividida pelas ações por unit (`referencias/units_b3.csv`, 13 units) ou o preço da outra classe. A CVM publica a quantidade em ações ou em milhares de ações sem indicar qual (Itaú em milhares, BB em unidades): fica, a cada data, a escala (1 ou 1.000) que deixa o P/VP mais perto de 1 (sem PL positivo, o preço sobre a receita). A alternativa erra por um fator de 1.000, então a escolha só falharia com P/VP real abaixo de 0,03 ou acima de 30; 42 de 5.834 P/VP ficam fora de 0,05–30, em geral por PL perto de zero (Braskem, Gafisa). Entram as ações do lote padrão e das situações especiais (código BDI 05 a 09, como Americanas e Light em recuperação judicial). Os emissores vêm das 4 primeiras letras dos códigos do FCA mais recente. Em dez/2025: 349 empresas com valor de mercado (de 331 com ações e balanço na data, 45 sem: papéis sem negócios, incorporadas como a BRF, código desatualizado no FCA como a Auren), somando R$ 4,35 tri (holdings e controladas listadas contam cada uma). Conferência: Itaú R$ 416 bi, Petrobras 410 bi, Vale 307 bi, Ambev 216 bi, WEG 204 bi, Bradesco 179 bi.

- Sinais conforme a CVM (fator_natureza = 1): custos e despesas ficam negativos, então as linhas somam como na DRE (Lucro Bruto = Receita + Custos). O mesmo vale para CapEx (saída de caixa) e para a D&A da DVA (retenção). Índices que usam custo ou despesa como base (ex.: prazo médio de estocagem) devem usar o valor absoluto.

- EBITDA pela DVA: a depreciação e amortização tem conta fixa na DVA (7.04.01, presente em 100% dos documentos do plano geral). Na DFC ela fica em contas livres com descrições heterogêneas, que misturam itens que não são D&A operacional (ex.: amortização de custo de captação, que é financeira). EBITDA = EBIT + D&A, como na Resolução CVM 156/2022, sem ajustes por itens não recorrentes.

- Regras por descrição para CapEx, arrendamentos e variação cambial nas despesas financeiras: não existe código fixo para eles, então map_conta_descricao aplica regex sobre a descrição normalizada (minúsculas, sem acentos) das contas livres abaixo de uma conta-pai, só no plano geral. Se uma conta e uma subconta dela casam com a mesma regra, só a mais rasa entra. O resultado fica em contas_livres_classificadas para auditoria. As regras foram conferidas nos dados (descrições incluídas e excluídas, sinal, cobertura):

  - CapEx: aquisições/adições de imobilizado, intangível, propriedades para investimento, ativos biológicos e, nas concessionárias, ativo contratual / ativo da concessão, excluindo vendas, baixas e recebimentos. Encontrado em 83,7% dos documentos com DFC; os que ficam sem CapEx são sobretudo holdings e SPEs (muitas entraram com os demonstrativos individuais), cujo fluxo de investimento é de dividendos, aplicações e aportes em controladas.

  - Dividendos e JCP pagos: linhas livres do fluxo de financiamento (6.03) com dividendos, JCP, proventos, remuneração aos acionistas ou distribuição de lucros, excluindo recebidos, propostos ou declarados sem pagamento, conversões e os pagos a não controladores (o payout é sobre o lucro da controladora). É a única regra por descrição que vale também nos bancos. Encontrada em 63,4% dos documentos do plano geral; sem a linha num período com DFC, o payout é 0% (a empresa não pagou). O payout é em base caixa: o pago nos últimos 12 meses inclui dividendos do exercício anterior e extraordinários (Itaú 2025: 108%; Vale: 145%), e usa o valor absoluto porque algumas empresas lançam o pagamento com sinal trocado.

  - Arrendamentos: além da conta fixa 2.01.04.03 / 2.02.01.03, cerca de 280 empresas lançam o passivo de arrendamento em contas livres de Outras Obrigações (2.01.05 / 2.02.02). Essas contas respondem por ~40% do total de arrendamentos; sem elas, a dívida dessas empresas não seria comparável à das demais.

- Duas definições de dívida: Dívida Bruta (empréstimos e debêntures) e Dívida Bruta com Arrendamentos, cada uma também na versão líquida, para usar a que fizer sentido na análise. Empréstimos e Debêntures = 2.01.04 − 2.01.04.03 (e não .01 + .02) porque ~5,5% dos documentos preenchem só o total 2.01.04 e deixam as subcontas zeradas.

- Semântica do mapeamento: uma conta de origem pode alimentar várias contas padronizadas (ex.: 2.01.04.03 entra com +1 em Arrendamentos e −1 em Empréstimos e Debêntures). Para cada par conta de origem × conta padronizada vale a regra mais específica: exceção da empresa > regra por descrição > regra global. Para anular uma regra global numa empresa, cadastre uma exceção com fator_multiplicacao = 0.

- Checagens de consistência: a cada execução, 2_padronizar_contas.py confere identidades contábeis (Ativo = AC + ANC, Ativo = Passivo Total, Lucro Bruto = Receita + Custos, EBIT, LAIR, FCO etc.) e mostra a taxa de períodos que fecham, além da cobertura de CapEx e D&A. Hoje todas as identidades ficam acima de 99,4%, exceto Resultado Financeiro = Receitas + Despesas Financeiras (97,6%) e Lucro = Controladora + Não Controladores (98,7%), por preenchimento inconsistente de algumas empresas. As identidades do plano geral só checam documentos dele; nos bancos, Ativo = Passivo Total fecha em 99,9% e Lucro = Controladora + Não Controladores em 97,5% (cobertura das contas dos bancos também é impressa). Uma queda nessas taxas indica mapeamento errado ou exceção mal cadastrada.

- Trimestres isolados (3_trimestres_ttm.py): usa o trimestre informado pela empresa quando o ITR traz (DRE do 2T e do 3T); nos demais casos (DFC, DVA, 1T, 4T), a diferença entre acumulados consecutivos, com o 4T = DFP anual − ITR de 9 meses. O informado tem preferência porque, quando a empresa reapresenta um trimestre anterior dentro do ano (~6% dos trimestres), o novo acumulado já vem ajustado e a diferença jogaria o ajuste inteiro no trimestre atual (ex.: AXIA, 2T22: 8.856 informado vs. 7.836 pela diferença). Um "trimestre" só é aceito com 85 a 95 dias; sem o acumulado anterior (ITR faltando) ou com período de 1 mês preenchido por engano, fica nulo. A coluna origem_trimestre diz de onde veio cada valor.

- TTM = acumulado atual + último exercício completo − acumulado do mesmo ponto no exercício anterior. Usa só números acumulados publicados e não depende dos ITRs intermediários. Bate com a soma dos 4 trimestres em ~94,5% dos casos; a diferença restante são as reapresentações dentro do ano. Tudo é calculado por datas, então funciona para exercícios que não terminam em dezembro.

- Contas derivadas no script 3: calculadas nas três colunas (trimestre, acumulado, TTM). Parcela obrigatória ausente deixa a derivada nula (ex.: Fluxo de Caixa Livre sem CapEx encontrado); parcela opcional ausente (arrendamentos, aplicações) conta como zero.

- Índices (4_indicadores.py):

  - Fluxo TTM sobre saldo médio de 12 meses em ROE, ROA, ROIC, giro e prazos médios, para que numerador e denominador cubram o mesmo intervalo. Sem o saldo de um ano antes, esses índices ficam nulos (por isso o primeiro ano da base só tem liquidez e estrutura).

  - Denominador zero ou negativo deixa o índice nulo, em vez de um número sem interpretação: ROE com PL negativo, Dívida Líquida / EBITDA com EBITDA negativo, margens sem receita. Por isso a cobertura de cada índice fica entre ~87% e 100% das empresas (fechamento de 2025).

  - ROE usa o lucro e o PL dos controladores (PL − Não Controladores); ROA usa o lucro consolidado. Muitas empresas sem minoritários deixam 3.11.01 (lucro dos controladores) vazia ou zerada e preenchem só 3.11, algumas alternando entre trimestres. Nesses documentos o lucro da controladora vira 3.11 − 3.11.02, antes do cálculo dos trimestres. Sem isso, 126 empresas tinham ROE 0,0% (ex.: BrasilAgro em todos os trimestres) e outras tinham TTM negativo com lucro positivo. A linha preenchida assim tem qtd_contas_origem = 0. ROIC = EBIT × (1 − 34%) / (PL + Dívida Líquida com Arrendamentos) médio, com a alíquota nominal de IR + CSLL como premissa simplificadora.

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

  - BP representa posição ("fotografia") em uma data (DT_REFER). Usar fechamentos anuais funciona bem para análise horizontal estrutural; manter ou consultar datas específicas também ajuda quando se quer alinhar saldo a um corte trimestral.

  - DRE e DFC representam fluxo entre DT_INI_EXERC e DT_FIM_EXERC. Usar trimestres é útil para observar sazonalidade e ritmo operacional, mas exige atenção ao fato de entregas trimestrais da CVM incluírem tanto o trimestre isolado quanto o acumulado no ano (YTD).

- Análise horizontal entre anos: a matriz "Contas por ano" (página Demonstrativos) mostra a variação de cada ano contra o anterior, para todos os anos captados, sem janela fixa. O filtro Ano escolhe quais aparecem.

- Índices que combinam fluxo e saldo (ROE, ROA, giro, prazos médios) devem usar fluxo TTM e saldo médio do BP no mesmo intervalo (ex.: média entre o saldo atual e o de 4 trimestres antes).

## 4. Questões em Aberto

- Cobertura de fontes além da CVM: definir se haverá coleta posterior de dados de outros mercados/fontes (ex.: EUA via SEC EDGAR ou APIs/wrappers específicos) e como isso se encaixará no schema.

- Reapresentações entre exercícios: a coleta usa a coluna ÚLTIMO de cada documento (valor conforme publicado naquele ano). A coluna PENÚLTIMO do documento seguinte pode trazer o mesmo período reapresentado. Decidir se a série deve preferir o valor reapresentado. (As reapresentações dentro do mesmo ano já são tratadas no script 3.)

- Limitações conhecidas:

  - Em 3 empresas há arrendamento em subconta livre dentro de Empréstimos e Financiamentos (2.01.04.01.xx), que fica em Empréstimos e Debêntures. Peso: 0,03% da dívida total; não tratado.

  - A variação cambial só sai das despesas financeiras quando a empresa a separa numa subconta (86 empresas). Quem lança tudo numa linha só continua com o câmbio dentro da cobertura de juros.

  - Índices extremos (ex.: liquidez de holdings sem passivo relevante) ficam como calculados; filtrar ou limitar no painel, se for o caso.

  - Grupos econômicos: a regra do FRE é uma heurística e a vigência é por ano do formulário (precisão de ±1 ano em aquisições e vendas). Holdings que consolidam só parte do que controlam continuam inteiras no agregado, e as controladas fora da consolidação também contam. As linhas marcadas "só controlador no FRE: confira se consolida" são as candidatas a revisão.

  - Estrangeiras sem cadastro nem FCA na CVM (JBS N.V., Aura) não têm tickers nem tipo de mercado; a listagem do grupo vem das outras empresas dele.

  - Bancos: os índices dependem de como cada banco distribui as linhas; comparar com cautela. O Santander não abre carteira de crédito nem depósitos (fica sem custo do crédito e carteira / depósitos); o Itaú lança pessoal dentro das administrativas (a eficiência usa a soma, então não muda) e só tem eficiência a partir de 2023; a DRE do DFP 2024 do BRB não veio nos dados abertos. A DFC de bancos não está no catálogo.

  - Valor de mercado: empresas com exercício fora de dezembro (fim de trimestre em fevereiro, maio etc.) não casam com o trimestre de calendário das cotações e ficam sem múltiplos; códigos de negociação desatualizados no FCA (ex.: Auren, AESO3 no FCA e AURE3 na bolsa) também.

  - Seguradoras (BB Seguridade, IRB, Aliança da Bahia) seguem fora do relatório; Porto Seguro e Caixa Seguridade publicam no plano geral e entram com os índices comuns.

### Respondidas

- Janela da análise horizontal: não há janela fixa de 3 períodos. A AH compara cada ano com o anterior na matriz "Contas por ano" (página Demonstrativos; o ano corrente incompleto vai até o mesmo ponto do calendário) e cada trimestre com o mesmo trimestre do ano anterior no gráfico ao lado. Vale para todos os anos captados, cuja quantidade se escolhe no `main.py` (padrão: 6). O filtro Ano só escolhe quais anos aparecem: o primeiro ano exibido mantém a AH se o ano anterior estiver na base, porque dim_calendario é tabela de datas e a comparação ignora o filtro. Só o primeiro ano captado fica sem AH.

- Empresas sem demonstrativo consolidado: entram pelo individual, por documento (ver Decisões).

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

- Revisar a primeira versão do relatório no Desktop (layout, formatação, desempenho das medidas de AV/AH; se ficarem lentas, calcular em Python e persistir) e evoluir: comparação da empresa com a mediana do seu setor, seleção padrão de empresa.

- Revisar as referências: o de-para de setores, as exceções por empresa (`setor_por_empresa.csv`, hoje as maiores empresas de comércio) e os grupos econômicos (`grupos_economicos.csv`, começando pelas linhas "só controlador"). Depois de editar, rodar `python src/6_exportar_powerbi.py` e atualizar o Power BI.

- Seguradoras: catálogo e índices próprios (prêmios ganhos, sinistralidade, índice combinado) para BB Seguridade, IRB e Aliança da Bahia, no mesmo molde dos bancos (regras por descrição no plano SEGURADORA, grupo de índices próprio, Visão geral trocando os KPIs).

- Múltiplos no painel: hoje entram no grupo Múltiplos (Indicadores, Empresa vs. Mercado) e na tabela da Banco vs. pares; avaliar o valor de mercado e o P/L agregado por setor na página Mercado e uma coluna de P/VP na matriz da página Bancos.

- Bancos: conferir no Desktop as linhas e os índices dos principais bancos; na camada CVM, se algum banco destoar, ajustar as regras por descrição (contas_banco_classificadas mostra o que casou).

- Quando necessário, cadastrar exceções por cnpj_cia (as checagens de consistência, o relatório de contas não mapeadas e contas_livres_classificadas ajudam a achar os casos).
