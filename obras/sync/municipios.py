"""Carga dos 399 municípios do Paraná a partir da malha municipal do IBGE empacotada no app."""

import json
from pathlib import Path

from django.db import transaction

from obras.models import Municipio

from .normalizacao import normalizar_nome

MALHA = Path(__file__).resolve().parent.parent / "static" / "obras" / "municipios-pr.geojson"

# Região Metropolitana de Curitiba: 29 municípios (Lei Complementar Estadual 139/2011 e alterações).
RMC = {
    "Adrianópolis", "Agudos do Sul", "Almirante Tamandaré", "Araucária", "Balsa Nova", "Bocaiúva do Sul",
    "Campina Grande do Sul", "Campo do Tenente", "Campo Largo", "Campo Magro", "Cerro Azul", "Colombo",
    "Contenda", "Curitiba", "Doutor Ulysses", "Fazenda Rio Grande", "Itaperuçu", "Lapa", "Mandirituba",
    "Piên", "Pinhais", "Piraquara", "Quatro Barras", "Quitandinha", "Rio Branco do Sul", "Rio Negro",
    "São José dos Pinhais", "Tijucas do Sul", "Tunas do Paraná",
}


def _centroide(anel):
    area = cx = cy = 0.0
    for (x0, y0), (x1, y1) in zip(anel, anel[1:] + anel[:1]):
        f = x0 * y1 - x1 * y0
        area += f
        cx += (x0 + x1) * f
        cy += (y0 + y1) * f
    area /= 2
    if not area:
        xs, ys = zip(*anel)
        return sum(xs) / len(xs), sum(ys) / len(ys), 0.0
    return cx / (6 * area), cy / (6 * area), abs(area)


def centro_municipio(geometria):
    poligonos = [geometria["coordinates"]] if geometria["type"] == "Polygon" else geometria["coordinates"]
    lon, lat, _ = max((_centroide(p[0]) for p in poligonos), key=lambda c: c[2])
    return lon, lat


@transaction.atomic
def carregar_municipios():
    dados = json.loads(MALHA.read_text(encoding="utf-8"))
    nomes_rmc = {normalizar_nome(n) for n in RMC}
    carregados = []
    for f in dados["features"]:
        p = f["properties"]
        lon, lat = centro_municipio(f["geometry"])
        norm = normalizar_nome(p["nome"])
        Municipio.objects.update_or_create(
            cod_ibge=p["cod_ibge"],
            defaults={"nome": p["nome"], "nome_normalizado": norm, "rmc": norm in nomes_rmc, "lat": lat, "lon": lon},
        )
        carregados.append(norm)
    faltando = nomes_rmc - set(carregados)
    if faltando:
        raise ValueError(f"Municípios da RMC ausentes da malha: {sorted(faltando)}")
    return len(carregados)
