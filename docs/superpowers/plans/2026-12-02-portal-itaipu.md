# Portal de gastos da Itaipu: plano de implementação

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** App `itaipu` com coleta dos PDFs mensais de convênios e patrocínios da Itaipu e telas de painel, mapa, lista e detalhe.

**Architecture:** A coleta guarda cada PDF (URL + hash) e cada linha de tabela como `Publicacao` imutável; os `Instrumento`s (convênio ou patrocínio, pelo número) são recalculados inteiros a partir das publicações ativas a cada coleta, dentro da mesma transação. Leitura de PDF, leitura de valor e classificação de destino são funções puras testadas com trechos reais. As telas seguem o padrão do app `apontamentos` (consultas.py + views + cotton + MapLibre).

**Tech Stack:** Django 6, SQLite, pdfplumber 0.11.11 (nova dependência), django-cotton/cotton-ui, MapLibre GL.

**Spec:** `docs/superpowers/specs/2026-12-02-portal-itaipu-design.md`

## Global Constraints

- Todo valor na tela leva ao PDF de origem (URL + página).
- Aditamento/encerramento nunca soma como dinheiro novo; vale o "Para" mais recente do valor Itaipu.
- Formato antigo (até out/2022): soma o valor total e marca "valor total (relatório antigo não separa a parte da Itaipu)".
- Célula ambígua: sem número, texto bruto guardado, alerta; totais contam "sem valor legível".
- Só Convênio (e Termo de compromisso) e Termo de Patrocínio somam; Acordo de Cooperação, Protocolo etc. só aparecem.
- Nada é apagado: PDF com hash novo desativa as publicações do anterior (`ativa=False`) e grava as novas.
- Destino: `municipio_pr`, `estado_pr`, `fora_pr`, `sem_local`, sempre com evidência (onde, trecho, regra).
- Coleta aborta se a lista de PDFs encolher mais de 30% (`QUEDA_MAXIMA = 0.3`, mesma regra dos apontamentos).
- Rótulos descritivos, sem adjetivo ("Destino fora do Paraná").
- Site da Itaipu só é alcançável do Mac: testes usam amostras em `itaipu/tests/amostras/`.

## Review Focus

- Mesmo número de convênio publicado em dois PDFs (republicação dez/2019 e fev–mar/2020): conta uma vez.
- Célula com dois números ("4500… / 4500…") e dois conveniados: chave = primeiro número; não cria dois instrumentos.
- Aditamento cujo instrumento original é anterior a nov/2019 (não está em nenhum PDF): o instrumento existe com valor só do "Para", marcado "original fora do período publicado", e não soma no ano (ano desconhecido).
- PDF re-publicado com outro conteúdo no mesmo mês: as linhas antigas saem (inativas), não duplicam.
- Município fora do PR com mesmo nome de um do PR ("Município de Mundo Novo" é MS; "Bela Vista" etc.): se o texto cita outra UF, `fora_pr`.

---

## Arquivos

```
itaipu/
  models.py          Coleta, Arquivo, Publicacao, Instrumento, EntidadeLocal
  sync/valores.py    ler_valor(texto) -> Valor
  sync/pdf.py        linhas_convenios(pdf_bytes), linhas_patrocinios(pdf_bytes)
  sync/destino.py    classificar(beneficiario, objeto, municipios, entidades) -> Destino
  sync/fonte.py      listar_pdfs(html) -> list[PdfFonte]; baixar(url) -> bytes
  sync/coleta.py     sincronizar_itaipu(); consolidar(coleta)
  management/commands/sync_itaipu.py
  consultas.py  views.py  urls.py  admin.py
  templates/itaipu/  painel.html mapa.html lista.html detalhe.html _municipio.html _instrumento.html _filtros.html _coletas.html
  tests/  amostras/  test_valores.py test_pdf.py test_destino.py test_coleta.py test_telas.py
obras/static/obras/js/itaipu.js
obras/menu.py, config/settings.py, config/urls.py, requirements.txt, README.md
```

### Task 1: Modelos, app e admin

**Files:** Create `itaipu/{__init__,apps,models,admin}.py`, migration. Modify `config/settings.py` (INSTALLED_APPS, `ITAIPU_PDF_DIR = BASE_DIR / "dados" / "itaipu"`), `.gitignore` (`dados/`), `requirements.txt` (`pdfplumber==0.11.11`).

