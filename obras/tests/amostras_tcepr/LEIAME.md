# Amostras do PIT (TCE-PR): obras paralisadas — coletadas em 30/11/2026

- Formulário público: `/Obra/ObraConsulta/Index` (`consulta_form.html`). `/Obra/ObraConsulta` sem `/Index` cai no login SSO.
- `lista_situacao2.html`: POST `idsSituacao=2` → **1096 paralisadas**, todas numa única resposta (3,3 MB, sem paginação).
- **Verba federal**: coluna "Fonte de Recurso" da lista (`dsFonteRecursoCalc`, 14ª `<td>`), texto como `Próprio + Federal`.
  Contendo "Federal": **188** (144 Próprio+Federal, 37 Federal, 4 Próprio+Estadual+Federal, 2 Próprio+Federal+Mista/Hibrida, 1 Próprio+Municipal+Federal).
- Surpresa: o filtro `idsFonteRecurso=4` (Federal) devolve só **37** — as de fonte exclusivamente federal (`lista_situacao2_federal.html`). Para as 188, filtrar a coluna no parser.
- Na aba Convênio o número vem com sufixo da esfera: `958150/2024 - Federal`.
- Motivo/medições: aba Acompanhamento lista medições (% executado) e termos de paralisação; o formulário tem `idMotivoParalisacao` (8 motivos).
- Aba Fonte de Recursos exige login (não salva). Há texto com mojibake na origem (ex.: obra 127700 "ModernizaÃ§Ã£o").
- Obras amostradas (id = `idIntervencao`, link `Detalhes/{id}` na última coluna): 151634 Cantagalo (Pav. Linha Janjão), 128504 Sertanópolis (barracão feira livre), 137034 Guarapuava (estrada do Guabiroba), 145766 Arapongas (estrada do Bule). Arquivos: `detalhe_`, `convenio_`, `contrato_`, `acompanhamento_<id>.html`.
- 25 requisições, ≥2,5 s entre elas, nenhum 429.

- Nos testes: `lista_amostra.html` é a resposta da lista reduzida a 7 linhas (as 4 obras amostradas e 3 sem verba federal). A resposta inteira (3,3 MB) está no commit 82c16f8.
- `obras/sync/pit_municipios.json` (código IBGE -> código do município no PIT) saiu do `<select name="Municipio_idMunicipio">` de `consulta_form.html`; o PIT escreve "Munhoz de Mello".
