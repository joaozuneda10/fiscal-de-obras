"""Gravação comum às coletas: atualiza pela chave da fonte e marca (nunca apaga) o que saiu."""

import re
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from obras.models import Municipio
from obras.sync.normalizacao import normalizar_nome
from obras.sync.servico import DadoIncompleto, SincronizacaoEmAndamento

from .models import Apontamento, Coleta

# Uma lista que encolhe mais que isto de uma vez é fonte quebrada, não melhora real.
QUEDA_MAXIMA = 0.3

# Grafias das fontes diferentes das do IBGE.
ALIAS_MUNICIPIO = {"munhoz de mello": "munhoz de melo"}

# "Itaipu" como palavra inteira (Itaipulândia fica de fora). Santa Terezinha de Itaipu é município,
# não indica recurso da Itaipu Binacional.
_ITAIPU = re.compile(r"\bitaip[uúùû]\b", re.I)
TRECHO = 60


def trecho_itaipu(texto):
    """(antes, palavra, depois) em volta da primeira menção à Itaipu, ou None. É o que a tela
    mostra como evidência da marcação, e é a mesma regra que marca."""
    texto = " ".join(str(texto or "").split())
    for m in _ITAIPU.finditer(texto):
        if normalizar_nome(texto[: m.start()]).endswith("santa terezinha de"):
            continue
        ini, fim = max(0, m.start() - TRECHO), m.end() + TRECHO
        return (("…" if ini else "") + texto[ini : m.start()], m.group(), texto[m.end() : fim] + ("…" if fim < len(texto) else ""))
    return None


def cita_itaipu(*textos):
    return any(trecho_itaipu(t) for t in textos)


def municipios_por_nome():
    return {m.nome_normalizado: m.cod_ibge for m in Municipio.objects.all()}


def cod_municipio(nome, municipios):
    n = normalizar_nome(nome or "")
    return municipios.get(ALIAS_MUNICIPIO.get(n, n))


def abrir_coleta(fonte):
    with transaction.atomic():
        recente = timezone.now() - timedelta(hours=6)
        if Coleta.objects.filter(fonte=fonte, status=Coleta.Status.EXECUTANDO, iniciada_em__gte=recente).exists():
            raise SincronizacaoEmAndamento(f"Já existe uma coleta de {fonte} em andamento.")
        return Coleta.objects.create(fonte=fonte)


def fechar_coleta(coleta, status, totais, avisos, erro=""):
    Coleta.objects.filter(pk=coleta.pk).update(status=status, totais=totais, avisos=avisos, erro=erro, concluida_em=timezone.now())
    coleta.refresh_from_db()
    return coleta


def publicar(coleta, itens, tipos, hoje, totais, avisos):
    """Grava os itens e fecha a coleta como OK numa transação só: ou a rodada aparece inteira, com a
    data certa, ou nada muda. Uma coleta mais nova da mesma fonte (aberta depois que esta travou por
    mais de 6 h) tem precedência: esta não publica nada."""
    with transaction.atomic():
        if Coleta.objects.filter(fonte=coleta.fonte, pk__gt=coleta.pk).exists():
            raise SincronizacaoEmAndamento(f"Coleta {coleta.pk} de {coleta.fonte} ficou para trás: há uma mais nova. Nada foi gravado.")
        totais = {**totais, **gravar(coleta, itens, tipos, hoje)}
        return fechar_coleta(coleta, Coleta.Status.OK, totais, avisos)


def gravar(coleta, itens, tipos, hoje):
    """Grava `itens` (dicts com os campos de Apontamento, incluindo `chave` e `tipo`) da fonte da coleta.

    `tipos` são as listas efetivamente lidas nesta rodada: só nelas algo pode ser marcado como saído.
    Tudo numa transação: ou a rodada inteira entra, ou nada muda.
    """
    fonte = coleta.fonte
    for tipo in tipos:
        antes = Apontamento.objects.filter(fonte=fonte, tipo=tipo, ativo=True).count()
        agora = len({i["chave"] for i in itens if i["tipo"] == tipo})  # chave repetida conta uma vez
        if antes and agora < antes * (1 - QUEDA_MAXIMA):
            raise DadoIncompleto(f"{tipo}: caiu de {antes} para {agora} de uma vez; nada foi gravado. Conferir a fonte à mão.")

    existentes = set(Apontamento.objects.filter(fonte=fonte).values_list("chave", flat=True))
    chaves = set()
    with transaction.atomic():
        for item in itens:
            dados = dict(item)
            chave = dados.pop("chave")
            chaves.add(chave)
            Apontamento.objects.update_or_create(fonte=fonte, chave=chave, defaults={
                **dados, "ativo": True, "saiu_da_fonte_em": None, "coleta": coleta,
            })
        sairam = (
            Apontamento.objects.filter(fonte=fonte, tipo__in=tipos, ativo=True)
            .exclude(chave__in=chaves)
            .update(ativo=False, saiu_da_fonte_em=hoje)
        )
    return {"novos": len(chaves - existentes), "atualizados": len(chaves & existentes), "sairam": sairam}