**Produces:**
- `Conjunto(TextChoices)`: `convenio`, `patrocinio`.
- `Destino(TextChoices)`: `municipio_pr` "Município do PR", `estado_pr` "Estado do Paraná", `fora_pr` "Fora do Paraná", `sem_local` "Sem local identificado".
- `Coleta`: igual a `apontamentos.Coleta` sem `fonte`.
- `Arquivo`: `conjunto`, `url` (max 400), `ano`, `mes`, `sha256` (64), `caminho` (relativo a ITAIPU_PDF_DIR), `ativo`, `coleta` FK PROTECT, `baixado_em`. Unique (`url`, `sha256`).
- `Publicacao`: `arquivo` FK PROTECT, `pagina`, `linha`, `tipo` (texto da fonte), `categoria` (`original`/`aditamento`/`encerramento`/`outro`), `numero`, `numeros_extra` (JSON list), `objeto`, `beneficiario`, `prazo`, `autorizacao`, `campos` (JSON: célula → texto bruto), `valores` (JSON: coluna → {status, valor, de, para} com Decimal como str), `ativa`. Unique (`arquivo`, `pagina`, `linha`).
- `Instrumento`: `conjunto`, `numero`, `tipo` (do original), `soma` (bool), `objeto`, `beneficiario`, `beneficiario_normalizado` (index), `ano`, `mes` (null quando só há aditamento), `valor_original`, `valor_atual` (Decimal 16,2 null), `base_valor` (`itaipu`/`total`/""), `valor_legivel` (bool), `alertas` (JSON list de str), `destino`, `municipio` FK `obras.Municipio` null PROTECT, `evidencia` (JSON {onde, trecho, regra}), `primeira_publicacao` FK Publicacao, `atualizado_em`. Unique (`conjunto`, `numero`).
- `EntidadeLocal`: `nome_normalizado` unique, `nome_exibicao`, `destino`, `municipio` FK null, `observacao`, `incluido_por` (CharField), `incluido_em` auto.
- Admin: Coleta, Arquivo, Publicacao, Instrumento só consulta (como apontamentos); EntidadeLocal editável, `incluido_por` preenchido com `request.user.get_username()` no `save_model`.

- [ ] Escrever `itaipu/tests/test_modelos.py::test_entidade_local_registra_quem_incluiu` (POST no admin com superusuário; `incluido_por == "admin"`).
- [ ] Rodar: `python manage.py test itaipu` → falha (app inexistente).
- [ ] Implementar modelos, admin, migração (`makemigrations itaipu`).
- [ ] Rodar: `python manage.py test itaipu` → passa.
- [ ] Commit "Itaipu: modelos e admin".

### Task 2: Leitura de valor

**Files:** Create `itaipu/sync/valores.py`, `itaipu/tests/test_valores.py`.

**Produces:** `Valor = NamedTuple(status: str, valor: Decimal|None, de: Decimal|None, para: Decimal|None)`; `ler_valor(texto: str) -> Valor`. Status: `valor`, `de_para`, `sem_valor` ("Não se aplica", "Sem alteração"), `vazio`, `ambiguo`.

- [ ] Testes (assertEqual no Valor):
  - `"R $ 1 . 6 5 4 . 7 0 0 , 0 0"` → valor 1654700.00
  - `"R$ 1 104 220,00"` → 1104220.00; `"R$ 6 4.764.190,00"` → 64764190.00
  - `"De R$ 90.224.970,07 Para R$ 72.775.349,98"` → de_para, de 90224970.07, para 72775349.98, valor = para
  - `"Para R$ 1.130.615,25"` (sem De) → de_para, de None, para 1130615.25
  - `"De R$ 18.559,392,94 Para R$17.278.197,98"` → ambiguo
  - `"De US$ 300,000,00 Para US$ 230.00,00"` → ambiguo (dólar nunca vira real)
  - `"R$ 1.901.545,63 + R$ 970.000,00 rendimento"` → ambiguo
  - `"S e m a l t e r ação"` → sem_valor; `""` → vazio
- [ ] Rodar → falha. Implementar: remove espaços entre dígitos/separadores, aceita só `\d{1,3}(\.\d{3})*,\d{2}`; mais de um valor fora do padrão De/Para → ambiguo.
- [ ] Rodar → passa. Commit "Itaipu: leitura de valores".

### Task 3: Leitura dos PDFs

**Files:** Create `itaipu/sync/pdf.py`, `itaipu/tests/test_pdf.py`, `itaipu/tests/amostras/*.pdf` (dos PDFs trazidos do Mac na branch `claude/itaipu-fixtures`; o script `_levantamento_itaipu/scripts/extract.py` dessa branch é a referência dos casos tratados).

