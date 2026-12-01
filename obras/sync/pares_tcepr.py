"""Pares candidatos entre as obras paralisadas do TCE-PR e as obras do Obrasgov.br.

Não há chave comum entre as bases (o Obrasgov.br não tem campo de convênio). O par sai de:
- mesmo município (obrigatório);
- valor dentro de 10% (valor do PIT contra o valor previsto do Obrasgov.br);
- palavras do objeto em comum, sem as genéricas ("obra", "construção") e sem o nome do município;
- nº de convênio ou contrato de repasse do PIT (aba Convênio ou objeto) citado em algum campo do
  registro do Obrasgov.br (só o CIPI traz).

Só se geram pares fortes: valor próximo e 2 ou mais palavras em comum, ou convênio citado nas duas
bases. O critério gravado diz qual dessas regras o par cumpriu. Pares fracos (só palavras, valor
diferente) deixaram de ser gerados por decisão do usuário em 01/12/2026: eram 150 de 189 e quase
todos obras diferentes.
Medição de 01/12/2026 (188 obras do PIT, com fichas): 34 com par forte (39 pares), 154 sem par
forte; numa amostra de 10 fortes, 2 estavam errados (valor próximo e duas palavras pouco
distintivas, como "agua, sistema"). Por isso nenhum par aparece na tela sem confirmação no admin.

Regra de gravação: par confirmado ou descartado nunca é alterado nem apagado. Candidatos que
deixam de ser gerados (a fonte mudou) são apagados, porque ninguém decidiu nada sobre eles.
"""

import re
from collections import defaultdict
from decimal import Decimal

from django.db import transaction

from obras.models import Obra, ObraTCEPR, VinculoTCEPR

from .normalizacao import normalizar_nome

TOLERANCIA_VALOR = Decimal("0.10")
PALAVRAS_FORTE = 2
TAMANHO_MINIMO_PALAVRA = 4
GENERICAS = set(
    """
    obra obras construcao execucao implantacao contratacao empresa especializada servico servicos
    municipio municipal prefeitura parana estado federal recurso recursos convenio contrato
    etapa fase lote conforme projeto memorial descritivo planilha anexo referente objeto
    para pela pelo com sem das dos nas nos uma entre sobre sede localizada localizado
    """.split()
)
RE_DIGITOS = re.compile(r"\d+")


def palavras(texto, excluir=()):
    excluidas = GENERICAS | set(excluir)
    return {p for p in normalizar_nome(texto).split() if len(p) >= TAMANHO_MINIMO_PALAVRA and not p.isdigit() and p not in excluidas}


def numeros_convenio(*textos):
    """Números de convênio ou contrato de repasse citados, com 6 dígitos ou mais ('871451/2018' -> '871451').

    Vêm da aba Convênio e também do objeto: o município às vezes cita lá outro número (contrato de
    repasse, Transferegov.br) diferente do cadastrado na aba.
    """
    return {d.lstrip("0") for t in textos for d in RE_DIGITOS.findall(t or "") if len(d.lstrip("0")) >= 6}


def valor_proximo(a, b):
    if not a or not b:
        return False
    return abs(a - b) / max(a, b) <= TOLERANCIA_VALOR


def _diferenca(a, b):
    return abs(a - b) / max(a, b) * 100


def avaliar(obra_tcepr, obra, palavras_pit, convenios, numeros_obra):
    """(nível, critério, pontuação) do par forte, ou None quando o par não é forte.

    O critério é uma oração que diz por que o par é forte, para ler no admin e na tela
    ("o nº 700106 aparece nas duas bases e ..."), mais os dados que completam a conferência.
    """
    comuns = sorted(palavras_pit & palavras(f"{obra.nome} {obra.descricao}"))
    perto = valor_proximo(obra_tcepr.valor, obra.valor_previsto)
    citados = sorted(convenios & numeros_obra)
    por_valor = perto and len(comuns) >= PALAVRAS_FORTE
    if not citados and not por_valor:
        return None
    motivos = []
    if citados:
        motivos.append(f"o nº de convênio ou repasse {', '.join(citados)} aparece nas duas bases")
    tem_valores = bool(obra_tcepr.valor and obra.valor_previsto)
    if por_valor:
        motivos.append(
            f"o valor difere {_diferenca(obra_tcepr.valor, obra.valor_previsto):.0f}% (limite de {TOLERANCIA_VALOR:.0%}) "
            f"e o objeto tem {len(comuns)} palavras em comum (mínimo de {PALAVRAS_FORTE}): {', '.join(comuns[:8])}"
        )
    else:
        # Forte só pelo convênio: o resto também ajuda a conferir, mesmo sem contar para a regra.
        if tem_valores:
            motivos.append(f"o valor difere {_diferenca(obra_tcepr.valor, obra.valor_previsto):.0f}%")
        if comuns:
            motivos.append(f"palavras em comum: {', '.join(comuns[:8])}")
    criterio = (motivos[0] + "".join(f"; {m}" for m in motivos[1:]))[:300]
    pontuacao = len(comuns) + (3 if perto else 0) + (5 if citados else 0)
    return VinculoTCEPR.Nivel.FORTE, criterio, float(pontuacao)


