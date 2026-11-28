"""Cliente da API pública do Obrasgov.br.

Regra de integridade: ou uma consulta paginada vem inteira, ou levanta erro.
Nunca devolve resultado parcial, para a sincronização não gravar um retrato incompleto.
"""

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from django.conf import settings

log = logging.getLogger(__name__)

TAMANHO_PAGINA = 200  # máximo aceito pela API
TENTATIVAS = 4


class ErroFonte(Exception):
    """A fonte não respondeu de forma confiável."""


class ClienteObrasgov:
    def __init__(self, base_url=None, timeout=120, paralelo=4):
        self.base_url = base_url or settings.OBRASGOV_API_URL
        self.timeout = timeout
        self.paralelo = paralelo

    def _get(self, recurso, params):
        url = f"{self.base_url}{recurso}?{urllib.parse.urlencode(params)}"
        ultimo_erro = None
        for tentativa in range(1, TENTATIVAS + 1):
            try:
                req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "fiscal-de-obras/0.1"})
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return json.load(resp)
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ConnectionError) as exc:
                ultimo_erro = exc
                log.warning("Falha em %s (tentativa %s/%s): %s", url, tentativa, TENTATIVAS, exc)
                time.sleep(2 * tentativa)
        raise ErroFonte(f"{recurso}: sem resposta após {TENTATIVAS} tentativas ({ultimo_erro})")

    def data_atualizacao(self):
        return self._get("data-atualizacao", {}).get("data_ultima_atualizacao")

    def listar(self, recurso, **filtros):
        """Baixa todas as páginas de um recurso e confere o total informado pela fonte."""
        primeira = self._get(recurso, {**filtros, "pagina": 1, "tamanho_da_pagina": TAMANHO_PAGINA})
        total_paginas = primeira["total_pages"]
        total_itens = primeira["total_items"]
        registros = list(primeira["data"])

        def pagina(n):
            return self._get(recurso, {**filtros, "pagina": n, "tamanho_da_pagina": TAMANHO_PAGINA})["data"]

        with ThreadPoolExecutor(max_workers=self.paralelo) as pool:
            for dados in pool.map(pagina, range(2, total_paginas + 1)):
                registros.extend(dados)

        log.info("%s %s: %s registros (fonte informa %s)", recurso, filtros or "", len(registros), total_itens)
        return registros, total_itens
