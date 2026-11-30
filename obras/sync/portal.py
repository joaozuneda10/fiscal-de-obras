"""Cliente da API de dados do Portal da Transparência (CGU).

O código de um documento no Portal é UG (6 dígitos) + gestão (5) + número (12),
por exemplo 393003 39252 2025NE001640. O Obrasgov.br informa a UG e o número do
empenho, mas não a gestão: a maioria dos órgãos usa 00001; autarquias, fundações e
universidades usam a própria (DNIT 39252, FNDE 15253, UFPR 15232...). A gestão de cada
UG é descoberta uma vez e guardada em UnidadeGestora.

Testado ao vivo em 29/11/2026. Documento inexistente volta como 200 com corpo vazio.
"""

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings

from .cliente import ErroFonte

log = logging.getLogger(__name__)

BASE_URL = "https://api.portaldatransparencia.gov.br/api-de-dados/"
GESTAO_PADRAO = "00001"
TAMANHO_PAGINA_PORTAL = 15
MAX_PAGINAS = 200  # trava de segurança: 3.000 empenhos num só documento
TENTATIVAS = 4
# O Portal limita as consultas por minuto (cerca de 90 durante o dia). 0,7 s entre chamadas fica abaixo disso.
INTERVALO = 0.7


class ChaveAusente(Exception):
    pass


def reais(texto):
    """'1.234.408,72' -> Decimal('1234408.72'); '-' ou vazio -> None."""
    if texto in (None, "", "-"):
        return None
    try:
        return Decimal(str(texto).replace(".", "").replace(",", "."))
    except InvalidOperation:
        return None


def data_br(texto):
    try:
        return datetime.strptime(texto, "%d/%m/%Y").date()
    except (TypeError, ValueError):
        return None


def codigo_documento(ug, gestao, numero):
    return f"{int(ug):06d}{gestao}{numero}"


class ClientePortal:
    def __init__(self, chave=None, intervalo=INTERVALO, timeout=60):
        self.chave = chave if chave is not None else settings.PORTAL_TRANSPARENCIA_API_KEY
        if not self.chave:
            raise ChaveAusente("Defina PORTAL_TRANSPARENCIA_API_KEY para consultar o Portal da Transparência.")
        self.intervalo = intervalo
        self.timeout = timeout
        self.chamadas = 0
        self._ultima = 0.0

    def _get(self, recurso, params=None):
        url = BASE_URL + recurso + (f"?{urllib.parse.urlencode(params)}" if params else "")
        ultimo_erro = None
        for tentativa in range(1, TENTATIVAS + 1):
            espera = self.intervalo - (time.monotonic() - self._ultima)
            if espera > 0:
                time.sleep(espera)
            self._ultima = time.monotonic()
            self.chamadas += 1
            try:
                req = urllib.request.Request(url, headers={"Accept": "application/json", "chave-api-dados": self.chave, "User-Agent": "fiscal-de-obras/0.1"})
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    corpo = resp.read()
                return json.loads(corpo) if corpo.strip() else None
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    return None
                if exc.code in (401, 403):
                    raise ErroFonte(f"Portal recusou a chave ({exc.code}).") from exc
                ultimo_erro = exc
                # 429: passou do limite por minuto. Espera a janela virar.
                time.sleep(60 if exc.code == 429 else 3 * tentativa)
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ConnectionError) as exc:
                ultimo_erro = exc
                time.sleep(3 * tentativa)
            log.warning("Portal: falha em %s (tentativa %s/%s): %s", url, tentativa, TENTATIVAS, ultimo_erro)
        raise ErroFonte(f"Portal da Transparência sem resposta em {recurso} ({ultimo_erro})")

    def documento(self, codigo):
        d = self._get(f"despesas/documentos/{codigo}")
        return d if d and d.get("documento") else None

    def descobrir_gestao(self, ug, hoje=None, dias=12):
        """Lista empenhos da UG em dias úteis recentes e lê a gestão do código do primeiro achado."""
        dia = hoje or date.today()
        tentados = 0
        while tentados < dias:
            dia -= timedelta(days=1 if tentados < 4 else 7)
            if dia.weekday() >= 5:
                continue
            tentados += 1
            r = self._get("despesas/documentos", {"unidadeGestora": f"{int(ug):06d}", "dataEmissao": dia.strftime("%d/%m/%Y"), "fase": 1, "pagina": 1})
            if r:
                return r[0]["documento"][6:11], r[0].get("ug", "")
        return None, ""

    def relacionados(self, codigo_empenho):
        return self._get("despesas/documentos-relacionados", {"codigoDocumento": codigo_empenho, "fase": 1}) or []

    def impactados(self, codigo, fase):
        itens, pagina = [], 1
        while True:
            r = self._get("despesas/empenhos-impactados", {"codigoDocumento": codigo, "fase": fase, "pagina": pagina}) or []
            itens.extend(r)
            if len(r) < TAMANHO_PAGINA_PORTAL:
                return itens
            if pagina >= MAX_PAGINAS:
                # Devolver só parte faria o empenho procurado sair com pago zero.
                raise ErroFonte(f"{codigo}: mais de {MAX_PAGINAS} páginas de empenhos impactados; consulta interrompida sem gravar.")
            pagina += 1

    def pagamentos(self, codigo_empenho):
        """Soma o liquidado e o pago (inclusive restos a pagar) deste empenho.

        Uma liquidação ou ordem bancária pode atender vários empenhos; o valor de cada um
        vem de empenhos-impactados. Ou soma tudo, ou levanta erro: nunca um total parcial.
        """
        liquidado = pago = Decimal("0")
        docs = self.relacionados(codigo_empenho)
        for d in docs:
            fase = {"Liquidação": 2, "Pagamento": 3}.get(d.get("fase"))
            if not fase:
                continue
            for item in self.impactados(d["documento"], fase):
                if item.get("empenho") != codigo_empenho:
                    continue
                if fase == 2:
                    liquidado += reais(item.get("valorLiquidado")) or 0
                else:
                    pago += (reais(item.get("valorPago")) or 0) + (reais(item.get("valorRestoPago")) or 0)
        return liquidado, pago, len(docs)