def calcular_pares(obras_tcepr, obras):
    """Pares fortes {(id_pit, id_projeto): (nivel, criterio, pontuacao)}. Função pura, sem banco."""
    por_municipio = defaultdict(list)
    for o in obras:
        for cod in o.cods_municipio:
            por_municipio[cod].append(o)
    pares = {}
    for pit in obras_tcepr:
        if pit.municipio_id is None:
            continue
        excluir = set(normalizar_nome(pit.municipio_nome).split())
        palavras_pit = palavras(pit.descricao, excluir)
        convenios = numeros_convenio(pit.numero_convenio, pit.descricao)
        for o in por_municipio.get(pit.municipio_id, []):
            r = avaliar(pit, o, palavras_pit, convenios, o.numeros)
            if r:
                pares[(pit.id_pit, o.id_projeto)] = r
    return pares


def _textos(valor):
    if isinstance(valor, str):
        yield valor
    elif isinstance(valor, dict):
        for v in valor.values():
            yield from _textos(v)
    elif isinstance(valor, list):
        for v in valor:
            yield from _textos(v)


def _obras_para_casar():
    obras = list(Obra.objects.filter(ativa_na_fonte=True).only("id_projeto", "nome", "descricao", "valor_previsto", "dados_fonte", "municipio_id").prefetch_related("municipios"))
    for o in obras:
        o.cods_municipio = {m.cod_ibge for m in o.municipios.all()} | ({o.municipio_id} if o.municipio_id else set())
        # Números citados nos textos do registro (o CIPI cita o instrumento nas observações). Só textos:
        # um valor numérico como 958150.0 não pode passar por nº de convênio.
        o.numeros = numeros_convenio(*_textos(o.dados_fonte))
    return obras


def gerar_pares():
    """Atualiza os candidatos. Devolve totais. Não toca em par confirmado ou descartado."""
    pits = list(ObraTCEPR.objects.filter(ativa_na_fonte=True))
    pares = calcular_pares(pits, _obras_para_casar())
    existentes = {(v.obra_tcepr_id, v.obra_id): v for v in VinculoTCEPR.objects.all()}
    novos, alterados, apagar = [], [], []
    for chave, (nivel, criterio, pontuacao) in pares.items():
        v = existentes.get(chave)
        if v is None:
            novos.append(VinculoTCEPR(obra_tcepr_id=chave[0], obra_id=chave[1], nivel=nivel, criterio=criterio, pontuacao=pontuacao))
        elif v.status == VinculoTCEPR.Status.CANDIDATO and (v.nivel, v.criterio, v.pontuacao) != (nivel, criterio, pontuacao):
            v.nivel, v.criterio, v.pontuacao = nivel, criterio, pontuacao
            alterados.append(v)
    for chave, v in existentes.items():
        if chave not in pares and v.status == VinculoTCEPR.Status.CANDIDATO:
            apagar.append(v.pk)
    candidato = VinculoTCEPR.Status.CANDIDATO
    with transaction.atomic():
        VinculoTCEPR.objects.bulk_create(novos)
        # O status é conferido de novo na hora de gravar: alguém pode ter decidido o par no admin
        # entre a leitura acima e aqui, e decisão nunca é alterada nem apagada.
        for v in alterados:
            VinculoTCEPR.objects.filter(pk=v.pk, status=candidato).update(nivel=v.nivel, criterio=v.criterio, pontuacao=v.pontuacao)
        VinculoTCEPR.objects.filter(pk__in=apagar, status=candidato).delete()
    com_par = {k[0] for k in pares}
    return {
        "pares_novos": len(novos),
        "pares_atualizados": len(alterados),
        "candidatos_apagados": len(apagar),
        "obras_pit_com_par_forte": len(com_par),
        "obras_pit_sem_par": len(pits) - len(com_par),
    }
