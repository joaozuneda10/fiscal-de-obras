"""Obras paralisadas com recurso federal declaradas pelos municípios ao TCE-PR (PIT).

Fonte: Portal Informação para Todos (pit.tce.pr.gov.br), público e sem chave, mas só em HTML.
A rede da nuvem não alcança o PIT: o comando roda no Mac, como o sync_gastos.
Leitura e cliente vieram do PR #7 (testados em 30/11/2026); aqui não há pareamento com obras.

Fluxo:
1. Uma consulta traz todas as paralisadas do estado (~1.100, ~3,3 MB, sem paginação).
   Ficam as que citam "Federal" na coluna Fonte de Recurso (188 em 30/11/2026). O filtro
   idsFonteRecurso=4 do PIT não serve: devolve só as de fonte exclusivamente federal.
2. Para cada obra nova, ou lida há mais de ATUALIZAR_FICHA_DIAS: ficha (motivo, objeto),
   aba Convênio (nº do convênio federal) e aba Contrato (contratada e CNPJ).
3. Obra que sai da lista fica marcada com a data (pode ter sido retomada); nunca é apagada.

O PIT devolve 429 acima de ~1 consulta a cada 1,5 s: o cliente espera INTERVALO entre consultas.
O dado é declaratório: o município informa e pode não atualizar.
"""

import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from bs4 import BeautifulSoup
from django.utils import timezone

from obras.sync.cliente import ErroFonte
from obras.sync.servico import DadoIncompleto

from ..gravacao import abrir_coleta, cita_itaipu, cod_municipio, fechar_coleta, municipios_por_nome, publicar
from ..models import Apontamento, Coleta, Fonte, Tipo

log = logging.getLogger(__name__)

BASE = "https://pit.tce.pr.gov.br"
URL_LISTA = BASE + "/Obra/ObraConsulta/Pesquisa"
URL_DETALHE = BASE + "/Obra/ObraDetalhes/Detalhes/{id}"
URL_ABA = BASE + "/Obra/ObraDetalhes/{aba}?idIntervencao={id}"
SITUACAO_PARALISADA = "2"
INTERVALO = 2.5  # segundos entre consultas ao PIT
ESPERA_429 = 60
TENTATIVAS = 4
ATUALIZAR_FICHA_DIAS = 7
# Em 30/11/2026 eram 1.096 paralisadas. Menos que isto indica fonte quebrada, não obras retomadas.
MINIMO_PARALISADAS = 500

RE_ID = re.compile(r"/Detalhes/(\d+)")
RE_DATA = re.compile(r"(\d{2})/(\d{2})/(\d{4})")
RE_PCT = re.compile(r"(\d+(?:[.,]\d+)?)\s*%")


# Leitura do HTML (funções puras) -------------------------------------------------------------

def texto(valor):
    """Espaços normalizados e acentuação corrompida na origem corrigida ("ModernizaÃ§Ã£o")."""
    t = " ".join((valor or "").split())
    if "Ã" in t or "Â" in t:
        # UTF-8 lido como Windows-1252 (ou Latin-1) na origem; se não desfizer limpo, fica como veio.
        for codificacao in ("cp1252", "latin-1"):
            try:
                return t.encode(codificacao).decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError):
                continue
    return t


def numero_br(valor):
    """'1.235.500,00' -> Decimal('1235500.00'); vazio ou inválido -> None."""
    t = re.sub(r"[^\d,.-]", "", valor or "").replace(".", "").replace(",", ".")
    try:
        return Decimal(t).quantize(Decimal("0.01")) if t else None
    except InvalidOperation:
        return None


def data_br(valor):
    m = RE_DATA.search(valor or "")
    if not m:
        return None
    try:
        return date(int(m[3]), int(m[2]), int(m[1]))
    except ValueError:
        return None


def percentual(valor):
    m = RE_PCT.search(valor or "")
    return Decimal(m[1].replace(",", ".")).quantize(Decimal("0.01")) if m else None


def _cabecalhos(tabela):
    return [texto(th.get_text(" ")) for th in tabela.find_all("th")]


