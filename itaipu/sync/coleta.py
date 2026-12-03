"""Coleta dos PDFs da Itaipu e consolidação em instrumentos.

Como protege o dado (mesmo padrão das outras coletas):
1. A coleta é registrada antes de começar; se falhar, fica com o erro e nada muda.
2. Tudo é baixado e lido antes de gravar.
3. Se a lista de PDFs encolher mais de 30% de uma vez, aborta.
4. Gravação e consolidação numa transação só.
5. PDF já conhecido (mesma URL e mesmo hash) não é reprocessado. Se a URL passar a servir outro
   conteúdo, o arquivo anterior e suas linhas ficam inativos (não apagados) e o novo entra.
6. Cada PDF lido fica guardado em ITAIPU_PDF_DIR com o hash no nome: é a prova do que foi lido.
"""

import difflib
import hashlib
import tempfile
from pathlib import Path
import logging
import re
from collections import Counter, defaultdict
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from obras.models import Municipio
from obras.sync.normalizacao import normalizar_nome
from obras.sync.servico import DadoIncompleto, SincronizacaoEmAndamento

from ..models import Arquivo, Coleta, Conjunto, EntidadeLocal, Instrumento, Publicacao
from .destino import classificar, entidade_citada, municipios_citados
from .fonte import URL_TRANSPARENCIA, baixar as baixar_url, listar_pdfs
from .pdf import FormatoDesconhecido, linhas_convenios, linhas_patrocinios
from .valores import ler_valor, ler_valor_patrocinio

log = logging.getLogger(__name__)

QUEDA_MAXIMA = 0.3
# A partir deste relatório, os convênios separam o valor da Itaipu do valor total.
INICIO_VALOR_ITAIPU = (2022, 11)

ALERTA_VALOR_TOTAL = "valor total (relatório antigo não separa a parte da Itaipu)"
ALERTA_ILEGIVEL = "valor ilegível no PDF"
ALERTA_ITAIPU_ILEGIVEL = "parte da Itaipu ilegível no PDF"
ALERTA_TOTAL_NAO_INFORMADO = "o PDF não informa o valor total, só a parte da Itaipu: valor total fica sem número"
ALERTA_TOTAL_SO_ITAIPU = "aditamento informa só a parte da Itaipu, sem o valor total: valor total fica sem número (conferir no PDF)"
ALERTA_SEM_ORIGINAL = "original fora do período publicado (antes de nov/2019 ou não localizado)"
ALERTA_REPUBLICADO = "publicado mais de uma vez como instrumento original"
ALERTA_ADITAMENTO_SEM_DE_PARA = "aditamento com valor sem “De/Para”: conferir no PDF"
ALERTA_VAZADO = "valor lido descartando letras da coluna vizinha que vazaram na célula: conferir no PDF"
ALERTA_RESCINDIDO = "o termo de encerramento informa valor zero (rescisão antes de executar)"
ALERTA_BASE_TROCADA = "o valor original é o total do convênio; o atual é a parte da Itaipu informada no aditamento de {}"
ALERTA_SEM_REPASSE = "o PDF não informa valor (“não se aplica”): fora da soma"
ALERTA_NUMERO_REPETIDO = (
    "o PDF usa este número para instrumentos de beneficiários diferentes; cada um ficou separado, "
    "com sufixo “-2”, “-3”… depois do número"
)
ALERTA_ADITAMENTO_OUTRO_BENEFICIARIO = "há aditamento com beneficiário diferente do original: conferir no PDF"
# Grafias do mesmo beneficiário não separam ("FPTI BR" e "ITAIPU - BR", "SELVAGEMN", "Instituto" e
# "Sociedade"): um nome contém o outro, ou são parecidos (≥ 0,8), ou citam a mesma entidade da tabela.
# Nomes que citam municípios diferentes do PR nunca são o mesmo (APAE de Cascavel × APAE de Corbélia).
MESMO_BENEFICIARIO = 0.8
_SEM_PESO = {"br", "brasil", "pr"}


