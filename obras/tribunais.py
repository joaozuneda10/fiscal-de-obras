"""Botões "Pesquisar no TCU" e "Pesquisar no TCE-PR" do detalhe da obra.

São só atalhos para a pesquisa pública de cada tribunal, já preenchida com o município (ou o
CNPJ da contratada, quando há par confirmado com o TCE-PR). Não afirmam nada sobre a obra: a
tela diz isso ao lado dos botões. Nenhuma consulta é feita pelo sistema.
"""

import json
from functools import cache
from pathlib import Path
from urllib.parse import quote

from .models import VinculoTCEPR

PIT_PESQUISA = "https://pit.tce.pr.gov.br/Obra/ObraConsulta/Pesquisa"
# A pesquisa do TCU é um aplicativo de página única: o termo vai no caminho, codificado duas vezes,
# seguido de campos fixos (ordenação por relevância). Formato copiado da própria pesquisa.
TCU_PESQUISA = "https://pesquisa.apps.tcu.gov.br/resultado/acordao-completo/{termo}/%2520/DTRELEVANCIA%2520desc%252C%2520NUMACORDAOINT%2520desc/0/%2520"


def _tcu(termo):
    return TCU_PESQUISA.format(termo=quote(quote(termo, safe=""), safe=""))


def cnpj_formatado(cnpj):
    d = "".join(c for c in cnpj or "" if c.isdigit())
    return f"{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}" if len(d) == 14 else ""


def links(obra):
    """Lista de {rotulo, url, detalhe} para o detalhe da obra."""
    saida = []
    par = obra.vinculos_tcepr.filter(status=VinculoTCEPR.Status.CONFIRMADO).select_related("obra_tcepr__municipio").first()
    # Obra em vários municípios: com par confirmado, vale o município que declarou ao TCE-PR.
    municipio = (par.obra_tcepr.municipio if par else None) or obra.municipio
    if municipio:
        saida.append({
            "rotulo": "Pesquisar no TCU",
            "detalhe": f"Acórdãos que citam “{municipio.nome}/PR”",
            "url": _tcu(f'"{municipio.nome}/PR"'),
        })
    cnpj = cnpj_formatado(par.obra_tcepr.cnpj_contratada) if par else ""
    if cnpj:
        saida.append({
            "rotulo": "Pesquisar a contratada no TCU",
            "detalhe": f"Acórdãos que citam o CNPJ {cnpj} ({par.obra_tcepr.contratada[:60]})",
            "url": _tcu(f'"{cnpj}"'),
        })
    if par:
        saida.append({"rotulo": "Ver no TCE-PR", "detalhe": "Ficha da obra no Portal Informação para Todos (PIT)", "url": par.obra_tcepr.url_detalhe})
    elif municipio and str(municipio.cod_ibge) in _ids_pit():
        # A consulta do PIT só aceita POST (não há endereço com filtro): o botão é um formulário
        # que abre a lista simples de obras do município, sem estilo, numa aba nova.
        saida.append({
            "rotulo": "Pesquisar no TCE-PR",
            "detalhe": f"Obras de {municipio.nome} declaradas ao TCE-PR (lista simples do PIT)",
            "url": PIT_PESQUISA,
            "post": {"Municipio_idMunicipio": _ids_pit()[str(municipio.cod_ibge)]},
        })
    return saida


@cache
def _ids_pit():
    """Código IBGE -> código do município no PIT (tirado do formulário do PIT em 30/11/2026)."""
    return json.loads((Path(__file__).parent / "sync" / "pit_municipios.json").read_text())
