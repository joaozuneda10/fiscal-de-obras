from django.core.paginator import Paginator
from django.db.models import F, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.urls import reverse

from apontamentos.models import Apontamento
from obras.models import Municipio

from . import consultas
from .models import Conjunto, Destino, Instrumento, Publicacao

POR_PAGINA = 50

def _contexto(request):
    f = consultas.filtros(request.GET)
    qs = consultas.recorte(f)
    return f, qs, {
        "f": f,
        "municipio": Municipio.objects.filter(pk=f["municipio"]).first() if "municipio" in f else None,
        "totais": consultas.totais(qs),
        "anos": consultas.anos_disponiveis(),
        "destinos": Destino.choices,
        "coleta": consultas.ultima_coleta(),
    }

def painel(request):
    f, qs, ctx = _contexto(request)
    ctx.update({
        "por_destino": consultas.por_destino(qs),
        "por_ano": consultas.por_ano(consultas.recorte({k: v for k, v in f.items() if k != "ano"})),
        "maiores": consultas.maiores(qs),
        "beneficiarios": consultas.maiores_beneficiarios(qs),
        "maiores_patrocinios": consultas.maiores(qs, Conjunto.PATROCINIO, 5),
    })
    return render(request, "itaipu/painel.html", ctx)

def mapa(request):
    f, _, ctx = _contexto(request)
    # O mapa mostra todos os municípios do recorte; o filtro de município só abre o painel dele.
    qs_mapa = consultas.recorte({k: v for k, v in f.items() if k != "municipio"})
    ctx["totais"] = consultas.totais(qs_mapa)
    ctx["por_destino"] = consultas.por_destino(qs_mapa)
    ctx["dados"] = {
        "municipios": consultas.por_municipio(qs_mapa),
        "url_painel": reverse("itaipu:municipio", args=[0]).replace("/0/", "/__COD__/"),
        "url_lista": reverse("itaipu:lista"),
        "filtros": {k: str(v) for k, v in f.items() if k != "municipio"},
        "aberto": str(f["municipio"]) if "municipio" in f else None,
    }
    return render(request, "itaipu/mapa.html", ctx)


def lista(request):
    _, qs, ctx = _contexto(request)
    ordem = request.GET.get("ordem")
    qs = qs.order_by(F("valor_total").desc(nulls_last=True), "numero") if ordem == "valor" else qs.order_by("-ano", "-mes", "numero")
    ctx["page_obj"] = Paginator(qs, POR_PAGINA).get_page(request.GET.get("page"))
    ctx["ordem"] = ordem
    return render(request, "itaipu/lista.html", ctx)

def detalhe(request, conjunto, numero):
    if conjunto not in Conjunto.values:
        raise Http404
    i = get_object_or_404(Instrumento.objects.select_related("municipio"), conjunto=conjunto, numero=numero)

    # As ativas são as do instrumento; as versões anteriores do PDF entram pelo número, salvo
    # quando o PDF repete o número para beneficiários diferentes (não dá para saber de qual eram).
    filtro = Q(pk__in=i.publicacoes) if i.publicacoes else Q(arquivo__conjunto=conjunto, numero=i.numero, ativa=True)
    numero_fonte = i.numero_fonte or i.numero
    if i.numero == numero_fonte and not Instrumento.objects.filter(conjunto=conjunto, numero_fonte=numero_fonte).exclude(pk=i.pk).exists():
        filtro |= Q(arquivo__conjunto=conjunto, numero=numero_fonte, ativa=False)
    publicacoes = Publicacao.objects.filter(filtro).select_related("arquivo").order_by("arquivo__ano", "arquivo__mes", "arquivo_id", "linha")
    return render(request, "itaipu/detalhe.html", {"i": i, "publicacoes": publicacoes, "coleta": consultas.ultima_coleta()})

def municipio(request, cod_ibge):
    """Painel do município no mapa (HTML parcial): convênios, patrocínios e obras paralisadas do
    TCE-PR no município que citam a Itaipu."""
    m = get_object_or_404(Municipio, pk=cod_ibge)
    f = {**consultas.filtros(request.GET), "municipio": m.pk}
    itens = consultas.recorte(f).order_by("conjunto", "-soma", F("valor_total").desc(nulls_last=True), "numero")
    obras = Apontamento.objects.filter(ativo=True, itaipu=True, municipio=m).order_by("-data_referencia", "pk")
    return render(request, "itaipu/_municipio.html", {
        "municipio": m, "itens": itens, "f": f, "totais": consultas.totais(itens), "obras_itaipu": obras,
    })
