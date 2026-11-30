from datetime import datetime
from decimal import Decimal

from django.core.paginator import Paginator
from django.db.models import Avg, Count, F, Q, Sum
from django.shortcuts import get_object_or_404, render
from django.urls import reverse

from . import indicios
from .filtros import FiltroObras
from . import tribunais
from .models import CasoVerificado, Empenho, Municipio, Obra, Sincronizacao, SincronizacaoGastos, VinculoTCEPR
from .sync.gastos import CATEGORIAS_FOCO

POR_PAGINA = (20, 50, 100)


def _contexto_filtros(request, form, url_limpar):
    ativos = form.ativos()
    return {
        "form": form,
        "filtros_ativos": ativos,
        "filter_id": "filtros-obras",
        "filter_label": "Filtrar obras",
        "filter_query": form.valores().get("q", ""),
        "filter_count": len(ativos),
        "filter_clear_url": url_limpar,
    }


def _ultima_sincronizacao():
    return Sincronizacao.objects.filter(status=Sincronizacao.Status.OK).order_by("-concluida_em").first()


def _ultima_sincronizacao_gastos():
    return SincronizacaoGastos.objects.filter(status=Sincronizacao.Status.OK).order_by("-concluida_em").first()


def _cobertura_gastos(qs):
    """Quantas obras do recorte têm empenho ligado no Obrasgov.br (e portanto gastos do Portal).

    Mostrada na tela para que a falta de alerta de gasto não seja lida como obra sem problema:
    em 29/11/2026, só 2.164 das 6.798 obras do PR tinham empenho ligado.
    """
    sinc = _ultima_sincronizacao_gastos()
    if sinc is None:
        return None
    total = qs.count()
    # Subconsulta, não junção: obra com várias notas seria contada uma vez por nota.
    com_empenho = qs.filter(pk__in=Empenho.objects.filter(ativo_na_fonte=True).values("obra_id")).count()
    pct = round(100 * com_empenho / total) if total else 0
    # "1 em cada 3" é mais fácil de ler que "34%"; acima de metade, o percentual diz mais.
    proporcao = f"cerca de 1 em cada {round(total / com_empenho)}" if com_empenho and com_empenho * 2 <= total else f"{pct}%"
    return {"total": total, "com_empenho": com_empenho, "sem_empenho": total - com_empenho,
            "pct": pct, "proporcao": proporcao, "data": sinc.concluida_em}


def _indicadores(qs, base):
    """Indicadores do recorte filtrado. `base` é o recorte sem o filtro de situação."""
    agg = qs.aggregate(total=Count("id_projeto", distinct=True), valor=Sum("valor_previsto"), sem_valor=Count("id_projeto", filter=Q(valor_previsto=None), distinct=True))
    por_cat = dict(base.values_list("categoria").annotate(n=Count("id_projeto", distinct=True)).order_by())
    atraso = base.filter(categoria=Obra.Categoria.ATRASADA).aggregate(media=Avg("dias_atraso"))["media"]
    return {
        "total": agg["total"],
        "valor": agg["valor"] or 0,
        "sem_valor": agg["sem_valor"],
        "paradas": por_cat.get(Obra.Categoria.PARADA, 0),
        "atrasadas": por_cat.get(Obra.Categoria.ATRASADA, 0),
        "sem_inicio": por_cat.get(Obra.Categoria.SEM_INICIO, 0),
        "atraso_medio": round(atraso) if atraso else None,
        "base_total": sum(por_cat.values()),
    }


def _url_com(request, **trocas):
    params = request.GET.copy()
    for k, v in trocas.items():
        params[k] = v
    params.pop("page", None)
    return "?" + params.urlencode()


