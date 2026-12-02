"""Empresas e entidades do Paraná nas listas públicas de responsáveis do TCU.

Fonte: certidoes.apps.tcu.gov.br/api/publico/responsaveis-{lista}, POST JSON {"uf": "PR"}
(formato capturado no Mac em 02/12/2026). A nuvem não alcança o TCU: roda no Mac.

Só entram registros com CNPJ. As listas também trazem pessoas físicas com CPF completo; elas
não são gravadas (LGPD e porque o requerimento pergunta sobre repasses a entidades). Por isso a
lista de inabilitados (só CPF) nem é consultada.
"""

import json
import logging
import re
import time
import urllib.error
import urllib.request
from datetime import date
from urllib.parse import urlsplit

from django.utils import timezone

from obras.sync.cliente import ErroFonte
from obras.sync.servico import DadoIncompleto

from ..gravacao import abrir_coleta, cod_municipio, fechar_coleta, municipios_por_nome, publicar
from ..models import Coleta, Fonte, Tipo

log = logging.getLogger(__name__)

URL = "https://certidoes.apps.tcu.gov.br/api/publico/responsaveis-{lista}"
LISTAS = {"inidoneos": Tipo.INIDONEA, "contas-irregulares": Tipo.CONTAS_IRREGULARES}
INTERVALO = 3.0
ESPERA_429 = 60
TENTATIVAS = 4
# 02/12/2026: 1.484 registros de contas irregulares no PR. Menos que isto é resposta quebrada.
MINIMO_CONTAS_IRREGULARES = 500
CAMPOS_OBRIGATORIOS = {"nome", "tipoRegistro", "numeroRegistro", "municipio", "uf", "linkAcompanhamentoProcesso"}
CAMPOS_GUARDADOS = (
    "nome", "tipoRegistro", "municipio", "uf", "numeroProcessoFormatado", "numeroAcordaoFormatado",
    "dataAcordao", "dataTransitoEmJulgado", "dataFinalSancao", "linkDeliberacoesProcesso",
    "linkAcompanhamentoProcesso", "codigoProcesso", "seProcessoGestao",
)


def data_tcu(valor):
    """Aceita ISO ("2026-01-23", "2026-01-23T00:00:00") e brasileira ("23/01/2026")."""
    t = str(valor or "").strip()
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", t) or re.match(r"(\d{2})/(\d{2})/(\d{4})", t)
    if not m:
        return None
    a, b, c = (int(x) for x in m.groups())
    try:
        return date(a, b, c) if a > 31 else date(c, b, a)
    except ValueError:
        return None


# Os links vão para a tela como "fonte oficial": só https e só domínios do TCU.
HOSTS_TCU = {"conecta-tcu.apps.tcu.gov.br", "contas.tcu.gov.br", "pesquisa.apps.tcu.gov.br", "portal.tcu.gov.br"}


def link_tcu(valor):
    """O link, se for https num domínio do TCU; senão ""."""
    texto = str(valor or "").strip()
    # Barra invertida, espaço e controle: o navegador lê o host diferente do urlsplit ("https://x.com\\@contas.tcu.gov.br").
    if re.search(r"[\\\s\x00-\x1f]", texto):
        return ""
    try:
        u = urlsplit(texto)
        if u.scheme != "https" or u.username is not None or u.password is not None or u.port is not None:
            return ""
    except ValueError:  # u.port lança ValueError em ":abc" ou ":99999"
        return ""
    return u.geturl() if (u.hostname or "") in HOSTS_TCU else ""


def so_digitos(valor):
    return re.sub(r"\D", "", valor or "")


