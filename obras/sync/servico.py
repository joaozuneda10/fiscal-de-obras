"""Sincronização das obras do PR com o Obrasgov.br.

Fluxo:
1. Registra a sincronização (em transação própria, para que uma falha também fique registrada).
2. Baixa tudo da fonte. Qualquer falha de rede aborta antes de gravar.
3. Grava numa única transação: ou o retrato novo entra inteiro, ou o anterior continua valendo.
4. Mudanças em campos acompanhados viram ObraHistorico; obra que sumiu da fonte é marcada,
   nunca apagada.
"""

import logging
from collections import defaultdict
from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone

from obras.models import Municipio, Obra, ObraHistorico, Sincronizacao

from .cliente import ClienteObrasgov
from .municipios import carregar_municipios
from .normalizacao import normalizar

log = logging.getLogger(__name__)

CAMPOS_ACOMPANHADOS = ["situacao_fonte", "categoria", "percentual_fisico", "valor_previsto", "dt_fim_prevista", "municipio_id"]
# Diferença tolerada entre o total informado pela fonte e o baixado (a base pode mudar durante a paginação).
TOLERANCIA_TOTAL = 0.005


class SincronizacaoEmAndamento(Exception):
    pass


class DadoIncompleto(Exception):
    pass


def _mais_recente(registros, *chaves):
    return max(registros, key=lambda r: tuple(str(r.get(c) or "") for c in chaves)) if registros else None


def _conferir_total(nome, baixados, informado, avisos):
    if informado and baixados < informado * (1 - TOLERANCIA_TOTAL):
        raise DadoIncompleto(f"{nome}: baixados {baixados} de {informado} informados pela fonte.")
    if baixados != informado:
        avisos.append(f"{nome}: baixados {baixados}, a fonte informa {informado}.")


def baixar(cliente, uf):
    avisos = []
    projetos, total = cliente.listar("projeto-investimento", uf_principal=uf)
    unicos = {p["id_projeto_investimento"]: p for p in projetos}
    if len(unicos) != len(projetos):
        avisos.append(f"projetos: {len(projetos) - len(unicos)} registros repetidos entre páginas foram descartados.")
    _conferir_total("projetos", len(unicos), total, avisos)

    geometrias, total = cliente.listar("geometria", sg_uf=uf)
    _conferir_total("geometrias", len(geometrias), total, avisos)

    # Execução física e paralisações não filtram por UF: baixa o nacional e filtra pelos projetos do PR.
    execucoes, total = cliente.listar("execucao-fisica")
    _conferir_total("execução física", len(execucoes), total, avisos)
    paralisacoes, total = cliente.listar("historico-situacao-cancelada-paralisada")
    _conferir_total("histórico de paralisação", len(paralisacoes), total, avisos)

    por_projeto = lambda regs: _agrupar(regs, unicos)  # noqa: E731
    return {
        "data_atualizacao": cliente.data_atualizacao(),
        "projetos": unicos,
        "geometrias": por_projeto(geometrias),
        "execucoes": por_projeto(execucoes),
        "paralisacoes": por_projeto(paralisacoes),
        "avisos": avisos,
    }


def _agrupar(registros, projetos):
    grupos = defaultdict(list)
    for r in registros:
        pid = r.get("id_projeto_investimento")
        if pid in projetos:
            grupos[pid].append(r)
    return grupos


def _texto(valor):
    return "" if valor is None else str(valor)


