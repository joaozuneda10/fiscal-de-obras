from django.contrib import admin

from .models import CasoVerificado


@admin.register(CasoVerificado)
class CasoVerificadoAdmin(admin.ModelAdmin):
    """Único cadastro manual do sistema. As obras não aparecem aqui: são cópia da fonte."""

    list_display = ("obra_id", "obra_nome", "resultado", "conferido_em", "conferido_por")
    list_filter = ("resultado",)
    search_fields = ("obra__id_projeto", "obra__nome", "resumo")
    raw_id_fields = ("obra",)
    date_hierarchy = "conferido_em"

    @admin.display(description="obra")
    def obra_nome(self, caso):
        return caso.obra.nome[:80]


admin.site.site_header = "Fiscal de Obras: cadastro de casos verificados"
admin.site.site_title = "Fiscal de Obras"
