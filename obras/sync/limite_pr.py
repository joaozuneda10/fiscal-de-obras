"""Teste de ponto dentro do Paraná, pela malha municipal empacotada no app.

O retângulo em volta do estado não serve: ele pega pedaços da Argentina, do Paraguai,
de Santa Catarina e de São Paulo. Aqui o ponto precisa cair num dos 399 municípios.
A malha é simplificada, então um ponto a até TOLERANCIA graus da divisa (cerca de 1,5 km)
também conta como dentro, para não descartar obra legítima na beira do rio ou da divisa.
"""

import json
from functools import lru_cache
from pathlib import Path

MALHA = Path(__file__).resolve().parent.parent / "static" / "obras" / "municipios-pr.geojson"
TOLERANCIA = 0.015


@lru_cache(maxsize=1)
def _aneis():
    """Anel externo de cada município, com o retângulo dele para descartar rápido."""
    dados = json.loads(MALHA.read_text(encoding="utf-8"))
    aneis = []
    for f in dados["features"]:
        g = f["geometry"]
        poligonos = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
        for p in poligonos:
            anel = [tuple(c[:2]) for c in p[0]]
            xs, ys = zip(*anel)
            aneis.append((min(xs), min(ys), max(xs), max(ys), anel))
    return aneis


def _dentro_do_anel(x, y, anel):
    dentro = False
    j = len(anel) - 1
    for i in range(len(anel)):
        xi, yi = anel[i]
        xj, yj = anel[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            dentro = not dentro
        j = i
    return dentro


def _distancia2_ao_anel(x, y, anel):
    melhor = float("inf")
    for (x0, y0), (x1, y1) in zip(anel, anel[1:]):
        dx, dy = x1 - x0, y1 - y0
        t = 0.0 if not (dx or dy) else max(0.0, min(1.0, ((x - x0) * dx + (y - y0) * dy) / (dx * dx + dy * dy)))
        px, py = x0 + t * dx - x, y0 + t * dy - y
        melhor = min(melhor, px * px + py * py)
    return melhor


def dentro_do_pr(lon, lat):
    perto = []
    for x0, y0, x1, y1, anel in _aneis():
        if x0 <= lon <= x1 and y0 <= lat <= y1 and _dentro_do_anel(lon, lat, anel):
            return True
        if x0 - TOLERANCIA <= lon <= x1 + TOLERANCIA and y0 - TOLERANCIA <= lat <= y1 + TOLERANCIA:
            perto.append(anel)
    return any(_distancia2_ao_anel(lon, lat, a) <= TOLERANCIA ** 2 for a in perto)
