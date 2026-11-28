from django.core.paginator import Paginator
from django.db.models import Avg, Count, F, Q, Sum
from django.shortcuts import get_object_or_404, render
from django.urls import reverse

from .filtros import PROBLEMATICAS, FiltroObras
from .models import Obra, Sincronizacao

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

    pontos = qs.exclude(lat=None).values_list("id_projeto", "lat", "lon", "categoria", "nome", "origem_localizacao")
    por_municipio = list(
        base.filter(categoria__in=PROBLEMATICAS).exclude(municipio=None).values("municipio_id", "municipio__nome")
        .annotate(n=Count("id_projeto", distinct=True)).order_by("-n", "municipio__nome")
    )
    parcial = bool(request.headers.get("HX-Request"))
    contexto = {
        **_contexto_filtros(request, form, reverse("obras:mapa")),
        "ind": ind,
        "meta_atrasadas": f"Atraso médio de {ind['atraso_medio']:,} dias".replace(",", ".") if ind["atraso_medio"] else "Em execução com prazo vencido",
        "urls_kpi": {c: _url_com(request, categoria=c) for c in ("parada", "atrasada", "sem_inicio")},
        "dados_mapa": {
            "pontos": [{"id": p[0], "lat": round(p[1], 5), "lon": round(p[2], 5), "c": p[3], "n": p[4][:90], "aprox": p[5] != "fonte"} for p in pontos],
            "por_municipio": {str(m["municipio_id"]): m["n"] for m in por_municipio},
            "url_detalhe": reverse("obras:detalhe", args=["__ID__"]),
        },
        "fora_do_mapa": qs.filter(lat=None).count(),
        "ranking": [{**m, "url": _url_com(request, municipio=m["municipio_id"])} for m in por_municipio[:10]],
        "sinc": _ultima_sincronizacao(),
        "parcial": parcial,
        "url_lista": reverse("obras:lista") + ("?" + request.GET.urlencode() if request.GET else ""),
    }
    template = "obras/_mapa_resultados.html" if parcial else "obras/mapa.html"
    return render(request, template, contexto)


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
    contexto = {
        **_contexto_filtros(request, form, reverse("obras:lista")),
        "page_obj": pagina,
        "ordering": ordem,
        "per_page_options": ",".join(map(str, POR_PAGINA)),
        "sinc": _ultima_sincronizacao(),
        "url_mapa": reverse("obras:mapa") + ("?" + request.GET.urlencode() if request.GET else ""),
    }
    template = "obras/_lista_resultados.html" if request.headers.get("HX-Request") else "obras/lista.html"
    return render(request, template, contexto)


def detalhe(request, id_projeto):
    obra = get_object_or_404(Obra.objects.select_related("municipio", "sincronizacao").prefetch_related("municipios"), pk=id_projeto)
    historico = obra.historico.select_related("sincronizacao")[:50]
    return render(request, "obras/detalhe.html", {
        "obra": obra,
        "historico": historico,
        "breadcrumbs": [("Mapa", reverse("obras:mapa")), ("Obras", reverse("obras:lista")), (obra.id_projeto, None)],
        "sinc": _ultima_sincronizacao(),
    })


def sobre(request):
    return render(request, "obras/sobre.html", {"sinc": _ultima_sincronizacao(), "historico_sinc": Sincronizacao.objects.all()[:10]})
