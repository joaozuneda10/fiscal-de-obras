from django import forms
from django.contrib import admin, messages
from django.db import transaction
from django.utils import timezone
from django.utils.html import format_html

from .models import CasoVerificado, ObraTCEPR, VinculoTCEPR
from .templatetags.obras_formato import reais


@admin.register(CasoVerificado)
class CasoVerificadoAdmin(admin.ModelAdmin):
    """Cadastro manual de verificações. As obras não aparecem aqui: são cópia da fonte."""

    list_display = ("obra_id", "obra_nome", "resultado", "conferido_em", "conferido_por")
    list_filter = ("resultado",)
    search_fields = ("obra__id_projeto", "obra__nome", "resumo")
    raw_id_fields = ("obra",)
    date_hierarchy = "conferido_em"

    @admin.display(description="obra")
    def obra_nome(self, caso):
        return caso.obra.nome[:80]


class VinculoTCEPRForm(forms.ModelForm):
    class Meta:
        model = VinculoTCEPR
        fields = ("status", "observacao")

    def clean(self):
        dados = super().clean()
        if dados.get("status") == VinculoTCEPR.Status.CONFIRMADO:
            outro = VinculoTCEPR.objects.filter(obra_tcepr=self.instance.obra_tcepr_id, status=VinculoTCEPR.Status.CONFIRMADO).exclude(pk=self.instance.pk).first()
            if outro:
                raise forms.ValidationError(f"Esta obra do TCE-PR já tem par confirmado com a obra {outro.obra_id}. Volte aquele par para candidato ou descarte-o antes.")
        return dados


def _link(url, texto):
    return format_html('<a href="{}" target="_blank" rel="noopener">{}</a>', url, texto)


