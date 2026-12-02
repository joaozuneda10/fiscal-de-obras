"""Recorte filtrado dos apontamentos e os dados do mapa. Tudo sai do mesmo recorte."""

import re

from django.db.models import Count, Q

from .models import Apontamento, Coleta, Fonte


def filtros(params):
    """Filtros válidos da URL: fonte (tcepr|tcu), itaipu (1) e municipio (código IBGE)."""
    f = {}
    if params.get("fonte") in Fonte.values:
        f["fonte"] = params["fonte"]
    if params.get("itaipu") == "1":
        f["itaipu"] = True
    # Só dígitos ASCII: str.isdigit() aceita "²", que o int() recusa.
    if re.fullmatch(r"[0-9]{1,7}", params.get("municipio") or ""):
        f["municipio"] = int(params["municipio"])
    return f


def recorte(f):
    qs = Apontamento.objects.filter(ativo=True).select_related("municipio")
    if "fonte" in f:
        qs = qs.filter(fonte=f["fonte"])
    if f.get("itaipu"):
        qs = qs.filter(itaipu=True)
    if "municipio" in f:
        qs = qs.filter(municipio_id=f["municipio"])
    return qs


def por_municipio(qs):
    """{cod_ibge: {"nome", "lat", "lon", "tcepr", "tcu"}} dos apontamentos com município."""
    linhas = (
        qs.exclude(municipio=None).order_by()
        .values("municipio_id", "municipio__nome", "municipio__lat", "municipio__lon")
        .annotate(tcepr=Count("id", filter=Q(fonte=Fonte.TCEPR)), tcu=Count("id", filter=Q(fonte=Fonte.TCU)))
    )
    return {
        str(r["municipio_id"]): {"nome": r["municipio__nome"], "lat": r["municipio__lat"], "lon": r["municipio__lon"], "tcepr": r["tcepr"], "tcu": r["tcu"]}
        for r in linhas
    }


def totais(qs):
    t = qs.aggregate(
        total=Count("id"), tcepr=Count("id", filter=Q(fonte=Fonte.TCEPR)), tcu=Count("id", filter=Q(fonte=Fonte.TCU)),
        itaipu=Count("id", filter=Q(itaipu=True)), sem_municipio=Count("id", filter=Q(municipio=None)),
        municipios=Count("municipio", distinct=True),
    )
    return t


def ultimas_coletas():
    """Última coleta concluída de cada fonte (para dizer de quando é o dado)."""
    return {fonte: Coleta.objects.filter(fonte=fonte, status=Coleta.Status.OK).order_by("-concluida_em").first() for fonte in Fonte.values}
