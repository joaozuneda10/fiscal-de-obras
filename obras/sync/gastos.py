"""Sincronização dos gastos: empenhos do Obrasgov.br conferidos no Portal da Transparência.

Roda depois do sync_obras, em comando separado: se o Portal cair, as obras continuam valendo.

Fluxo:
1. Baixa os empenhos do Obrasgov.br (nacional; filtra pelas obras do PR) e grava numa
   transação: a lista de empenhos de cada obra entra inteira ou não entra.
2. Consulta no Portal cada empenho ainda não encontrado: valor, data, favorecido.
   O documento de empenho não muda depois de emitido, então só se consulta uma vez.
3. Para as obras do foco, soma o liquidado e o pago de cada empenho, todo dia. O foco era
   paradas e atrasadas (decisão do usuário em 29/11/2026); em 30/11/2026 entraram as "sem
   início", para o indício de cadastro desatualizado (obras/indicios.py). Só as que têm
   empenho geram consulta.

Cada consulta ao Portal grava só o próprio empenho, e só depois de vir completa. Uma queda
no meio deixa os já consultados gravados e os outros como estavam.
"""

import logging
from collections import Counter
from decimal import Decimal

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from obras.models import Empenho, Obra, Sincronizacao, SincronizacaoGastos, UnidadeGestora

from .cliente import ClienteObrasgov
from .portal import GESTAO_PADRAO, ClientePortal, codigo_documento, data_br, reais
from .servico import SincronizacaoEmAndamento, _conferir_total

log = logging.getLogger(__name__)

CATEGORIAS_FOCO = [Obra.Categoria.PARADA, Obra.Categoria.ATRASADA, Obra.Categoria.SEM_INICIO]
# Quem não foi achado no Portal é tentado de novo depois deste prazo (o Portal demora a publicar).
REPETIR_NAO_ENCONTRADO_DIAS = 7
# O pago de cada empenho é reconsultado depois deste prazo.
ATUALIZAR_PAGO_DIAS = 7


def _decimal(valor):
    return None if valor is None else Decimal(str(valor)).quantize(Decimal("0.01"))


def gravar_empenhos(registros):
    """Atualiza a lista de empenhos a partir do Obrasgov.br. Devolve totais e avisos."""
    obras = set(Obra.objects.values_list("id_projeto", flat=True))
    avisos = []
    do_pr = {}
    for r in registros:
        pid, numero, ug = r.get("id_projeto_investimento"), r.get("nr_empenho"), r.get("ug_emitente")
        if pid not in obras:
            continue
        if not numero or not ug:
            avisos.append(f"Empenho sem número ou UG na obra {pid}; ignorado.")
            continue
        chave = (int(ug), numero)
        if chave in do_pr and do_pr[chave]["id_projeto_investimento"] != pid:
            # Um mesmo empenho em duas obras seria somado duas vezes. Não aconteceu no teste de 29/11/2026.
            avisos.append(f"Empenho {ug} {numero} aparece nas obras {do_pr[chave]['id_projeto_investimento']} e {pid}; ficou na primeira.")
            continue
        do_pr[chave] = r

    existentes = {(e.ug, e.numero): e for e in Empenho.objects.all()}
    novos, alterados = [], []
    for chave, r in do_pr.items():
        campos = {"obra_id": r["id_projeto_investimento"], "valor_obrasgov": _decimal(r.get("valor_empenho")), "dados_obrasgov": r, "ativo_na_fonte": True}
        e = existentes.pop(chave, None)
        if e is None:
            novos.append(Empenho(ug=chave[0], numero=chave[1], **campos))
        else:
            for k, v in campos.items():
                setattr(e, k, v)
            alterados.append(e)
    sumidos = [e for e in existentes.values() if e.ativo_na_fonte]
    for e in sumidos:
        e.ativo_na_fonte = False

    with transaction.atomic():
        Empenho.objects.bulk_create(novos, batch_size=500)
        Empenho.objects.bulk_update(alterados + sumidos, ["obra_id", "valor_obrasgov", "dados_obrasgov", "ativo_na_fonte"], batch_size=500)
    return {"empenhos": len(do_pr), "novos": len(novos), "sumidos_da_fonte": len(sumidos)}, avisos


def _gestao(portal, ug, cache, hoje):
    if ug in cache:
        return cache[ug]
    un = UnidadeGestora.objects.filter(pk=ug).first()
    # Gestão descoberta fica guardada. A que não foi achada (UG sem empenho recente ou Portal instável)
    # é procurada de novo depois do mesmo prazo dos empenhos não encontrados.
    expirou = un is not None and not un.gestao and un.consultada_em < timezone.now() - timezone.timedelta(days=REPETIR_NAO_ENCONTRADO_DIAS)
    if un is None or expirou:
        gestao, nome = portal.descobrir_gestao(ug, hoje)
        un, _ = UnidadeGestora.objects.update_or_create(codigo=ug, defaults={"gestao": gestao or "", "nome": nome or (un.nome if un else "")})
    cache[ug] = un.gestao
    return un.gestao