def categoria(conjunto, tipo):
    t = normalizar_nome(tipo)
    if conjunto == Conjunto.PATROCINIO:
        return Publicacao.Categoria.ORIGINAL
    if re.search(r"encerramento|rescis|distrato", t):
        return Publicacao.Categoria.ENCERRAMENTO
    if "adit" in t or "rerratific" in t:
        return Publicacao.Categoria.ADITAMENTO
    if t.startswith(("convenio", "termo de compromisso")):
        return Publicacao.Categoria.ORIGINAL
    return Publicacao.Categoria.OUTRO


def _ler_pdf(conjunto, conteudo):
    return linhas_convenios(conteudo) if conjunto == Conjunto.CONVENIO else linhas_patrocinios(conteudo)


def _valores(colunas):
    saida = {}
    for coluna, bruto in colunas.items():
        v, vazado = ler_valor_patrocinio(bruto) if coluna == "valor" else (ler_valor(bruto), False)
        saida[coluna] = {
            "status": v.status, "bruto": bruto, **({"vazado": True} if vazado else {}),
            **{k: (str(getattr(v, k)) if getattr(v, k) is not None else None) for k in ("valor", "de", "para")},
        }
    return saida


def abrir_coleta():
    with transaction.atomic():
        recente = timezone.now() - timedelta(hours=6)
        if Coleta.objects.filter(status=Coleta.Status.EXECUTANDO, iniciada_em__gte=recente).exists():
            raise SincronizacaoEmAndamento("Já existe uma coleta da Itaipu em andamento.")
        return Coleta.objects.create()


def _fechar(coleta, status, totais, avisos, erro=""):
    Coleta.objects.filter(pk=coleta.pk).update(status=status, totais=totais, avisos=avisos, erro=erro, concluida_em=timezone.now())
    coleta.refresh_from_db()
    return coleta


def sincronizar_itaipu(baixar=baixar_url, html=None):
    coleta = abrir_coleta()
    totais, avisos = {}, []
    try:
        if html is None:
            html = baixar(URL_TRANSPARENCIA).decode("utf-8", "replace")
        pdfs, avisos_lista = listar_pdfs(html)
        avisos += avisos_lista
        totais["pdfs_na_pagina"] = len(pdfs)
        conhecidas = Arquivo.objects.filter(ativo=True).values("url").distinct().count()
        if not pdfs or (conhecidas and len(pdfs) < conhecidas * (1 - QUEDA_MAXIMA)):
            raise DadoIncompleto(f"A página listou {len(pdfs)} PDFs; havia {conhecidas}. Nada foi gravado. Conferir a página à mão.")
        ativos = {a.url: a for a in Arquivo.objects.filter(ativo=True)}
        novos = []
        for pdf in pdfs:
            conteudo = baixar(pdf.url)
            sha = hashlib.sha256(conteudo).hexdigest()
            if pdf.url in ativos and ativos[pdf.url].sha256 == sha:
                continue
            try:
                linhas = _ler_pdf(pdf.conjunto, conteudo)
            except FormatoDesconhecido as exc:
                avisos.append(f"{pdf.rotulo or pdf.url}: não foi possível ler a tabela ({exc}). Arquivo não gravado.")
                continue
            novos.append((pdf, conteudo, sha, linhas))
        # O mês que voltou com outra URL é tratado em _publicar (substitui o anterior, com aviso próprio).
        meses_novos = {(p.conjunto, p.ano, p.mes) for p, *_ in novos}
        urls = {p.url for p in pdfs}
        sumiram = [u for u, a in ativos.items() if u not in urls and (a.conjunto, a.ano, a.mes) not in meses_novos]
        if sumiram:
            avisos.append(f"{len(sumiram)} PDF(s) saíram da página; o que já foi lido deles continua valendo.")
        totais["pdfs_novos_ou_mudados"] = len(novos)
        return _publicar(coleta, novos, totais, avisos, {p.url for p in pdfs})
    except Exception as exc:
        _fechar(coleta, Coleta.Status.FALHA, totais, avisos, f"{type(exc).__name__}: {exc}")
        log.exception("Coleta da Itaipu %s falhou", coleta.pk)
        raise


