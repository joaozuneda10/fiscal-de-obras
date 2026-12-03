# Fiscal de Obras

Mapa das obras federais no Paraná: onde há obras **paradas**, **atrasadas** ou **sem início**, separando as executadas por órgão federal das executadas por prefeitura ou estado com recurso federal (convênio ou repasse). Protótipo de uso interno, com identidade visual neutra.

- Fonte: [Obrasgov.br](https://www.gov.br/obrasgov/pt-br) (MGI), pela API pública `api-publica.obrasgov.gestao.gov.br/obras/`.
- Stack: Django 6, SQLite, [django-cotton](https://github.com/wrabit/django-cotton) 2.9 e [django-cotton-ui](https://github.com/wrabit/django-cotton-ui) 0.3.4 (Tailwind CSS 4 e Alpine.js 3), htmx 2 e MapLibre GL JS 6.18 (fundo vetorial do OpenFreeMap, sem chave). Os JS de terceiros ficam em `obras/static/obras/vendor/`, sem CDN.
- A tela nunca consulta a API na hora: lê a cópia local, atualizada pelo comando de sincronização.

## Rodar

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows (Linux/macOS: source .venv/bin/activate)
pip install -r requirements.txt
python manage.py migrate
python manage.py carregar_municipios
python manage.py sync_obras      # ~3 minutos; baixa as ~6.800 obras do PR
python manage.py sync_gastos     # opcional; precisa da PORTAL_TRANSPARENCIA_API_KEY (primeira carga ~1h30)
python manage.py runserver
```

Abra http://127.0.0.1:8000/. O fundo do mapa (ruas e nomes, do OpenFreeMap) precisa de internet. Sem internet, a malha dos municípios, os pontos, os indicadores e a lista continuam funcionando.

### Atualização diária

Agende `python manage.py sync_obras` uma vez por dia, e `python manage.py sync_gastos` logo depois. No Windows, pelo Agendador de Tarefas, com o programa `C:\caminho\fiscal-de-obras\.venv\Scripts\python.exe`, os argumentos `manage.py sync_obras` e a pasta do projeto em "Iniciar em". Se a sincronização falhar, os dados anteriores continuam valendo e a falha fica registrada em "Sobre os dados".

### Testes

```bash
python manage.py test
```

### CSS (só para quem muda o visual)

O CSS compilado (`obras/static/obras/css/app.css`) fica no repositório, então **rodar o site não precisa de Node**. Para mudar classes ou cores:

```bash
npm install
npm run css          # compila assets/app.css (Tailwind 4) para obras/static/obras/css/app.css
npm run css:watch    # recompila a cada mudança, durante o desenvolvimento
npm run vendor       # recopia Alpine, htmx, MapLibre e os ícones Lucide para o projeto
python manage.py cotton_ui_sources -o assets/cotton-ui.sources.css   # depois de atualizar o django-cotton-ui
```

Commite o `app.css` gerado junto com a mudança. O Tailwind só gera as classes que encontra nos templates, então classe montada por concatenação de texto não funciona.

## Como a sincronização protege o dado

1. A sincronização é registrada antes de começar. Se falhar, o registro fica com o erro.
2. Tudo é baixado antes de gravar. Uma página que não vem depois de 4 tentativas aborta a sincronização.
3. Se o total baixado ficar mais de 0,5% abaixo do total informado pela fonte, aborta. Diferenças menores viram aviso visível em "Sobre os dados".
4. A gravação é uma transação única: ou o retrato novo entra inteiro, ou o anterior continua valendo.
5. Cada obra guarda o registro bruto da fonte (`dados_fonte`) e a sincronização que a gravou.
6. Mudanças em situação, categoria, execução física, valor, prazo e município viram histórico (`ObraHistorico`), visível no detalhe da obra.
7. Obra que some da fonte é marcada (`ativa_na_fonte = False`), nunca apagada.
8. Duas sincronizações não rodam ao mesmo tempo.

## Regras de tratamento

Levantadas no teste com as 6.798 obras do PR em 28/11/2026. Cada correção deixa um alerta na obra, mostrado no detalhe.

**Situação (categoria do mapa)**, decidida em 28/11/2026:

| Categoria | Regra |
|---|---|
| Parada | Situação na fonte "Paralisada" ou "Inacabada" |
| Atrasada | "Em execução" com prazo final previsto vencido |
| Sem início | "Cadastrada" com prazo final previsto vencido (categoria própria, não somada às paradas) |
| Em execução no prazo, Cadastrada no prazo, Concluída, Cancelada | Demais casos |

Dias de atraso = data da sincronização menos o prazo final previsto, só para as três primeiras categorias.

**Filtro padrão das telas**, mudado em 28/11/2026 (auditoria de UI/UX, aprovada pelo usuário): o mapa e a lista abrem só com **paradas e atrasadas**. "Sem início" saiu do padrão porque pode ser cadastro desatualizado; fica a um clique (opção "Com sem início" no filtro de situação ou no indicador "Sem início (a confirmar)"). Antes o padrão somava as três categorias. A regra está em `obras/filtros.py` (`PADRAO`).

**Quem executa: órgão federal x prefeitura ou estado** (convênio ou repasse)

- Sistemas de transferência (Transferegov.br, SISMOB, SIMEC-FNDE, SIMEC-MCID): prefeitura ou estado.
- Demais sistemas (CIPI, SUPRA, OPUS): decide o executor. Município, fundo municipal, consórcio, estado ou entidade estadual é prefeitura ou estado; órgão federal é execução direta. O repassador não decide, porque no CIPI ele aparece também quando o executor é federal.

**Correções do dado da fonte**

- Coordenada lida do campo WKT `pin`: os campos `latitude`/`longitude` vêm quebrados em ~770 registros.
- SIMEC-FNDE: 1.227 escolas e creches vêm no mesmo ponto no centro de Curitiba e com a geometria marcada como Curitiba. O município é tirado do fim do nome da obra ("Escola X - Cambira - PR") e a obra vai para o centro desse município. Sem município no nome, a obra fica fora do mapa e sem município (cerca de 410 obras), em vez de inflar Curitiba.
- Coordenada fora do Paraná ou ausente: centro do município da obra; sem município, a obra fica fora do mapa. "Fora do Paraná" é fora do desenho dos 399 municípios (malha do IBGE), com tolerância de cerca de 500 m na divisa e na costa, porque a malha é simplificada. Obra com município que cai além disso vai para o centro do município (fica aproximada, não some). Até 29/11/2026 o teste era um retângulo em volta do estado, que deixava passar pontos na Argentina, no Paraguai, em SC e em SP.
- Prazo anterior a 1990 (há prazos em 1900): sem cálculo de atraso.
- Valor previsto abaixo de R$ 1 (o SIMEC-FNDE informa R$ 0,01): não informado.

**Limites conhecidos**

- Contratos e pagamentos quase não vêm no Obrasgov.br; empenhado, liquidado e pago vêm do Portal da Transparência (abaixo).
- Obras lineares (rodovias do DNIT, por exemplo) costumam vir com o ponto da sede regional, não do trecho.
- "Sem início" pode ser obra que não saiu do papel ou cadastro desatualizado pelo órgão; a tela diz isso.

## Gastos (Portal da Transparência)

`sync_gastos` roda depois do `sync_obras`, em comando separado: se o Portal cair, as obras continuam valendo. A chave gratuita do Portal vai na variável `PORTAL_TRANSPARENCIA_API_KEY`.

1. Baixa do Obrasgov.br os empenhos ligados a cada obra (UG e número da nota). Em 29/11/2026, 2.164 das 6.798 obras do PR tinham empenho (3.646 notas). Obra sem empenho aparece como "o Obrasgov.br não registra empenho", nunca como gasto zero.
2. Busca cada nota no Portal (`/despesas/documentos/{UG+gestão+número}`). O Obrasgov.br não informa a gestão: tenta 00001 e, se não achar, descobre a gestão própria da UG (DNIT 39252, FNDE 15253, UFPR 15232...) e guarda em `UnidadeGestora`. A nota é consultada uma vez; a não encontrada é tentada de novo depois de 7 dias.
3. Pago só para obras **paradas, atrasadas e sem início** (paradas e atrasadas em 29/11/2026, pelo volume de consultas; sem início entrou em 30/11/2026, para o indício de cadastro desatualizado): soma, em cada liquidação e pagamento da nota, a parte deste empenho (`empenhos-impactados`). Pago inclui restos a pagar.

O liquidado é guardado, mas não aparece na tela: na liquidação de restos a pagar o Portal devolve valor zero para o empenho, e o total sairia menor que o pago. O empenhado é o valor original da nota; reforços e anulações são documentos à parte no Portal e não entram (o Obrasgov.br às vezes já traz o valor atualizado, daí parte das divergências: 455 de 3.616 notas em 29/11/2026).

Regras de integridade:

- O valor do Obrasgov.br e o do Portal ficam lado a lado; nenhum sobrescreve o outro. Diferença acima de R$ 1 vira alerta na obra.
- Cada nota é gravada só depois da consulta completa. Uma queda no meio deixa as já consultadas gravadas e as outras como estavam.
- Empenhado acima do valor previsto vira alerta "Empenho acima do previsto: verificar" (era "mais caro que o previsto" até 30/11/2026). É indício, não conclusão: o previsto é informado pelo órgão e pode estar desatualizado.
- A chamada respeita o limite por minuto do Portal (uma a cada 0,7 s; espera 1 minuto se receber 429).

## Confiabilidade dos números na tela

Decidido em 30/11/2026, para a apresentação a quem não conhece as fontes:

- **Selo em cada número** (`<c-selo>`), com fonte e data. "Portal da Transparência · conferível" para empenhado e pago (cada nota tem link para o Portal). "Obrasgov.br · informado pelo órgão" para situação, prazos, execução física e valor previsto. "Parte informada pelo órgão" quando a obra tem nota não achada no Portal. A data do selo é a mais antiga entre as consultas, para nunca parecer mais nova do que é.
- **Alertas como indício**: os títulos terminam em "verificar" e o texto diz que o previsto pode estar desatualizado.
- **Cobertura dos gastos** no mapa e na lista ("gastos disponíveis para N de M obras mostradas"), calculada sobre o recorte filtrado, para que a falta de alerta não seja lida como obra em ordem.
- "Sobre os dados" explica os selos e as lacunas (cobertura, liquidado).

## Indícios para verificar

Decididos em 30/11/2026. Cada indício cruza duas informações que deveriam andar juntas, e a tela mostra os dois números, com a fonte de cada um. São indícios ("verificar"), não conclusões. Regras em `obras/indicios.py`, calculadas na hora a partir do que já está gravado (cerca de 70 ms para todas as obras), então nunca ficam defasadas em relação ao resto da tela.

| Indício | Regra | Em 30/11/2026 |
|---|---|---|
| Cadastro possivelmente desatualizado | Obra "sem início" (Cadastrada com prazo vencido) em que o próprio órgão informa execução física acima de 0%, ou que já tem pagamento no Portal | 85 pela execução informada (52 do IFPR, 46 delas com 100%); o número com o pago está no PR |
| Pago à frente da execução | Pago (Portal) sobre o maior entre previsto e empenhado passa a execução física informada em 50 pontos ou mais. Só com o pago de todas as notas consultado e com execução informada | 18 das 155 paradas e atrasadas com pago completo (30 com 30 pontos; 9 com 70) |

Decisões e porquês:

- A proposta inicial marcava também a "sem início" com início previsto vencido há mais de um ano. Pegava 1.989 das 2.011, ou seja, não distinguia nada. O usuário trocou pela execução informada (30/11/2026).
- Para ter o pago das "sem início", o `sync_gastos` passou a consultar o pagamento também dessas obras (só as que têm empenho: 156 obras, 680 notas). Isso aumenta a carga diária do Portal.
- A base do percentual pago é o maior entre previsto e empenhado: previsto desatualizado (menor que o empenhado) não infla o indício.
- Em obra de prefeitura ou estado, o pago é o repasse federal para a conta do convênio, não o pagamento à empresa. A tela diz isso (12 das 18 obras de 30/11/2026 são desse tipo).
- O inverso (execução muito à frente do pago) não virou indício: em 30/11/2026, eram 10 obras, quase todas com pago zero, o que indica nota não ligada à obra, e não problema na obra.
- Com um indício escolhido no filtro, a situação padrão passa a ser "todas", porque o cadastro desatualizado só existe nas "sem início", que o padrão esconde.

## Casos verificados

Decidido em 30/11/2026: obra conferida à mão (Portal, Transferegov.br, notícia, foto) é registrada no admin do Django (`/admin/`, modelo `CasoVerificado`). É o único cadastro manual do sistema e fica separado da obra, que é cópia da fonte, então a sincronização nunca o apaga. Cada registro guarda data, quem conferiu, resultado (indício confirmado, explicado ou inconclusivo), o que foi conferido e os links das provas. O histórico do admin guarda quem criou ou mudou cada registro. A tela mostra a verificação mais recente no detalhe, no balão e na lista, e o filtro "Caso verificado" em "Mais filtros".

Para entrar no admin, crie um usuário uma vez: `python manage.py createsuperuser`. Logado, o detalhe da obra mostra o link "Registrar verificação desta obra". As obras não aparecem no admin, de propósito.

## Apontamentos do TCE-PR e do TCU (mapa separado)

Página `/apontamentos/` (menu "Tribunais de contas"), separada das obras do Obrasgov.br: nada é
pareado com elas. Mostra só apontamentos com ponta federal, que podem virar requerimento de
informação (art. 50, §2º da CF), cada um com o link da fonte. Desenho em
`docs/superpowers/specs/2026-12-02-mapa-apontamentos-design.md`.

- `python manage.py sync_tcepr`: obras paralisadas declaradas ao PIT com recurso federal
  (~188). Primeira rodada ~25 min (2,5 s entre consultas); depois só relê fichas com mais de 7 dias.
- `python manage.py sync_tcu`: empresas e entidades do PR (só CNPJ) inidôneas ou com contas
  julgadas irregulares. Pessoas físicas (CPF) não são gravadas.
- As duas rodam no Mac (a nuvem não alcança PIT nem TCU). Ainda **não** estão na coleta das 03h15.
- Item que sai da fonte fica marcado com a data, nunca apagado; queda de mais de 30% numa rodada
  aborta sem gravar nada.
- O ponto fica na sede do município (o PIT não informa o local da obra). "Cita a Itaipu" é
  busca no texto da obra e do convênio (nomes de municípios com "Itaipu" não contam).

## Itaipu Binacional: convênios e patrocínios

Telas em `/itaipu/` (painel, mapa e lista), no menu "Itaipu Binacional". Fonte: os PDFs mensais que a própria Itaipu publica em [www.itaipu.gov.br/institucional/transparencia](https://www.itaipu.gov.br/institucional/transparencia): convênios desde nov/2019 e patrocínios desde out/2019. Não há API nem planilha. Desenho em `docs/superpowers/specs/2026-12-02-portal-itaipu-design.md`.

```bash
python manage.py semear_entidades_itaipu   # uma vez: locais das entidades mais frequentes (editáveis no admin)
python manage.py sync_itaipu               # rodar no Mac: a nuvem não alcança o site da Itaipu (~3 min na primeira vez)
```

- **Como a coleta protege o dado:** registra a coleta antes, baixa e lê tudo antes de gravar, grava numa transação, aborta se a lista de PDFs encolher mais de 30%. Cada PDF fica guardado em `dados/itaipu/` (fora do git) com o hash no nome. Se o site trocar o conteúdo de um PDF, a versão anterior fica inativa, não é apagada.
- **Unidade:** o instrumento (número do convênio ou do termo de patrocínio). Cada linha de PDF é uma publicação guardada como veio; os instrumentos são refeitos a cada coleta.
- **Valor que soma:** convênio original e termo de patrocínio. Aditamento troca o valor pelo "Para" mais recente e nunca soma como dinheiro novo; termo de encerramento com valor simples vira o valor final. Célula ambígua fica sem número, com alerta. Acordo de cooperação, protocolo de intenções e aditamento cujo original é anterior a nov/2019 aparecem, mas não somam.
- **Valor total x parte da Itaipu (regra de 03/12/2026):** até out/2022 os relatórios de convênios só trazem o valor total (com a contrapartida); de nov/2022 em diante trazem também a parte da Itaipu e a contrapartida. Somas, comparação entre anos, destinos, mapa e rankings usam o **valor total**, que existe nos dois formatos. A parte da Itaipu aparece à parte (segunda barra da série por ano e no detalhe), só para convênios do formato novo, e nunca se soma ao total. Se um aditamento informa só a parte da Itaipu sem o total, ou o PDF não traz o total, o valor total fica sem número, com alerta, até um De/Para do total: nunca é deduzido. Antes desta regra, os anos até 2022 eram comparados pelo total e os seguintes pela parte da Itaipu.
- **Destino:** os PDFs não trazem município nem CNPJ. Ordem: tabela de entidades do admin; prefeitura ("Município de X", aceita grafia aproximada); outro estado, "município de X" fora do PR ou obra para a COP 30 = fora do Paraná; órgão estadual = Estado do Paraná; um único município do PR no nome do beneficiário ou no objeto; senão, sem local identificado. A tela mostra a regra e o trecho.
- **Ligação com os apontamentos:** o painel do município no mapa lista as obras paralisadas do TCE-PR ali que citam a Itaipu.

Primeira coleta real (02/12/2026, no Mac): 162 PDFs, 723 convênios e 1.386 patrocínios.

## Visual neutro (django-cotton-ui)

- Trocado do saep-ds para django-cotton + django-cotton-ui em 29/11/2026, a pedido do usuário. A versão com o saep-ds está no PR #1.
- `templates/base.html`: esqueleto das telas (menu lateral com o espaço pontilhado do logotipo, barra superior, cabeçalho). `templates/cotton/`: componentes do projeto (`<c-kpi>`, `<c-cartao>`, `<c-badge-categoria>`, `<c-campo-select>`, `<c-icone>`). Os do kit são usados como `<c-ui.card>`, `<c-ui.badge>`, `<c-ui.button>`, `<c-ui.table>`, `<c-ui.alert>`, `<c-ui.navlist>`.
- `assets/app.css`: paleta neutra (o "ink" do kit trocado de zinco para ardósia, sem modo escuro) e as cores das situações (`--color-cat-*`). Para adotar a identidade do cliente, troque `--color-accent` e a paleta `ink` ali e recompile.
- `FISCAL_NOME_PROJETO` (variável de ambiente) substitui o espaço pontilhado do logotipo por um nome.
- Modo apresentação (botão no mapa): esconde o menu lateral e mostra o espaço do logotipo na barra superior.
- Caixas de seleção dos filtros: componente próprio (`<c-campo-select>` com `obras/static/obras/js/campos.js`, em Alpine), no visual do kit, com busca nas listas longas (municípios, órgãos). O kit não tem uma seleção simples que guarde valor e rótulo e avise o HTMX da troca. O `<select>` nativo fica por baixo e guarda o valor; sem JavaScript, ele aparece e funciona sozinho.
- Ícones: [Lucide](https://lucide.dev) (licença ISC), copiados para `obras/templates/icones/`.
- O django-cotton-ui ainda não chegou à versão 1: ao atualizar, confira as telas, porque pode haver mudança incompatível. A versão está fixada em `requirements.txt`.