def consultar_documentos(portal, hoje, limite=None):
    """Busca no Portal os empenhos pendentes. Tenta a gestão 00001 e depois a gestão própria da UG."""
    repetir = timezone.now() - timezone.timedelta(days=REPETIR_NAO_ENCONTRADO_DIAS)
    pendentes = Q(situacao_portal=Empenho.SituacaoPortal.PENDENTE) | Q(situacao_portal=Empenho.SituacaoPortal.NAO_ENCONTRADO, consultado_em__lt=repetir)
    fila = Empenho.objects.filter(pendentes, ativo_na_fonte=True).order_by("ug", "numero")
    if limite is not None:
        fila = fila[:limite]
    cache, contagem = {}, Counter()
    for e in fila:
        doc = portal.documento(codigo_documento(e.ug, GESTAO_PADRAO, e.numero))
        if doc is None:
            gestao = _gestao(portal, e.ug, cache, hoje)
            if gestao and gestao != GESTAO_PADRAO:
                doc = portal.documento(codigo_documento(e.ug, gestao, e.numero))
        e.consultado_em = timezone.now()
        if doc:
            e.situacao_portal = Empenho.SituacaoPortal.ENCONTRADO
            e.codigo_portal = doc["documento"]
            e.valor_portal = reais(doc.get("valor"))
            e.data_emissao = data_br(doc.get("data"))
            e.favorecido = (doc.get("favorecido") or "")[:300]
            e.observacao = doc.get("observacao") or ""
        else:
            e.situacao_portal = Empenho.SituacaoPortal.NAO_ENCONTRADO
        e.save(update_fields=["situacao_portal", "codigo_portal", "valor_portal", "data_emissao", "favorecido", "observacao", "consultado_em"])
        contagem[e.situacao_portal] += 1
    return dict(contagem)


def consultar_pagamentos(portal, limite=None):
    """Liquidado e pago dos empenhos encontrados das obras do foco.

    Só consulta o empenho que nunca teve o pago consultado ou cujo pago tem mais de
    ATUALIZAR_PAGO_DIAS (decisão do usuário em 30/11/2026: com as "sem início" no foco,
    reconsultar tudo todo dia levaria umas 5 horas). A tela mostra a data da consulta.
    """
    vencido = timezone.now() - timezone.timedelta(days=ATUALIZAR_PAGO_DIAS)
    fila = Empenho.objects.filter(
        Q(pagamentos_consultados_em__isnull=True) | Q(pagamentos_consultados_em__lt=vencido),
        ativo_na_fonte=True, situacao_portal=Empenho.SituacaoPortal.ENCONTRADO, obra__categoria__in=CATEGORIAS_FOCO,
    ).order_by("pagamentos_consultados_em", "pk")
    if limite is not None:
        fila = fila[:limite]
    n = 0
    for e in fila:
        liquidado, pago, _ = portal.pagamentos(e.codigo_portal)
        e.liquidado, e.pago, e.pagamentos_consultados_em = liquidado, pago, timezone.now()
        e.save(update_fields=["liquidado", "pago", "pagamentos_consultados_em"])
        n += 1
    return n


def sincronizar_gastos(obrasgov=None, portal=None, hoje=None, limite=None, so_obrasgov=False):
    hoje = hoje or timezone.localdate()
    if not Sincronizacao.objects.filter(status=Sincronizacao.Status.OK).exists():
        raise SincronizacaoEmAndamento("Rode o sync_obras antes: ainda não há obras sincronizadas.")
    with transaction.atomic():
        limite_tempo = timezone.now() - timezone.timedelta(hours=6)
        if SincronizacaoGastos.objects.filter(status=Sincronizacao.Status.EXECUTANDO, iniciada_em__gte=limite_tempo).exists():
            raise SincronizacaoEmAndamento("Já existe uma sincronização de gastos em andamento.")
        sinc = SincronizacaoGastos.objects.create()

    totais, avisos = {}, []
    try:
        obrasgov = obrasgov or ClienteObrasgov()
        registros, total = obrasgov.listar("empenho")
        _conferir_total("empenhos", len(registros), total, avisos)
        t, a = gravar_empenhos(registros)
        totais.update(t)
        avisos.extend(a)
        if not so_obrasgov:
            portal = portal or ClientePortal()
            totais["portal"] = consultar_documentos(portal, hoje, limite)
            totais["pagamentos_consultados"] = consultar_pagamentos(portal, limite)
            totais["chamadas_portal"] = portal.chamadas
        SincronizacaoGastos.objects.filter(pk=sinc.pk).update(status=Sincronizacao.Status.OK, totais=totais, avisos=avisos, concluida_em=timezone.now())
    except Exception as exc:
        SincronizacaoGastos.objects.filter(pk=sinc.pk).update(
            status=Sincronizacao.Status.FALHA, totais=totais, avisos=avisos, erro=f"{type(exc).__name__}: {exc}", concluida_em=timezone.now()
        )
        log.exception("Sincronização de gastos %s falhou", sinc.pk)
        raise
    sinc.refresh_from_db()
    return sinc
