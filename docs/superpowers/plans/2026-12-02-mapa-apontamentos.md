# Mapa de apontamentos TCE-PR/TCU — plano de implementação

> Execução: nativa (Claude implementa tudo nesta sessão; revisão do branch inteiro no fim).

**Goal:** página "Apontamentos" com mapa e lista dos apontamentos do TCE-PR e do TCU que têm ponta federal.

**Architecture:** app Django novo `apontamentos`, separado de `obras` (só reaproveita `Municipio`
e `normalizar_nome`). Um modelo único `Apontamento` (cópia da fonte, nunca apagado) alimentado por
dois comandos (`sync_tcepr`, `sync_tcu`) que rodam no Mac. Tela server-side com JSON embutido para
o mapa MapLibre e um painel do município carregado por fetch.

**Tech Stack:** Django 6, django-cotton-ui, MapLibre GL 6.18 (vendorizado), BeautifulSoup 4.15.

**Spec:** `docs/superpowers/specs/2026-12-02-mapa-apontamentos-design.md`

## Global Constraints

- Nenhuma mudança nas telas de obras além do item de menu.
- CPF nunca é gravado: itens do TCU com `tipoRegistro != "CNPJ"` são descartados na leitura.
- Item que sai da fonte é marcado (`ativo=False`, `saiu_da_fonte_em`), nunca apagado.
- Queda de mais de 30% dos ativos de uma lista numa rodada: aborta sem marcar saídas.
- PIT: ≥ 2,5 s entre consultas; TCU: ≥ 3 s.
- Cada apontamento mostra o link da fonte.

## Review Focus

1. Município do TCE-PR/TCU que não casa com o IBGE (grafia): fica na lista como "sem município", aviso na coleta.
2. Itaipu: municípios "Itaipulândia" e "Santa Terezinha de Itaipu" não podem marcar Itaipu.
3. Resposta do TCU vazia ou fora do formato (HTML de erro): aborta sem marcar saídas.
4. Banco sem nenhuma coleta: telas abrem com aviso, sem erro.
5. Mesmo CNPJ em vários processos: um apontamento por processo, contagem por município soma todos.

---

### Task 1: Modelo e gravação comum

**Files:** create `apontamentos/{__init__,apps,models,admin}.py`, `apontamentos/gravacao.py`, migration; modify `config/settings.py`, `requirements.txt` (beautifulsoup4==4.15.0). Test: `apontamentos/tests/test_gravacao.py`.

**Produces:**
- `Coleta(fonte, iniciada_em, concluida_em, status, totais, avisos, erro)`.
- `Apontamento(fonte, tipo, chave, municipio→obras.Municipio null, municipio_nome, titulo, entidade, cnpj, valor, data_referencia, processo, numero, itaipu, url_fonte, url_extra, dados_fonte, ativo, saiu_da_fonte_em, coleta, primeira_vez_em, atualizado_em)`, único em `(fonte, chave)`.
- `gravar(fonte, itens: list[dict], tipos: set[str], hoje) -> dict` (novos, atualizados, sairam). Levanta `DadoIncompleto` na queda > 30%.
- `cita_itaipu(*textos) -> bool`.

Testes: grava novo; atualiza existente sem duplicar; marca saída só no tipo coletado; queda > 30% não marca ninguém; `cita_itaipu("... Santa Terezinha de Itaipu")` é False, `("convênio ITAIPU BINACIONAL")` é True.

### Task 2: Coleta TCE-PR

**Files:** create `apontamentos/sync/{__init__,tcepr}.py`, `apontamentos/sync/pit_municipios.json` não é preciso; `apontamentos/management/commands/sync_tcepr.py`; amostras em `apontamentos/tests/amostras_tcepr/` (do PR #7). Test: `test_tcepr.py`.

Parser e cliente do PR #7 (sem pares); `montar_item(linha, ficha, convenios, contratos) -> dict` no formato de `gravar`; tipo `paralisada`; `numero` = convênios federais; `entidade` = contratada.

### Task 3: Coleta TCU

**Files:** create `apontamentos/sync/tcu.py`, `apontamentos/management/commands/sync_tcu.py`. Test: `test_tcu.py` com JSON sintético no formato capturado.

`ler(lista, itens_json) -> list[dict]` (só CNPJ e uf PR); listas `inidoneos` e `contas-irregulares`; chave `"{tipo}:{codigoProcesso}:{cnpj}"`; `url_fonte` = acompanhamento, `url_extra` = acórdão.

### Task 4: Telas

**Files:** create `apontamentos/{urls,views,consultas}.py`, templates `apontamentos/{mapa,lista,_municipio}.html`, `obras/static/obras/js/apontamentos.js`; modify `config/urls.py`, `obras/menu.py`. Test: `test_telas.py`.

Filtros GET `fonte` (tcepr|tcu), `itaipu=1`, `municipio=<ibge>`. `/apontamentos/` (mapa + painel), `/apontamentos/lista/`, `/apontamentos/municipio/<ibge>/` (parcial). Testes: 200 sem dados; filtros reduzem a contagem; inativos não aparecem; JSON do mapa por município.

### Task 5: Verificação e PR

CSS recompilado, testes completos, captura de tela com dados de exemplo, PR com assignee/reviewer.