def tabela_grid(html, exigir=None):
    """Linhas da grade do PIT como dicionários {cabeçalho: texto}, mais o link da última coluna.

    Com `exigir`, usa a primeira tabela que tenha um desses cabeçalhos (e não a primeira da página)."""
    sopa = BeautifulSoup(html, "html.parser")
    tabelas = sopa.find_all("table")
    if exigir:
        tabelas = [t for t in tabelas if set(_cabecalhos(t)) & exigir]
    if not tabelas:
        return []
    tabela = tabelas[0]
    cabecalhos = _cabecalhos(tabela)
    linhas = []
    for tr in tabela.select("tbody tr"):
        tds = tr.find_all("td", recursive=False)
        if not tds or len(tds) < len(cabecalhos) - 1:
            continue  # linha "nenhum registro encontrado"
        linha = {cab or f"col{i}": texto(td.get_text(" ")) for i, (cab, td) in enumerate(zip(cabecalhos, tds))}
        a = tr.find("a", href=RE_ID)
        if a:
            linha["_id"] = RE_ID.search(a["href"])[1]
        linhas.append(linha)
    return linhas


def ler_lista(html):
    """Paralisadas da consulta do PIT. Devolve (todas, federais)."""
    linhas = tabela_grid(html)
    federais = [linha for linha in linhas if "federal" in linha.get("Fonte de Recurso", "").lower() and linha.get("_id")]
    return linhas, federais


def ler_ficha(html):
    """Pares rótulo/valor da ficha (spans .descricao e .dados no mesmo bloco)."""
    sopa = BeautifulSoup(html, "html.parser")
    campos = {}
    for desc in sopa.select("span.descricao"):
        dados = desc.find_previous_sibling("span", class_="dados") or desc.find_next_sibling("span", class_="dados")
        rotulo = texto(desc.get_text(" "))
        if dados and rotulo and rotulo not in campos:
            campos[rotulo] = texto(dados.get_text(" "))
    return campos


CABECALHOS_ABAS = {"N° Convênio", "Contratados"}


def ler_aba(html, cabecalho):
    """Linhas de uma aba, ou None quando a resposta não é a grade esperada (página de erro, de
    manutenção ou a grade de outra aba). Grade sem nenhum registro é válida e devolve [].

    Cada aba tem um cabeçalho próprio ("N° Convênio" na de convênios, "Contratados" na de
    contratos): só vale a tabela com esse cabeçalho, e é essa mesma tabela que se lê.
    """
    sopa = BeautifulSoup(html, "html.parser")
    cabecalhos = {c for t in sopa.find_all("table") for c in _cabecalhos(t)}
    if cabecalho not in cabecalhos:
        # Grade de outra aba (mesmo vazia, com "nenhum registro") não vale: apagaria o que estava gravado.
        if cabecalhos & (CABECALHOS_ABAS - {cabecalho}):
            return None
        if "nenhum registro" not in sopa.get_text(" ").lower():
            return None
    return tabela_grid(html, exigir={cabecalho})


def ler_convenios(html):
    return ler_aba(html, "N° Convênio")


def ler_contratos(html):
    return ler_aba(html, "Contratados")


def montar_campos(linha, ficha, convenios, contratos):
    """Campos da ObraTCEPR a partir da linha da lista e das abas (quando consultadas)."""
    ultima = linha.get("Última Medição", "")
    campos = {
        "municipio_nome": linha.get("Municipio", "").title(),
        "descricao": ficha.get("Descrição do Objeto") or linha.get("Nome da Intervenção", ""),
        "valor": numero_br(linha.get("Valor Estimado(R$)")),
        "percentual_executado": percentual(ultima),
        "dt_ultima_medicao": data_br(ultima),
        "motivo_paralisacao": ficha.get("Motivo da Paralisação", ""),
    }
    if ficha.get("Nome da Obra") and ficha["Nome da Obra"].lower() not in campos["descricao"].lower():
        campos["descricao"] = f"{ficha['Nome da Obra']}: {campos['descricao']}"
    federais = [c for c in convenios if "federal" in c.get("N° Convênio", "").lower()]
    campos["numero_convenio"] = "; ".join(c["N° Convênio"].split(" - ")[0] for c in federais)[:60]
    campos["concedente"] = ""
    contratadas, cnpjs = [], []
    for c in contratos:
        bruto = c.get("Contratados", "")
        m = re.search(r"\(?(\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2})\)?", bruto)
        nome = texto(bruto.replace(m[0], "")) if m else bruto
        if nome and nome not in contratadas:
            contratadas.append(nome)
        if m:
            cnpjs.append(re.sub(r"\D", "", m[1]))
    campos["contratada"] = "; ".join(contratadas)[:300]
    # Um CNPJ só quando há um contrato (ou todos com a mesma empresa); com vários, fica vazio.
    campos["cnpj_contratada"] = cnpjs[0] if cnpjs and len(set(cnpjs)) == 1 else ""
    return campos


