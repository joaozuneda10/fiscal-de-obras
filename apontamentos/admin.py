from django.contrib import admin

from .models import Apontamento, Coleta


@admin.register(Apontamento)
class ApontamentoAdmin(admin.ModelAdmin):
    """Só consulta: os apontamentos são cópia da fonte."""

    list_display = ("municipio_nome", "fonte", "tipo", "titulo", "ativo", "itaipu")
    list_filter = ("fonte", "tipo", "ativo", "itaipu")
    search_fields = ("titulo", "entidade", "cnpj", "processo", "numero", "municipio_nome")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Coleta)
class ColetaAdmin(admin.ModelAdmin):
    """Só consulta: o histórico das coletas é trilha de auditoria, e `publicar` decide quem
    publica pela existência de uma coleta mais nova. Apagar uma delas mudaria essa decisão."""

    list_display = ("pk", "fonte", "status", "iniciada_em", "concluida_em")
    list_filter = ("fonte", "status")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
