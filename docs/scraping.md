# Coleta de dados

Como os dados chegam das fontes ao SQLite. Não há raspagem de páginas HTML: todas as fontes oferecem arquivos ou API públicos, sem login. O conteúdo de cada fonte está em [data-sources.md](data-sources.md).

## Princípios comuns

- Uma sessão HTTP por script, com até 4 novas tentativas e espera exponencial (fator 2) para os códigos 429, 500, 502, 503 e 504. Os timeouts são explícitos (de 60 s a 10 min, conforme o tamanho do arquivo).
- As requisições são sequenciais, uma de cada vez, e só dos anos pedidos.
- Os arquivos são lidos em memória: nada é salvo em disco além do SQLite.
- A gravação é idempotente. Cada carga apaga e regrava a sua fatia numa única transação; se o download ou a gravação falhar, a carga anterior permanece. Rodar de novo substitui em vez de duplicar.
- Dados pessoais ficam de fora:
  - responsáveis, e-mails e telefones do cadastro da CVM;
  - CPFs do FRE;
  - administradores, contatos e participações acionárias da SUSEP.
- Sem coleta (`--sem-coleta` ou resposta "não" no `main.py`), os scripts das camadas de bancos e SUSEP só recalculam os índices com o que já está no banco.

## CVM: ITR, DFP, cadastro e FCA

Script: `src/1_demonstrativos.py`.

```bash
python src/1_demonstrativos.py                          # últimos 6 anos, ITR + DFP + cadastro
python src/1_demonstrativos.py --anos 2025 2026         # só os anos indicados
python src/1_demonstrativos.py --docs ITR --anos 2026   # só o ITR de 2026 (ex.: novo trimestre)
python src/1_demonstrativos.py --sem-cadastro           # sem cadastro nem valores mobiliários (FCA)
```

### Demonstrativos (ITR e DFP)

1. Baixa um ZIP por tipo e ano: `DOC/{ITR|DFP}/DADOS/{itr|dfp}_cia_aberta_{ano}.zip`.
2. Lê os CSVs `{tipo}_cia_aberta_{demonstrativo}_{con|ind}_{ano}.csv` (separador `;`, latin1) para BPA, BPP, DRE, DFC_MI, DFC_MD e DVA.
3. Mantém só ORDEM_EXERC = ÚLTIMO: o exercício corrente do documento. PENÚLTIMO é a coluna comparativa.
4. Escolhe o escopo por documento (CNPJ, data, versão). Fica o consolidado se ele tiver algum valor diferente de zero; senão, o individual.
5. Converte ESCALA_MOEDA (UNIDADE ou MIL) para reais em VL_AJUSTADO. Uma escala desconhecida interrompe a coleta.
6. Trata as repetições:
   - com o mesmo valor, fica uma linha;
   - com valores diferentes, a chave inteira é descartada e o log lista as empresas e datas.
7. Grava em demonstrativos_brutos, apagando antes a carga do mesmo TIPO_DOC + ANO_ARQUIVO.

A composição do capital (`{tipo}_cia_aberta_composicao_capital_{ano}.csv`, versão mais recente de cada documento) vai para composicao_capital, com a mesma chave de carga.

### Cadastro e FCA

- Cadastro: `CAD/DADOS/cad_cia_aberta.csv`, um retrato atual que substitui o anterior por completo.
- FCA: `DOC/FCA/DADOS/fca_cia_aberta_{ano}.zip`, arquivo `fca_cia_aberta_valor_mobiliario_{ano}.csv`. Fica a maior versão de cada companhia no ano e, entre os anos, o FCA mais recente. Um ano sem arquivo (404) é pulado.

## CVM: FRE

Script: `src/5_grupos_economicos.py`.

```bash
python src/5_grupos_economicos.py                  # FRE dos últimos 6 anos
python src/5_grupos_economicos.py --anos 2025 2026
```

Baixa `DOC/FRE/DADOS/fre_cia_aberta_{ano}.zip` e lê só dois arquivos:

- `fre_cia_aberta_posicao_acionaria_{ano}.csv`;
- `fre_cia_aberta_participacao_sociedade_{ano}.csv`.

Dos dois, usa só as colunas de empresas. O resultado vai para `referencias/grupos_economicos.csv`, não para o SQLite.

## B3: COTAHIST

Script: `src/1c_cotacoes_b3.py`.

```bash
python src/1c_cotacoes_b3.py                  # últimos 6 anos
python src/1c_cotacoes_b3.py --anos 2025 2026
```

