# Decisões, hipóteses e limitações

O que foi decidido no pipeline e por quê, as hipóteses de trabalho, as questões ainda em aberto e as limitações conhecidas. A descrição de cada etapa fica em [data-pipeline.md](data-pipeline.md); as fontes, em [data-sources.md](data-sources.md).

- [Arquitetura do pipeline](#arquitetura-do-pipeline)
- [Coleta](#coleta)
- [Padronização de contas](#padronização-de-contas)
- [Períodos](#períodos)
- [Índices](#índices)
- [Valor de mercado](#valor-de-mercado)
- [Setores e grupos econômicos](#setores-e-grupos-econômicos)
- [Hipóteses](#hipóteses)
- [Questões em aberto](#questões-em-aberto)
- [Limitações conhecidas](#limitações-conhecidas)
- [Questões respondidas](#questões-respondidas)

## Arquitetura do pipeline

### Separação dos scripts

A coleta fica separada da padronização, e a padronização separada dos períodos. A padronização e limpeza de contas roda num segundo script (`2_padronizar_contas.py`). Assim não é preciso baixar da CVM de novo, o risco de rate limit ou timeout cai e o mapeamento pode ser refeito só sobre os dados já gravados no SQLite. O tratamento de períodos (trimestres, TTM) fica num terceiro script, sobre a camada já padronizada.

### Escrita idempotente

- Coleta: cada arquivo (TIPO_DOC, ANO_ARQUIVO) é apagado e regravado numa única transação. Se o download ou a gravação falhar, a carga anterior permanece.

- Padronização e períodos: as tabelas derivadas são apagadas e recriadas a cada execução, numa única transação. Mudanças no schema delas não exigem migração, e uma falha não deixa o banco pela metade.

- Regras: as regras globais (map_conta_cvm com cnpj_cia nulo) e as regras por descrição vêm do código e são sincronizadas a cada execução; remover uma regra do código remove do banco. As exceções por empresa ficam no banco e são preservadas. O catálogo (dim_conta_padrao) entra por upsert. Em map_conta_cvm a unicidade usa COALESCE(cnpj_cia, ''), porque no SQLite um UNIQUE comum não impede duplicatas quando cnpj_cia é NULL.

### Versões dos documentos

Vale a versão mais recente (VERSAO) de cada documento e período nas tabelas padronizadas, para que reapresentações antigas não contaminem as séries temporais e as análises horizontais.

## Coleta

### Fontes ITR e DFP, vários anos

O ITR traz só 1T, 2T e 3T; o 4º trimestre e o fechamento anual do BP existem apenas na DFP. A coleta cobre os anos pedidos no `main.py` (padrão: últimos 6). A análise horizontal compara cada ano com o anterior em todos os anos. Só o primeiro ano captado fica sem AH, e é dele que saem o TTM e os saldos médios do ano seguinte.

### Consolidado quando existe, individual quando não

Empresas sem controladas só publicam o demonstrativo individual (_ind). Usar só o consolidado deixava de fora ~230 empresas por ano (R$ 571 bi de receita em 2025), entre elas Assaí, Sanepar, Comgás e as distribuidoras de energia.

A escolha é por documento (CNPJ, data, versão). O individual só entra se o documento não tem nenhuma linha consolidada com valor, porque quem consolida também publica o individual, que somaria em dobro.

Há quem entregue o consolidado todo zerado, com os números no individual: TIM, Rio Paranapanema, CLI Sul, Claranet e Celgpar, em 22 documentos de 2022 a 2025. Antes, o DFP zerado da TIM virava um 4º trimestre negativo e apagava o TTM.

Com isso a base passou de 533 para 844 empresas no plano geral. Boa parte das novas são controladas de grupos já presentes, por isso os agregados de mercado dependem do [tratamento de grupos econômicos](#grupos-econômicos).

### DFC pelos dois métodos

Cada empresa entrega a DFC por um dos dois métodos, DFC_MI ou DFC_MD. Os dois são coletados e mapeados para as mesmas contas padronizadas (6.01, 6.02, 6.03, 6.05).

### Cadastro sem dados pessoais

Do cadastro da CVM só são gravadas colunas da companhia; responsáveis, e-mails e telefones ficam de fora. O FRE é lido só nos dados de empresas (CPFs não são lidos). Da SUSEP não se baixam administradores, contatos nem participações acionárias.

### Conflitos na origem

Os arquivos da CVM têm alguns casos (poucas dezenas de linhas por ano, de 1 a 3 companhias) com a mesma conta e o mesmo período repetidos com valores diferentes. Repetições com o mesmo valor viram uma linha só. Com valores diferentes, a chave inteira é descartada e o documento aparece no log da coleta. Uma lacuna visível é preferível a um valor escolhido arbitrariamente.

### Listagem em bolsa pelo FCA

O TP_MERC do cadastro vem vazio para ~90 companhias ativas de categoria A, entre elas a Raízen (RAIZ4). A listagem usa os valores mobiliários do Formulário Cadastral: ações, units ou BDRs com mercado "Bolsa". Sem FCA, vale o TP_MERC.

O filtro do relatório é pela listagem do grupo econômico: "Com ações em bolsa" se alguma empresa do grupo tem ações em bolsa. Assim J&F e JBS não ficam separadas. Tickers só entram no padrão da B3, porque o FCA traz alguns códigos internos.

## Padronização de contas

### Plano de contas por documento

Bancos e seguradoras usam os mesmos códigos com outro significado: em bancos, 1.01 é Caixa e 2.03 são Provisões; em seguradoras, o EBIT é 3.07 e o lucro é 3.13. Cada documento é classificado pela descrição de 1.01 e 3.01. As regras globais só valem para o plano GERAL; os demais planos só entram por exceção por empresa.

A classificação é por documento porque a empresa pode trocar de plano (ex.: a Alper usou o de seguradoras até 2021).

Situação atual:

- 844 empresas no GERAL;
- 52 bancos, 37 deles só com documentos de banco;
- 4 seguradoras;
- 5 documentos OUTRO, sem a conta 3.01.

Bancos e seguradoras têm regras próprias por descrição ([abaixo](#bancos-na-cvm)). OUTRO fica fora.

### Mapeamento canônico

- dim_conta_padrao: define o catálogo de linhas padronizadas (ex.: BP_ATIVO_TOTAL, DRE_RECEITA_LIQUIDA, DFC_FCO), com ordem de exibição e fator de natureza.

- map_conta_cvm: mapeia CD_CONTA (e demonstrativo) para conta_padrao_id. Aceita:
  - regras globais (cnpj_cia IS NULL);
  - exceções por empresa (cnpj_cia preenchido), com prioridade;
  - multiplicadores (fator_multiplicacao);
  - soma (SUM) de contas compostas.

- map_conta_descricao: [regras por descrição](#regras-por-descrição) para contas livres.

### Semântica do mapeamento

Uma conta de origem pode alimentar várias contas padronizadas. Exemplo: 2.01.04.03 entra com +1 em Arrendamentos e −1 em Empréstimos e Debêntures.

Para cada par conta de origem × conta padronizada vale a regra mais específica: exceção da empresa > regra por descrição > regra global. Para anular uma regra global numa empresa, cadastre uma exceção com fator_multiplicacao = 0.

### Sinais conforme a CVM

Os sinais seguem a CVM (fator_natureza = 1): custos e despesas ficam negativos, então as linhas somam como na DRE (Lucro Bruto = Receita + Custos). O mesmo vale para o CapEx (saída de caixa) e para a D&A da DVA (retenção). Índices que usam custo ou despesa como base (ex.: prazo médio de estocagem) devem usar o valor absoluto.

### EBITDA pela DVA

A depreciação e amortização tem conta fixa na DVA (7.04.01), presente em 100% dos documentos do plano geral. Na DFC ela fica em contas livres com descrições heterogêneas, que misturam itens que não são D&A operacional (ex.: amortização de custo de captação, que é financeira).

EBITDA = EBIT + D&A, como na Resolução CVM 156/2022, sem ajustes por itens não recorrentes.

### Regras por descrição

CapEx, arrendamentos e variação cambial nas despesas financeiras não têm código fixo. Por isso map_conta_descricao aplica regex sobre a descrição normalizada (minúsculas, sem acentos) das contas livres abaixo de uma conta-pai, só no plano geral. Se uma conta e uma subconta dela casam com a mesma regra, só a mais rasa entra. O resultado fica em contas_livres_classificadas, para auditoria. As regras foram conferidas nos dados: descrições incluídas e excluídas, sinal e cobertura.

- CapEx: aquisições e adições de imobilizado, intangível, propriedades para investimento, ativos biológicos e, nas concessionárias, ativo contratual / ativo da concessão. Excluídos: vendas, baixas e recebimentos.
  - Encontrado em 83,7% dos documentos com DFC.
  - Os que ficam sem CapEx são sobretudo holdings e SPEs (muitas entraram com os demonstrativos individuais), cujo fluxo de investimento é de dividendos, aplicações e aportes em controladas.

- Dividendos e JCP pagos: linhas livres do fluxo de financiamento (6.03) com dividendos, JCP, proventos, remuneração aos acionistas ou distribuição de lucros.
  - Excluídos: recebidos, propostos ou declarados sem pagamento, conversões e os pagos a não controladores (o payout é sobre o lucro da controladora).
  - É a única regra por descrição que vale também nos bancos.
  - Encontrada em 63,4% dos documentos do plano geral. Sem a linha num período com DFC, o payout é 0% (a empresa não pagou).
  - O payout é em base caixa: o pago nos últimos 12 meses inclui dividendos do exercício anterior e extraordinários (Itaú 2025: 108%; Vale: 145%).
  - Usa o valor absoluto, porque algumas empresas lançam o pagamento com sinal trocado.

- Arrendamentos: além da conta fixa 2.01.04.03 / 2.02.01.03, cerca de 280 empresas lançam o passivo de arrendamento em contas livres de Outras Obrigações (2.01.05 / 2.02.02). Essas contas respondem por ~40% do total de arrendamentos; sem elas, a dívida dessas empresas não seria comparável à das demais.

### Duas definições de dívida

A dívida existe em duas definições, cada uma também na versão líquida, para usar a que fizer sentido na análise:

- Dívida Bruta: empréstimos e debêntures;
- Dívida Bruta com Arrendamentos.

Empréstimos e Debêntures = 2.01.04 − 2.01.04.03, e não .01 + .02, porque ~5,5% dos documentos preenchem só o total 2.01.04 e deixam as subcontas zeradas.

### Bancos na CVM

No plano BANCO convivem três variantes do modelo de instituição financeira da CVM: PL em 2.05, 2.07 ou 2.08; lucro em 3.09, 3.11 ou 3.13. Cada banco preenche as linhas a seu modo. A PDD, por exemplo, está em 3.02.02 no Itaú, em 3.04.01 no Bradesco e no BB, e dentro das despesas administrativas no Santander. A receita de serviços fica dentro de 3.01 no Itaú.

Por isso o mapeamento é pela descrição, em qualquer conta (fixa ou livre), com o nível permitido de cada regra (SEED_REGRAS_BANCO em `2_padronizar_contas.py`). Regras:

- A primeira regra que casa vence. A subconta de uma conta já casada pela mesma regra sai, porque está somada na mãe. O lucro da controladora e o PL de não controladores só valem como filhos do lucro e do PL.

- Recorte: quando uma linha de uma conta (ex.: PDD) está dentro de outra (ex.: despesas da intermediação), ela sai da conta de fora, para os conceitos não se sobreporem. Assim:
  - a margem financeira fica sem PDD, serviços e seguros em todos os bancos;
  - a carteira de crédito fica bruta (a provisão sai quando vem dentro da linha da carteira).

- Ativo, passivo, PL, LAIR, IR, lucro e equivalência usam as contas comuns, então ROE e ROA saem com a fórmula das demais empresas.

- Eficiência e cobertura de serviços só saem com o TTM das despesas coerente: quatro trimestres com despesa e soma a até 10% do TTM. O Itaú lançava pessoal e administrativas em outra linha até 2021 e zerou o 1T22, o que misturaria os dois jeitos até 2023. Carteira e depósitos zerados contam como não informados (o Santander não os abre em quase todos os balanços).

Conferência em 2025 (lucro da controladora no DFP consolidado):

| Banco | Lucro (R$ bi) |
|---|---|
| Itaú | 44,9 |
| Bradesco | 23,7 |
| BTG | 16,0 |
| BB | 13,7 |
| Santander | 12,8 |

O lucro gerencial ou recorrente que os bancos divulgam pode diferir. Os índices seguem definições únicas para todos e não reproduzem os divulgados por cada banco, que usam bases gerenciais próprias (ex.: eficiência do Itaú de 50% aqui).

Para comparar bancos entre si, o relatório usa a [camada do IF.data](data-pipeline.md#camada-de-bancos-ifdata), padronizada pelo Banco Central. O catálogo da CVM continua nos Demonstrativos, nos Indicadores e na Visão geral, que mostram o balanço publicado.

### Seguradoras na CVM

Só BB Seguridade, IRB e Aliança da Bahia (até 2023) usam o plano das seguradoras.

- BB Seguridade e Aliança são holdings (equivalência e comissões), sem prêmios nem sinistros na DRE.
- O IRB só abre sinistros e comercialização até 2022, porque a IFRS 17 agrega tudo em receita e despesa de seguro.
- Porto Seguro, Caixa Seguridade e Sul América publicam no plano geral e entram com os índices de empresas não financeiras.
- Sem receita líquida, BB Seguridade e IRB entram na página Mercado só no valor de mercado, no P/L agregado e nas contagens.

A análise de seguros vem da [camada SUSEP](data-pipeline.md#camada-susep-seguros-previdência-capitalização-e-resseguro).

### Checagens de consistência

A cada execução, `2_padronizar_contas.py` confere identidades contábeis (Ativo = AC + ANC, Ativo = Passivo Total, Lucro Bruto = Receita + Custos, EBIT, LAIR, FCO etc.) e mostra a taxa de períodos que fecham, além da cobertura de CapEx e D&A.

Hoje todas as identidades ficam acima de 99,4%, com duas exceções, por preenchimento inconsistente de algumas empresas:

- Resultado Financeiro = Receitas + Despesas Financeiras: 97,6%;
- Lucro = Controladora + Não Controladores: 98,7%.

As identidades do plano geral só checam documentos dele. Nos bancos, Ativo = Passivo Total fecha em 99,9% e Lucro = Controladora + Não Controladores em 97,5%; a cobertura das contas dos bancos também é impressa. As seguradoras têm checagens próprias.

Uma queda nessas taxas indica mapeamento errado ou exceção mal cadastrada.

## Períodos

### Trimestres isolados

`3_trimestres_ttm.py` usa o trimestre informado pela empresa quando o ITR traz (DRE do 2T e do 3T). Nos demais casos (DFC, DVA, 1T, 4T), usa a diferença entre acumulados consecutivos, com o 4T = DFP anual − ITR de 9 meses.

O informado tem preferência por causa das reapresentações: quando a empresa reapresenta um trimestre anterior dentro do ano (~6% dos trimestres), o novo acumulado já vem ajustado, e a diferença jogaria o ajuste inteiro no trimestre atual. Exemplo: AXIA, 2T22: 8.856 informado contra 7.836 pela diferença.

Um "trimestre" só é aceito com 85 a 95 dias. Fica nulo quando falta o acumulado anterior (ITR faltando) ou quando o período de 1 mês foi preenchido por engano. A coluna origem_trimestre diz de onde veio cada valor.

### TTM

TTM = acumulado atual + último exercício completo − acumulado do mesmo ponto no exercício anterior.

- Usa só números acumulados publicados e não depende dos ITRs intermediários.
- Bate com a soma dos 4 trimestres em ~94,5% dos casos; a diferença restante são as reapresentações dentro do ano.
- Tudo é calculado por datas, então funciona para exercícios que não terminam em dezembro.

### Contas derivadas

As contas derivadas são calculadas no script 3, nas três colunas (trimestre, acumulado, TTM).

- Parcela obrigatória ausente deixa a derivada nula. Exemplo: Fluxo de Caixa Livre sem CapEx encontrado.
- Parcela opcional ausente (arrendamentos, aplicações) conta como zero.

## Índices

Regras de `4_indicadores.py`:

- ROE, ROA, ROIC, giro e prazos médios usam fluxo TTM sobre saldo médio de 12 meses, para que numerador e denominador cubram o mesmo intervalo. Sem o saldo de um ano antes, esses índices ficam nulos; por isso o primeiro ano da base só tem liquidez e estrutura.

- Denominador zero ou negativo deixa o índice nulo, em vez de um número sem interpretação: ROE com PL negativo, Dívida Líquida / EBITDA com EBITDA negativo, margens sem receita. Por isso a cobertura de cada índice fica entre ~87% e 100% das empresas (fechamento de 2025).

- Lucro e PL no ROE, ROA e ROIC:
  - O ROE usa o lucro e o PL dos controladores (PL − Não Controladores); o ROA usa o lucro consolidado.
  - Muitas empresas sem minoritários deixam 3.11.01 (lucro dos controladores) vazia ou zerada e preenchem só 3.11, algumas alternando entre trimestres. Nesses documentos o lucro da controladora vira 3.11 − 3.11.02, antes do cálculo dos trimestres. Sem isso, 126 empresas tinham ROE 0,0% (ex.: BrasilAgro em todos os trimestres) e outras tinham TTM negativo com lucro positivo. A linha preenchida assim tem qtd_contas_origem = 0.
  - ROIC = EBIT × (1 − 34%) / (PL + Dívida Líquida com Arrendamentos) médio. A alíquota nominal de IR + CSLL é uma premissa simplificadora.

- O prazo médio de pagamento usa o custo dos produtos vendidos no lugar das compras, que não são publicadas (aproximação usual).

- A cobertura de juros usa as despesas financeiras sem a variação cambial. Cerca de 13% das empresas lançam o câmbio dentro de 3.06.02, às vezes como ganho, o que distorce o índice (Petrobras 2025: 43,9x com câmbio, 6,1x sem). A variação monetária (inflação sobre dívida indexada) permanece, porque é custo da dívida.

- Percentuais são guardados como fração (0,25 = 25%), para formatar no Power BI.

## Valor de mercado

Conta derivada DER_VALOR_MERCADO, em `3_trimestres_ttm.py`.

**Cálculo.** Ações em circulação (integralizadas − tesouraria, por classe) do ITR/DFP da data, vezes o fechamento do último pregão do trimestre na B3.

**Preço de cada classe.** É o do papel mais líquido da classe no trimestre, ou a unit dividida pelas ações por unit (`referencias/units_b3.csv`, 13 units) quando a unit negocia mais que o papel da classe. Sem nenhum dos dois, vale o preço da outra classe. A ON avulsa de quem tem unit quase não negocia e sai longe da parte dela na unit. No BTG, a BPAC3 estava a R$ 37 contra R$ 17,5 implícitos na BPAC11, o que dava R$ 317 bi em vez de 203 bi. Na Iguatemi acontece o contrário.

**Escala das ações.** A CVM publica a quantidade em ações ou em milhares de ações sem indicar qual (Itaú em milhares, BB em unidades), e a mesma empresa troca de unidade entre formulários. A escala é escolhida em dois passos:

1. Cada data vota na escala (1 ou 1.000) que deixa o P/VP mais perto de 1. Sem PL positivo, a referência é o preço sobre a receita.
2. A escala da maioria vale para o trecho de datas seguidas sem salto de mais de 200 vezes no valor bruto (ações × preço). Só a troca de unidade dá esse salto: desdobramento e grupamento mexem no preço na direção oposta.

Decidir data a data errava quando o PL ficava quase nulo ou negativo e a referência caía na receita, que em empresa de margem fina fica longe de 1. A Raízen valia R$ 5,3 tri em mar/2026, e a General Shopping alternava entre R$ 5 mi e R$ 5 bi.

**Trimestres descartados.** Depois da escala, sai o trimestre 5 vezes acima ou abaixo dos dois vizinhos. As causas são:

- quantidade digitada errada na CVM: Jalles Machado e Lavvi com 10 vezes as ações em jun/2026, CSN Mineração no DFP 2025;
- grupamento que já está nas ações mas não no preço: Azevedo & Travassos.

São 20 trimestres descartados e 86 trocas de unidade. Hoje 49 de 6.099 P/VP ficam fora de 0,05–30, em geral por PL perto de zero (Braskem, Gafisa).

**Papéis e emissores.** Entram as ações do lote padrão e das situações especiais (código BDI 05 a 09, como Americanas e Light em recuperação judicial). Os emissores vêm das 4 primeiras letras dos códigos do FCA mais recente. Quem tem código inválido no FCA entra por `referencias/tickers_complementares.csv`: BTG com "000000", CSN com "4030", CSN Mineração, Marfrig/MBRF, Marisa e outras.

**Resultado.** Em dez/2025, 296 empresas têm valor de mercado, somando R$ 4,59 tri; holdings e controladas listadas contam cada uma. Conferência:

| Empresa | Valor de mercado (R$ bi) |
|---|---|
| Itaú | 416 |
| Petrobras | 410 |
| Vale | 307 |
| Ambev | 216 |
| WEG | 204 |
| BTG | 203 |
| Bradesco | 179 |

## Setores e grupos econômicos

### Setores padronizados

O de-para fica em `referencias/de_para_setores.csv` e é aplicado por `6_exportar_powerbi.py`. A CVM tem 70 setores no cadastro, com holdings separadas do setor de origem ("Emp. Adm. Part. – Energia Elétrica" fora de "Energia Elétrica") e grafias diferentes para o mesmo setor.

dim_empresa tem dois níveis:

- subsetor: o setor da CVM limpo, com as holdings no setor de origem;
- setor: 10 grupos amplos, inspirados na classificação setorial da B3. Construção civil fica em Consumo Cíclico, como na B3.

O original fica em setor_cvm. Um setor novo da CVM sem linha no de-para faz a exportação falhar com o nome do setor, em vez de deixar empresas sem setor.

As exceções por empresa (`referencias/setor_por_empresa.csv`, com o motivo) prevalecem sobre o de-para. Servem para empresas grandes em que o setor da CVM distorce o peso dos setores. "Comércio (Atacado e Varejo)" junta varejo de moda, supermercados, farmácias e distribuidoras de combustível; Raízen e Vibra sozinhas somam ~9% da receita do mercado.

As exceções criam 4 subsetores:

- Distribuição de combustíveis: Raízen, Vibra e Ultrapar, separadas da Petrobras nas medianas;
- Comércio de alimentos, em Consumo não Cíclico;
- Comércio de medicamentos, em Saúde;
- Higiene pessoal e limpeza: Natura e Bombril, em Consumo não Cíclico.

Também entram nas exceções:

- as estrangeiras sem cadastro na CVM: JBS N.V., Aura, Inter & Co e Wilson Sons;
- duas empresas que a CVM põe em Bancos mas publicam no plano geral: BR Partners e Banrisul Soluções em Pagamentos, movidas para Intermediação Financeira. Assim o subsetor Bancos tem só os bancos do plano bancário, analisados na camada própria.

São 26 exceções no total. Resultado: 10 setores e 37 subsetores.

### Duas lentes: medianas e agregados

Cada lente fica no seu lugar:

- Medianas (empresa típica) servem para comparar empresas e setores, porque a soma seria dominada pelas maiores.
- Somas (agregados) servem para o peso de cada segmento na economia, na página Mercado.

As duas divergem muito porque o mercado é concentrado: em 2025, os 10 maiores grupos têm 47% da receita agregada. Mostrar a margem agregada ao lado da mediana revela se o desempenho de um setor vem de poucos gigantes. O grupo de comparação de uma empresa é o seu subsetor, mais homogêneo que o setor amplo.

### Grupos econômicos

Os pares ficam em `referencias/grupos_economicos.csv`, sugeridos por `5_grupos_economicos.py`.

**O problema.** Holding e controlada que publicam demonstrativos consolidam a mesma operação. J&F, JBS N.V. e JBS S.A. reportam cada uma ~R$ 480–500 bi de receita: é a mesma JBS três vezes. Somadas sem tratamento, as repetições eram ~19% da receita do mercado.

**A marca na exportação.** Uma linha de empresa × data fica fora dos agregados (entra_no_agregado = 0) quando uma controladora sua, direta ou indireta e vigente naquele ano, tem valor na mesma conta e data (TTM nos fluxos, saldo nos saldos). Sem a controladora naquela data, ou com ela sem aquele valor, a controlada conta.

A marca é por conta porque a controladora pode ter o balanço sem ter o TTM. A J&F só publica desde o DFP 2025, então em 2026 a dívida do grupo vem dela e a receita vem da JBS N.V. Com a marca por empresa e data, a JBS (~10% da receita do mercado) sumia dos agregados de 2026. Pelo mesmo motivo entram a receita e o EBITDA de controladas de bancos (Bradsaúde, BTG Pactual Commodities), que o plano dos bancos não tem.

A contagem de grupos usa o nome do grupo, para a J&F (saldos) e a JBS N.V. (fluxos) contarem como um grupo só. As medianas não usam essa marca: cada empresa é um balanço real.

**De onde vêm os pares.** Do Formulário de Referência da CVM, de 2021 em diante.

- Evidência forte: participação do emissor acima de 50%.
- Evidências fracas: "controlador" na posição acionária e "Controlada" no tipo de sociedade. Elas também marcam controle compartilhado (Norte Energia, MRS, CTC).

Regras de consolidação:

- A controladora precisa ter receita de pelo menos 80% da receita da controlada (ou ativo, sem receita). Isso descarta holdings por equivalência (ex.: Itaúsa → Motiva).
- Com evidência só fraca, a controlada não pode ter outro controlador na base sem relação de controle com o primeiro.
- Linhas com origem "manual" prevalecem e são preservadas ao rodar o script de novo. Hoje são 34, entre elas Cemig → Taesa, Cyrela → Cury/Lavvi/Plano & Plano, Petrobras → Braskem, Cosan → Raízen, Itaúsa → Alpargatas/NTS, BNDESPAR e NCF. Nos bancos:
  - não consolidam: BB → Banco Votorantim, Itaú → Porto Seguro e afiliadas, Santander → Banco RCI e NCF → Bradesco;
  - consolidam: Itaú → Dibens Leasing e Investimentos Bemge. A regra do controle compartilhado as marcava como não, porque o Itaúsa também aparece como controlador.

**Resultado em 2025-12-31.** 671 empresas com demonstrativo (25 bancos) em 502 grupos, com receita agregada de R$ 4,65 tri. Os bancos não têm receita líquida e ficam fora dela; entram no lucro agregado.

## Hipóteses

- Granularidade temporal por demonstrativo (BP anual contra DRE/DFC trimestral):

  - O BP representa a posição ("fotografia") numa data (DT_REFER). Fechamentos anuais funcionam bem para a análise horizontal estrutural. Datas específicas ajudam quando se quer alinhar o saldo a um corte trimestral.

  - DRE e DFC representam o fluxo entre DT_INI_EXERC e DT_FIM_EXERC. Trimestres servem para observar sazonalidade e ritmo operacional. Atenção: as entregas trimestrais da CVM incluem tanto o trimestre isolado quanto o acumulado no ano (YTD).

- Análise horizontal entre anos: a matriz "Contas por ano" (página Demonstrativos) mostra a variação de cada ano contra o anterior, para todos os anos captados, sem janela fixa. O filtro Ano escolhe quais anos aparecem.

- Índices que combinam fluxo e saldo (ROE, ROA, giro, prazos médios) devem usar o fluxo TTM e o saldo médio do BP no mesmo intervalo (ex.: média entre o saldo atual e o de 4 trimestres antes).

## Questões em aberto

- Fontes além da CVM: definir se haverá coleta de outros mercados ou fontes (ex.: EUA via SEC EDGAR ou APIs/wrappers específicos) e como isso se encaixaria no schema.

- Reapresentações entre exercícios: a coleta usa a coluna ÚLTIMO de cada documento, ou seja, o valor como publicado naquele ano. A coluna PENÚLTIMO do documento seguinte pode trazer o mesmo período reapresentado. Falta decidir se a série deve preferir o valor reapresentado. As reapresentações dentro do mesmo ano já são tratadas no script 3.

  Caso concreto: a JBS N.V. assumiu o grupo em meados de 2025. O ITR do 1T25 veio zerado e o DFP 2025 traz o ano inteiro, então o TTM de mar/2026 soma um trimestre a mais (R$ 594 bi, contra ~480 bi nos vizinhos). O comparativo reapresentado do ITR do 1T26 corrigiria.

## Limitações conhecidas

- Em 3 empresas há arrendamento em subconta livre dentro de Empréstimos e Financiamentos (2.01.04.01.xx), que fica em Empréstimos e Debêntures. O peso é de 0,03% da dívida total; não tratado.

- A variação cambial só sai das despesas financeiras quando a empresa a separa numa subconta (86 empresas). Quem lança tudo numa linha só continua com o câmbio dentro da cobertura de juros.

- Índices extremos (ex.: liquidez de holdings sem passivo relevante) ficam como calculados. Filtrar ou limitar no painel, se for o caso.

- Grupos econômicos:
  - A regra do FRE é uma heurística, e a vigência é por ano do formulário (precisão de ±1 ano em aquisições e vendas).
  - Holdings que consolidam só parte do que controlam continuam inteiras no agregado, e as controladas fora da consolidação também contam.
  - As linhas marcadas "só controlador no FRE: confira se consolida" são as candidatas a revisão.

- Estrangeiras sem cadastro nem FCA na CVM (JBS N.V., Aura) não têm tickers nem tipo de mercado. A listagem do grupo vem das outras empresas dele.

- Bancos na CVM: os índices dependem de como cada banco distribui as linhas; compare com cautela.
  - O Santander não abre carteira de crédito nem depósitos, então fica sem custo do crédito e sem carteira / depósitos.
  - O Itaú lança pessoal dentro das administrativas (a eficiência usa a soma, então não muda) e só tem eficiência a partir de 2023.
  - A DRE do DFP 2024 do BRB não veio nos dados abertos.
  - A DFC de bancos não está no catálogo.

- Valor de mercado: alguns casos ficam sem múltiplos.
  - Empresas com exercício fora de dezembro (fim de trimestre em fevereiro, maio etc.) não casam com o trimestre de calendário das cotações.
  - Códigos de negociação desatualizados no FCA (ex.: Auren, AESO3 no FCA e AURE3 na bolsa) também ficam sem, até entrarem em `referencias/tickers_complementares.csv`. A correção vale a partir da próxima coleta de cotações.

- Seguros (SUSEP):
  - O índice combinado e as despesas administrativas vêm da demonstração de resultado da seguradora inteira. Nas que também vendem previdência ou VGBL (Bradesco Vida e Previdência, Caixa Vida e Previdência), as despesas administrativas incluem essa operação e o combinado fica menos comparável. Sinistralidade e comissionamento vêm só dos seguros.
  - O ramo principal é estático (o dos últimos 12 meses): uma seguradora que mudou de foco é comparada ao ramo de hoje em toda a série.

- Previdência e resseguro (SUSEP):
  - A taxa de resgate e a captação sobre reservas usam as reservas de VGBL e PGBL, mas os fluxos incluem a previdência tradicional, cuja reserva não vem separada no SES. Ela é pequena: R$ 3 bi de contribuições em 12 meses.
  - Resseguradores admitidos e eventuais (no exterior) só têm as cessões: sem combinado, ROE nem solvência.
  - A receita operacional soma negócios diferentes (prêmios, contribuições de acumulação, cessões) e só serve para ordenar o ranking dentro do grupo de comparação.

- P/L agregado (página Mercado): soma os prejuízos, como o P/L de um índice, então um prejuízo grande domina o setor. Em dez/2025, o da Oi (R$ 36 bi no TTM) deixa Tecnologia e Comunicações sem P/L, e os de Oncoclínicas, Dasa e Alliança levam Saúde a 75x. A mediana do P/L por empresa fica nos Indicadores.

- Seguradoras na CVM: poucas usam o plano próprio, e com pouca abertura (ver [Seguradoras na CVM](#seguradoras-na-cvm)).

## Questões respondidas

- Janela da análise horizontal: não há janela fixa de 3 períodos.
  - A AH compara cada ano com o anterior na matriz "Contas por ano" (página Demonstrativos; o ano corrente incompleto vai até o mesmo ponto do calendário). No gráfico ao lado, compara cada trimestre com o mesmo trimestre do ano anterior.
  - Vale para todos os anos captados, cuja quantidade se escolhe no `main.py` (padrão: 6).
  - O filtro Ano só escolhe quais anos aparecem. O primeiro ano exibido mantém a AH se o ano anterior estiver na base, porque dim_calendario é tabela de datas e a comparação ignora o filtro. Só o primeiro ano captado fica sem AH.

- Empresas sem demonstrativo consolidado: entram pelo individual, por documento (ver [Consolidado quando existe, individual quando não](#consolidado-quando-existe-individual-quando-não)).

- Tabela de origem: os dados brutos ficavam em demonstrativos_itr (só ITR 2025, já removida). Agora ficam em demonstrativos_brutos (ITR + DFP, vários anos).

- YTD contra trimestre isolado (verificado nos dados):

  - DRE do ITR: no 1T há uma linha (trimestre = acumulado). No 2T e no 3T há duas linhas por conta: o trimestre isolado (DT_INI_EXERC no início do trimestre) e o acumulado do ano (DT_INI_EXERC no início do exercício).

  - DFC e DVA do ITR: só o acumulado do ano. O trimestre isolado sai da diferença entre acumulados consecutivos.

  - 4º trimestre: não existe no ITR. Sai de DFP anual − ITR acumulado de 9 meses.

  - Exercício fiscal: algumas empresas não fecham em dezembro (há DT_REFER em 05-31, 08-31, 11-30). O TTM é calculado sobre as datas, não sobre o número do trimestre.

- Versões: cada arquivo da CVM traz só a versão mais recente de cada documento, mas a regra de usar a maior VERSAO continua valendo como proteção.

- Arrendamentos (IFRS 16): parte das empresas usa a conta fixa dentro de Empréstimos e Financiamentos (2.01.04.03 / 2.02.01.03) e parte lança em Outras Obrigações. Os dois casos são somados em Arrendamentos, e a dívida tem versões com e sem arrendamentos.

- EBITDA e CapEx: o EBITDA usa a D&A da DVA (conta fixa 7.04.01); o CapEx usa regra por descrição na DFC. Os dois têm código próprio no catálogo (DVA_DEPREC_AMORT, DFC_CAPEX, DER_EBITDA, DER_FCL).
