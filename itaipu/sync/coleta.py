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

import hashlib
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
from .destino import classificar
from .fonte import URL_TRANSPARENCIA, baixar as baixar_url, listar_pdfs
from .pdf import FormatoDesconhecido, linhas_convenios, linhas_patrocinios
from .valores import ler_valor, ler_valor_patrocinio

log = logging.getLogger(__name__)

QUEDA_MAXIMA = 0.3
# A partir deste relatório, os convênios separam o valor da Itaipu do valor total.
INICIO_VALOR_ITAIPU = (2022, 11)

ALERTA_VALOR_TOTAL = "valor total (relatório antigo não separa a parte da Itaipu)"
ALERTA_ILEGIVEL = "valor ilegível no PDF"
ALERTA_SEM_ORIGINAL = "original fora do período publicado (antes de nov/2019 ou não localizado)"
ALERTA_REPUBLICADO = "publicado mais de uma vez como instrumento original"
ALERTA_ADITAMENTO_SEM_DE_PARA = "aditamento com valor sem “De/Para”: conferir no PDF"
ALERTA_VAZADO = "valor lido descartando letras da coluna vizinha que vazaram na célula: conferir no PDF"
ALERTA_RESCINDIDO = "o termo de encerramento informa valor zero (rescisão antes de executar)"
ALERTA_BASE_TROCADA = "o valor original é o total do convênio; o atual é a parte da Itaipu informada no aditamento de {}"
ALERTA_SEM_REPASSE = "o PDF não informa valor (“não se aplica”): fora da soma"


def categoria(conjunto, tipo):
    t = normalizar_nome(tipo)
    if conjunto == Conjunto.PATROCINIO:
        return Publicacao.Categoria.ORIGINAL
    if re.search(r"encerramento|rescis|distrato", t):
        return Publicacao.Categoria.ENCERRAMENTO
    if "adit" in t:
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
        sumiram = set(ativos) - {p.url for p in pdfs}
        if sumiram:
            avisos.append(f"{len(sumiram)} PDF(s) saíram da página; o que já foi lido deles continua valendo.")
        totais["pdfs_novos_ou_mudados"] = len(novos)
        return _publicar(coleta, novos, totais, avisos)
    except Exception as exc:
        _fechar(coleta, Coleta.Status.FALHA, totais, avisos, f"{type(exc).__name__}: {exc}")
        log.exception("Coleta da Itaipu %s falhou", coleta.pk)
        raise


def _guardar(conteudo, sha):
    pasta = settings.ITAIPU_PDF_DIR
    pasta.mkdir(parents=True, exist_ok=True)
    caminho = pasta / f"{sha}.pdf"
    if not caminho.exists():
        caminho.write_bytes(conteudo)
    return caminho.name


def _publicar(coleta, novos, totais, avisos):
    caminhos = {sha: _guardar(conteudo, sha) for _, conteudo, sha, _ in novos}
    with transaction.atomic():
        if Coleta.objects.filter(pk__gt=coleta.pk).exists():
            raise SincronizacaoEmAndamento(f"Coleta {coleta.pk} ficou para trás: há uma mais nova. Nada foi gravado.")
        substituidos = 0
        linhas_novas = 0
        for pdf, _, sha, linhas in novos:
            antigos = Arquivo.objects.filter(url=pdf.url, ativo=True)
            for antigo in antigos:
                substituidos += 1
                antigo.publicacoes.update(ativa=False)
            antigos.update(ativo=False)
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


def consolidar():
    """Refaz todos os instrumentos a partir das publicações ativas. Chamar dentro de uma transação."""
    municipios = {m.nome_normalizado: m.cod_ibge for m in Municipio.objects.all()}
    entidades = {e.nome_normalizado: (e.destino, e.municipio_id) for e in EntidadeLocal.objects.all()}
    grupos = defaultdict(list)
    pubs = Publicacao.objects.filter(ativa=True).select_related("arquivo").order_by("arquivo__ano", "arquivo__mes", "linha", "pk")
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
    for (conjunto, numero), lista in grupos.items():
        originais = [p for p in lista if p.categoria == Publicacao.Categoria.ORIGINAL]
        primeira = originais[0] if originais else lista[0]
        alertas = []
        base = _base(conjunto, primeira.arquivo)
        coluna = "valor" if conjunto == Conjunto.PATROCINIO else base
        v0 = primeira.valores.get(coluna, {})
        valor_original = _decimal(v0.get("valor")) if primeira in originais else None
        valor_atual = valor_original
        sem_repasse = bool(originais) and v0.get("status") in ("sem_valor", "vazio")
        if originais and valor_original is None and not sem_repasse:
            alertas.append(ALERTA_ILEGIVEL)
        if sem_repasse:
            alertas.append(ALERTA_SEM_REPASSE)
        if v0.get("vazado"):
            alertas.append(ALERTA_VAZADO)
        if not originais:
            alertas.append(ALERTA_SEM_ORIGINAL)
        if len(originais) > 1:
            alertas.append(ALERTA_REPUBLICADO)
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
                alertas.append(ALERTA_ILEGIVEL)
        if base == "total" and conjunto == Conjunto.CONVENIO:
            alertas.append(ALERTA_VALOR_TOTAL)
        local = classificar(primeira.beneficiario, primeira.objeto, municipios, entidades)
        soma = bool(originais) and not (sem_repasse and valor_atual is None)
        novos.append(Instrumento(
            conjunto=conjunto, numero=numero, tipo=primeira.tipo, soma=soma, objeto=primeira.objeto,
            beneficiario=primeira.beneficiario, beneficiario_normalizado=normalizar_nome(primeira.beneficiario)[:300],
            ano=primeira.arquivo.ano if originais else None, mes=primeira.arquivo.mes if originais else None,
            valor_original=valor_original, valor_atual=valor_atual, base_valor=base if soma else "",
            valor_legivel=valor_atual is not None or not soma, alertas=sorted(set(alertas)),
            destino=local.destino, municipio_id=local.cod_ibge,
            evidencia={"onde": local.onde, "trecho": local.trecho, "regra": local.regra},
            primeira_publicacao=primeira, n_publicacoes=len(lista),
        ))
        contagem[f"{conjunto}_instrumentos"] += 1
        contagem[f"{conjunto}_{local.destino}"] += 1
    Instrumento.objects.bulk_create(novos, batch_size=500)
    return dict(contagem)