- Baixa `https://bvmf.bmfbovespa.com.br/InstDados/SerHist/COTAHIST_A{ano}.ZIP` (~89 MB por ano, timeout de 10 min).
- Lê o arquivo de largura fixa linha a linha, ainda compactado em memória. Posições a partir de 1:

  | Campo | Posições |
  |---|---|
  | Tipo de registro | 1-2 |
  | Data | 3-10 |
  | Código BDI | 11-12 |
  | Código de negociação | 13-24 |
  | Tipo de mercado | 25-27 |
  | Especificação | 40-49 |
  | Preço de fechamento (2 decimais) | 109-121 |
  | Volume (2 decimais) | 171-188 |
  | Fator de cotação | 211-217 |
  | ISIN | 231-242 |

- Uma linha só entra se cumprir todas estas condições:
  - registro 01;
  - mercado à vista (010);
  - código BDI 02 (lote padrão) ou 05 a 09 (situações especiais, como recuperação judicial);
  - raiz do ticker (4 primeiras letras) entre as das empresas com ações em bolsa. As raízes vêm dos códigos do FCA mais `referencias/tickers_complementares.csv`.
- Agrega por papel e trimestre, guardando:
  - o fechamento do último pregão com negócio (preço / fator de cotação);
  - o volume financeiro somado;
  - a especificação (ON, PN, UNT…) e o ISIN.
- Grava em cotacoes_trimestre.

## Banco Central: IF.data

Script: `src/1b_bancos_ifdata.py`.

```bash
python src/1b_bancos_ifdata.py                  # últimos 6 anos
python src/1b_bancos_ifdata.py --anos 2025 2026
python src/1b_bancos_ifdata.py --sem-coleta     # só recalcula os indicadores
```

API OData em `https://olinda.bcb.gov.br/olinda/servico/IFDATA/versao/v1/odata`, sempre com `$format=json`. O script consulta os trimestres dos anos pedidos já encerrados (março, junho, setembro e dezembro). Para cada trimestre:

1. `IfDataCadastro(AnoMes=@AnoMes)`: o cadastro das instituições. Define o universo: conglomerados prudenciais S1 a S4 e as instituições cuja raiz de CNPJ é de um banco com documentos no plano BANCO na CVM.
2. `IfDataValores(AnoMes=@AnoMes,TipoInstituicao=@TipoInstituicao,Relatorio=@Relatorio)` com `$select=CodInst,Grupo,NomeColuna,Saldo`. É chamado para os relatórios 1, 4, 5 e 16 (tipo 1, conglomerado prudencial) e 8 (tipo 2, conglomerado financeiro).
3. A API repete cada linha, uma por coluna do relatório na tela: fica uma por instituição, grupo e coluna.
4. Grava só o universo em ifdata_instituicao e ifdata_valores. A chave de carga é o ano_mes.

São muitas chamadas pequenas, por isso é a coleta mais demorada (~8 min para 6 anos).

## SUSEP: SES

Script: `src/1d_seguros_susep.py`.

```bash
python src/1d_seguros_susep.py                  # últimos 6 anos (e o anterior, para o TTM)
python src/1d_seguros_susep.py --anos 2025 2026
python src/1d_seguros_susep.py --sem-coleta     # só recalcula os indicadores
```

A SUSEP publica o SES como um único ZIP de ~580 MB (`BaseCompleta.zip`) com muitos CSVs, dos quais o pipeline usa 13. Em vez de baixar o ZIP inteiro, o script lê só o necessário por faixas de bytes, porque o servidor aceita o cabeçalho HTTP `Range`:

1. `HEAD` no ZIP para saber o tamanho total (Content-Length).
2. Baixa os últimos 64 KiB e acha o registro de fim do diretório central (assinatura `PK\x05\x06`), que diz onde começa o diretório central e o tamanho dele.
3. Baixa o diretório central e monta o índice: para cada arquivo, o método de compressão, o tamanho compactado e a posição do cabeçalho local.
4. Para cada CSV usado:
   1. Baixa os 30 bytes do cabeçalho local, que dão o início exato dos dados.
   2. Pede a faixa compactada em fluxo, em blocos de 8 MiB.
   3. Descompacta com `zlib` (deflate bruto) à medida que chega.
   4. Filtra linha a linha: só os meses a partir do ano anterior ao primeiro pedido (para o TTM) e, no SES_Balanco, só os campos de CAMPOS_FIP. Assim o arquivo maior nunca fica inteiro em memória.
5. Baixa a lista de empresas (`LISTAEMPRESAS.csv`, separador `;`, latin1), que dá o CNPJ de cada entidade.

Se o servidor não devolver a faixa pedida (status diferente de 206), a coleta para com erro em vez de baixar o arquivo inteiro. A sessão envia um User-Agent genérico de navegador. A coleta toda leva de 20 s a 1 min.

Os dados brutos vão para as tabelas susep_*, com os campos como vieram, só do período coletado.