# Rede ------------------------------------------------------------------------------------------

class ClientePIT:
    def __init__(self, intervalo=INTERVALO, timeout=120):
        self.intervalo = intervalo
        self.timeout = timeout
        self.chamadas = 0
        self._ultima = 0.0

    def _abrir(self, url, dados=None):
        corpo = urllib.parse.urlencode(dados).encode() if dados is not None else None
        cabecalhos = {
            "User-Agent": "fiscal-de-obras/0.1 (consulta publica; 1 requisicao a cada 2,5 s)",
            "X-Requested-With": "XMLHttpRequest",
            "Referer": BASE + "/Obra/ObraConsulta/Index",
        }
        ultimo_erro = None
        for tentativa in range(1, TENTATIVAS + 1):
            espera = self.intervalo - (time.monotonic() - self._ultima)
            if espera > 0:
                time.sleep(espera)
            self._ultima = time.monotonic()
            self.chamadas += 1
            try:
                req = urllib.request.Request(url, data=corpo, headers=cabecalhos)
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    final = resp.geturl()
                    html = resp.read().decode("utf-8", errors="replace")
                if "sso" in final.lower() or "login" in final.lower():
                    raise ErroFonte(f"{url}: o PIT pediu login (foi para {final}).")
                return html
            except urllib.error.HTTPError as exc:
                ultimo_erro = exc
                if exc.code == 429:
                    log.warning("PIT pediu para esperar (429); aguardando %s s", ESPERA_429)
                    time.sleep(ESPERA_429)
                    continue
                if exc.code < 500:
                    break
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                ultimo_erro = exc
            log.warning("Falha em %s (tentativa %s/%s): %s", url, tentativa, TENTATIVAS, ultimo_erro)
            time.sleep(5 * tentativa)
        raise ErroFonte(f"{url}: sem resposta confiável ({ultimo_erro})")

    def lista_paralisadas(self):
        return self._abrir(URL_LISTA, {"idsSituacao": SITUACAO_PARALISADA})

    def ficha(self, id_pit):
        return self._abrir(URL_DETALHE.format(id=id_pit))

    def aba(self, nome, id_pit):
        return self._abrir(URL_ABA.format(aba=nome, id=id_pit))


# Gravação --------------------------------------------------------------------------------------


def montar_item(linha, brutos):
    """Apontamento (dict para gravacao.gravar) a partir da linha da lista e da ficha/abas guardadas."""
    ficha, convenios, contratos = brutos.get("ficha", {}), brutos.get("convenios", []), brutos.get("contratos", [])
    c = montar_campos(linha, ficha, convenios, contratos)
    detalhe = c["motivo_paralisacao"]
    if c["percentual_executado"] is not None:
        detalhe = f"{detalhe} · executado declarado: {c['percentual_executado']}%".strip(" ·")
    return {
        "chave": linha["_id"],
        "tipo": Tipo.PARALISADA,
        "municipio_nome": c["municipio_nome"],
        "titulo": c["descricao"],
        "entidade": c["contratada"],
        "cnpj": c["cnpj_contratada"],
        "valor": c["valor"],
        "data_referencia": c["dt_ultima_medicao"],
        "numero": c["numero_convenio"],
        "detalhe": detalhe[:2000],
        "itaipu": cita_itaipu(*(t for _, t in textos_itaipu(c["descricao"], brutos, linha))),
        "url_fonte": URL_DETALHE.format(id=linha["_id"]),
        "dados_fonte": brutos,
    }


def textos_itaipu(titulo, brutos, linha=None):
    """Textos onde se procura a Itaipu, com o lugar onde ficam no PIT (a tela mostra o trecho)."""
    ficha = brutos.get("ficha") or {}
    linha = linha or brutos.get("lista") or {}
    textos = [("Título", titulo), ("Ficha, Nome da Obra", ficha.get("Nome da Obra"))]
    for conv in brutos.get("convenios") or []:
        numero = conv.get("N° Convênio")
        for campo, valor in conv.items():
            if isinstance(valor, str):
                textos.append((f"Aba Convênio, {campo}" + (f" (convênio {numero})" if numero else ""), valor))
    textos.append(("Lista, Fonte de Recurso", linha.get("Fonte de Recurso")))
    return textos