def _guardar(conteudo, sha):
    pasta = settings.ITAIPU_PDF_DIR
    pasta.mkdir(parents=True, exist_ok=True)
    caminho = pasta / f"{sha}.pdf"
    # Grava num temporário e troca de uma vez: uma escrita interrompida nunca fica no nome final. Um
    # arquivo que já está lá mas não bate com o hash (resto de versão antiga) é regravado.
    if not caminho.exists() or hashlib.sha256(caminho.read_bytes()).hexdigest() != sha:
        # Nome temporário único: duas coletas ao mesmo tempo não escrevem no mesmo arquivo.
        with tempfile.NamedTemporaryFile(dir=pasta, suffix=".tmp", delete=False) as tmp:
            tmp.write(conteudo)
        Path(tmp.name).replace(caminho)
    return caminho.name


def _publicar(coleta, novos, totais, avisos, urls_na_pagina=()):
    caminhos = {sha: _guardar(conteudo, sha) for _, conteudo, sha, _ in novos}
    with transaction.atomic():
        if Coleta.objects.filter(pk__gt=coleta.pk).exists():
            raise SincronizacaoEmAndamento(f"Coleta {coleta.pk} ficou para trás: há uma mais nova. Nada foi gravado.")
        if not Coleta.objects.filter(pk=coleta.pk, status=Coleta.Status.EXECUTANDO).exists():
            raise SincronizacaoEmAndamento(f"Coleta {coleta.pk} foi liberada à mão (--liberar-travada). Nada foi gravado.")
        substituidos = 0
        linhas_novas = 0
        for pdf, _, sha, linhas in novos:
            antigos = list(Arquivo.objects.filter(url=pdf.url, ativo=True))
            # O mesmo mês republicado com outra URL (a antiga saiu da página) substitui o anterior.
            outra_url = list(
                Arquivo.objects.filter(conjunto=pdf.conjunto, ano=pdf.ano, mes=pdf.mes, ativo=True)
                .exclude(url=pdf.url).exclude(url__in=urls_na_pagina)
            )
            for antigo in outra_url:
                avisos.append(
                    f"{pdf.conjunto} {pdf.mes:02d}/{pdf.ano}: o PDF {pdf.url} substitui {antigo.url}, que saiu da página; "
                    "a versão anterior ficou guardada como inativa."
                )
            numeros_novos = {l["numero"] for l in linhas}
            for antigo in antigos + outra_url:
                substituidos += 1
                sumiram = sorted(set(antigo.publicacoes.filter(ativa=True).values_list("numero", flat=True)) - numeros_novos)
                if sumiram:
                    mostra = ", ".join(sumiram[:20]) + (f" e mais {len(sumiram) - 20}" if len(sumiram) > 20 else "")
                    avisos.append(
                        f"{pdf.conjunto} {pdf.mes:02d}/{pdf.ano}: a nova versão do PDF não traz mais {len(sumiram)} número(s) "
                        f"da anterior: {mostra}."
                    )
                antigo.publicacoes.update(ativa=False)
                Arquivo.objects.filter(pk=antigo.pk).update(ativo=False)
            volta = Arquivo.objects.filter(url=pdf.url, sha256=sha).first()
            if volta:  # o site voltou a servir um conteúdo que já tínhamos: reativa, sem duplicar
                Arquivo.objects.filter(pk=volta.pk).update(ativo=True)
                volta.publicacoes.update(ativa=True)
                continue
            arquivo = Arquivo.objects.create(
                url=pdf.url, sha256=sha, conjunto=pdf.conjunto, rotulo=pdf.rotulo[:200], ano=pdf.ano, mes=pdf.mes,
                caminho=caminhos[sha], coleta=coleta,
            )
            Publicacao.objects.bulk_create([
                Publicacao(
                    arquivo=arquivo, pagina=l["pagina"], linha=l["linha"], tipo=l["tipo"][:200],
                    categoria=categoria(pdf.conjunto, l["tipo"]), numero=l["numero"][:80], numeros_extra=l["numeros_extra"],
                    objeto=l["objeto"], beneficiario=l["beneficiario"], prazo=l["prazo"][:300], autorizacao=l["autorizacao"][:300],
                    campos=l["campos"], valores=_valores(l["colunas_valor"]),
                )
                for l in linhas
            ])
            linhas_novas += len(linhas)
        if substituidos:
            avisos.append(f"{substituidos} PDF(s) mudaram de conteúdo no site; a versão anterior ficou guardada como inativa.")
        totais.update({"linhas_novas": linhas_novas, "arquivos_substituidos": substituidos, **consolidar()})
        return _fechar(coleta, Coleta.Status.OK, totais, avisos)


