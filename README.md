# Fiscal de Obras

Mapa das obras federais no Paraná: onde há obras **paradas**, **atrasadas** ou **sem início**, separando as executadas por órgão federal das executadas por prefeitura ou estado com recurso federal (convênio ou repasse). Protótipo de uso interno, com identidade visual neutra.

- Fonte: [Obrasgov.br](https://www.gov.br/obrasgov/pt-br) (MGI), pela API pública `api-publica.obrasgov.gestao.gov.br/obras/`.
- Stack: Django 6, SQLite, [saep-ds](https://github.com/joaorighetto/saep-ds) v0.4.1 (com htmx 2), Leaflet 1.9.4 e Leaflet.markercluster 1.5.3 guardados em `obras/static/obras/vendor/`.
- A tela nunca consulta a API na hora: lê a cópia local, atualizada pelo comando de sincronização.

## Rodar

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows (Linux/macOS: source .venv/bin/activate)
pip install -r requirements.txt
python manage.py migrate
python manage.py carregar_municipios
python manage.py sync_obras      # ~3 minutos; baixa as ~6.800 obras do PR
python manage.py runserver
```

Abra http://127.0.0.1:8000/. O fundo do mapa (OpenStreetMap) precisa de internet. Sem internet, a malha dos municípios, os pontos, os indicadores e a lista continuam funcionando.

### Atualização diária

Agende `python manage.py sync_obras` uma vez por dia. No Windows, pelo Agendador de Tarefas, com o programa `C:\caminho\fiscal-de-obras\.venv\Scripts\python.exe`, os argumentos `manage.py sync_obras` e a pasta do projeto em "Iniciar em". Se a sincronização falhar, os dados anteriores continuam valendo e a falha fica registrada em "Sobre os dados".

### Testes

```bash
python manage.py test obras
python ../saep-ds/scripts/lint_literals.py obras/static/obras/css/neutro.css
```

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

- Contratos e pagamentos quase não vêm no Obrasgov.br: "mais caro que o previsto" e as fases do recurso (empenhado, liquidado, pago) dependem do Portal da Transparência (`PORTAL_TRANSPARENCIA_API_KEY`), ainda não integrado.
- Obras lineares (rodovias do DNIT, por exemplo) costumam vir com o ponto da sede regional, não do trecho.
- "Sem início" pode ser obra que não saiu do papel ou cadastro desatualizado pelo órgão; a tela diz isso.

## Identidade neutra sobre o saep-ds

- `templates/saep_ds/`: sobrescreve `base.html`, `components/sidebar.html` e `components/topbar.html` do DS v0.4.1 para tirar o nome, o logotipo e o favicon do SAEP. Ao atualizar o DS, compare esses três arquivos com os originais.
- `obras/static/obras/css/marca-neutra.css`: troca a cor da marca SAEP por cinza-ardósia. É a única exceção à regra de tokens; para adotar a identidade do cliente, troque só esse arquivo.
- `FISCAL_NOME_PROJETO` (variável de ambiente) substitui o espaço pontilhado do logotipo por um nome.
- Leaflet e Leaflet.markercluster são as únicas dependências JS fora do DS: o mapa não tem equivalente no design system.
- Modo apresentação (botão no mapa): esconde a barra lateral e mostra o espaço do logotipo na barra superior.
- Proposta para o DS (não feita aqui): um bloco ou parâmetro de marca (`SAEP_DS["BRAND"]` com nome, logotipo e favicon) evitaria sobrescrever `base.html`, `sidebar.html` e `topbar.html` em cada projeto neutro.