def _ler_fichas(cliente, id_pit, anteriores):
    """Ficha e abas de uma obra. Devolve (brutos, problema) — problema é None, "ficha" ou "aba"."""
    ficha = ler_ficha(cliente.ficha(id_pit))
    if not (ficha.get("Nome da Obra") or ficha.get("Descrição do Objeto")):
        return None, "ficha"  # página de erro ou formato novo: não sobrescreve o que havia
    convenios = ler_convenios(cliente.aba("Convenio", id_pit))
    contratos = ler_contratos(cliente.aba("Contrato", id_pit))
    agora = timezone.now().isoformat()
    brutos = {
        "ficha": ficha,
        "convenios": anteriores.get("convenios", []) if convenios is None else convenios,
        "contratos": anteriores.get("contratos", []) if contratos is None else contratos,
        "_ficha_lida_em": agora,
    }
    if convenios is None or contratos is None:
        return brutos, "aba"  # sem _fichas_em: tenta de novo na próxima rodada
    brutos["_fichas_em"] = agora
    return brutos, None


def sincronizar_tcepr(cliente=None, hoje=None, limite=None):
    """Atualiza as paralisadas com recurso federal do PIT. Devolve a Coleta."""
    hoje = hoje or timezone.localdate()
    coleta = abrir_coleta(Fonte.TCEPR)
    totais, avisos = {}, []
    try:
        cliente = cliente or ClientePIT()
        todas, federais = ler_lista(cliente.lista_paralisadas())
        totais.update(paralisadas_no_pit=len(todas), federais=len(federais))
        if len(todas) < MINIMO_PARALISADAS or not federais:
            raise DadoIncompleto(f"O PIT devolveu {len(todas)} paralisadas ({len(federais)} federais); esperado mais de {MINIMO_PARALISADAS}. Formato ou filtro mudou?")

        municipios = municipios_por_nome()
        guardados = dict(Apontamento.objects.filter(fonte=Fonte.TCEPR).values_list("chave", "dados_fonte"))
        prazo = (timezone.now() - timedelta(days=ATUALIZAR_FICHA_DIAS)).isoformat()
        itens, problemas, sem_municipio, fichas = [], {"ficha": [], "aba": []}, [], 0
        for linha in federais:
            id_pit = linha["_id"]
            anteriores = guardados.get(id_pit, {})
            brutos = {k: v for k, v in anteriores.items() if k != "lista"}
            lida = anteriores.get("_fichas_em")
            if (not lida or lida < prazo) and (limite is None or fichas < limite):
                fichas += 1
                novos, problema = _ler_fichas(cliente, id_pit, anteriores)
                if problema:
                    problemas[problema].append(id_pit)
                if novos is not None:
                    brutos = novos
            brutos["lista"] = linha
            item = montar_item(linha, brutos)
            item["municipio_id"] = cod_municipio(linha.get("Municipio", ""), municipios)
            if item["municipio_id"] is None:
                sem_municipio.append(linha.get("Municipio", ""))
            itens.append(item)

        totais.update(fichas_consultadas=fichas, chamadas_pit=cliente.chamadas, itaipu=sum(i["itaipu"] for i in itens))
        if problemas["ficha"]:
            avisos.append(f"Ficha sem nome nem objeto em {len(problemas['ficha'])} obra(s) (ex.: {', '.join(problemas['ficha'][:5])}); dados anteriores mantidos.")
        if problemas["aba"]:
            avisos.append(f"Aba Convênio ou Contrato inválida em {len(problemas['aba'])} obra(s) (ex.: {', '.join(problemas['aba'][:5])}); nova tentativa na próxima rodada.")
        if sem_municipio:
            avisos.append(f"Município não reconhecido em {len(sem_municipio)} obra(s): {', '.join(sorted(set(sem_municipio))[:10])}. Ficam fora do mapa, só na lista.")
        return publicar(coleta, itens, {Tipo.PARALISADA}, hoje, totais, avisos)
    except Exception as exc:
        fechar_coleta(coleta, Coleta.Status.FALHA, totais, avisos, f"{type(exc).__name__}: {exc}")
        log.exception("Coleta do TCE-PR %s falhou", coleta.pk)
        raise