def _decimal(d):
    from decimal import Decimal

    return Decimal(d) if d is not None else None


def _base(conjunto, arquivo):
    if conjunto == Conjunto.PATROCINIO:
        return "valor"
    return "itaipu" if (arquivo.ano, arquivo.mes) >= INICIO_VALOR_ITAIPU else "total"


class _Comparador:
    def __init__(self, municipios, entidades):
        self.municipios, self.entidades, self._cache = municipios, entidades, {}

    def _chave(self, nome):
        if nome not in self._cache:
            limpo = " ".join(w for w in normalizar_nome(re.sub(r"\(.*?\)", " ", nome or "")).split() if w not in _SEM_PESO)
            self._cache[nome] = (limpo, municipios_citados(nome or "", self.municipios), entidade_citada(nome or "", self.entidades))
        return self._cache[nome]

    def conflita(self, a, b):
        """Os dois nomes citam municípios do PR, e nenhum em comum."""
        ma, mb = self._chave(a)[1], self._chave(b)[1]
        return bool(ma and mb and not ma & mb)

    def mesmo(self, a, b):
        (na, ma, ea), (nb, mb, eb) = self._chave(a), self._chave(b)
        if self.conflita(a, b):
            return False
        if na == nb or (ea and ea == eb):
            return True
        if na and nb and (f" {na} " in f" {nb} " or f" {nb} " in f" {na} "):
            return True
        return difflib.SequenceMatcher(None, na, nb).ratio() >= MESMO_BENEFICIARIO


def _separar(lista, mesmo, conflita):
    """Separa as publicações de um número em instrumentos. O normal é um só; quando o PDF repete o
    número para originais de beneficiários diferentes, cada beneficiário vira um, na ordem em que
    aparece. Aditamento vai para o do mesmo beneficiário; se não bater com nenhum, fica num à parte
    (sem original, fora da soma), para não mudar o valor de um instrumento que pode não ser o seu."""
    grupos = []  # [[nomes dos originais do grupo], [publicações]]
    for p in lista:
        if p.categoria != Publicacao.Categoria.ORIGINAL:
            continue
        # Entra no grupo cujo nome bate com algum original e não conflita (município) com nenhum.
        alvo = next((nomes for nomes, _ in grupos
                     if any(mesmo(p.beneficiario, n) for n in nomes) and not any(conflita(p.beneficiario, n) for n in nomes)), None)
        if alvo is None:
            grupos.append(([p.beneficiario], []))
        elif p.beneficiario not in alvo:
            alvo.append(p.beneficiario)
    if len(grupos) <= 1:
        # Com um original só, tudo fica junto (o aditamento costuma abreviar o nome: "FPTI-BR"); o que
        # não bater com o beneficiário do original ganha alerta para conferir.
        return [lista]
    orfas = []
    for p in lista:
        destino = next((g for nomes, g in grupos if p.beneficiario in nomes), None)
        if destino is None:  # (lista vazia é falsa: não usar "or")
            destino = next((g for nomes, g in grupos
                            if any(mesmo(p.beneficiario, n) for n in nomes)
                            and not any(conflita(p.beneficiario, n) for n in nomes)), None)
        (destino if destino is not None else orfas).append(p)
    return [g for _, g in grupos] + ([orfas] if orfas else [])


def _por_instrumento(grupos, mesmo, conflita):
    """(conjunto, número, publicações, número repetido?) de cada instrumento. O primeiro fica com o
    número do PDF; os seguintes, com "-2", "-3"…"""
    for (conjunto, numero), grupo in grupos.items():
        partes = _separar(grupo, mesmo, conflita)
        for i, lista in enumerate(partes):
            yield conjunto, (numero if i == 0 else f"{numero}-{i + 1}"), lista, len(partes) > 1


