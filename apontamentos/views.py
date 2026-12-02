from django.core.paginator import Paginator
from django.db.models import F
from django.shortcuts import get_object_or_404, render
from django.urls import reverse

from obras.models import Municipio

from . import consultas

POR_PAGINA = 50


def _contexto(request):
    f = consultas.filtros(request.GET)
    qs = consultas.recorte(f)
    municipio = Municipio.objects.filter(pk=f["municipio"]).first() if "municipio" in f else None
    return f, qs, {
        "f": f,
        "municipio": municipio,
        "totais": consultas.totais(qs),
        "coletas": consultas.ultimas_coletas(),
    }


def mapa(request):
    f, qs, ctx = _contexto(request)
    # O mapa mostra todos os municípios do recorte; o filtro de município só abre o painel dele.
    qs_mapa = consultas.recorte({k: v for k, v in f.items() if k != "municipio"})
    ctx["totais"] = consultas.totais(qs_mapa)
    ctx["dados"] = {
        "municipios": consultas.por_municipio(qs_mapa),
        "url_painel": reverse("apontamentos:municipio", args=[0]).replace("/0/", "/__COD__/"),
        "filtros": {k: (str(v).lower() if isinstance(v, bool) else str(v)) for k, v in f.items() if k != "municipio"},
        "aberto": str(f["municipio"]) if "municipio" in f else None,
    }
    return render(request, "apontamentos/mapa.html", ctx)


def lista(request):
    _, qs, ctx = _contexto(request)
    # Agrupa pelo município reconhecido (nome do IBGE), não pela grafia de cada fonte; os sem município vão ao fim.
    ordem = (F("municipio__nome").asc(nulls_last=True), "municipio_id", "fonte", "-data_referencia", "pk")
    pagina = Paginator(qs.order_by(*ordem), POR_PAGINA).get_page(request.GET.get("page"))
    ctx["page_obj"] = pagina
    return render(request, "apontamentos/lista.html", ctx)


def municipio(request, cod_ibge):
    """Painel do município no mapa (HTML parcial). Respeita os filtros de fonte e Itaipu."""
    m = get_object_or_404(Municipio, pk=cod_ibge)
    f = {**consultas.filtros(request.GET), "municipio": m.pk}
    itens = consultas.recorte(f).order_by("fonte", "-data_referencia", "pk")
    return render(request, "apontamentos/_municipio.html", {"municipio": m, "itens": itens, "f": f})
