# Portal de gastos da Itaipu: desenho

Data: 02/12/2026. Situação: aguardando aprovação do usuário.

## Por que

Segundo protótipo de portfólio para o gabinete do deputado federal Guilherme Kilter (NOVO-PR), apresentado ao vivo junto com o mapa de obras até 07/12/2026 (20 min para os dois, plateia sem perfil de TI). O gabinete quer fiscalizar o dinheiro do lado brasileiro da Itaipu Binacional com **dados públicos da própria Itaipu**, em tom técnico e neutro, num painel melhor que o "Painel de Itaipu" da Frente FIT. O que impressiona: dado atualizado sozinho.

## Recorte aprovado (02/12/2026)

- App novo `itaipu` no mesmo sistema fiscal-de-obras, com página e menu próprios.
- **Convênios** e **patrocínios**, por município do PR no mapa, ligados às obras paralisadas do TCE-PR que citam a Itaipu (app `apontamentos`).

Ajustes depois do levantamento das fontes (propostos ao usuário em 02/12):

- **Doações saem**: a Itaipu só publicou um PDF (jan–jun/2020, 3 linhas).
- **Patrocínios não entram no mapa como camada principal**: 55% não têm município (entidades nacionais). Entram nos totais, no ranking e na lista; os que têm município aparecem no painel do município.

## Fontes (testadas em 02/12/2026, no Mac; o site é bloqueado na nuvem)

| Conjunto | Onde | Formato | Período |
|---|---|---|---|
| Convênios | links da página `/institucional/transparencia` | PDF mensal com tabela | nov/2019 a out/2026 (83 PDFs; maio/2023 aponta para abril) |
| Patrocínios | mesma página e `/comunicacao-social/patrocinios` | PDF mensal com tabela | out/2019 a set/2026 (79 PDFs; meses sem concessão não têm arquivo) |

- Não há API nem CSV. A lista de PDFs sai dos links do HTML da página de transparência; a API de mídia do WordPress (`/wp-json/wp/v2/media?search=`) acha só os arquivos novos, não os antigos em `/sites/default/files`.
- `pdfplumber.extract_tables()` lê todos os 162 PDFs.
- Nenhum dos dois traz **CNPJ** nem **município**. A data é só o **mês do relatório**.
- Convênios mudam de cabeçalho em nov/2022: antes, 7 colunas e um só "Valor" (total); depois, Valor Total, Valor ITAIPU e Contrapartida.
- Tipos de linha: Convênio (464), Aditamento (412), Termo de encerramento (323), outros (Acordo de Cooperação, Rerratificação, Protocolo de Intenções etc., 80). 1.279 linhas, 723 números distintos.
- Aditamento e encerramento trazem valor como "De X Para Y".
- Texto sujo: espaços no meio de números ("R $ 1 . 6 5 4"), vírgula no lugar de ponto, valor em US$, várias conveniadas na mesma célula. 56 células de valor ficam ambíguas; 7 valores de patrocínio saem embaralhados (precisam de extração por posição).
- Patrocínios de abr–jul/2026 vêm com fonte sem mapa de caracteres (`(cid:NN)`); decodifica com `chr(NN)`.

Scripts do levantamento (descartáveis, só referência): `/tmp/itaipu-fontes/scripts/` no Mac.

## O que a tela mostra

1. **Painel da Itaipu** (página de entrada do menu "Itaipu Binacional"):
   - Totais por ano: convênios (valor Itaipu) e patrocínios.
   - Para onde vai o dinheiro dos convênios: município do PR, Estado do PR, **fora do Paraná**, entidade sem local identificado.
   - Maiores convênios e maiores beneficiários (somados pelo nome normalizado do conveniado).
2. **Mapa**: círculo por município do PR, tamanho pelo valor dos convênios. Clique abre o painel do município: convênios e patrocínios daquele município, cada um com link para o PDF e a página, e as obras paralisadas do TCE-PR no município que citam a Itaipu (link para o mapa de apontamentos).
3. **Lista** com filtros: tipo (convênio/patrocínio), ano, destino, município, busca no texto.
4. **Detalhe do instrumento**: linha do tempo das publicações (original, aditamentos, encerramento), cada uma com o texto como veio, o valor lido e o link do PDF.
5. "Sobre os dados": de onde vem, quando foi a última coleta, o que não foi possível ler.

