# Mapa de apontamentos do TCE-PR e do TCU (desenho curto)

Data: 02/12/2026. Pedido por João Marcos.

## Por quê

O gabinete de um deputado federal precisa achar rápido, por município do Paraná, apontamentos
dos tribunais de contas que possam virar **requerimento de informação** (art. 50, §2º da CF).
O requerimento só pode ser dirigido a ministro de Estado e órgãos ligados à Presidência, então
um apontamento só conta se tiver uma ponta federal a quem perguntar.

O PR #7 (pareamento obra a obra com o Obrasgov.br) foi abandonado por confundir as telas sem
ganho. Este mapa é **separado** e não tenta casar nada com as obras do mapa principal.

## Objetivos

- Página nova "Apontamentos" no menu, com mapa (MapLibre) e lista.
- Um marcador por município, com a contagem; ao clicar, a lista dos apontamentos dali.
- Cada apontamento mostra o que o tribunal registrou e **o link da fonte**. Nada mais.

## Recorte (decidido em 02/12/2026)

1. **TCE-PR**: obras paralisadas declaradas ao PIT com recurso federal (188 em 30/11/2026).
   Marcar à parte as que citam a Itaipu no concedente (o PIT classifica a Itaipu como "Federal").
2. **TCU**: CNPJs do Paraná nas listas públicas de responsáveis (contas julgadas irregulares,
   inidôneos, inabilitados), situados pelo município que a própria lista informa.
3. Fora: paralisadas só com recurso municipal ou estadual (sem destinatário federal).

## Não objetivos

- Nada de pareamento com as obras do Obrasgov.br, nem botões de tribunal nas telas de obras.
- Nada de rascunho de requerimento (decidido: só apontamento + link da fonte).
- Sem admin de conferência.

## Restrições

- A nuvem não alcança PIT nem TCU: as coletas rodam no Mac do usuário, como o sync_gastos.
- O PIT não traz coordenada da obra: ponto na sede do município (tabela Municipio).
- PIT aceita ~1 consulta a cada 1,5 s; o código do PR #7 já respeita isso.
- Dado do PIT é declaratório (o município informa); a tela diz isso.
- Base: branch do PR #8 (MapLibre). O ideal é mesclar o PR #8 antes deste.

## Abordagens consideradas

1. **Página nova no mesmo sistema** (escolhida): mapa e lista próprios, coleta diária no Mac.
2. Página avulsa com dados embutidos: mais rápida, mas sem atualização e fora do sistema.
3. Camada no mapa de obras: descartada, repete a confusão do PR #7.

## Desenho

- Modelos: `ObraTCEPR` e `SincronizacaoTCEPR` do PR #7 (sem `VinculoTCEPR`); novo
  `ResponsavelTCU` (CNPJ, nome, lista, processo/acórdão, município, link) com a mesma regra:
  cópia da fonte, nunca apagada, marcada com a data quando sai da lista.
- Comandos: `sync_tcepr` (do PR #7, sem gerar pares) e `sync_tcu` (novo). Podem entrar na
  coleta das 03h15 depois que o usuário aprovar.
- Tela `/apontamentos/`: mapa com marcadores por município (cor por fonte: TCE-PR, TCU, ambos),
  filtro por fonte e "só Itaipu", lista lateral do município clicado; `/apontamentos/lista/`
  com tabela e o mesmo filtro.

## Escolhas minhas (corrija se discordar)

- **TCU só com CNPJ**: as listas também trazem pessoas físicas (CPF, ex-prefeitos etc.).
  Mostrar pessoas no mapa expõe dado pessoal sem ganho para o requerimento, que pergunta sobre
  repasses a entidades. Fica fora.
- Município do TCU vem do endereço da própria lista; sem município, não entra no mapa e aparece
  só na lista, marcado "sem município".
- O formato exato da resposta do TCU ainda não foi visto (a nuvem não alcança): o primeiro passo
  da construção é capturar uma amostra pelo Mac.
