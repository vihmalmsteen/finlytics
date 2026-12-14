# Fontes de dados

Todas as fontes são públicas e gratuitas, sem login nem chave de API. Como os arquivos são baixados: [scraping.md](scraping.md). O que é feito com eles: [data-pipeline.md](data-pipeline.md).

## Resumo

| Fonte | Conjunto | O que traz | Usado em | Script |
|---|---|---|---|---|
| CVM (Portal de Dados Abertos) | ITR e DFP | Demonstrativos trimestrais (1T a 3T) e anuais: BP, DRE, DFC, DVA e composição do capital | Todas as páginas de empresas e mercado | `1_demonstrativos.py` |
| CVM | Cadastro de companhias | Razão social, setor, situação, tipo de mercado, categoria, controle acionário, UF | Setores, filtros, listagem | `1_demonstrativos.py` |
| CVM | FCA (Formulário Cadastral) | Valores mobiliários: tipo, código de negociação, mercado e segmento | Listagem em bolsa, tickers | `1_demonstrativos.py` |
| CVM | FRE (Formulário de Referência) | Posição acionária e participações em sociedades | Grupos econômicos | `5_grupos_economicos.py` |
| B3 | COTAHIST (série histórica de cotações) | Negócios diários de cada papel: fechamento, volume, especificação, ISIN | Valor de mercado e múltiplos | `1c_cotacoes_b3.py` |
| Banco Central | IF.data (API OData) | Dados contábeis e prudenciais padronizados por conglomerado | Páginas Bancos e Banco vs. pares | `1b_bancos_ifdata.py` |
| SUSEP | SES (Sistema de Estatísticas) | Prêmios, sinistros, previdência, capitalização, resseguro, demonstração de resultado e capital, por entidade e mês | Páginas Seguros, Seguradora vs. pares, Previdência e capitalização, Resseguro | `1d_seguros_susep.py` |
| Próprias | `referencias/*.csv` | Classificações e correções mantidas no repositório | Exportação e coleta | vários |

## CVM

Endereço base: `https://dados.cvm.gov.br/dados/CIA_ABERTA`.

