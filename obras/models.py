"""Modelo local das obras federais.

A fonte oficial é o Obrasgov.br. Este banco é uma cópia sincronizada, nunca editada à mão:
cada obra guarda o registro bruto da fonte, a sincronização que a gravou e o histórico
das mudanças observadas entre uma sincronização e outra.
"""

from django.db import models


class Municipio(models.Model):
    cod_ibge = models.PositiveIntegerField("código IBGE", primary_key=True)
    nome = models.CharField(max_length=80)
    nome_normalizado = models.CharField(max_length=80, db_index=True)
    rmc = models.BooleanField("Região Metropolitana de Curitiba", default=False)
    lat = models.FloatField()
    lon = models.FloatField()

    class Meta:
        ordering = ["nome"]
        verbose_name = "município"

    def __str__(self):
        return self.nome


class Sincronizacao(models.Model):
    class Status(models.TextChoices):
        EXECUTANDO = "executando", "Em execução"
        OK = "ok", "Concluída"
        FALHA = "falha", "Falhou"

    iniciada_em = models.DateTimeField(auto_now_add=True)
    concluida_em = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=Status, default=Status.EXECUTANDO)
    data_referencia = models.DateField("data usada no cálculo de prazos")
    data_atualizacao_fonte = models.DateTimeField("última atualização informada pela fonte", null=True, blank=True)
    totais = models.JSONField(default=dict, blank=True)
    avisos = models.JSONField(default=list, blank=True)
    erro = models.TextField(blank=True)

    class Meta:
        ordering = ["-iniciada_em"]
        get_latest_by = "iniciada_em"
        verbose_name = "sincronização"
        verbose_name_plural = "sincronizações"

    def __str__(self):
        return f"Sincronização {self.pk} ({self.get_status_display()})"


class Obra(models.Model):
    class Categoria(models.TextChoices):
        # Regra decidida pelo usuário em 28/11/2026: "sem início" é categoria própria, não "parada".
        PARADA = "parada", "Parada"
        ATRASADA = "atrasada", "Atrasada"
        SEM_INICIO = "sem_inicio", "Sem início"
        EM_EXECUCAO = "em_execucao", "Em execução no prazo"
        CADASTRADA = "cadastrada", "Cadastrada no prazo"
        CONCLUIDA = "concluida", "Concluída"
        CANCELADA = "cancelada", "Cancelada"
        OUTRA = "outra", "Outra situação"

    class TipoExecucao(models.TextChoices):
        DIRETA = "direta", "Órgão federal"
        TRANSFERENCIA = "transferencia", "Prefeitura ou estado"

    class OrigemLocalizacao(models.TextChoices):
        FONTE = "fonte", "Coordenada informada pela fonte"
        CENTRO_MUNICIPIO = "centro_municipio", "Centro do município (coordenada da fonte inválida)"
        SEM = "sem", "Sem localização"

    id_projeto = models.CharField("ID do projeto (Obrasgov)", max_length=40, primary_key=True)
    nome = models.TextField()
    descricao = models.TextField(blank=True)
    situacao_fonte = models.CharField("situação na fonte", max_length=40)
    categoria = models.CharField(max_length=16, choices=Categoria, db_index=True)
    tipo_execucao = models.CharField("tipo de execução", max_length=16, choices=TipoExecucao, db_index=True)
    sistema_origem = models.CharField(max_length=40, db_index=True)
    orgao_responsavel = models.CharField("órgão responsável", max_length=200, db_index=True)
    executor = models.CharField(max_length=300, blank=True)
    repassador = models.CharField(max_length=300, blank=True)
    natureza = models.CharField(max_length=80, blank=True)
    eixo = models.CharField(max_length=120, blank=True)

    municipio = models.ForeignKey(Municipio, null=True, blank=True, on_delete=models.PROTECT, related_name="obras_principais")
    municipios = models.ManyToManyField(Municipio, blank=True, related_name="obras")
    lat = models.FloatField(null=True, blank=True)
    lon = models.FloatField(null=True, blank=True)
    origem_localizacao = models.CharField(max_length=20, choices=OrigemLocalizacao)

    valor_previsto = models.DecimalField(max_digits=16, decimal_places=2, null=True, blank=True)
    dt_inicio_prevista = models.DateField(null=True, blank=True)
    dt_fim_prevista = models.DateField(null=True, blank=True)
    dt_fim_execucao = models.DateField("prazo final na execução física", null=True, blank=True)
    ano_cadastro = models.PositiveSmallIntegerField(null=True, blank=True, db_index=True)
    percentual_fisico = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    dt_atualizacao_fisico = models.DateField(null=True, blank=True)
    dias_atraso = models.PositiveIntegerField(null=True, blank=True)
    justificativa_paralisacao = models.TextField(blank=True)

    alertas = models.JSONField("alertas de qualidade do dado", default=list, blank=True)
    dados_fonte = models.JSONField("registro bruto da fonte", default=dict)
    ativa_na_fonte = models.BooleanField(default=True, help_text="Falso quando a obra sumiu da fonte; o registro não é apagado.")
    sincronizacao = models.ForeignKey(Sincronizacao, on_delete=models.PROTECT, related_name="obras")
    atualizada_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-dias_atraso", "nome"]

    def __str__(self):
        return self.nome

    @property
    def problematica(self):
        return self.categoria in {self.Categoria.PARADA, self.Categoria.ATRASADA, self.Categoria.SEM_INICIO}


class ObraHistorico(models.Model):
    """Mudança observada em um campo acompanhado, entre duas sincronizações."""

    obra = models.ForeignKey(Obra, on_delete=models.CASCADE, related_name="historico")
    sincronizacao = models.ForeignKey(Sincronizacao, on_delete=models.PROTECT, related_name="mudancas")
    campo = models.CharField(max_length=40)
    valor_anterior = models.TextField(blank=True)
    valor_novo = models.TextField(blank=True)

    ROTULOS = {
        "situacao_fonte": "Situação na fonte",
        "categoria": "Situação calculada",
        "percentual_fisico": "Execução física (%)",
        "valor_previsto": "Valor previsto (R$)",
        "dt_fim_prevista": "Fim previsto",
        "municipio_id": "Município (código IBGE)",
        "ativa_na_fonte": "Presença na fonte",
    }

    class Meta:
        ordering = ["-sincronizacao__iniciada_em", "campo"]
        verbose_name = "mudança de obra"

    def get_campo_rotulo(self):
        return self.ROTULOS.get(self.campo, self.campo)
