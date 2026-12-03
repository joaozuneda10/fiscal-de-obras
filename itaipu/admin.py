from django.contrib import admin

from .models import Arquivo, Coleta, EntidadeLocal, Instrumento, Publicacao


class SoConsulta(admin.ModelAdmin):
    """Cópia da fonte ou derivado dela: não se edita nem apaga à mão."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Coleta)
class ColetaAdmin(SoConsulta):
    list_display = ("pk", "status", "iniciada_em", "concluida_em")
    list_filter = ("status",)


@admin.register(Arquivo)
class ArquivoAdmin(SoConsulta):
    list_display = ("conjunto", "ano", "mes", "ativo", "url")
    list_filter = ("conjunto", "ativo", "ano")


@admin.register(Publicacao)
class PublicacaoAdmin(SoConsulta):
    list_display = ("numero", "tipo", "beneficiario", "arquivo", "ativa")
    list_filter = ("categoria", "ativa", "arquivo__conjunto")
    search_fields = ("numero", "beneficiario", "objeto")


@admin.register(Instrumento)
class InstrumentoAdmin(SoConsulta):
    list_display = ("numero", "conjunto", "ano", "beneficiario", "valor_atual", "destino", "municipio")
    list_filter = ("conjunto", "destino", "soma", "ano")
    search_fields = ("numero", "beneficiario", "objeto")


@admin.register(EntidadeLocal)
class EntidadeLocalAdmin(admin.ModelAdmin):
    """Único cadastro manual do app. Quem incluiu e quando ficam gravados."""

    list_display = ("nome_exibicao", "destino", "municipio", "incluido_por", "incluido_em")
    readonly_fields = ("incluido_por", "incluido_em")
    search_fields = ("nome_exibicao",)
    autocomplete_fields = ()

    def save_model(self, request, obj, form, change):
        if not change:
            obj.incluido_por = request.user.get_username()
        super().save_model(request, obj, form, change)
