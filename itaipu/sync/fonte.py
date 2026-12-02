"""Onde estão os PDFs da Itaipu e como baixá-los.

A lista sai dos links da página de transparência (a API de mídia do WordPress não lista os arquivos
antigos, em /sites/default/files). A nuvem não alcança www.itaipu.gov.br: a coleta roda no Mac.
"""

import http.client
import re
import time
import unicodedata
import urllib.error
import urllib.request
from typing import NamedTuple
from urllib.parse import quote, unquote, urljoin

from bs4 import BeautifulSoup

from obras.sync.cliente import ErroFonte

URL_TRANSPARENCIA = "https://www.itaipu.gov.br/institucional/transparencia"
BASE = "https://www.itaipu.gov.br/"
USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Safari/605.1.15"
TENTATIVAS = 4
INTERVALO = 1.0
MESES = {
    "janeiro": 1, "fevereiro": 2, "marco": 3, "abril": 4, "maio": 5, "junho": 6, "julho": 7, "agosto": 8,
    "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12,
}
_MES_ANO = re.compile(r"(" + "|".join(MESES) + r")\s+de\s*(\d{4})?")
_ANO = re.compile(r"(20\d\d)")


class PdfFonte(NamedTuple):
    conjunto: str
    url: str
    ano: int
    mes: int
    rotulo: str


def _sem_acento(texto):
    return unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode().lower()


def listar_pdfs(html):
    """([PdfFonte], [avisos]). Convênios: links "Convênios celebrados em <mês> de <ano>".
    Patrocínios: links para arquivo com "patrocin" no nome e um mês no texto. A mesma URL sob dois
    meses (o link de maio/2023 aponta para o arquivo de abril/2023) fica com o mês do nome do arquivo."""
    vistos, avisos = {}, []
    for a in BeautifulSoup(html, "html.parser").find_all("a", href=True):
        href = a["href"].strip()
        if not href.lower().endswith(".pdf"):
            continue
        rotulo = " ".join(a.get_text(" ").split())
        nr, nh = _sem_acento(rotulo), _sem_acento(unquote(href))
        if "convenios celebrados" in nr:
            conjunto = "convenio"
        elif "patrocin" in nh:
            conjunto = "patrocinio"
        else:
            continue
        m = _MES_ANO.search(nr)
        if not m:
            continue
        ano = m.group(2) or (_ANO.search(nh).group(1) if _ANO.search(nh) else None)
        if not ano:
            avisos.append(f"Sem ano no link “{rotulo}” ({href}); ignorado.")
            continue
        url = urljoin(BASE, href)
        if not url.startswith(BASE):
            avisos.append(f"Link fora do site da Itaipu “{rotulo}” ({href}); ignorado.")
            continue
        pdf = PdfFonte(conjunto, url, int(ano), MESES[m.group(1)], rotulo)
        anterior = vistos.get(pdf.url)
        if anterior is None:
            vistos[pdf.url] = pdf
            continue
        nome_mes = {v: k for k, v in MESES.items()}
        certo = next((p for p in (anterior, pdf) if nome_mes[p.mes] in nh), anterior)
        errado = pdf if certo is anterior else anterior
        vistos[pdf.url] = certo
        avisos.append(
            f"O link de {errado.mes:02d}/{errado.ano} aponta para o mesmo arquivo de {certo.mes:02d}/{certo.ano}; "
            f"o mês {errado.mes:02d}/{errado.ano} fica sem relatório."
        )
    return sorted(vistos.values(), key=lambda p: (p.conjunto, p.ano, p.mes, p.url)), avisos


def url_segura(url):
    """Codifica acento e espaço ("Convênios - Julho 2022.pdf") sem recodificar o que já vem em %XX."""
    return quote(url, safe=":/%?#=&~+,;@!$'()*")


class _SoNoSite(urllib.request.HTTPRedirectHandler):
    """Recusa o redirecionamento para fora do site da Itaipu antes de seguir."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not urljoin(req.full_url, newurl).startswith(BASE):
            raise ErroFonte(f"{req.full_url} redirecionou para fora do site da Itaipu ({newurl}); não baixado.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_abridor = urllib.request.build_opener(_SoNoSite)


def baixar(url):
    """Bytes da URL, com até 4 tentativas. Falha → ErroFonte."""
    try:
        alvo = url_segura(url)
    except (UnicodeError, ValueError) as exc:
        raise ErroFonte(f"Endereço inválido: {url!r} ({exc})") from exc
    erro = None
    for tentativa in range(TENTATIVAS):
        if tentativa:
            time.sleep(INTERVALO * 2**tentativa)
        try:
            pedido = urllib.request.Request(alvo, headers={"User-Agent": USER_AGENT})
            with _abridor.open(pedido, timeout=60) as r:
                if not r.geturl().startswith(BASE):
                    raise ErroFonte(f"{url} redirecionou para fora do site da Itaipu ({r.geturl()}); não baixado.")
                corpo = r.read()
            time.sleep(INTERVALO)
            return corpo
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, ConnectionError, UnicodeError, ValueError) as exc:
            erro = exc
    raise ErroFonte(f"Não foi possível baixar {url}: {erro}")