def _valor_total(conjunto, lista, primeira, originais):
    """(valor total original, valor total atual, alertas). O original dá o valor; De/Para troca pelo
    "Para"; o termo de encerramento com valor dá o valor final; "sem alteração" mantém. Quando um
    aditamento muda a parte da Itaipu e deixa o total em branco, o total fica sem número até um
    De/Para do total: nunca é deduzido."""
    coluna = "valor" if conjunto == Conjunto.PATROCINIO else "total"
    alertas = []
    v0 = primeira.valores.get(coluna, {})
    original = _decimal(v0.get("valor")) if primeira in originais and v0.get("status") == "valor" else None
    atual, so_itaipu = original, False
    if originais and original is None:
        if v0.get("status") not in ("sem_valor", "vazio"):
            alertas.append(ALERTA_ILEGIVEL)
        elif coluna == "total" and primeira.valores.get("itaipu", {}).get("status") == "valor":
            alertas.append(ALERTA_TOTAL_NAO_INFORMADO)
    for p in lista:
        if (p is primeira and originais) or p.categoria not in (Publicacao.Categoria.ADITAMENTO, Publicacao.Categoria.ENCERRAMENTO):
            continue
        encerra = p.categoria == Publicacao.Categoria.ENCERRAMENTO
        v = p.valores.get(coluna, {})
        if v.get("status") == "de_para":
            atual, so_itaipu = _decimal(v["para"]), False
        elif v.get("status") == "valor" and encerra:
            atual, so_itaipu = _decimal(v["valor"]), False
        elif v.get("status") == "valor":
            alertas.append(ALERTA_ADITAMENTO_SEM_DE_PARA)
        elif v.get("status") == "ambiguo":
            alertas.append(ALERTA_ILEGIVEL)
        elif v.get("status") in (None, "vazio") and coluna == "total":
            vi = p.valores.get("itaipu", {})
            if vi.get("status") == "de_para" or (encerra and vi.get("status") == "valor"):
                atual, so_itaipu = None, True
    if so_itaipu:
        alertas.append(ALERTA_TOTAL_SO_ITAIPU)
    return original, atual, alertas