def mapa(request):
    form = FiltroObras(request.GET)
    ativas = Obra.objects.filter(ativa_na_fonte=True)
    qs = form.aplicar(ativas)
    # Indicadores de situação: mesmo recorte, mas com todas as situações, para as contagens não zerarem.
    base = FiltroObras({**request.GET.dict(), "categoria": "todas"}).aplicar(ativas)
    ind = _indicadores(qs, base)
    # Das "sem início" do recorte, quantas têm sinal de que começaram (execução ou pagamento).
    ind["sem_inicio_desatualizadas"] = base.filter(
        categoria=Obra.Categoria.SEM_INICIO, pk__in=indicios.ids_com(indicios.CADASTRO_DESATUALIZADO)
    ).count()

    pontos = qs.exclude(lat=None).values_list("id_projeto", "lat", "lon", "categoria", "origem_localizacao")
    # Mapa de calor e ranking seguem exatamente o que está filtrado (o que se vê no mapa).
    por_municipio = list(
        qs.exclude(municipio=None).values("municipio_id", "municipio__nome")
        .annotate(n=Count("id_projeto", distinct=True)).order_by("-n", "municipio__nome")
    )
    por_categoria = dict(qs.values_list("categoria").annotate(n=Count("id_projeto", distinct=True)).order_by())
    rotulos = dict(Obra.Categoria.choices)
    ordem_legenda = ["parada", "atrasada", "sem_inicio", "em_execucao", "cadastrada", "concluida", "cancelada", "outra"]
    municipio_ativo = form.valores().get("municipio")
    maior = por_municipio[0]["n"] if por_municipio else 1
    parcial = bool(request.headers.get("HX-Request"))
    contexto = {
        **_contexto_filtros(request, form, reverse("obras:mapa")),
        "ind": ind,
        "meta_atrasadas": f"Atraso médio de {ind['atraso_medio']:,} dias".replace(",", ".") if ind["atraso_medio"] else "Em execução com prazo vencido",
        "urls_kpi": {c: _url_com(request, categoria=c) for c in ("parada", "atrasada", "sem_inicio")},
        "meta_sem_inicio": (
            f"{ind['sem_inicio_desatualizadas']:,} com sinal de que começaram".replace(",", ".")
            if ind["sem_inicio_desatualizadas"] else "Prazo vencido; pode ser cadastro desatualizado"
        ),
        "dados_mapa": {
            "pontos": [{"id": p[0], "lat": round(p[1], 5), "lon": round(p[2], 5), "c": p[3]} for p in pontos],
            "por_municipio": {str(m["municipio_id"]): m["n"] for m in por_municipio},
            "legenda": [{"c": c, "rotulo": rotulos[c], "n": por_categoria[c]} for c in ordem_legenda if por_categoria.get(c)],
            "url_resumo": reverse("obras:resumo", args=["__ID__"]),
            "municipio_ativo": Municipio.objects.filter(pk=municipio_ativo).values_list("nome", flat=True).first() if municipio_ativo else None,
        },
        "fora_do_mapa": qs.filter(lat=None).count(),
        "cobertura": _cobertura_gastos(qs),
        "ranking": [{**m, "url": _url_com(request, municipio=m["municipio_id"]), "pct": round(100 * m["n"] / maior)} for m in por_municipio[:10]],
        "sinc": _ultima_sincronizacao(),
        "parcial": parcial,
        "url_lista": reverse("obras:lista") + ("?" + request.GET.urlencode() if request.GET else ""),
    }
    template = "obras/_mapa_resultados.html" if parcial else "obras/mapa.html"
    return render(request, template, contexto)


def _tcepr_da_obra(obra):
    """Registros do TCE-PR ligados à obra por par CONFIRMADO no admin (candidatos nunca aparecem)."""
    return list(obra.vinculos_tcepr.filter(status=VinculoTCEPR.Status.CONFIRMADO).select_related("obra_tcepr", "decidido_por").order_by("-obra_tcepr__ativa_na_fonte"))


def resumo(request, id_projeto):
    """Conteúdo do balão do mapa (carregado ao clicar na obra, para não pesar o JSON do mapa)."""
    obra = get_object_or_404(Obra.objects.select_related("municipio", "sincronizacao"), pk=id_projeto)
    return render(request, "obras/_resumo.html", {"obra": obra, "indicios": indicios.da_obra(obra), "caso": obra.casos_verificados.first(), "tcepr": _tcepr_da_obra(obra)})


def lista(request):
    form = FiltroObras(request.GET)
    qs = form.aplicar(Obra.objects.filter(ativa_na_fonte=True)).select_related("municipio")
    ordem = request.GET.get("ordem", "-dias_atraso")
    ordens = {"dias_atraso", "-dias_atraso", "valor_previsto", "-valor_previsto", "nome", "-nome", "percentual_fisico", "-percentual_fisico"}
    if ordem not in ordens:
        ordem = "-dias_atraso"
    campo = ordem.lstrip("-")
    # Vazios sempre no fim, nos dois sentidos: obra sem prazo ou sem valor não deve abrir a lista.
    expressao = F(campo).desc(nulls_last=True) if ordem.startswith("-") else F(campo).asc(nulls_last=True)
    qs = qs.order_by(expressao, "nome")
    try:
        por_pagina = int(request.GET.get("por_pagina", 20))
    except ValueError:
        por_pagina = 20
    if por_pagina not in POR_PAGINA:
        por_pagina = 20
    pagina = Paginator(qs, por_pagina).get_page(request.GET.get("page"))
    da_pagina = indicios.calcular([o.pk for o in pagina])
    verificadas = set(CasoVerificado.objects.filter(obra__in=[o.pk for o in pagina]).values_list("obra_id", flat=True))
    no_tcepr = set(VinculoTCEPR.objects.filter(obra__in=[o.pk for o in pagina], status=VinculoTCEPR.Status.CONFIRMADO, obra_tcepr__ativa_na_fonte=True).values_list("obra_id", flat=True))
    for obra in pagina:
        obra.indicios = da_pagina.get(obra.pk, [])
        obra.verificada = obra.pk in verificadas
        obra.paralisada_tcepr = obra.pk in no_tcepr
    contexto = {
        **_contexto_filtros(request, form, reverse("obras:lista")),
        "page_obj": pagina,
        "ordering": ordem,
        "per_page_options_list": POR_PAGINA,
        "cobertura": _cobertura_gastos(qs),
        "sinc": _ultima_sincronizacao(),
        "url_mapa": reverse("obras:mapa") + ("?" + request.GET.urlencode() if request.GET else ""),
    }
    template = "obras/_lista_resultados.html" if request.headers.get("HX-Request") else "obras/lista.html"
    return render(request, template, contexto)