def gravar(sinc, dados, hoje):
    municipios = {m.cod_ibge: m for m in Municipio.objects.all()}
    por_nome = {m.nome_normalizado: m for m in municipios.values()}
    existentes = {o.id_projeto: o for o in Obra.objects.all()}

    novas, alteradas, historico, vinculos = [], [], [], []
    contagem = defaultdict(int)
    for pid, projeto in dados["projetos"].items():
        execucao = _mais_recente(dados["execucoes"].get(pid, []), "dt_atualizacao_execucao", "id_execucao_fisica")
        paralisacao = _mais_recente(dados["paralisacoes"].get(pid, []), "data_historico_situacao_investimento")
        campos, codigos, _ = normalizar(projeto, dados["geometrias"].get(pid, []), execucao, paralisacao, municipios, por_nome, hoje)
        campos.update(dados_fonte=projeto, ativa_na_fonte=True, sincronizacao=sinc)
        contagem[campos["categoria"]] += 1

        obra = existentes.pop(pid, None)
        if obra is None:
            obra = Obra(id_projeto=pid, **campos)
            novas.append(obra)
        else:
            antes = {c: getattr(obra, c) for c in CAMPOS_ACOMPANHADOS}
            for k, v in campos.items():
                setattr(obra, k, v)
            for c in CAMPOS_ACOMPANHADOS:
                if _texto(antes[c]) != _texto(getattr(obra, c)):
                    historico.append(ObraHistorico(obra=obra, sincronizacao=sinc, campo=c, valor_anterior=_texto(antes[c]), valor_novo=_texto(getattr(obra, c))))
            alteradas.append(obra)
        vinculos.extend(Obra.municipios.through(obra_id=pid, municipio_id=c) for c in codigos)

    # O que sobrou em `existentes` saiu da fonte: marca e registra, sem apagar.
    sumidas = [o for o in existentes.values() if o.ativa_na_fonte]
    for o in sumidas:
        o.ativa_na_fonte = False
        o.sincronizacao = sinc
        historico.append(ObraHistorico(obra=o, sincronizacao=sinc, campo="ativa_na_fonte", valor_anterior="True", valor_novo="False"))

    campos_update = [f.name for f in Obra._meta.concrete_fields if not f.primary_key and f.name != "atualizada_em"]
    Obra.objects.bulk_create(novas, batch_size=500)
    Obra.objects.bulk_update(alteradas + sumidas, campos_update, batch_size=500)
    Obra.municipios.through.objects.filter(obra_id__in=dados["projetos"].keys()).delete()
    Obra.municipios.through.objects.bulk_create(vinculos, batch_size=1000)
    ObraHistorico.objects.bulk_create(historico, batch_size=1000)

    return {
        "obras": len(dados["projetos"]),
        "novas": len(novas),
        "atualizadas": len(alteradas),
        "removidas_da_fonte": len(sumidas),
        "mudancas_registradas": len(historico),
        "por_categoria": dict(contagem),
    }


def sincronizar(uf="PR", cliente=None, hoje=None):
    hoje = hoje or timezone.localdate()
    cliente = cliente or ClienteObrasgov()

    with transaction.atomic():
        limite = timezone.now() - timedelta(hours=2)
        if Sincronizacao.objects.filter(status=Sincronizacao.Status.EXECUTANDO, iniciada_em__gte=limite).exists():
            raise SincronizacaoEmAndamento("Já existe uma sincronização em andamento.")
        sinc = Sincronizacao.objects.create(data_referencia=hoje)

    try:
        if not Municipio.objects.exists():
            carregar_municipios()
        dados = baixar(cliente, uf)
        with transaction.atomic():
            totais = gravar(sinc, dados, hoje)
            sinc.totais = totais
            sinc.avisos = dados["avisos"]
            fonte = dados["data_atualizacao"]
            sinc.data_atualizacao_fonte = timezone.make_aware(datetime.fromisoformat(fonte)) if fonte else None
            sinc.status = Sincronizacao.Status.OK
            sinc.concluida_em = timezone.now()
            sinc.save()
    except Exception as exc:
        Sincronizacao.objects.filter(pk=sinc.pk).update(status=Sincronizacao.Status.FALHA, erro=f"{type(exc).__name__}: {exc}", concluida_em=timezone.now())
        log.exception("Sincronização %s falhou", sinc.pk)
        raise
    return sinc
