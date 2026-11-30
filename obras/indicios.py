"""Indícios para verificar: contradições entre o cadastro do órgão e os gastos conferíveis.

Cada indício compara duas informações que deveriam andar juntas. Não é conclusão: o mais
comum é o órgão não ter atualizado o cadastro no Obrasgov.br. A tela diz isso com todas as
letras e manda conferir no Portal.

Calculado na hora, a partir das obras e empenhos já gravados, para nunca ficar defasado em
relação ao que a tela mostra. Com ~7 mil obras e ~4 mil empenhos, custa poucos milissegundos.

Regras e limites medidos com a carga de 30/11/2026 (ver README, "Indícios para verificar").
"""

from dataclasses import dataclass
from decimal import Decimal

from .models import Empenho, Obra
from .templatetags.obras_formato import percentual, reais

CADASTRO_DESATUALIZADO = "cadastro_desatualizado"
PAGO_A_FRENTE = "pago_a_frente"

ROTULOS = {
    CADASTRO_DESATUALIZADO: "Cadastro possivelmente desatualizado",
    PAGO_A_FRENTE: "Pago à frente da execução",
}

# Pago à frente da execução: o percentual pago passa a execução física em pelo menos
# DIFERENCA_MINIMA pontos. Em 30/11/2026: 18 das 155 paradas e atrasadas com pago completo
# (30 com 30 pontos, 9 com 70). Um piso de valor pago (R$ 100 mil) foi testado e não tirava nenhuma.
DIFERENCA_MINIMA = Decimal("50")
CEM = Decimal("100")


@dataclass(frozen=True)
class Indicio:
    codigo: str
    motivos: tuple  # frases prontas para a tela, cada uma com o número e a fonte

    @property
    def rotulo(self):
        return ROTULOS[self.codigo]


def _gastos_por_obra(obras=None):
    """Empenhado e pago de cada obra com empenho, pelas mesmas regras do detalhe da obra."""
    gastos = {}
    empenhos = Empenho.objects.filter(ativo_na_fonte=True)
    if obras is not None:
        empenhos = empenhos.filter(obra_id__in=obras)
    linhas = empenhos.values_list(
        "obra_id", "situacao_portal", "valor_portal", "valor_obrasgov", "pago", "pagamentos_consultados_em"
    )
    for obra_id, situacao, v_portal, v_obrasgov, pago, consultado in linhas:
        g = gastos.setdefault(obra_id, {"empenhado": Decimal(0), "encontrados": 0, "consultados": 0, "pago": Decimal(0)})
        valor = v_portal if v_portal is not None else v_obrasgov
        g["empenhado"] += valor or 0
        if situacao == Empenho.SituacaoPortal.ENCONTRADO:
            g["encontrados"] += 1
            if consultado:
                g["consultados"] += 1
                g["pago"] += pago or 0
    for g in gastos.values():
        # O pago só vale como total quando todos os empenhos achados no Portal foram consultados.
        g["pago_completo"] = g["encontrados"] > 0 and g["consultados"] == g["encontrados"]
    return gastos


def _em(data):
    return f" em {data:%d/%m/%Y}" if data else ""


def _cadastro_desatualizado(obra, g):
    """Obra 'sem início' (Cadastrada, prazo vencido) com sinal de que, na verdade, começou."""
    if obra.categoria != Obra.Categoria.SEM_INICIO:
        return None
    motivos = []
    if obra.percentual_fisico:
        motivos.append(f"O próprio órgão informa {percentual(obra.percentual_fisico)} de execução física{_em(obra.dt_atualizacao_fisico)} (Obrasgov.br).")
    # Qualquer pagamento já basta: não precisa do total completo para saber que houve.
    if g and g["pago"] > 0:
        motivos.append(f"{'Já foram pagos' if g['pago_completo'] else 'Já foram pagos pelo menos'} {reais(g['pago'])} nas notas de empenho da obra (Portal da Transparência).")
    return Indicio(CADASTRO_DESATUALIZADO, tuple(motivos)) if motivos else None


def _pago_a_frente(obra, g):
    """Pago bem acima do que a execução física informada justificaria."""
    if not g or not g["pago_completo"] or obra.percentual_fisico is None or not g["pago"]:
        return None
    # Base conservadora: o maior entre previsto e empenhado. Previsto desatualizado (menor que o
    # empenhado) não infla o percentual pago.
    base = max(obra.valor_previsto or 0, g["empenhado"])
    if not base:
        return None
    # Sem teto: pago acima da base (reforço de empenho) aparece como está, por exemplo 150%.
    pct_pago = g["pago"] / base * CEM
    if pct_pago - obra.percentual_fisico < DIFERENCA_MINIMA:
        return None
    return Indicio(PAGO_A_FRENTE, (
        f"Foram pagos {reais(g['pago'])}, {percentual(pct_pago)} do valor da obra ({reais(base)}, o maior entre o previsto e o empenhado), segundo o Portal da Transparência.",
        f"O próprio órgão informa {percentual(obra.percentual_fisico)} de execução física{_em(obra.dt_atualizacao_fisico)} (Obrasgov.br).",
    ))


def calcular(obras=None):
    """{id da obra: [Indicio, ...]} das obras ativas (ou só das obras indicadas) que têm indício."""
    gastos = _gastos_por_obra(obras)
    qs = Obra.objects.filter(ativa_na_fonte=True).only("id_projeto", "categoria", "percentual_fisico", "dt_atualizacao_fisico", "valor_previsto")
    if obras is not None:
        qs = qs.filter(pk__in=obras)
    else:
        # Só podem ter indício as obras com empenho ou as "sem início" com execução informada.
        qs = qs.filter(pk__in=list(gastos)) | qs.filter(categoria=Obra.Categoria.SEM_INICIO, percentual_fisico__gt=0)
    resultado = {}
    for obra in qs:
        g = gastos.get(obra.pk)
        achados = [i for i in (_cadastro_desatualizado(obra, g), _pago_a_frente(obra, g)) if i]
        if achados:
            resultado[obra.pk] = achados
    return resultado


def da_obra(obra):
    return calcular([obra.pk]).get(obra.pk, [])


def ids_com(codigo, indicios=None):
    indicios = calcular() if indicios is None else indicios
    return [pk for pk, lista in indicios.items() if any(i.codigo == codigo for i in lista)]
