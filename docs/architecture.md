# Arquitetura

Componentes, tabelas do banco local, esquema estrela, modelo semântico e construção do relatório. O passo a passo das etapas está em [data-pipeline.md](data-pipeline.md).

- [Componentes](#componentes)
- [Banco SQLite](#banco-sqlite)
- [Esquema estrela (Parquet)](#esquema-estrela-parquet)
- [Modelo semântico](#modelo-semântico)
- [Relatório](#relatório)

## Componentes

| Componente | Tecnologia | Onde | Papel |
|---|---|---|---|
| Orquestração | Python | `main.py` | Roda as etapas em ordem, cada uma num processo; para na primeira falha |
| Coleta e cálculo | Python (pandas, requests, pyarrow) | `src/` | Um script por etapa; cada um lê o que os anteriores gravaram |
| Banco local | SQLite | `demonstrativos_cvm.db` (fora do git, ~1,6 GB) | Dados brutos, camada padronizada, trimestres, índices e camadas de bancos e SUSEP |
| Referências | CSV | `referencias/` | Setores, grupos econômicos, tickers e units mantidos à mão |
| Esquema estrela | Parquet | `powerbi/dados/` (fora do git, regenerável) | 17 arquivos lidos pelo Power BI |
| Modelo semântico | Power BI, TMDL | `powerbi/finlytics.SemanticModel/` | Tabelas, relacionamentos e medidas DAX |
| Relatório | Power BI, PBIR | `powerbi/finlytics.Report/` | 11 páginas, tema escuro, layout móvel |

O projeto Power BI está no formato PBIP (`powerbi/finlytics.pbip`): relatório e modelo são pastas de arquivos de texto, versionáveis no git.

```mermaid
flowchart LR
    subgraph fontes["Fontes"]
        CVM["CVM"]
        B3["B3"]
        BCB["Banco Central"]
        SUSEP["SUSEP"]
    end
    subgraph sqlite["SQLite"]
        BRUTO["Brutos<br/>demonstrativos_brutos, cotacoes_trimestre,<br/>ifdata_*, susep_*"]
        PADRAO["Padronizado<br/>fact_demonstrativos_padrao"]
        TRIM["Períodos<br/>fact_trimestral"]
        IND["Índices<br/>fact_indicadores, fact_bancos, fact_seguros"]
    end
    REF[/"referencias/*.csv"/]
    PQ[("Parquet<br/>esquema estrela")]
    PBI["Power BI<br/>modelo + relatório"]
    CVM & B3 & BCB & SUSEP --> BRUTO --> PADRAO --> TRIM --> IND
    BRUTO --> IND
    TRIM & IND & REF --> PQ --> PBI
```

## Banco SQLite

Arquivo `demonstrativos_cvm.db` na raiz. A base bruta fica separada da camada padronizada. As tabelas derivadas são recriadas a cada execução (ver [Escrita idempotente](decisions.md#escrita-idempotente)).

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
    composicao_capital {
        TEXT TIPO_DOC PK
        INTEGER ANO_ARQUIVO
        TEXT CNPJ_CIA PK
        TEXT DT_REFER PK
        INTEGER VERSAO
        REAL QT_ACAO_ORDIN_CAP_INTEGR
        REAL QT_ACAO_PREF_CAP_INTEGR
        REAL QT_ACAO_TOTAL_CAP_INTEGR
        REAL QT_ACAO_ORDIN_TESOURO
        REAL QT_ACAO_PREF_TESOURO
        REAL QT_ACAO_TOTAL_TESOURO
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
    contas_seguradora_classificadas {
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
    cotacoes_trimestre {
        TEXT ticker PK
        TEXT raiz
        TEXT dt_fim PK
        TEXT data_pregao
        REAL preco
        REAL volume
        TEXT especificacao
        TEXT isin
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
    dim_banco {
        TEXT cod_inst PK
        TEXT nome
        TEXT segmento
        TEXT controle
        TEXT tipo
        TEXT cnpj_lider
        TEXT cnpj_cia
        TEXT listado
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
    dim_metrica_banco {
        TEXT metrica_id PK
        TEXT grupo
        TEXT nome
        TEXT unidade
        TEXT formula
        INTEGER polaridade
        INTEGER ordem
    }
    dim_metrica_seguro {
        TEXT metrica_id PK
        TEXT grupo
        TEXT nome
        TEXT unidade
        TEXT formula
        INTEGER polaridade
        INTEGER ordem
    }
    dim_seguradora {
        TEXT cod_seguradora PK
        TEXT nome
        TEXT grupo
        TEXT mercado_principal
        TEXT ramo_principal
        TEXT ramo_seguros
        TEXT atuacao_prev_cap
        TEXT tipo_resseguro
        TEXT cnpj
        TEXT cnpj_cia
        TEXT listado
    }
    fact_bancos {
        TEXT cod_inst PK
        TEXT dt_fim PK
        TEXT metrica_id PK
        REAL valor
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
    fact_previdencia {
        TEXT cod_seguradora PK
        TEXT dt_fim PK
        TEXT produto PK
        REAL contribuicoes
        REAL resgates
        REAL reservas
    }
    fact_resseguro_ramo {
        TEXT cod_seguradora PK
        TEXT dt_fim PK
        TEXT ramo PK
        REAL cessoes
        REAL recuperacoes
        REAL comissoes
    }
    fact_seguros {
        TEXT cod_seguradora PK
        TEXT dt_fim PK
        TEXT metrica_id PK
        REAL valor
    }
    fact_seguros_ramo {
        TEXT cod_seguradora PK
        TEXT dt_fim PK
        TEXT ramo PK
        REAL premios_emitidos
        REAL premios_ganhos
        REAL sinistros
        REAL comissoes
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
    ifdata_instituicao {
        TEXT ano_mes PK
        TEXT cod_inst PK
        TEXT nome
        TEXT segmento
        TEXT cnpj_lider
        TEXT controle
        TEXT tipo
        TEXT cod_financeiro
    }
    ifdata_valores {
        TEXT ano_mes PK
        TEXT cod_inst PK
        TEXT relatorio PK
        TEXT grupo PK
        TEXT coluna PK
        REAL saldo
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
    susep_capital {
        INTEGER damesano PK
        TEXT coenti PK
        REAL pl_ajustado
        REAL capital_minimo
    }
    susep_capitalizacao {
        INTEGER damesano PK
        TEXT coenti PK
        REAL receitas
        REAL resgates
        REAL sorteios
    }
    susep_previdencia {
        INTEGER damesano PK
        TEXT coenti PK
        TEXT produto PK
        REAL contribuicoes
        REAL beneficios
        REAL resgates
        REAL reservas
    }
    susep_resseguro {
        INTEGER damesano PK
        TEXT coenti PK
        TEXT grupo_ramo PK
        REAL cessoes
        REAL recuperacoes
        REAL comissoes
    }
    susep_resultado {
        INTEGER damesano PK
        TEXT coenti PK
        TEXT conta PK
        REAL valor
    }
    susep_seguradora {
        TEXT coenti PK
        TEXT nome
        TEXT cnpj
        TEXT cogrupo
        TEXT grupo_susep
    }
    susep_seguros {
        INTEGER damesano PK
        TEXT coenti PK
        TEXT grupo_ramo PK
        REAL premio_emitido
        REAL premio_ganho
        REAL sinistro_ocorrido
        REAL despesa_comercial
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
| demonstrativos_brutos | 1_demonstrativos.py | BPA, BPP, DRE, DFC_MI, DFC_MD e DVA, exercício corrente (ORDEM_EXERC = ÚLTIMO), valores em R$ (VL_AJUSTADO). ESCOPO: CON (consolidado) ou IND (individual, só em documentos sem consolidado ou com o consolidado todo zerado). ST_CONTA_FIXA indica se a conta é do plano padrão da CVM (S) ou livre da empresa (N). Chave de carga: TIPO_DOC + ANO_ARQUIVO. |
| cadastro_cias | 1_demonstrativos.py | Retrato atual do cadastro de companhias da CVM (setor, situação, tipo de mercado). Pode ter mais de uma linha por CNPJ. |
| valores_mobiliarios | 1_demonstrativos.py | Valores mobiliários do Formulário Cadastral (FCA) mais recente de cada companhia: tipo (ações, units, debêntures...), código de negociação, mercado (Bolsa, Balcão) e segmento. Dá a listagem em bolsa e os tickers. |
| composicao_capital | 1_demonstrativos.py | Quantidade de ações ON e PN, integralizadas e em tesouraria, de cada ITR/DFP (versão mais recente). A unidade (ações ou milhares) varia por empresa e não vem no arquivo. Chave de carga: TIPO_DOC + ANO_ARQUIVO. |
| cotacoes_trimestre | 1c_cotacoes_b3.py | Por papel e trimestre: fechamento do último pregão (por ação, sem ajuste por proventos), volume do trimestre, especificação (ON, PN, UNT) e ISIN. Só ações à vista das empresas com ações em bolsa. |
| dim_conta_padrao | 2 e 3 | Catálogo de contas padronizadas: 69 contas de BP, DRE, DFC e DVA (11 só do plano dos bancos, 8 só do das seguradoras) e 10 contas derivadas gravadas pelo script 3 (2 de bancos, 1 de seguradoras e o valor de mercado). |
| map_conta_cvm | 2_padronizar_contas.py | Regras por código: CD_CONTA → conta padronizada (globais e exceções por empresa). |
| map_conta_descricao | 2_padronizar_contas.py | Regras por descrição (regex) para linhas sem código fixo: CapEx, arrendamentos, variação cambial dentro das despesas financeiras e dividendos e JCP pagos. |
| plano_contas_documento | 2_padronizar_contas.py | Plano de contas de cada documento: GERAL, BANCO, SEGURADORA ou OUTRO. Recriada a cada execução. |
| contas_livres_classificadas | 2_padronizar_contas.py | Trilha de auditoria das regras por descrição: quais contas livres de cada empresa viraram CapEx, arrendamento, câmbio ou dividendos pagos (estes também nos bancos). Recriada a cada execução. |
| contas_banco_classificadas | 2_padronizar_contas.py | Trilha de auditoria das regras dos bancos (SEED_REGRAS_BANCO): que linha de cada documento virou qual conta, e os recortes (linha de uma conta lançada dentro de outra, que sai dela com fator −1, regra_id terminado em _RECORTE). Recriada a cada execução. |
| contas_seguradora_classificadas | 2_padronizar_contas.py | O mesmo para as seguradoras (SEED_REGRAS_SEGURADORA), sem recortes. Recriada a cada execução. |
| fact_demonstrativos_padrao | 2_padronizar_contas.py | Valores por empresa, documento, período (como publicado: trimestre isolado, acumulado ou ano) e conta padronizada. Recriada a cada execução. |
| fact_trimestral | 3_trimestres_ttm.py | Uma linha por empresa × fim de trimestre × conta: trimestre isolado (ou saldo, no BP), acumulado no ano e TTM, mais as contas derivadas. É a base para índices e para o Power BI. Recriada a cada execução. |
| dim_indicador | 4_indicadores.py | Catálogo dos índices: grupo, nome, unidade ('x', '%' guardado como fração, 'dias'), fórmula e polaridade. Recriada a cada execução. |
| dim_indicador_componente | 4_indicadores.py | Contas que compõem cada índice: papel (numerador, denominador, prazos do ciclo), base (saldo, saldo médio, TTM) e sinal. Recriada a cada execução. |
| fact_indicadores | 4_indicadores.py | Uma linha por empresa × fim de trimestre × índice (só valores calculáveis). Recriada a cada execução. |
| ifdata_instituicao | 1b_bancos_ifdata.py | Instituições do universo da camada de bancos por trimestre (conglomerados prudenciais S1 a S4 e bancos listados na CVM): nome, segmento, CNPJ da líder, controle, tipo e conglomerado financeiro. Chave de carga: ano_mes. |
| ifdata_valores | 1b_bancos_ifdata.py | Valores do IF.data como vieram (relatórios 1, 4, 5, 16 e 8), só do universo: instituição, trimestre, relatório, grupo, coluna, saldo. |
| dim_banco, dim_metrica_banco, fact_bancos | 1b_bancos_ifdata.py | Bancos (com a empresa da CVM do mesmo CNPJ, quando listados), catálogo das 21 métricas e valor por banco × trimestre × métrica. Recriadas a cada execução. |
| susep_seguradora | 1d_seguros_susep.py | Entidades do SES (código FIP, nome, CNPJ, grupo econômico no mês mais recente). |
| susep_seguros | 1d_seguros_susep.py | Prêmios emitidos e ganhos, sinistros ocorridos e despesas de comercialização por seguradora, grupo de ramos e mês (Ses_seguros, só seguros de danos e pessoas). |
| susep_previdencia | 1d_seguros_susep.py | Contribuições, benefícios, resgates e reservas (provisão matemática de benefícios a conceder) por entidade, produto (VGBL, PGBL, Tradicional) e mês. |
| susep_capitalizacao | 1d_seguros_susep.py | Receitas, resgates e sorteios pagos de títulos de capitalização por entidade e mês. |
| susep_resseguro | 1d_seguros_susep.py | Cessões recebidas, recuperações e comissões por ressegurador (cessionária), grupo de ramos e mês; só resseguro, sem retrocessão. |
| susep_resultado | 1d_seguros_susep.py | Campos do FIP usados (CAMPOS_FIP): demonstração de resultado acumulada no ano (quadro 23), PL (22P) e ativo total (22A), por seguradora e mês. |
| susep_capital | 1d_seguros_susep.py | PL ajustado e capital mínimo requerido por seguradora e mês (Ses_pl_margem). |
| dim_seguradora, dim_metrica_seguro, fact_seguros, fact_seguros_ramo, fact_resseguro_ramo, fact_previdencia | 1d_seguros_susep.py | Entidades (grupo, mercado principal, grupo de comparação, ramo de seguros, atuação em previdência e capitalização, tipo de ressegurador, holding listada), catálogo das 27 métricas, valor por entidade × trimestre × métrica, e por ramo (seguros e resseguro) e produto (previdência). Recriadas a cada execução. |

## Esquema estrela (Parquet)

`6_exportar_powerbi.py` grava em `powerbi/dados/` (ver [Exportação](data-pipeline.md#6-exportação-para-o-power-bi)):

| Tipo | Tabelas |
|---|---|
| Dimensões | dim_empresa, dim_subsetor, dim_conta, dim_indicador, dim_indicador_componente, dim_calendario, dim_banco, dim_metrica_banco, dim_seguradora, dim_metrica_seguro |
| Fatos de empresas | fato_contas (trimestre ou saldo, acumulado no ano, TTM, entra_no_agregado), fato_indicadores |
| Fatos de bancos | fato_bancos |
| Fatos da SUSEP | fato_seguros, fato_seguros_ramo, fato_resseguro_ramo, fato_previdencia |

## Modelo semântico

Pasta `powerbi/finlytics.SemanticModel/definition` (TMDL). As 20 tabelas importam os Parquet pelo parâmetro **PastaDados**, o caminho absoluto da pasta `powerbi/dados`. Se o projeto mudar de lugar, ajuste em Transformar dados > Parâmetros. As 17 tabelas dos Parquet ganham três tabelas de eixo de ranking (dim_empresa_ranking, dim_banco_ranking, dim_seguradora_ranking), lidas pelo Power Query dos mesmos Parquet das dimensões.

### Relacionamentos

Todos os relacionamentos são muitos-para-um e ativos:

| Dimensão (chave) | Fato (coluna) |
|---|---|
| dim_empresa (cnpj_cia) | fato_contas, fato_indicadores (cnpj_cia) |
| dim_conta (conta_padrao_id) | fato_contas (conta_padrao_id) |
| dim_indicador (indicador_id) | fato_indicadores (indicador_id) |
| dim_subsetor (subsetor) | dim_empresa (subsetor) |
| dim_empresa_ranking (nome) | dim_empresa (nome) |
| dim_banco (cod_inst), dim_metrica_banco (metrica_id), dim_calendario (data) | fato_bancos (cod_inst, metrica_id, dt_fim) |
| dim_banco_ranking (cod_inst) | dim_banco (cod_inst) |
| dim_seguradora (cod_seguradora), dim_metrica_seguro (metrica_id), dim_calendario (data) | fato_seguros (cod_seguradora, metrica_id, dt_fim) |
| dim_seguradora (cod_seguradora), dim_calendario (data) | fato_seguros_ramo (cod_seguradora, dt_fim) |
| dim_seguradora (cod_seguradora), dim_calendario (data) | fato_resseguro_ramo, fato_previdencia (cod_seguradora, dt_fim) |
| dim_seguradora_ranking (cod_seguradora) | dim_seguradora (cod_seguradora) |
| dim_calendario (data) | fato_contas, fato_indicadores (dt_fim) |

dim_subsetor (subsetor e setor) filtra dim_empresa. Assim, gráficos com eixo de setor ou subsetor vindo dela continuam mostrando todos os grupos quando há uma empresa selecionada, e o ranking pode destacar o grupo da empresa. Com o eixo em dim_empresa, a seleção da empresa deixaria só o grupo dela.

Pelo mesmo motivo, dim_empresa_ranking é o eixo do ranking de empresas: a segmentação Empresa filtra dim_empresa e não encolhe esse eixo. Ela tem os nomes distintos das empresas, lidos pelo Power Query do mesmo Parquet de dim_empresa. Não é tabela calculada porque o Desktop, ao abrir o projeto, recusa relacionamento com coluna de tabela calculada. dim_banco_ranking e dim_seguradora_ranking seguem a mesma ideia.

Além do cadastro, dim_empresa traz:

- setor e subsetor padronizados;
- grupo econômico (controladora de topo na base);
- listagem do grupo (com ou sem ações em bolsa);
- tickers;
- se o demonstrativo é consolidado ou individual.

fato_contas tem a coluna oculta entra_no_agregado (ver [Grupos econômicos](decisions.md#grupos-econômicos)).

dim_calendario está marcada como tabela de datas, e a data/hora automática do Power BI está desligada, o que evita uma tabela de datas oculta por coluna de data. Demonstrativos, contas, grupos de índices e meses têm coluna de ordenação. As colunas técnicas e de valores das fatos ficam ocultas: o uso é pelas medidas.

### Medidas

As medidas ficam em pastas de exibição em fato_contas e fato_indicadores, e nas fatos de bancos e da SUSEP.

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
| Contagens | Empresas |

As pastas mais extensas, uma por item:

- **Mercado.** Somas na data de referência, cada grupo econômico uma vez. A data de referência é a última da seleção e é a mesma em todas as linhas de um visual: quem parou de publicar, como o Atacadão desde set/2025, fica de fora em vez de aparecer com o último valor.
  - Agregados: Receita, EBITDA e Lucro Líquido Agregados (TTM; também em R$ bi), Dívida Líquida Agregada; Margem EBITDA e Margem Líquida Agregadas, Dív. Líq. / EBITDA Agregado, Margem EBITDA Agregada do Mercado.
  - Participações e variação: Participação na Receita e no EBITDA; Receita Agregada Var. a/a (amostra constante).
  - Contagens: Empresas, Grupos Econômicos, Setores e Subsetores na Data; Participação dos 10 Maiores Grupos.
  - Valor de mercado: Valor de Mercado Agregado (também em R$ bi; toda empresa com cotação, com holding e controlada listadas cada uma, como o total da B3); Participação no Valor de Mercado (mantém o filtro de plano da página); P/L Agregado (valor de mercado somado / lucro da controladora TTM somado, nas empresas com os dois; prejuízos entram; em branco se o lucro somado não for positivo).
  - Ocultas: Data de Referência do Mercado, Agregado na Data, Posição na Receita, Cor Var. Agregada.

- **Foco.** Medidas do índice em foco, aquele único no contexto:
  - Escolha do índice: o clicado na tabela ou um filtro de Índice. Sem nenhum, Margem EBITDA; ROE se a empresa escolhida for um banco; ou o primeiro do grupo filtrado.
  - Valores: Índice em Foco, Indicador, Mediana do Subsetor, do Setor e do Mercado, Posição e Empresas com Indicador no índice em foco.
  - Para os rankings: Mediana do Grupo em Foco e Empresas do Grupo em Foco (setor ou subsetor do eixo, ignorando a empresa).
  - Ocultas:
    - ID em Foco;
    - medidas do ranking de empresas: Indicador, Subsetor e Participação no EBITDA no Ranking, que ignoram a segmentação Empresa; Receita para Ranking, Posição por Receita em Foco e Mostrar no Ranking de Empresas, que fazem o corte das 15 maiores mais a escolhida;
    - Cor do Grupo da Empresa e títulos dinâmicos.

- **Visão Geral.** As medidas trocam conforme o tipo das empresas em contexto:
  - Empresas em geral: Receita TTM, EBITDA TTM, Margem EBITDA e Alavancagem Visão Geral (dívida líquida c/ arrend. / EBITDA).
  - Bancos: Margem Financeira TTM, Resultado antes da PDD TTM, Eficiência e alavancagem como ativo / PL.
  - Seguradoras: receitas de seguros e comissões, resultado antes dos tributos, índice combinado (nas holdings, equivalência / LAIR) e resultado financeiro / LAIR.
  - Ocultas: Empresa É Banco, Empresa É Seguradora, Valor TTM e Indicador Visão Geral (só as contas e índices do tipo de empresa em contexto), títulos e subtítulos dinâmicos.

- **Bancos (fato_bancos).**
  - Valores: Métrica Banco (último valor de cada banco; com vários, a mediana), Mediana do Segmento e do Sistema, Posição no Segmento, Segmento do Banco.
  - Somas na data de referência: Ativo Total, Carteira de Crédito e Lucro TTM Bancos, Ativo em R$ bi, Participação no Ativo e na Carteira, Bancos na Data.
  - Atalhos por métrica: Basileia, Capital Principal, ROE, NIM, Eficiência, Custo do Crédito, Inadimplência, P/VP "(bancos)".
  - Métrica em foco (padrão ROE), com valor, medianas, posição, ranking do segmento e títulos dinâmicos.
  - Ocultas: ID Métrica Banco em Foco, Posição no Ativo, cores e filtro do ranking.

- **Seguros (fato_seguros e fatos por ramo e produto).**
  - Valores: Métrica Seguradora (último valor de cada seguradora; com várias, a mediana), Mediana do Ramo e do Mercado, Posição no Ramo, Ramo e Grupo da Seguradora.
  - Somas na data de referência da seleção: Prêmios Emitidos e Ganhos, Lucro TTM, Prêmios em R$ bi, Participação nos Prêmios, Seguradoras na Data.
  - Atalhos por métrica: Sinistralidade, Comissionamento, Despesas Administrativas, Índice Combinado e Ampliado, ROE, Solvência "(seguros)".
  - Por ramo de seguros: prêmios, participação, sinistralidade e comissionamento agregados (somas sobre somas).
  - Previdência: reservas, contribuições, resgates e captação somados (também em R$ bi), participação nas reservas, taxa de resgate agregada, entidades.
  - Capitalização: receitas e resgates, participação.
  - Resseguro: cessões, participação, fatia dos locais, resseguradores.
  - Atalhos para os índices desses mercados e, por ramo de resseguro e por produto de previdência, somas, participações e índices agregados.
  - Métrica em foco (padrão índice combinado), com valor, medianas, posição ("–" sem escolha), ranking do ramo e títulos dinâmicos.
  - Ocultas: Data de Referência dos Seguros, ID Métrica Seguro em Foco, posições, cores e filtro do ranking.

### Regras embutidas nas medidas

- Saldos (dim_conta[natureza] = SALDO) nunca se somam no tempo: num ano ou trimestre, vale o saldo da última data com dados de cada empresa. Fluxos somam os trimestres isolados do contexto (um ano = soma dos 4 trimestres). TTM e acumulado também pegam a última data.

- A matriz anual dos Demonstrativos não soma trimestres. Usa Valor no Ano, o anual como publicado, com AV e AH na mesma base:
  - quando a última data do ano é dezembro, o TTM, que é o anual do DFP. Nas 12 empresas com exercício fora de dezembro, é o ano-calendário;
  - no ano corrente incompleto, o acumulado até o último trimestre.

  A soma dos trimestres isolados diverge do anual em 5,2% das combinações empresa-ano-conta, quando um ITR vem com erro. Exemplos:
  - Hapvida 2T24: a receita de 2024 somava R$ 16,9 bi contra 28,9 bi publicados;
  - JBS N.V. começou a publicar no 2T25 com o 1T25 zerado;
  - o Itaú mudou em 2021 a linha das despesas administrativas.

  Os gráficos trimestrais seguem com o trimestre isolado.

- As medidas de valor exigem uma única conta no contexto, porque somar contas diferentes não tem significado. Totais de matriz sobre várias contas ficam em branco.

- A análise vertical divide pela conta-base de dim_conta[conta_base_av], no mesmo contexto de empresa e data: Ativo Total para saldos, Receita Líquida para fluxos. Bancos não têm receita líquida: os fluxos deles dividem pelas Receitas da Intermediação Financeira. Nas seguradoras do plano próprio, pelas receitas de seguros e comissões.

- A análise horizontal usa o calendário (SAMEPERIODLASTYEAR, DATEADD trimestral).
  - O "ano anterior" vai só até o mesmo ponto do calendário da última data com dados. Com o ano corrente incompleto (ex.: 2026 até setembro), compara 9 meses com 9 meses e o saldo de setembro com o de setembro, em vez de 9 meses com o ano cheio.
  - A variação percentual divide pela base em módulo: com base negativa (custo, prejuízo), o sinal continua indicando melhora ou piora.

- KPIs: atalhos para uma conta ou índice fixo (ex.: Receita Líquida TTM), para usar em cartões e gráficos sem filtro de visual.

- Indicador: valor da última data por empresa. Com várias empresas no contexto (ex.: um setor), vale a mediana entre elas, mais robusta que a média a valores extremos. O formato segue a unidade (%, x, dias).

- Medidas de mercado:
  - Somam todas as empresas do contexto numa única data de referência (a última data do contexto), só com as linhas que entram no agregado (cada grupo econômico uma vez).
  - Margens agregadas = soma dos numeradores / soma dos denominadores, ponderadas pelo tamanho.
  - As participações dividem pelo mercado inteiro, mantendo só o filtro de listagem.
  - A variação a/a compara só empresas presentes nas duas datas, para que entradas e saídas da base não pareçam crescimento.

- Análise vertical e horizontal são feitas como medidas DAX. Se ficarem lentas, passam a ser calculadas em Python e persistidas como colunas.

## Relatório

Pasta `powerbi/finlytics.Report/definition` (PBIR). São 11 páginas, do macro ao micro (mercado → setor → empresa), mais as camadas de bancos e da SUSEP, com filtros numa faixa no topo. A descrição para quem usa o relatório está no [README](../README.md#3-o-relatório-power-bi). Abaixo, os detalhes de construção.

| Página | Pasta | Filtros | Conteúdo |
|---|---|---|---|
| Mercado | mercado | Setor, Subsetor, Listagem do grupo, Ano | Cartões: empresas, grupos econômicos, setores, subsetores, receita agregada, margem EBITDA agregada e fatia dos 10 maiores grupos. Gráficos: peso dos setores na receita (sem bancos, que não têm receita líquida), 10 maiores grupos econômicos e margem EBITDA agregada da seleção contra a do mercado. Matriz setor/subsetor (total = mercado) com grupos, receita, participação, variação a/a, margem EBITDA agregada e mediana, alavancagem agregada, ROE mediano, valor de mercado (R$ bi) e P/L agregado. A dica do peso dos setores traz o valor de mercado, a participação nele e o P/L agregado. Clicar num setor filtra os maiores grupos, o gráfico e os cartões. |
| Empresa vs. Mercado | empresa_setor | Grupo de índices; Setor, Subsetor e Empresa (em cascata; Empresa sincronizada com as outras páginas); Ano | Tabela com os índices do grupo: valor em verde ou vermelho contra a mediana do subsetor, medianas do subsetor e do mercado, posição. Cartões e evolução contra as medianas do subsetor, do setor e do mercado. Três rankings que acompanham o índice em foco:<br>• setores e subsetores pela mediana (azul = grupo da empresa escolhida; o clique filtra os rankings seguintes);<br>• as 15 maiores empresas da seleção por receita, ordenadas pelo índice. Sem receita líquida, bancos entram pelas receitas da intermediação + serviços e seguradoras do plano próprio pelas receitas de seguros e comissões. O corte evita que empresas pequenas com valores extremos dominem o eixo.<br>A segmentação Empresa não filtra o ranking de empresas: as demais continuam visíveis, com a escolhida em azul, incluída mesmo fora das 15. A participação no EBITDA do mercado fica na dica. Índice em foco: o clicado na tabela; sem clique, Margem EBITDA (ROE quando a empresa é um banco) ou o primeiro do grupo filtrado. O Power BI guarda um clique por vez na página: clicar num ranking desfaz o clique na tabela. Sem empresa escolhida, os valores são medianas de todas as empresas. |
| Visão geral | visao_geral | Setor, Subsetor, Empresa, Ano | Para empresas em geral, 6 KPIs (receita, EBITDA, margem EBITDA, lucro, dívida líquida c/ arrend. / EBITDA, ROE) e 4 tendências (receita e EBITDA; margens; geração de caixa: FCO, CapEx, FCL; alavancagem com e sem arrendamentos). Para bancos e seguradoras, os mesmos visuais trocam de conteúdo (abaixo). Os títulos trocam junto. O filtro de ano afeta só os KPIs; as tendências mostram a série inteira. |
| Demonstrativos | demonstrativos | Empresa, Demonstrativo, Ano | Matriz conta × ano com valor (R$ mi; fluxos pelo anual publicado e, no ano corrente, o acumulado), AV % e AH % a/a. Para bancos, as linhas do catálogo de bancos, com AV dos fluxos sobre as receitas da intermediação. Clicar numa conta mostra a evolução trimestral e a variação contra o mesmo trimestre do ano anterior. |
| Indicadores | indicadores | Empresa, Grupo, Ano | Matriz índice × ano com valor e variação a/a (grupo Bancos para bancos). Clicar num índice mostra, ao lado, o painel de componentes (papel, conta, base, valor, AH a/a com seta e minigráfico; subtítulo com a fórmula) e, abaixo, a evolução trimestral do índice e dos componentes. |
| Bancos | bancos | Segmento, Tipo, Controle, Listagem, Métrica, Ano | Sistema bancário pelo IF.data. Cartões: bancos, ativo, carteira, lucro TTM, e Basileia, ROE e inadimplência medianos. Gráficos: 15 maiores pela participação no ativo, peso dos segmentos e mediana por segmento ao longo do tempo na métrica escolhida (padrão ROE). Matriz segmento › banco com ativo, participação, índices e P/VP (só bancos listados; subtotais = mediana do segmento). |
| Banco vs. pares | banco_pares | Segmento, Banco, Grupo de métricas, Métrica, Ano | Banco contra a mediana do seu segmento e do sistema. Cartões: segmento, valor, medianas, posição. Tabela com todas as métricas (verde ou vermelho contra o segmento; o clique muda a métrica em foco) e evolução trimestral. Ranking dos 15 maiores pelo ativo do segmento do escolhido (sem escolha, do sistema), com o escolhido sempre incluído e em azul. O corte usa a posição pelo ativo na última data da camada (dim_banco: posicao_ativo e posicao_ativo_segmento) e evita que instituições minúsculas dominem o eixo: corretoras do S4 chegavam a 13.977% de Basileia, por quase não terem ativo de risco. Sem banco escolhido, os valores são medianas e a posição mostra "–". |
| Seguros | seguros | Ramo, Grupo, Listagem, Métrica, Ano | Mercado de seguros pelo SES da SUSEP. Cartões: seguradoras, prêmios emitidos, lucro TTM, sinistralidade e comissionamento agregados, e índice combinado e ROE medianos. Gráficos: 15 maiores grupos pela participação nos prêmios (o clique mostra os ramos do grupo), peso dos ramos (com sinistralidade e comissionamento agregados na dica) e mediana por ramo principal ao longo do tempo na métrica escolhida (padrão índice combinado). Matriz ramo › seguradora com grupo, prêmios, participação e índices (subtotais = mediana do ramo). Filtro de página travado: só quem tem seguros (pelo ramo de seguros) e só as métricas de seguros. |
| Seguradora vs. pares | seguradora_pares | Ramo principal, Seguradora, Grupo de métricas, Métrica, Ano | Entidade contra a mediana do seu grupo de comparação (ramo de seguros, ou Previdência, Capitalização, Resseguro) e de todas. Cartões: ramo, valor, medianas, posição. Tabela com todas as métricas (verde ou vermelho contra o ramo; o clique muda a métrica em foco) e evolução trimestral. Ranking das 15 maiores pela receita operacional do grupo da escolhida (sem escolha, de todas), com a escolhida sempre incluída e em azul. |
| Previdência e capitalização | previdencia | Atuação, Grupo, Listagem, Ano | Cartões: reservas de VGBL e PGBL; contribuições, resgates e captação líquida TTM; resgates / reservas; receitas e resgates de capitalização. Gráficos: 10 maiores grupos em previdência (pelas reservas) e em capitalização (pelas receitas); contribuições, resgates e captação do mercado ao longo do tempo. Matriz grupo › entidade com reservas, participação, fluxos, taxas de resgate e de gestão, crescimento das reservas, capitalização e ROE. Filtro de página travado: só quem atua em previdência ou capitalização. |
| Resseguro | resseguro | Tipo de ressegurador, Métrica, Ano | Cartões: resseguradores, cessões recebidas TTM, fatia dos locais, recuperações e comissões sobre cessões agregadas, e combinado e ROE medianos dos locais. Gráficos: 15 maiores resseguradores, cessões por ramo e mediana por tipo ao longo do tempo na métrica escolhida. Matriz tipo › ressegurador com cessões, participação, recuperações, comissões, combinado, ROE e solvência. Filtros de página travados: só resseguradores e só métricas de resseguro, operação, rentabilidade e capital. |

Na Visão geral, os visuais trocam de conteúdo conforme o tipo de empresa:

- **Bancos.** Os KPIs mostram margem financeira, resultado antes da PDD, eficiência, lucro, alavancagem (ativo / PL) e ROE. As tendências mostram:
  - margem financeira e resultado antes da PDD;
  - margem financeira e custo do crédito; a eficiência, de outra escala, fica no cartão;
  - alavancagem.

  A geração de caixa não se aplica.

- **Seguradoras do plano próprio.** Os KPIs mostram receitas de seguros e comissões, resultado antes dos tributos, índice combinado, lucro, resultado financeiro / LAIR e ROE. Nas holdings como a BB Seguridade, sem operação de seguro, o índice combinado dá lugar a equivalência / LAIR. As tendências mostram:
  - receitas e LAIR;
  - índice combinado, sinistralidade (até 2022) e despesas administrativas;
  - composição do resultado (financeiro e equivalência sobre o LAIR).

### Bancos e seguradoras nas páginas de empresas

Mercado e Empresa vs. Mercado têm um filtro de página travado: plano de contas diferente de BANCO. A Empresa vs. Mercado também tira o grupo de índices Bancos, que sobrava em empresas com documentos no plano bancário só em alguns trimestres. Assim os bancos ficam só na camada própria, inclusive nas medianas, que mantêm esse filtro (ALLEXCEPT no plano de contas em vez de REMOVEFILTERS em dim_empresa). Visão geral, Demonstrativos e Indicadores continuam mostrando os bancos pelo balanço publicado na CVM. Com um banco escolhido na segmentação sincronizada, a página Empresa vs. Mercado fica vazia.

Sem empresa selecionada, os valores das páginas de empresa somam todas as empresas (soma simples, que repete holdings e controladas) e os índices mostram a mediana entre elas. Para totais de mercado, a página Mercado conta cada grupo econômico uma vez.

### Destaques nas tabelas

- Variações (AH a/a nos demonstrativos e nos componentes, Var. a/a nos índices):
  - Levam seta ▲/▼ no formato e cor pela polaridade: verde se melhorou, vermelho se piorou, cinza se a conta é neutra.
  - A seta indica a direção do valor com sinal. Como custos são negativos, um custo que aumenta aparece como ▼ vermelho.
  - A cor nunca aparece sem a seta.
  - As cores de texto têm contraste ≥ 5:1 sobre o fundo (`#53c556`, `#eb6263`, `#9c9c9c`).

- Polaridade (1 maior é melhor, -1 menor é melhor, 0 neutro). Os índices ficam em `4_indicadores.py` (POLARIDADE) e as contas em `6_exportar_powerbi.py` (POLARIDADE_CONTA).

  | Polaridade | Contas e índices |
  |---|---|
  | Maior é melhor | Linhas da DRE, EBITDA, FCO, FCL, PL, liquidez, cobertura de juros, margens, ROE/ROA/ROIC, giro, prazo médio de pagamento |
  | Menor é melhor | Dívidas, endividamento, dívida/EBITDA e /PL, capital de terceiros/PL, composição do endividamento, imobilização do PL, prazos de recebimento e estocagem, ciclos |
  | Neutro | Ativos e passivos operacionais, CapEx, FCI, FCF, variação de caixa, D&A |

- AV % com barras de dados de uma cor: AV é composição, não variação, por isso fica sem seta.

- Minigráficos só no painel de componentes, porque numa matriz com anos nas colunas o Power BI repetiria o minigráfico dentro de cada ano.
  - O minigráfico usa a medida Componente Tendência, de mesmo valor que Componente Valor. Dentro do cálculo do minigráfico, `HASONEVALUE` não reconhece o filtro da linha e a série fica vazia. Isso foi isolado em teste no Desktop: a mesma soma desenha sem `HASONEVALUE` e some com ele.
  - Regra para medidas de minigráfico: não usar `HASONEVALUE`; iterar as linhas da tabela (`AVERAGEX`/`SUMX`).
  - Eixo: dim_calendario[ano_trimestre].

- Componentes do índice na própria página, e não em dica de ferramenta. Segue o padrão "clique na linha, detalhe ao lado" das outras páginas, aproveita o espaço livre e não esconde informação atrás do mouse (dica não funciona em toque nem em PDF). A tabela de componentes reproduz 100% dos valores dos 25 índices (conferido em todas as empresas e datas).

### Detalhes de construção

- Os trimestres são rotulados no padrão do mercado (1T21), pela coluna dim_calendario[trimestre_rotulo], ordenada por ano_trimestre.
- Os gráficos de TTM da visão geral e os dois gráficos de evolução da página de Indicadores começam no primeiro trimestre em que a maioria das empresas tem TTM (dim_calendario[periodo_com_ttm], hoje 4T21). Antes disso, o agregado refletiria só as poucas empresas com exercício deslocado. Nos gráficos de Indicadores o corte vale também para índices só de balanço, que perdem 1T21 a 3T21.
- O painel de componentes só mostra linhas com valor (filtro "Componente Valor não está em branco") e não tem linha de total.
- Nas matrizes, os totais estão desligados, porque somar contas ou anos não tem significado. O clique numa linha filtra os gráficos abaixo; gráficos de colunas, por padrão, só realçariam.
- O clique num gráfico não filtra a lista de uma segmentação. Foi testado: nem com interação explícita "Filtrar", numa segmentação sincronizada entre páginas. Por isso a página Empresa vs. Mercado escolhe setor, subsetor e empresa por segmentações em cascata, e o clique nos rankings filtra os outros gráficos, mas não as listas das segmentações.
- Os filtros de página travados usam a forma "Não está em"; "não está em branco" é escrito como Não está em `null`.

### Layout móvel

Cada visual tem um `mobile.json` com a posição no canvas do celular, separado do layout de computador. O canvas tem 324 px de largura, numa grade de 18 colunas de 18 px.

O layout é de coluna única, em ordem de leitura:

1. título;
2. filtros, em linha inteira;
3. KPIs, dois a dois;
4. gráficos e tabelas, na largura toda.

Matrizes com muitos anos rolam na horizontal. Para ver ou ajustar no Desktop: Exibir > Layout móvel.

### Tema escuro

O tema fica em `powerbi/temas/finlytics_escuro.json` e já está registrado no relatório (StaticResources/RegisteredResources). Para usar em outro relatório: Exibir > Temas > Procurar temas.

Cores:

- Séries (dataColors, nesta ordem): azul `#338ced`, laranja `#e76624`, água `#00a888`, amarelo `#d28e05`, magenta `#e24d8b`, verde `#0aac23`, violeta `#9887ef`, vermelho `#eb6263`.
  - A ordem garante distinção para daltonismo entre séries vizinhas. Foi validada: o pior par tem ΔE 10,1, com meta ≥ 8, e o contraste é ≥ 3:1 sobre o fundo.
  - Até 8 séries por gráfico. Acima disso o Power BI repete cores, então agrupe o excedente em "Outros". Em dispersão e mapas, até 3 séries.

- Status (good/neutral/bad): `#0aac23`, `#fbb315`, `#dc3c3d`. Divergente (mínimo/centro/máximo, para formatação condicional de variações): vermelho `#eb6263`, cinza `#383838`, azul `#338ced`.

- Superfícies e textos:

  | Elemento | Cor | Contraste |
  |---|---|---|
  | Página | `#0b0b0b` | |
  | Visuais | `#191919` | |
  | Linhas de grade | `#303030` | |
  | Texto | `#efefef` | 15:1 |
  | Texto secundário | `#9c9c9c` | 6,4:1 |

- Linhas retas (2 px) em gráficos de linha e área, porque a suavização padrão do Power BI desenha valores inexistentes entre os trimestres.