def consolidar():
    """Refaz todos os instrumentos a partir das publicações ativas. Chamar dentro de uma transação."""
    municipios = {m.nome_normalizado: m.cod_ibge for m in Municipio.objects.all()}
    entidades = {e.nome_normalizado: (e.destino, e.municipio_id) for e in EntidadeLocal.objects.all()}
    grupos = defaultdict(list)
    pubs = Publicacao.objects.filter(ativa=True).select_related("arquivo").order_by("arquivo__ano", "arquivo__mes", "arquivo_id", "linha", "pk")
    releitura = []
    for p in pubs:
        # Categoria e valores são derivados do texto bruto: relidos a cada coleta, para uma regra
        # nova valer também para os PDFs que não mudaram. O texto bruto nunca é alterado.
        valores = _valores({col: v.get("bruto", "") for col, v in p.valores.items()})
        cat = categoria(p.arquivo.conjunto, p.tipo)
        if valores != p.valores or cat != p.categoria:
            p.valores, p.categoria = valores, cat
            releitura.append(p)
        grupos[(p.arquivo.conjunto, p.numero)].append(p)
    Publicacao.objects.bulk_update(releitura, ["valores", "categoria"], batch_size=500)

    Instrumento.objects.all().delete()
    novos, contagem = [], Counter()
    comparador = _Comparador(municipios, entidades)
    for conjunto, numero, lista, repetido in _por_instrumento(grupos, comparador.mesmo, comparador.conflita):
        originais = [p for p in lista if p.categoria == Publicacao.Categoria.ORIGINAL]
        primeira = originais[0] if originais else lista[0]
        alertas = []
        base = _base(conjunto, primeira.arquivo)
        coluna = "valor" if conjunto == Conjunto.PATROCINIO else base
        v0 = primeira.valores.get(coluna, {})
        valor_original = _decimal(v0.get("valor")) if primeira in originais else None
        valor_atual = valor_original
        total_original, valor_total, alertas_total = _valor_total(conjunto, lista, primeira, originais)
        alertas += alertas_total
        # Fora da soma só quando o PDF não traz valor nenhum ("não se aplica"): nem total, nem parte da Itaipu.
        sem_repasse = bool(originais) and all(
            primeira.valores.get(c, {}).get("status") in (None, "sem_valor", "vazio") for c in {coluna, "valor" if conjunto == Conjunto.PATROCINIO else "total"}
        )
        # A parte da Itaipu (quando é ela a base) tem alerta próprio; o do total sai de `_valor_total`.
        ilegivel = ALERTA_ITAIPU_ILEGIVEL if coluna == "itaipu" else ALERTA_ILEGIVEL
        if originais and valor_original is None and v0.get("status") not in ("sem_valor", "vazio") and coluna == "itaipu":
            alertas.append(ilegivel)
        if sem_repasse:
            alertas.append(ALERTA_SEM_REPASSE)
        if v0.get("vazado"):
            alertas.append(ALERTA_VAZADO)
        if not originais:
            alertas.append(ALERTA_SEM_ORIGINAL)
        if len(originais) > 1:
            alertas.append(ALERTA_REPUBLICADO)
        if repetido:
            alertas.append(ALERTA_NUMERO_REPETIDO)
        elif originais and any(
            p.categoria != Publicacao.Categoria.ORIGINAL and p.beneficiario and not comparador.mesmo(p.beneficiario, primeira.beneficiario)
            for p in lista
        ):
            alertas.append(ALERTA_ADITAMENTO_OUTRO_BENEFICIARIO)
        for p in lista:
            if (p is primeira and originais) or p.categoria not in (Publicacao.Categoria.ADITAMENTO, Publicacao.Categoria.ENCERRAMENTO):
                continue
            vi = p.valores.get("itaipu", {})
            encerra = p.categoria == Publicacao.Categoria.ENCERRAMENTO
            if base == "total" and (vi.get("status") == "de_para" or (encerra and vi.get("status") == "valor")):
                # Convênio do formato antigo que ganhou, num aditamento novo, a parte da Itaipu: passa a valer ela.
                base = coluna = "itaipu"
                alertas.append(ALERTA_BASE_TROCADA.format(f"{p.arquivo.mes:02d}/{p.arquivo.ano}"))
            v = p.valores.get(coluna, {})
            if v.get("status") == "de_para":
                valor_atual = _decimal(v["para"])
            elif v.get("status") == "valor" and encerra:
                valor_atual = _decimal(v["valor"])  # o termo de encerramento traz o valor final
                if valor_atual == 0:
                    alertas.append(ALERTA_RESCINDIDO)
            elif v.get("status") == "valor":
                alertas.append(ALERTA_ADITAMENTO_SEM_DE_PARA)
            elif v.get("status") == "ambiguo":
                alertas.append(ALERTA_ITAIPU_ILEGIVEL if coluna == "itaipu" else ALERTA_ILEGIVEL)
        if base == "total" and conjunto == Conjunto.CONVENIO:
            alertas.append(ALERTA_VALOR_TOTAL)
        local = classificar(primeira.beneficiario, primeira.objeto, municipios, entidades)
        soma = bool(originais) and not (sem_repasse and valor_total is None)
        novos.append(Instrumento(
            conjunto=conjunto, numero=numero, numero_fonte=lista[0].numero, publicacoes=[p.pk for p in lista], tipo=primeira.tipo, soma=soma, objeto=primeira.objeto,
            beneficiario=primeira.beneficiario, beneficiario_normalizado=normalizar_nome(primeira.beneficiario)[:300],
            ano=primeira.arquivo.ano if originais else None, mes=primeira.arquivo.mes if originais else None,
            valor_total_original=total_original, valor_total=valor_total,
            valor_original=valor_original, valor_atual=valor_atual, base_valor=base if soma else "",
            valor_legivel=valor_total is not None or not soma, alertas=sorted(set(alertas)),
            destino=local.destino, municipio_id=local.cod_ibge,
            evidencia={"onde": local.onde, "trecho": local.trecho, "regra": local.regra},
            primeira_publicacao=primeira, n_publicacoes=len(lista),
        ))
        contagem[f"{conjunto}_instrumentos"] += 1
        contagem[f"{conjunto}_{local.destino}"] += 1
    Instrumento.objects.bulk_create(novos, batch_size=500)
    return dict(contagem)
