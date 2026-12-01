"""Obras paralisadas com verba federal declaradas pelos municípios ao TCE-PR (PIT).

Fonte: Portal Informação para Todos (pit.tce.pr.gov.br), público e sem chave, mas só em HTML.
A rede da nuvem não alcança o PIT: o comando roda no Mac, como o sync_gastos.

Fluxo (testado em 30/11/2026, amostras em obras/tests/amostras_tcepr):
1. Uma consulta traz todas as paralisadas do estado (1.096, ~3,3 MB, sem paginação).
   Ficam as que citam "Federal" na coluna Fonte de Recurso (188). O filtro idsFonteRecurso=4
   do PIT não serve: devolve só as 37 de fonte exclusivamente federal.
2. Para cada obra nova, ou consultada há mais de ATUALIZAR_FICHA_DIAS: ficha (motivo, objeto
   completo), aba Convênio (nº do convênio federal) e aba Contrato (contratada e CNPJ).
3. Obra que sai da lista fica marcada com a data (pode ter sido retomada); nunca é apagada.
4. Gera os pares candidatos com o Obrasgov.br (pares_tcepr.py).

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
from django.db import transaction
from django.utils import timezone

from obras.models import Municipio, ObraTCEPR, Sincronizacao, SincronizacaoTCEPR

from .cliente import ErroFonte
from .normalizacao import normalizar_nome
from .pares_tcepr import gerar_pares
from .servico import DadoIncompleto, SincronizacaoEmAndamento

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
QUEDA_MAXIMA = 0.3  # federais: queda de mais de 30% de uma vez para a coleta, sem marcar ninguém como saído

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


def ler_aba(html, cabecalho):
    """Linhas de uma aba, ou None quando a resposta não é a grade esperada (página de erro, de
    manutenção ou a grade de outra aba). Grade sem nenhum registro é válida e devolve [].

    Cada aba tem um cabeçalho próprio ("N° Convênio" na de convênios, "Contratados" na de
    contratos): só vale a tabela com esse cabeçalho, e é essa mesma tabela que se lê.
    """
    sopa = BeautifulSoup(html, "html.parser")
    tem_grade = any(cabecalho in _cabecalhos(t) for t in sopa.find_all("table"))
    if not tem_grade and "nenhum registro" not in sopa.get_text(" ").lower():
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

# Grafias do PIT diferentes das do IBGE.
ALIAS_MUNICIPIO = {"munhoz de mello": "munhoz de melo"}


def _municipios_por_nome():
    return {m.nome_normalizado: m.cod_ibge for m in Municipio.objects.all()}


def cod_municipio(nome_pit, municipios):
    n = normalizar_nome(nome_pit)
    return municipios.get(ALIAS_MUNICIPIO.get(n, n))


def sincronizar_tcepr(cliente=None, hoje=None, limite=None, gerar=True):
    """Atualiza as obras paralisadas do PIT e os pares candidatos. Devolve a SincronizacaoTCEPR."""
    hoje = hoje or timezone.localdate()
    if not Sincronizacao.objects.filter(status=Sincronizacao.Status.OK).exists():
        raise SincronizacaoEmAndamento("Rode o sync_obras antes: ainda não há obras sincronizadas.")
    with transaction.atomic():
        limite_tempo = timezone.now() - timedelta(hours=6)
        if SincronizacaoTCEPR.objects.filter(status=Sincronizacao.Status.EXECUTANDO, iniciada_em__gte=limite_tempo).exists():
            raise SincronizacaoEmAndamento("Já existe uma sincronização do TCE-PR em andamento.")
        sinc = SincronizacaoTCEPR.objects.create()

    totais, avisos = {}, []
    try:
        cliente = cliente or ClientePIT()
        todas, federais = ler_lista(cliente.lista_paralisadas())
        totais.update(paralisadas_no_pit=len(todas), federais=len(federais))
        ativas_antes = ObraTCEPR.objects.filter(ativa_na_fonte=True).count()
        if len(todas) < MINIMO_PARALISADAS or not federais:
            raise DadoIncompleto(f"O PIT devolveu {len(todas)} paralisadas ({len(federais)} federais); esperado mais de {MINIMO_PARALISADAS}. Formato ou filtro mudou?")
        if ativas_antes and len(federais) < ativas_antes * (1 - QUEDA_MAXIMA):
            raise DadoIncompleto(f"Federais caíram de {ativas_antes} para {len(federais)} de uma vez; nada foi marcado como saído. Conferir o PIT à mão.")

        municipios = _municipios_por_nome()
        existentes = {o.id_pit: o for o in ObraTCEPR.objects.all()}
        prazo_ficha = timezone.now() - timedelta(days=ATUALIZAR_FICHA_DIAS)
        sem_municipio, fichas_vazias, abas_invalidas, fichas = [], [], [], 0
        for linha in federais:
            id_pit = linha["_id"]
            obra = existentes.get(id_pit)
            consultada = obra.dados_fonte.get("_fichas_em") if obra else None
            precisa_ficha = obra is None or not consultada or consultada < prazo_ficha.isoformat()
            ficha = None
            if precisa_ficha and (limite is None or fichas < limite):
                fichas += 1
                ficha = ler_ficha(cliente.ficha(id_pit))
                if not (ficha.get("Nome da Obra") or ficha.get("Descrição do Objeto")):
                    # Ficha vazia (página de erro ou formato novo): não sobrescreve o que já estava gravado.
                    fichas_vazias.append(id_pit)
                    ficha = None
            if ficha is not None:
                anteriores = obra.dados_fonte if obra else {}
                convenios = ler_convenios(cliente.aba("Convenio", id_pit))
                contratos = ler_contratos(cliente.aba("Contrato", id_pit))
                agora = timezone.now().isoformat()
                # _ficha_lida_em: data mostrada na tela. _fichas_em: ficha e abas completas (controla a releitura).
                brutos = {"lista": linha, "ficha": ficha, "convenios": anteriores.get("convenios", []), "contratos": anteriores.get("contratos", []), "_ficha_lida_em": agora}
                if convenios is not None:
                    brutos["convenios"] = convenios
                if contratos is not None:
                    brutos["contratos"] = contratos
                if convenios is None or contratos is None:
                    # Aba inválida: mantém o que havia e não marca a data, para tentar de novo na próxima rodada.
                    abas_invalidas.append(id_pit)
                else:
                    brutos["_fichas_em"] = agora
            elif obra:
                brutos = {**obra.dados_fonte, "lista": linha}
            else:
                brutos = {"lista": linha}
            campos = montar_campos(linha, brutos.get("ficha", {}), brutos.get("convenios", []), brutos.get("contratos", []))
            cod = cod_municipio(linha.get("Municipio", ""), municipios)
            if cod is None:
                sem_municipio.append(linha.get("Municipio", ""))
            with transaction.atomic():
                ObraTCEPR.objects.update_or_create(id_pit=id_pit, defaults={
                    **campos, "municipio_id": cod, "url_detalhe": URL_DETALHE.format(id=id_pit), "dados_fonte": brutos,
                    "ativa_na_fonte": True, "saiu_da_fonte_em": None, "sincronizacao": sinc,
                })
        ids = {linha["_id"] for linha in federais}
        sairam = ObraTCEPR.objects.filter(ativa_na_fonte=True).exclude(id_pit__in=ids).update(ativa_na_fonte=False, saiu_da_fonte_em=hoje)
        totais.update(novas=len(ids - set(existentes)), sairam_da_lista=sairam, fichas_consultadas=fichas, chamadas_pit=cliente.chamadas)
        if fichas_vazias:
            avisos.append(f"Ficha sem nome nem objeto em {len(fichas_vazias)} obra(s) (ex.: {', '.join(fichas_vazias[:5])}); dados anteriores mantidos, nova tentativa na próxima rodada.")
        if abas_invalidas:
            avisos.append(f"Aba Convênio ou Contrato inválida em {len(abas_invalidas)} obra(s) (ex.: {', '.join(abas_invalidas[:5])}); dados anteriores mantidos, nova tentativa na próxima rodada.")
        if sem_municipio:
            avisos.append(f"Município não reconhecido em {len(sem_municipio)} obra(s): {', '.join(sorted(set(sem_municipio))[:10])}. Ficam sem par.")
        if gerar:
            totais["pares"] = gerar_pares()
        SincronizacaoTCEPR.objects.filter(pk=sinc.pk).update(status=Sincronizacao.Status.OK, totais=totais, avisos=avisos, concluida_em=timezone.now())
    except Exception as exc:
        SincronizacaoTCEPR.objects.filter(pk=sinc.pk).update(
            status=Sincronizacao.Status.FALHA, totais=totais, avisos=avisos, erro=f"{type(exc).__name__}: {exc}", concluida_em=timezone.now()
        )
        log.exception("Sincronização do TCE-PR %s falhou", sinc.pk)
        raise
    sinc.refresh_from_db()
    return sinc
