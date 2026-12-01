"""Dados da tela do mapa: pontos, contagens por município e ranking.

Tudo sai do mesmo recorte filtrado que alimenta os indicadores, para o mapa nunca mostrar
outra coisa. O JSON vai inteiro na página (bloco #obras-dados) e é trocado pelo HTMX a cada
filtro; por isso cada ponto leva só o mínimo e o resto (nome, órgão, valor) vem no balão.
"""

from django.db.models import Count, Sum
from django.urls import reverse

from .models import Municipio, Obra

# Ordem de gravidade: legenda, anel dos grupos e barras do ranking.
ORDEM = [
    Obra.Categoria.PARADA,
    Obra.Categoria.ATRASADA,
    Obra.Categoria.SEM_INICIO,
    Obra.Categoria.EM_EXECUCAO,
    Obra.Categoria.CADASTRADA,
    Obra.Categoria.CONCLUIDA,
    Obra.Categoria.CANCELADA,
    Obra.Categoria.OUTRA,
]
TAMANHO_RANKING = 10


def _pontos(qs):
    pontos = []
    for id_projeto, lat, lon, categoria, origem in qs.exclude(lat=None).values_list(
        "id_projeto", "lat", "lon", "categoria", "origem_localizacao"
    ):
        p = {"id": id_projeto, "lat": round(lat, 5), "lon": round(lon, 5), "c": categoria}
        if origem == Obra.OrigemLocalizacao.CENTRO_MUNICIPIO:
            p["a"] = 1  # local aproximado: o mapa desenha com outro símbolo
        pontos.append(p)
    return pontos


def _por_municipio(qs):
    """{cod_ibge: {"nome", "c": {categoria: n}, "v": {categoria: reais}}}, numa consulta só."""
    linhas = (
        qs.exclude(municipio=None)
        .values("municipio_id", "municipio__nome", "categoria")
        .annotate(n=Count("id_projeto", distinct=True), v=Sum("valor_previsto"))
        .order_by()
    )
    municipios = {}
    for linha in linhas:
        m = municipios.setdefault(linha["municipio_id"], {"nome": linha["municipio__nome"], "c": {}, "v": {}})
        m["c"][linha["categoria"]] = linha["n"]
        # Reais inteiros bastam para colorir e para "R$ 12,3 mi"; o valor exato está na lista.
        m["v"][linha["categoria"]] = int(linha["v"] or 0)
    return municipios


def _ranking(municipios, url_com, rotulos):
    ordenados = sorted(municipios.items(), key=lambda kv: (-sum(kv[1]["c"].values()), kv[1]["nome"]))[:TAMANHO_RANKING]
    if not ordenados:
        return []
    maior = sum(ordenados[0][1]["c"].values())
    ranking = []
    for cod, m in ordenados:
        n = sum(m["c"].values())
        ranking.append({
            "cod": cod,
            "nome": m["nome"],
            "n": n,
            "url": url_com(municipio=cod),
            # Cada parte é um pedaço da barra, em % da barra do maior município.
            "partes": [
                {"c": c, "rotulo": rotulos[c], "n": m["c"][c], "pct": round(100 * m["c"][c] / maior, 2)}
                for c in ORDEM if m["c"].get(c)
            ],
        })
    return ranking


def montar(qs, municipio_ativo, url_com):
    """Contexto do mapa. `url_com(**trocas)` monta o endereço com os filtros atuais trocados."""
    municipios = _por_municipio(qs)
    por_categoria = dict(qs.values_list("categoria").annotate(n=Count("id_projeto", distinct=True)).order_by())
    rotulos = dict(Obra.Categoria.choices)
    nome_ativo = Municipio.objects.filter(pk=municipio_ativo).values_list("nome", flat=True).first() if municipio_ativo else None
    dados = {
        "pontos": _pontos(qs),
        "municipios": {str(cod): {"c": m["c"], "v": m["v"]} for cod, m in municipios.items()},
        "legenda": [{"c": c, "rotulo": rotulos[c], "n": por_categoria[c]} for c in ORDEM if por_categoria.get(c)],
        "url_resumo": reverse("obras:resumo", args=["__ID__"]),
        "municipio_ativo": nome_ativo,
        "municipio_ativo_cod": municipio_ativo if nome_ativo else None,
    }
    return dados, _ranking(municipios, url_com, rotulos)