@admin.register(VinculoTCEPR)
class VinculoTCEPRAdmin(admin.ModelAdmin):
    """Conferência dos pares TCE-PR × Obrasgov.br. Só o par confirmado aparece na tela.

    O par é gerado pelo sync_tcepr; aqui só se decide (confirmar ou descartar) e anota. Quem
    decidiu e quando é gravado sozinho, e o histórico do admin guarda cada mudança.
    """

    form = VinculoTCEPRForm
    list_display = ("municipio", "objeto_pit", "valor_pit", "obra_obrasgov", "valor_obrasgov", "situacao_obrasgov", "por_que_forte", "status")
    list_filter = ("status", "nivel", ("obra_tcepr__municipio", admin.RelatedOnlyFieldListFilter))
    search_fields = ("obra_tcepr__id_pit", "obra_tcepr__descricao", "obra_tcepr__municipio_nome", "obra__id_projeto", "obra__nome")
    list_select_related = ("obra_tcepr", "obra")
    ordering = ("obra_tcepr__municipio_nome", "obra_tcepr__id_pit", "-pontuacao")
    actions = ["descartar"]
    fieldsets = (
        ("Obra no TCE-PR (declarada pelo município)", {"fields": ("pit_objeto", "pit_dados", "pit_link")}),
        ("Obra no Obrasgov.br (informada pelo órgão federal)", {"fields": ("obrasgov_nome", "obrasgov_dados", "obrasgov_link")}),
        ("Por que é um par forte", {"fields": ("motivo",)}),
        ("Decisão", {"fields": ("status", "observacao", "decidido_por", "decidido_em")}),
    )
    readonly_fields = ("pit_objeto", "pit_dados", "pit_link", "obrasgov_nome", "obrasgov_dados", "obrasgov_link", "motivo", "decidido_por", "decidido_em")

    def has_add_permission(self, request):
        # Par novo só pelo gerador: assim todo par tem o critério que o justificou.
        return False

    def has_delete_permission(self, request, obj=None):
        # Decisão não se apaga; se mudar de ideia, troca o status (fica no histórico).
        return False

    def save_model(self, request, obj, form, change):
        if "status" in form.changed_data:
            obj.decidido_por = request.user if obj.status != VinculoTCEPR.Status.CANDIDATO else None
            obj.decidido_em = timezone.now() if obj.status != VinculoTCEPR.Status.CANDIDATO else None
        super().save_model(request, obj, form, change)

    @admin.action(description="Descartar os pares selecionados (obras diferentes)", permissions=["change"])
    def descartar(self, request, queryset):
        # Um a um, para cada decisão ficar no histórico do admin (o update em lote não registra).
        n = 0
        with transaction.atomic():
            for v in queryset.exclude(status=VinculoTCEPR.Status.DESCARTADO).select_for_update():
                anterior = v.get_status_display()
                v.status, v.decidido_por, v.decidido_em = VinculoTCEPR.Status.DESCARTADO, request.user, timezone.now()
                v.save(update_fields=["status", "decidido_por", "decidido_em"])
                self.log_change(request, v, f"Descartado em lote (antes: {anterior}).")
                n += 1
        self.message_user(request, f"{n} par(es) descartado(s).", messages.SUCCESS)

    # Colunas da lista
    @admin.display(description="por que é forte")
    def por_que_forte(self, v):
        return v.criterio

    @admin.display(description="por que é forte")
    def motivo(self, v):
        regra = (
            "Só se sugerem pares fortes, no mesmo município: nº de convênio ou repasse citado nas duas bases, "
            "ou valor até 10% diferente com 2 ou mais palavras do objeto em comum."
        )
        return format_html("Forte porque {}.<br><small>{}</small>", v.criterio, regra)

    @admin.display(description="município", ordering="obra_tcepr__municipio_nome")
    def municipio(self, v):
        return v.obra_tcepr.municipio_nome

    @admin.display(description="objeto no TCE-PR")
    def objeto_pit(self, v):
        return v.obra_tcepr.descricao[:90]

    @admin.display(description="valor TCE-PR")
    def valor_pit(self, v):
        return reais(v.obra_tcepr.valor)

    @admin.display(description="obra no Obrasgov.br")
    def obra_obrasgov(self, v):
        return f"{v.obra_id} · {v.obra.nome[:80]}"

    @admin.display(description="valor previsto")
    def valor_obrasgov(self, v):
        return reais(v.obra.valor_previsto)

    @admin.display(description="situação no Obrasgov.br")
    def situacao_obrasgov(self, v):
        return v.obra.situacao_fonte

    # Comparação no formulário
    @admin.display(description="objeto")
    def pit_objeto(self, v):
        return v.obra_tcepr.descricao

    @admin.display(description="dados")
    def pit_dados(self, v):
        p = v.obra_tcepr
        return format_html(
            "Município: {}<br>Valor: {}<br>Executado declarado: {}<br>Última medição: {}<br>Motivo: {}<br>Convênio: {} {}<br>Contratada: {} {}",
            p.municipio_nome, reais(p.valor), f"{p.percentual_executado}%" if p.percentual_executado is not None else "não informado",
            p.dt_ultima_medicao.strftime("%d/%m/%Y") if p.dt_ultima_medicao else "não informada", p.motivo_paralisacao or "não informado",
            p.numero_convenio or "não informado", f"({p.concedente})" if p.concedente else "", p.contratada or "não informada",
            f"(CNPJ {p.cnpj_contratada})" if p.cnpj_contratada else "",
        )

    @admin.display(description="página no PIT")
    def pit_link(self, v):
        return _link(v.obra_tcepr.url_detalhe, f"Abrir obra {v.obra_tcepr.id_pit} no PIT do TCE-PR")

    @admin.display(description="nome")
    def obrasgov_nome(self, v):
        return v.obra.nome

    @admin.display(description="dados")
    def obrasgov_dados(self, v):
        o = v.obra
        return format_html(
            "ID: {}<br>Municípios: {}<br>Valor previsto: {}<br>Situação na fonte: {}<br>Execução física: {}<br>Executor: {}<br>Descrição: {}",
            o.id_projeto, ", ".join(m.nome for m in o.municipios.all()) or "não identificado", reais(o.valor_previsto), o.situacao_fonte,
            f"{o.percentual_fisico}%" if o.percentual_fisico is not None else "não informada", o.executor or "não informado", o.descricao[:600] or "—",
        )

    @admin.display(description="página da obra")
    def obrasgov_link(self, v):
        from django.urls import reverse

        return _link(reverse("obras:detalhe", args=[v.obra_id]), f"Abrir obra {v.obra_id} neste sistema")


@admin.register(ObraTCEPR)
class ObraTCEPRAdmin(admin.ModelAdmin):
    """Só consulta: é cópia da fonte (PIT), atualizada pelo sync_tcepr."""

    list_display = ("id_pit", "municipio_nome", "descricao_curta", "valor_formatado", "ativa_na_fonte", "pares")
    list_filter = ("ativa_na_fonte",)
    search_fields = ("id_pit", "descricao", "municipio_nome", "numero_convenio", "cnpj_contratada")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description="objeto")
    def descricao_curta(self, o):
        return o.descricao[:100]

    @admin.display(description="valor")
    def valor_formatado(self, o):
        return reais(o.valor)

    @admin.display(description="pares")
    def pares(self, o):
        return ", ".join(f"{v.obra_id} ({v.get_status_display().split(' ')[0].lower()})" for v in o.vinculos.all()) or "—"


admin.site.site_header = "Fiscal de Obras: cadastros manuais"
admin.site.site_title = "Fiscal de Obras"