def _data_mais_antiga(datas):
    """Mais antiga entre datas e datetimes (o selo nunca promete um dado mais novo do que é)."""
    return min(datas, key=lambda d: d.date() if isinstance(d, datetime) else d, default=None)


def resumo_gastos(obra):
    """Empenhado, liquidado e pago da obra, com o que falta saber dito com todas as letras."""
    empenhos = list(obra.empenhos.filter(ativo_na_fonte=True))
    if not SincronizacaoGastos.objects.filter(status=Sincronizacao.Status.OK).exists() and not empenhos:
        return None
    encontrados = [e for e in empenhos if e.situacao_portal == Empenho.SituacaoPortal.ENCONTRADO]
    com_pagamento = [e for e in encontrados if e.pagamentos_consultados_em]
    empenhado = sum((e.valor for e in empenhos if e.valor is not None), Decimal(0))
    # Selo do empenhado: conferível só quando todas as notas foram achadas no Portal.
    # O Portal pode devolver a nota sem valor: aí o total usa o do Obrasgov.br e não é conferível.
    com_valor_portal = [e for e in encontrados if e.valor_portal is not None]
    if com_valor_portal and len(com_valor_portal) == len(empenhos):
        fonte_empenhado = "portal"
    elif com_valor_portal:
        fonte_empenhado = "misto"
    else:
        fonte_empenhado = "obrasgov"
    r = {
        "empenhos": empenhos,
        "empenhado": empenhado,
        "nao_encontrados": sum(1 for e in empenhos if e.situacao_portal == Empenho.SituacaoPortal.NAO_ENCONTRADO),
        "pendentes": sum(1 for e in empenhos if e.situacao_portal == Empenho.SituacaoPortal.PENDENTE),
        "divergentes": [e for e in empenhos if e.divergente],
        # Liquidado e pago só valem como total quando todos os empenhos achados foram consultados.
        "pagamentos_completos": bool(encontrados) and len(com_pagamento) == len(encontrados),
        "foco": obra.categoria in CATEGORIAS_FOCO,
        # Indício para verificar, não conclusão: o previsto é informado pelo órgão e pode estar desatualizado.
        "acima_do_previsto": bool(obra.valor_previsto) and empenhado > obra.valor_previsto,
        "razao_previsto": empenhado / obra.valor_previsto if obra.valor_previsto else None,
        "fonte_empenhado": fonte_empenhado,
        # Data mais antiga entre as consultas: o selo nunca promete um dado mais novo do que é.
        "data_empenhado": _data_mais_antiga(
            [e.consultado_em for e in com_valor_portal if e.consultado_em]
            + ([obra.sincronizacao.data_dados] if fonte_empenhado != "portal" and obra.sincronizacao.data_dados else [])
        ),
    }
    if r["pagamentos_completos"]:
        # O liquidado fica guardado mas não aparece: o Portal não atribui ao empenho a liquidação de restos a pagar.
        r["pago"] = sum((e.pago for e in com_pagamento), Decimal(0))
        r["pct_pago"] = r["pago"] / empenhado * 100 if empenhado else None
        r["pago_acima"] = r["pago"] > empenhado
        r["data_pago"] = min(e.pagamentos_consultados_em for e in com_pagamento)
    return r


def detalhe(request, id_projeto):
    obra = get_object_or_404(Obra.objects.select_related("municipio", "sincronizacao").prefetch_related("municipios"), pk=id_projeto)
    historico = obra.historico.select_related("sincronizacao")[:50]
    return render(request, "obras/detalhe.html", {
        "obra": obra,
        "gastos": resumo_gastos(obra),
        "indicios": indicios.da_obra(obra),
        "caso": obra.casos_verificados.first(),
        "tcepr": _tcepr_da_obra(obra),
        "tribunais": tribunais.links(obra),
        "pares_a_conferir": obra.vinculos_tcepr.filter(status=VinculoTCEPR.Status.CANDIDATO).count() if request.user.is_staff else 0,
        "historico": historico,
        "breadcrumbs": [("Mapa", reverse("obras:mapa")), ("Obras", reverse("obras:lista")), (obra.id_projeto, None)],
        "sinc": _ultima_sincronizacao(),
    })


def sobre(request):
    return render(request, "obras/sobre.html", {
        "sinc": _ultima_sincronizacao(),
        "historico_sinc": Sincronizacao.objects.all()[:10],
        "cobertura": _cobertura_gastos(Obra.objects.filter(ativa_na_fonte=True)),
    })