**Produces:** `linhas_convenios(pdf: bytes) -> list[dict]` e `linhas_patrocinios(pdf: bytes) -> list[dict]`. Cada dict: `pagina`, `linha`, `tipo`, `numero`, `numeros_extra`, `objeto`, `beneficiario`, `prazo`, `autorizacao`, `campos` (dict cabeçalho → texto), `colunas_valor` (dict `total`/`itaipu`/`contrapartida`/`valor` → texto bruto). Lança `FormatoDesconhecido` quando nenhuma tabela tem cabeçalho reconhecível.

- [ ] Testes com as amostras: nº de linhas e campos da 1ª linha de cada amostra, conferidos contra `convenios.csv`/`patrocinios.csv` da branch de amostras (out/2026: 19 linhas, 1ª = Convênio 4500085739, COOPAVEL, Valor ITAIPU "R$ 1.901.545,63"); formato antigo (out/2022) só tem `colunas_valor["total"]`; jul/2025 com página sem cabeçalho realinhada; patrocínio abr/2026 (`(cid:NN)`) decodificado; set/2026 patrocínio 6 linhas, 1ª AMB R$ 150.000,00; célula com dois números → `numeros_extra`; texto do cabeçalho repetido em cada página não vira linha.
- [ ] Rodar → falha. Implementar com `pdfplumber.open(io.BytesIO(pdf))`, `extract_tables()`, mapeamento de cabeçalho por palavras-chave normalizadas, células "De/Para" partidas unidas, `(cid:(\d+))` → `chr`. Valor embaralhado de patrocínio (7 casos): fica no texto bruto (vira `ambiguo` na Task 2), sem extração por posição nesta versão.
- [ ] Rodar → passa. Commit "Itaipu: leitura dos PDFs".

### Task 4: Destino

**Files:** Create `itaipu/sync/destino.py`, `itaipu/tests/test_destino.py`.

**Produces:** `Local = NamedTuple(destino: str, cod_ibge: int|None, onde: str, trecho: str, regra: str)`; `classificar(beneficiario: str, objeto: str, municipios: dict[str,int], entidades: dict[str, tuple[str,int|None]]) -> Local`. `municipios` = `{nome_normalizado: cod_ibge}` (reusa `obras.sync.normalizacao.normalizar_nome`). Ordem das regras e lista de ambíguos copiadas do spec.

- [ ] Testes: "MUNICÍPIO DE IBEMA." → municipio_pr Ibema, regra "prefeitura"; "MUNICÍPIO DE BELÉM" → fora_pr; "Município de Mundo Novo - MS" → fora_pr; "ESTADO DO PARANÁ / DER" → estado_pr; "ASSOCIAÇÃO DE PAIS E AMIGOS DOS EXCEPCIONAIS DE FOZ DO IGUAÇU" → Foz, regra "nome no beneficiário"; "Fundação Araucária" → sem_local (ambíguo sem "Município de"); "MUNICÍPIO DE ARAUCÁRIA" → Araucária; beneficiário "SANTA TEREZINHA DE ITAIPU" → Santa Terezinha (não gera outro); objeto citando Ramilândia e Santa Helena → sem_local regra "mais de um município"; "FPTI-BR" com entidade cadastrada → Foz, regra "tabela de entidades"; trecho contém o nome achado.
- [ ] Rodar → falha. Implementar. Rodar → passa. Commit "Itaipu: classificação do destino".

### Task 5: Coleta e consolidação

**Files:** Create `itaipu/sync/{fonte,coleta}.py`, `itaipu/management/commands/sync_itaipu.py`, `itaipu/tests/test_coleta.py`, `itaipu/tests/amostras/transparencia.html`.

**Consumes:** Tasks 1–4. Reusa `obras.sync.servico.DadoIncompleto`, `SincronizacaoEmAndamento`, `obras.sync.cliente.ErroFonte`.

**Produces:**
- `PdfFonte = NamedTuple(conjunto, url, ano, mes)`; `listar_pdfs(html: str) -> list[PdfFonte]` (links de convênio "Relatorio-de-Convenio"/"Convenios" e patrocínio "Patrocinios-concedidos"; mês/ano pelo texto do link e, na falta, pelo nome do arquivo; mesma URL repetida conta uma vez).
- `baixar(url) -> bytes` (User-Agent de navegador, 4 tentativas, `ErroFonte`).
- `sincronizar_itaipu(baixar=baixar, html=None) -> Coleta`: abre coleta (trava como apontamentos), lista, aborta se lista < 70% da anterior, baixa só URLs cujo hash difere do `Arquivo` ativo, lê todas antes de gravar, e numa transação: grava Arquivos/Publicações novas, desativa as do arquivo substituído, chama `consolidar`, fecha a coleta. Falha → coleta com erro, nada muda.
- `consolidar(coleta) -> dict` (totais): apaga e recria `Instrumento` a partir das publicações ativas (instrumento é derivado, não fonte), na ordem (ano, mes, pagina, linha). Regras de valor do spec; `soma=True` só para tipo original Convênio/Termo de compromisso/Termo de Patrocínio; ano/mes = primeira publicação original. Alertas: "valor total (relatório antigo não separa a parte da Itaipu)", "valor ilegível no PDF", "original fora do período publicado", "publicado mais de uma vez como convênio".
- Comando `sync_itaipu` imprime totais e avisos (mesmo formato de `sync_tcu`).