## Regras de tratamento

**Unidade**: o **instrumento** (número do convênio ou do termo de patrocínio). Cada linha de PDF vira uma **publicação** do instrumento, guardada como veio e nunca apagada. Quando a célula traz dois números, a chave é o primeiro e o segundo fica registrado.

**Valor do instrumento** (o que soma nos totais):
- Formato novo (nov/2022 em diante): **valor Itaipu**. Se houve aditamento ou encerramento com "De/Para" no valor Itaipu, vale o "Para" mais recente; a tela mostra o original e o atual.
- Formato antigo (até out/2022): só existe o **valor total**. Soma junto, mas a tela marca "valor total (relatório antigo não separa a parte da Itaipu)".
- Célula ambígua: fica sem número, com o texto bruto e um alerta. Os totais dizem quantos instrumentos ficaram sem valor legível. Nunca chutar.
- Linhas que não são convênio nem patrocínio (Acordo de Cooperação, Protocolo etc.) aparecem na lista e no detalhe, mas não somam valor.
- Ano = ano do relatório em que o instrumento apareceu pela primeira vez como Convênio/Patrocínio.

**Destino (onde o dinheiro vai)**, nesta ordem, sempre com a evidência mostrada (lugar + trecho), como na marcação da Itaipu nos apontamentos:
1. Conveniado "Município de X" / "Prefeitura": X. Se X não é do PR (Belém, Mundo Novo, Ponta Porã…) ou o texto cita outra UF: **fora do Paraná**.
2. Conveniado é o Estado do PR, secretaria ou autarquia estadual: **Estado do PR** (sem ponto no mapa, a não ser que o objeto cite um único município).
3. Exatamente um município do PR no conveniado, depois no objeto: esse município.
4. Tabela **Entidade → município** mantida no admin (ex.: FPTI/Itaipu Parquetec, Fundação de Saúde Itaiguapy → Foz do Iguaçu). Semeada com as entidades mais frequentes; cada entrada registra quem incluiu e quando.
5. Mais de um município ou nenhum: **sem local identificado** (entra nos totais, fica fora do mapa).

Nomes ambíguos (Palmas, Rondon, Ivaí, Araucária, Fênix, Sertaneja, Planalto, Floresta…) só valem como "Município de X" ou "X/PR". Nome contido em outro maior que também casou é descartado (Santa Terezinha de Itaipu não gera "Itaipu"). Mesma normalização de nomes do app `obras`.

Resultado medido no histórico (723 convênios): 246 prefeituras, 50 + 30 pelo nome no conveniado/objeto, 3 com mais de um município, 394 sem local antes da tabela de entidades (107 delas são FPTI/Parquetec, 15 Itaiguapy). Patrocínios: 45% com município.

## Coleta (`sync_itaipu`)

- Roda no **Mac** (a nuvem não alcança o site), no mesmo padrão das outras coletas: registro de coleta, tudo baixado antes de gravar, gravação numa transação, aborta se a lista de PDFs encolher mais de 30%, nunca apaga.
- Guarda cada PDF baixado com URL, data e hash; só reprocessa PDF novo ou com hash diferente (se um mês publicado mudar, a mudança vira publicação nova e alerta).
- Proposta: entra no agendamento das 03h15 depois de o usuário ver a primeira carga.
- Dependência nova: `pdfplumber` (puro Python, roda no Windows).

## Fora do protótipo (por ora)

Doações, licitações (o site não publica valor nem vencedor), viagens, pessoal e salários, orçamento (PDF escaneado), tarifa (não há dado), royalties (estão na ANEEL), cadastro de respostas a pedidos de informação. **Viagens** é a próxima candidata: extratos mensais com texto legível e totais por ano.

## Anti-objetivos

- Número sem fonte: todo valor na tela leva ao PDF e à página de onde saiu.
- Somar em dobro: aditamento nunca soma como dinheiro novo.
- Local inventado: na dúvida, "sem local identificado".
- Tom de denúncia: rótulos descritivos ("destino fora do Paraná"), sem adjetivo.

## Deixado para quem implementa

Nomes de modelos e campos; leiaute dentro do visual atual (cotton-ui, MapLibre); como dividir os templates; testes com trechos reais dos PDFs como fixtures.
