"""Recorte filtrado dos instrumentos da Itaipu e os números das telas. Tudo sai do mesmo recorte."""

import re

from django.db.models import Count, Max, Q, Sum

from .models import Coleta, Conjunto, Destino, Instrumento

TOP = 10


def filtros(params):
    """Filtros válidos da URL: conjunto, ano, destino, municipio (código IBGE) e q (busca)."""
    f = {}
    if params.get("conjunto") in Conjunto.values:
        f["conjunto"] = params["conjunto"]
    if re.fullmatch(r"20[0-9]{2}", params.get("ano") or ""):
        f["ano"] = int(params["ano"])
    if params.get("destino") in Destino.values:
        f["destino"] = params["destino"]
    # Só dígitos ASCII: str.isdigit() aceita "²", que o int() recusa.
    if re.fullmatch(r"[0-9]{1,7}", params.get("municipio") or ""):
        f["municipio"] = int(params["municipio"])
    q = " ".join((params.get("q") or "").split())[:100]
    if q:
        f["q"] = q
    return f


def recorte(f):
    qs = Instrumento.objects.select_related("municipio", "primeira_publicacao__arquivo")
    if "conjunto" in f:
        qs = qs.filter(conjunto=f["conjunto"])
    if "ano" in f:
        qs = qs.filter(ano=f["ano"])
    if "destino" in f:
        qs = qs.filter(destino=f["destino"])
    if "municipio" in f:
        qs = qs.filter(municipio_id=f["municipio"])
    if "q" in f:
        qs = qs.filter(Q(beneficiario__icontains=f["q"]) | Q(objeto__icontains=f["q"]) | Q(numero__icontains=f["q"]))
    return qs


def totais(qs):
    """Soma só instrumentos originais (`soma=True`): aditamento nunca é dinheiro novo."""
    return qs.aggregate(
        convenios=Sum("valor_atual", filter=Q(soma=True, conjunto=Conjunto.CONVENIO)),
        patrocinios=Sum("valor_atual", filter=Q(soma=True, conjunto=Conjunto.PATROCINIO)),
        n_convenios=Count("id", filter=Q(soma=True, conjunto=Conjunto.CONVENIO)),
        n_patrocinios=Count("id", filter=Q(soma=True, conjunto=Conjunto.PATROCINIO)),
        sem_valor=Count("id", filter=Q(soma=True, valor_legivel=False)),
        so_aditamento=Count("id", filter=Q(soma=False)),
        valor_total_antigo=Count("id", filter=Q(soma=True, base_valor="total")),
    )


def por_destino(qs):
    """[{destino, rotulo, valor, n, pct}] dos convênios, na ordem fixa dos destinos."""
    linhas = {
        r["destino"]: r
        for r in qs.filter(soma=True, conjunto=Conjunto.CONVENIO).order_by().values("destino").annotate(valor=Sum("valor_atual"), n=Count("id"))
    }
    total = sum((r["valor"] or 0) for r in linhas.values()) or 1
    saida = []
    for valor, rotulo in Destino.choices:
        r = linhas.get(valor, {"valor": 0, "n": 0})
        saida.append({"destino": valor, "rotulo": rotulo, "valor": r["valor"] or 0, "n": r["n"], "pct": round(100 * (r["valor"] or 0) / total, 1)})
    return saida


def por_ano(qs):
    """[{ano, convenios, patrocinios, pct_convenios, pct_patrocinios}], do mais antigo ao mais novo."""
    linhas = (
        qs.filter(soma=True).exclude(ano=None).order_by().values("ano")
        .annotate(
            convenios=Sum("valor_atual", filter=Q(conjunto=Conjunto.CONVENIO)),
            patrocinios=Sum("valor_atual", filter=Q(conjunto=Conjunto.PATROCINIO)),
        )
        .order_by("ano")
    )
    linhas = [{**r, "convenios": r["convenios"] or 0, "patrocinios": r["patrocinios"] or 0} for r in linhas]
    maior_c = max((r["convenios"] for r in linhas), default=0) or 1
    maior_p = max((r["patrocinios"] for r in linhas), default=0) or 1
    for r in linhas:
        r["pct_convenios"] = round(100 * r["convenios"] / maior_c, 1)
        r["pct_patrocinios"] = round(100 * r["patrocinios"] / maior_p, 1)
    return linhas


def maiores(qs, conjunto=Conjunto.CONVENIO, n=TOP):
    return list(qs.filter(soma=True, conjunto=conjunto).exclude(valor_atual=None).order_by("-valor_atual", "numero")[:n])


def maiores_beneficiarios(qs, conjunto=Conjunto.CONVENIO, n=TOP):
    """Somados pelo nome normalizado (o PDF não traz CNPJ, então grafias diferentes não se juntam)."""
    return list(
        qs.filter(soma=True, conjunto=conjunto).exclude(valor_atual=None).order_by()
        .values("beneficiario_normalizado").annotate(valor=Sum("valor_atual"), n=Count("id"), nome=Max("beneficiario"))
        .order_by("-valor", "beneficiario_normalizado")[:n]
    )


def por_municipio(qs):
    """{cod_ibge: {nome, lat, lon, valor, n, patrocinios}} — círculo do mapa pelo valor dos convênios."""
    linhas = (
        qs.filter(soma=True).exclude(municipio=None).order_by()
        .values("municipio_id", "municipio__nome", "municipio__lat", "municipio__lon")
        .annotate(
            valor=Sum("valor_atual", filter=Q(conjunto=Conjunto.CONVENIO)),
            n=Count("id", filter=Q(conjunto=Conjunto.CONVENIO)),
            patrocinios=Count("id", filter=Q(conjunto=Conjunto.PATROCINIO)),
        )
    )
    return {
        str(r["municipio_id"]): {
            "nome": r["municipio__nome"], "lat": r["municipio__lat"], "lon": r["municipio__lon"],
            "valor": int(r["valor"] or 0), "n": r["n"], "patrocinios": r["patrocinios"],
        }
        for r in linhas
    }


def anos_disponiveis():
    return list(Instrumento.objects.filter(soma=True).exclude(ano=None).order_by("-ano").values_list("ano", flat=True).distinct())


def ultima_coleta():
    return Coleta.objects.filter(status=Coleta.Status.OK).order_by("-concluida_em").first()