- [ ] Testes (baixar falso que devolve as amostras): coleta grava N publicações e instrumentos esperados; segunda coleta igual não cria nada (`novas == 0`); PDF com hash novo desativa linhas antigas e não duplica; HTML com metade dos links → `DadoIncompleto` e banco intacto; aditamento atualiza `valor_atual` e não cria instrumento; republicação do mesmo número conta uma vez com alerta; aditamento sem original → instrumento com `ano=None`, `soma=False` e alerta; Acordo de Cooperação → `soma=False`.
- [ ] Rodar → falha. Implementar. Rodar → passa. Commit "Itaipu: coleta e consolidação".

### Task 6: Telas

**Files:** Create `itaipu/{consultas,views,urls}.py`, templates, `obras/static/obras/js/itaipu.js`, `itaipu/tests/test_telas.py`. Modify `config/urls.py` (`path("itaipu/", include("itaipu.urls"))`), `obras/menu.py` (grupo "Itaipu Binacional": Painel `itaipu:painel` ícone "landmark", Mapa `itaipu:mapa` "map-pin", Lista `itaipu:lista` "list").

**Produces:**
- `consultas.filtros(params) -> dict` (conjunto, ano, destino, municipio, q) com a mesma validação dos apontamentos; `recorte(f) -> QuerySet[Instrumento]`; `totais(qs)` → soma de `valor_atual` com `soma=True`, nº de instrumentos, nº sem valor legível, por destino; `por_ano(qs)`; `por_municipio(qs)` → `{cod: {nome, lat, lon, valor, n}}` só convênios; `maiores(qs, n=10)`; `maiores_beneficiarios(qs, n=10)` agrupando por `beneficiario_normalizado`.
- Views: `painel` (`/itaipu/`), `mapa` (`/itaipu/mapa/`), `lista` (`/itaipu/lista/`, paginada 50), `detalhe` (`/itaipu/<conjunto>/<numero>/`, publicações ativas e inativas com link `url#page=N`), `municipio` (`/itaipu/municipio/<cod>/`, parcial: convênios e patrocínios do município + `Apontamento` ativos com `itaipu=True` no município, com link `apontamentos:mapa?municipio=cod&itaipu=1`).
- `itaipu.js`: cópia adaptada de `apontamentos.js`; raio pela raiz do valor; uma cor só; dica "Município: R$ X mi em N convênios".
- Cada instrumento mostra evidência do destino como em "Onde cita a Itaipu" (lugar + trecho marcado).

- [ ] Testes: telas abrem vazias com mensagem "Rode python manage.py sync_itaipu no Mac"; menu contém `itaipu:painel`; totais somam `valor_atual` só de `soma=True` e ignoram aditamento; filtro destino=fora_pr; painel do município lista a obra TCE-PR que cita a Itaipu no mesmo município; detalhe mostra link do PDF com `#page=`; município inexistente → 404; `municipio=²` ignorado.
- [ ] Rodar → falha. Implementar. Rodar → passa. Rodar `npm run css` se novas classes. Commit "Itaipu: painel, mapa, lista e detalhe".

### Task 7: Primeira carga real, README e PR

- [ ] README: seção "Itaipu Binacional" (fonte, regras de valor e destino, `python manage.py sync_itaipu`, roda no Mac).
- [ ] Suite inteira: `python manage.py test` → OK.
- [ ] No Mac (Remote Control), num worktree com cópia do banco (`FISCAL_DB_PATH`): `migrate`, `sync_itaipu`; conferir totais por ano contra o levantamento (2023 ≈ R$ 1,72 bi, 2024 ≈ R$ 2,33 bi atualizados); semear `EntidadeLocal` (FPTI/Parquetec, Itaiguapy → Foz) e rodar de novo; screenshots das quatro telas em `/mnt/project-files/fiscal-de-obras/itaipu/`.
- [ ] Abrir PR para `main`; remover a pasta `_levantamento_itaipu/` (não entra no PR).