def ler(lista, itens):
    """Itens da resposta do TCU -> dicts para gravacao.gravar. Descarta CPF e outras UFs."""
    if not isinstance(itens, list):
        raise DadoIncompleto(f"TCU {lista}: resposta não é uma lista ({type(itens).__name__}).")
    tipo = LISTAS[lista]
    faltando = [r for r in itens if not isinstance(r, dict) or not CAMPOS_OBRIGATORIOS <= r.keys()]
    if faltando:
        raise DadoIncompleto(f"TCU {lista}: {len(faltando)} registro(s) sem os campos {sorted(CAMPOS_OBRIGATORIOS)}. Formato mudou?")
    saida = []
    for r in itens:
        cnpj = so_digitos(r.get("numeroRegistro"))
        if r.get("tipoRegistro") != "CNPJ" or len(cnpj) != 14 or (r.get("uf") or "").upper() != "PR":
            continue
        processo = r.get("numeroProcessoFormatado") or ""
        acordao = r.get("numeroAcordaoFormatado") or ""
        detalhe = ""
        if tipo == Tipo.INIDONEA and r.get("dataFinalSancao"):
            fim = data_tcu(r["dataFinalSancao"])
            detalhe = f"Proibida de licitar com a União até {fim:%d/%m/%Y}" if fim else ""
        elif tipo == Tipo.CONTAS_IRREGULARES:
            detalhe = "Contas julgadas irregulares pelo TCU (Cadirreg)"
        saida.append({
            # Mesmo CNPJ pode estar em vários processos: um apontamento por processo.
            "chave": f"{tipo}:{r.get('codigoProcesso') or processo}:{cnpj}",
            "tipo": tipo,
            "municipio_nome": (r.get("municipio") or "").strip().title(),
            "titulo": (r.get("nome") or "").strip(),
            "entidade": (r.get("nome") or "").strip()[:300],
            "cnpj": cnpj,
            "data_referencia": data_tcu(r.get("dataTransitoEmJulgado")),
            "processo": processo[:40],
            "numero": f"Acórdão {acordao}" if acordao else "",
            "detalhe": detalhe,
            "url_fonte": link_tcu(r.get("linkAcompanhamentoProcesso")),
            "url_extra": link_tcu(r.get("linkDeliberacoesProcesso")),
            "dados_fonte": {k: r.get(k) for k in CAMPOS_GUARDADOS if k in r},
        })
    return saida


class ClienteTCU:
    def __init__(self, intervalo=INTERVALO, timeout=120):
        self.intervalo = intervalo
        self.timeout = timeout
        self.chamadas = 0
        self._ultima = 0.0

    def lista(self, nome):
        corpo = json.dumps({"uf": "PR"}).encode()
        cabecalhos = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "fiscal-de-obras/0.1 (consulta publica)"}
        ultimo_erro = None
        for tentativa in range(1, TENTATIVAS + 1):
            espera = self.intervalo - (time.monotonic() - self._ultima)
            if espera > 0:
                time.sleep(espera)
            self._ultima = time.monotonic()
            self.chamadas += 1
            try:
                req = urllib.request.Request(URL.format(lista=nome), data=corpo, headers=cabecalhos)
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                ultimo_erro = exc
                if exc.code == 429:
                    time.sleep(ESPERA_429)
                    continue
                if exc.code < 500:
                    break
            except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as exc:
                ultimo_erro = exc
            log.warning("TCU %s (tentativa %s/%s): %s", nome, tentativa, TENTATIVAS, ultimo_erro)
            time.sleep(5 * tentativa)
        raise ErroFonte(f"TCU {nome}: sem resposta confiável ({ultimo_erro})")


def sincronizar_tcu(cliente=None, hoje=None):
    hoje = hoje or timezone.localdate()
    coleta = abrir_coleta(Fonte.TCU)
    totais, avisos = {}, []
    try:
        cliente = cliente or ClienteTCU()
        itens = []
        for nome in LISTAS:
            bruto = cliente.lista(nome)
            lidos = ler(nome, bruto)
            totais[f"{nome}_no_pr"] = len(bruto) if isinstance(bruto, list) else 0
            totais[f"{nome}_cnpj"] = len(lidos)
            itens += lidos
        if totais["contas-irregulares_no_pr"] < MINIMO_CONTAS_IRREGULARES:
            raise DadoIncompleto(f"O TCU devolveu {totais['contas-irregulares_no_pr']} registros de contas irregulares no PR; esperado mais de {MINIMO_CONTAS_IRREGULARES}.")
        if not totais["contas-irregulares_cnpj"]:
            raise DadoIncompleto("Nenhum registro de contas irregulares com CNPJ no PR (eram 270 em 02/12/2026). Formato mudou?")
        municipios = municipios_por_nome()
        sem_municipio = []
        for i in itens:
            i["municipio_id"] = cod_municipio(i["municipio_nome"], municipios)
            if i["municipio_id"] is None:
                sem_municipio.append(i["municipio_nome"] or "(vazio)")
        sem_link = [i["chave"] for i in itens if not i["url_fonte"]]
        if sem_link:
            raise DadoIncompleto(f"{len(sem_link)} registro(s) do TCU sem link de acompanhamento https do TCU (ex.: {sem_link[0]}). Formato mudou?")
        totais["chamadas_tcu"] = cliente.chamadas
        if sem_municipio:
            avisos.append(f"Município não reconhecido em {len(sem_municipio)} registro(s): {', '.join(sorted(set(sem_municipio))[:10])}. Ficam fora do mapa, só na lista.")
        return publicar(coleta, itens, set(LISTAS.values()), hoje, totais, avisos)
    except Exception as exc:
        fechar_coleta(coleta, Coleta.Status.FALHA, totais, avisos, f"{type(exc).__name__}: {exc}")
        log.exception("Coleta do TCU %s falhou", coleta.pk)
        raise