- ITR e DFP (`DOC/ITR` e `DOC/DFP`, um ZIP por ano):
  - Arquivos usados: BPA, BPP, DRE, DFC_MI, DFC_MD e DVA, consolidados e individuais, mais a composição do capital.
  - O ITR traz 1T, 2T e 3T; o 4º trimestre e o fechamento anual só existem na DFP.
  - Os valores vêm em reais ou em milhares, conforme ESCALA_MOEDA, e são convertidos para reais.
  - A quantidade de ações da composição do capital vem em ações ou em milhares, sem indicação (ver [Valor de mercado](decisions.md#valor-de-mercado)).
- Cadastro (`CAD/DADOS/cad_cia_aberta.csv`): retrato atual, substituído a cada coleta. Só colunas da companhia; responsáveis, e-mails e telefones não são gravados.
- FCA (`DOC/FCA`): fica o documento mais recente de cada companhia (empresas canceladas mantêm o último entregue).
- FRE (`DOC/FRE`): posição acionária e participações em sociedades, de 2021 em diante. CPFs não são lidos.

Planos de contas: a CVM usa o mesmo formulário com significados diferentes para empresas em geral, bancos e seguradoras; o pipeline classifica cada documento (ver [Plano de contas por documento](decisions.md#plano-de-contas-por-documento)).

## B3

Arquivo anual `COTAHIST_A{ano}.ZIP` (~89 MB por ano), texto de largura fixa com todos os negócios do ano. Entram só ações do mercado à vista (lote padrão e situações especiais) de emissores com ações em bolsa. Os preços não são ajustados por proventos: valem para o valor de mercado na data, com a quantidade de ações da mesma data.

## Banco Central: IF.data

API OData em `https://olinda.bcb.gov.br/olinda/servico/IFDATA/versao/v1/odata`. São usados o cadastro de instituições de cada trimestre e os relatórios 1 (Resumo), 4 (Demonstração de Resultado), 5 (Informações de Capital) e 16 (Carteira por instrumentos, desde 2025), por conglomerado prudencial, e o 8 (Carteira por nível de risco, até 2024), por conglomerado financeiro. Detalhes em [Camada de bancos](data-pipeline.md#camada-de-bancos-ifdata).

## SUSEP: SES

- Base completa: `https://www2.susep.gov.br/download/estatisticas/BaseCompleta.zip` (~580 MB, atualizada semanalmente).
- Lista de empresas, que dá o CNPJ: `https://www2.susep.gov.br/menuestatistica/SES/download/LISTAEMPRESAS.csv`.

Arquivos usados:

| Arquivo | Conteúdo |
|---|---|
| Ses_seguros | Prêmios emitidos e ganhos, sinistros ocorridos e despesas de comercialização, por seguradora, ramo e mês |
| Ses_Contrib_Benef | Contribuições e benefícios de previdência |
| Ses_vgbl_resgates, ses_pgbl_resgates, ses_prev_trad_resgates | Resgates por produto |
| Ses_vgbl_fundos, ses_pgbl_fundos | Reservas (provisão matemática de benefícios a conceder) |
| Ses_Dados_Cap | Receitas, resgates e sorteios de capitalização |
| Ses_Cessoes_Recebidas | Cessões, recuperações e comissões por ressegurador (só resseguro, sem retrocessão) |
| SES_Balanco | Demonstração de resultado (quadro 23, acumulada no ano), PL (22P) e ativo (22A); só os campos de CAMPOS_FIP |
| Ses_pl_margem | PL ajustado e capital mínimo requerido |
| Ses_cias, Ses_grupos_economicos | Nome e grupo econômico de cada entidade |

Administradores, contatos e participações acionárias (dados pessoais) não são baixados.

## Referências próprias (`referencias/`)

Tabelas mantidas à mão ou sugeridas por script e revisadas, versionadas no git. São separadas por `;`.

| Arquivo | Conteúdo | Origem |
|---|---|---|
| de_para_setores.csv | Setor da CVM → subsetor e setor padronizados | Manual ([Setores padronizados](decisions.md#setores-padronizados)) |
| setor_por_empresa.csv | Exceções de setor por empresa, com o motivo | Manual |
| grupos_economicos.csv | Pares controladora → controlada, com evidência, vigência e se consolida | Sugerido por `5_grupos_economicos.py`; linhas "manual" preservadas |
| grupos_seguros.csv | Grupo da SUSEP → nome legível e CNPJ da holding listada | Manual |
| tickers_complementares.csv | Tickers de quem tem código inválido ou desatualizado no FCA | Manual |
| units_b3.csv | Units da B3 e quantas ações de cada classe compõem uma unit | Manual |

Depois de editar um desses arquivos, rodar `python src/6_exportar_powerbi.py` e atualizar o Power BI. Os de tickers e units entram no valor de mercado: valem a partir da próxima coleta de cotações (`1c`) e do script 3.

## Período coberto

A coleta cobre os últimos N anos, incluindo o atual (padrão: 6, escolhido no `main.py`). A base atual vai de 2021 a 2026:

| Camada | Primeira data | Última data |
|---|---|---|
| Demonstrativos e índices (CVM) | 1T21 (TTM e índices de fluxo a partir de 4T21) | 3T26 (set/2026) |
| Bancos (IF.data) | mar/2021 | set/2026 |
| SUSEP | mar/2021 (o ano de 2020 é baixado só para o TTM) | set/2026 |
| Cotações (B3) | 2021 | último pregão de 2026 coletado |

O primeiro ano captado serve de base: fica sem análise horizontal e sem índices de fluxo sobre saldo médio. Os dados abertos da CVM vão até 2010 (DFP e FRE) e 2011 (ITR), então a série pode ser ampliada pedindo mais anos.

## Frequência de atualização

Das fontes:

| Fonte | Ritmo |
|---|---|
| CVM | As companhias entregam o ITR até 45 dias após o fim de cada trimestre e a DFP até 3 meses após o fim do exercício |
| B3 | Cotações diárias; o arquivo do ano corrente cresce ao longo do ano |
| IF.data | Trimestral, publicado com alguns meses de defasagem |
| SUSEP | Dados mensais; a base completa é atualizada semanalmente |

Do projeto: não há agendamento. A base é atualizada rodando `main.py` com nova captação, de preferência depois do prazo de entrega dos ITRs. O relatório publicado reflete a última execução, com dados até set/2026.

## Ressalvas sobre os dados

- Os números são os publicados pelas empresas e órgãos, com os erros de origem. Repetições conflitantes são descartadas em vez de escolhidas ([Conflitos na origem](decisions.md#conflitos-na-origem)), e reapresentações entre exercícios ainda não são aplicadas ([Questões em aberto](decisions.md#questões-em-aberto)).
- Bancos e seguradoras aparecem em duas fontes com bases diferentes: o balanço IFRS publicado na CVM e o regulatório do Banco Central ou da SUSEP. Os valores diferem um pouco (ex.: lucro do Itaú em 2025, R$ 46,7 bi no IF.data e 45,8 bi na CVM).
- A lista completa de limitações conhecidas está em [decisions.md](decisions.md#limitações-conhecidas).
