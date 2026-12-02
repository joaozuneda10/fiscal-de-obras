"""Apontamentos dos tribunais de contas que têm uma ponta federal (e podem virar requerimento
de informação). Separado das obras do Obrasgov.br de propósito: nada aqui é pareado com elas.
"""

from django.db import models

from obras.models import Municipio


class Fonte(models.TextChoices):
    TCEPR = "tcepr", "TCE-PR"
    TCU = "tcu", "TCU"


class Tipo(models.TextChoices):
    PARALISADA = "paralisada", "Obra paralisada com recurso federal"
    INIDONEA = "inidonea", "Empresa declarada inidônea"
    CONTAS_IRREGULARES = "contas_irregulares", "Contas julgadas irregulares"


class Coleta(models.Model):
    """Uma rodada de sync_tcepr ou sync_tcu."""

    class Status(models.TextChoices):
        EXECUTANDO = "executando", "Em execução"
        OK = "ok", "Concluída"
        FALHA = "falha", "Falhou"

    fonte = models.CharField(max_length=8, choices=Fonte)
    iniciada_em = models.DateTimeField(auto_now_add=True)
    concluida_em = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=Status, default=Status.EXECUTANDO)
    totais = models.JSONField(default=dict, blank=True)
    avisos = models.JSONField(default=list, blank=True)
    erro = models.TextField(blank=True)

    class Meta:
        ordering = ["-iniciada_em"]
        verbose_name = "coleta"

    def __str__(self):
        return f"{self.get_fonte_display()} {self.pk} ({self.get_status_display()})"


class Apontamento(models.Model):
    """Cópia do que o tribunal publica. Nunca editado à mão nem apagado: quando some da fonte,
    fica marcado com a data (obra retomada, sanção vencida, cadastro corrigido)."""

    fonte = models.CharField(max_length=8, choices=Fonte, db_index=True)
    tipo = models.CharField(max_length=24, choices=Tipo, db_index=True)
    chave = models.CharField("identificador na fonte", max_length=80)
    municipio = models.ForeignKey(Municipio, null=True, blank=True, on_delete=models.PROTECT, related_name="apontamentos")
    municipio_nome = models.CharField("município (como veio da fonte)", max_length=80, blank=True)
    titulo = models.TextField("objeto ou entidade")
    entidade = models.CharField("contratada ou responsável", max_length=300, blank=True)
    cnpj = models.CharField("CNPJ", max_length=14, blank=True, db_index=True)
    valor = models.DecimalField(max_digits=16, decimal_places=2, null=True, blank=True)
    data_referencia = models.DateField("data", null=True, blank=True, help_text="Última medição (TCE-PR) ou trânsito em julgado (TCU).")
    processo = models.CharField(max_length=40, blank=True)
    numero = models.CharField("convênio ou acórdão", max_length=120, blank=True)
    detalhe = models.TextField("motivo ou sanção", blank=True)
    itaipu = models.BooleanField("cita a Itaipu", default=False, db_index=True)
    url_fonte = models.URLField("página na fonte", max_length=300)
    url_extra = models.URLField("outro documento", max_length=300, blank=True)
    dados_fonte = models.JSONField("campos brutos", default=dict)
    ativo = models.BooleanField(default=True, db_index=True)
    saiu_da_fonte_em = models.DateField(null=True, blank=True)
    coleta = models.ForeignKey(Coleta, on_delete=models.PROTECT, related_name="apontamentos")
    primeira_vez_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["municipio_nome", "fonte", "-data_referencia"]
        constraints = [models.UniqueConstraint(fields=["fonte", "chave"], name="apontamento_unico_na_fonte")]

    def __str__(self):
        return f"{self.get_fonte_display()} · {self.municipio_nome}: {self.titulo[:70]}"

    def onde_cita_itaipu(self):
        """[(onde, antes, palavra, depois)]: os textos guardados da fonte que deram a marcação."""
        if not self.itaipu or self.fonte != Fonte.TCEPR:
            return []
        from .gravacao import trecho_itaipu
        from .sync.tcepr import textos_itaipu

        saida = []
        for onde, texto in textos_itaipu(self.titulo, self.dados_fonte or {}):
            trecho = trecho_itaipu(texto)
            if trecho:
                saida.append((onde, *trecho))
        return saida
