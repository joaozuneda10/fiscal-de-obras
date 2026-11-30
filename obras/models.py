"""Modelo local das obras federais.

A fonte oficial é o Obrasgov.br. Este banco é uma cópia sincronizada, nunca editada à mão:
cada obra guarda o registro bruto da fonte, a sincronização que a gravou e o histórico
das mudanças observadas entre uma sincronização e outra.
"""

from datetime import datetime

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

    @property
    def data_dados(self):
        """Data dos dados para o selo de confiabilidade: a da base da fonte, senão a da cópia local."""
        return self.data_atualizacao_fonte or self.concluida_em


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


class SincronizacaoGastos(models.Model):
    """Rodada do sync_gastos: empenhos do Obrasgov.br conferidos no Portal da Transparência."""

    iniciada_em = models.DateTimeField(auto_now_add=True)
    concluida_em = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=Sincronizacao.Status, default=Sincronizacao.Status.EXECUTANDO)
    totais = models.JSONField(default=dict, blank=True)
    avisos = models.JSONField(default=list, blank=True)
    erro = models.TextField(blank=True)

    class Meta:
        ordering = ["-iniciada_em"]
        get_latest_by = "iniciada_em"
        verbose_name = "sincronização de gastos"
        verbose_name_plural = "sincronizações de gastos"


class UnidadeGestora(models.Model):
    """Gestão de cada UG no SIAFI, descoberta no Portal (o Obrasgov.br não informa)."""

    codigo = models.PositiveIntegerField("código da UG", primary_key=True)
    gestao = models.CharField(max_length=5, blank=True, help_text="Vazio quando não foi possível descobrir.")
    nome = models.CharField(max_length=200, blank=True)
    consultada_em = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "unidade gestora"
        verbose_name_plural = "unidades gestoras"


class Empenho(models.Model):
    """Empenho ligado a uma obra pelo Obrasgov.br, com os valores conferidos no Portal.

    Os valores das duas fontes ficam lado a lado e nenhum sobrescreve o outro.
    """

    class SituacaoPortal(models.TextChoices):
        PENDENTE = "pendente", "Ainda não consultado"
        ENCONTRADO = "encontrado", "Encontrado no Portal"
        NAO_ENCONTRADO = "nao_encontrado", "Não encontrado no Portal"

    obra = models.ForeignKey(Obra, on_delete=models.PROTECT, related_name="empenhos")
    ug = models.PositiveIntegerField("UG emitente")
    numero = models.CharField(max_length=12)
    valor_obrasgov = models.DecimalField("valor no Obrasgov.br", max_digits=16, decimal_places=2, null=True, blank=True)
    dados_obrasgov = models.JSONField(default=dict)
    ativo_na_fonte = models.BooleanField(default=True)

    situacao_portal = models.CharField(max_length=16, choices=SituacaoPortal, default=SituacaoPortal.PENDENTE, db_index=True)
    codigo_portal = models.CharField(max_length=23, blank=True)
    valor_portal = models.DecimalField("valor da nota no Portal", max_digits=16, decimal_places=2, null=True, blank=True)
    data_emissao = models.DateField(null=True, blank=True)
    favorecido = models.CharField(max_length=300, blank=True)
    observacao = models.TextField(blank=True)
    consultado_em = models.DateTimeField(null=True, blank=True)

    liquidado = models.DecimalField(max_digits=16, decimal_places=2, null=True, blank=True)
    pago = models.DecimalField("pago (inclui restos a pagar)", max_digits=16, decimal_places=2, null=True, blank=True)
    pagamentos_consultados_em = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-data_emissao", "numero"]
        constraints = [models.UniqueConstraint(fields=["ug", "numero"], name="empenho_unico_por_ug")]

    def __str__(self):
        return f"{self.ug} {self.numero}"

    @property
    def valor(self):
        """Valor de referência: o do Portal quando encontrado, senão o do Obrasgov."""
        return self.valor_portal if self.valor_portal is not None else self.valor_obrasgov

    @property
    def favorecido_exibido(self):
        return self.favorecido or self.dados_obrasgov.get("credor") or ""

    @property
    def divergente(self):
        return self.valor_portal is not None and self.valor_obrasgov is not None and abs(self.valor_portal - self.valor_obrasgov) > 1

    @property
    def url_portal(self):
        return f"https://portaldatransparencia.gov.br/despesas/empenho/{self.codigo_portal}" if self.codigo_portal else ""


class CasoVerificado(models.Model):
    """Obra conferida à mão fora do sistema (Portal, Transferegov.br, notícia, foto).

    Fica separado da obra, que é cópia da fonte: a sincronização nunca apaga nem altera.
    Uma obra pode ter mais de uma verificação; a tela mostra a mais recente. O admin do
    Django registra quem criou e quem mudou cada uma (histórico do admin).
    """

    class Resultado(models.TextChoices):
        CONFIRMADO = "confirmado", "Indício confirmado"
        EXPLICADO = "explicado", "Explicado: não é problema"
        INCONCLUSIVO = "inconclusivo", "Inconclusivo"

    obra = models.ForeignKey(Obra, on_delete=models.PROTECT, related_name="casos_verificados", help_text="ID do projeto no Obrasgov.br, por exemplo 16500.41-72.")
    conferido_em = models.DateField("conferido em")
    conferido_por = models.CharField("conferido por", max_length=120)
    resultado = models.CharField(max_length=16, choices=Resultado)
    resumo = models.TextField("o que foi conferido e o que se achou")
    provas = models.TextField("links das provas", blank=True, help_text="Um link por linha: notas no Portal, convênio no Transferegov.br, notícia, foto.")
    criado_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-conferido_em", "-criado_em"]
        verbose_name = "caso verificado"
        verbose_name_plural = "casos verificados"

    def __str__(self):
        return f"{self.obra_id} ({self.get_resultado_display()}, {self.conferido_em:%d/%m/%Y})"

    def links(self):
        return [linha.strip() for linha in self.provas.splitlines() if linha.strip().startswith(("http://", "https://"))]


class SincronizacaoTCEPR(models.Model):
    """Rodada do sync_tcepr: obras paralisadas declaradas pelos municípios ao TCE-PR (PIT)."""

    iniciada_em = models.DateTimeField(auto_now_add=True)
    concluida_em = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=Sincronizacao.Status, default=Sincronizacao.Status.EXECUTANDO)
    totais = models.JSONField(default=dict, blank=True)
    avisos = models.JSONField(default=list, blank=True)
    erro = models.TextField(blank=True)

    class Meta:
        ordering = ["-iniciada_em"]
        get_latest_by = "iniciada_em"
        verbose_name = "sincronização do TCE-PR"
        verbose_name_plural = "sincronizações do TCE-PR"

    def __str__(self):
        return f"TCE-PR {self.pk} ({self.get_status_display()})"


class ObraTCEPR(models.Model):
    """Obra paralisada com verba federal, como o município declarou ao TCE-PR no PIT.

    Cópia da fonte, como a Obra: nunca editada à mão nem apagada. Quando some da lista de
    paralisadas (retomada, concluída ou corrigida pelo município), fica marcada com a data.
    """

    id_pit = models.CharField("ID da obra no PIT", max_length=20, primary_key=True)
    municipio = models.ForeignKey(Municipio, null=True, blank=True, on_delete=models.PROTECT, related_name="obras_tcepr")
    municipio_nome = models.CharField("município (como veio do PIT)", max_length=80)
    descricao = models.TextField("objeto")
    valor = models.DecimalField(max_digits=16, decimal_places=2, null=True, blank=True)
    percentual_executado = models.DecimalField("executado declarado (%)", max_digits=5, decimal_places=2, null=True, blank=True)
    dt_ultima_medicao = models.DateField("última medição", null=True, blank=True)
    dt_paralisacao = models.DateField("paralisada em", null=True, blank=True)
    motivo_paralisacao = models.TextField("motivo da paralisação", blank=True)
    numero_convenio = models.CharField("nº do convênio", max_length=60, blank=True)
    concedente = models.CharField(max_length=300, blank=True)
    contratada = models.CharField(max_length=300, blank=True)
    cnpj_contratada = models.CharField("CNPJ da contratada", max_length=14, blank=True)
    url_detalhe = models.URLField("página no PIT", max_length=300)

    dados_fonte = models.JSONField("campos brutos lidos do PIT", default=dict)
    ativa_na_fonte = models.BooleanField(default=True, help_text="Falso quando saiu da lista de paralisadas com verba federal do PIT; o registro não é apagado.")
    saiu_da_fonte_em = models.DateField(null=True, blank=True)
    sincronizacao = models.ForeignKey(SincronizacaoTCEPR, on_delete=models.PROTECT, related_name="obras")
    primeira_vez_em = models.DateTimeField(auto_now_add=True)
    atualizada_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["municipio_nome", "descricao"]
        verbose_name = "obra paralisada no TCE-PR"
        verbose_name_plural = "obras paralisadas no TCE-PR"

    def __str__(self):
        return f"{self.municipio_nome}: {self.descricao[:70]} (PIT {self.id_pit})"

    @property
    def ficha_lida_em(self):
        """Quando a ficha (motivo, objeto, abas) foi lida no PIT; None se nunca foi."""
        valor = self.dados_fonte.get("_ficha_lida_em") or self.dados_fonte.get("_fichas_em")
        return datetime.fromisoformat(valor) if valor else None


class VinculoTCEPR(models.Model):
    """Par candidato entre uma obra paralisada do TCE-PR e uma obra do Obrasgov.br.

    Não existe chave comum entre as duas bases: o par sai de município, valor, palavras do
    objeto e nº do convênio citado. Em 30/11/2026, 2 de 15 pares fortes conferidos estavam
    errados, por isso a tela só mostra o par CONFIRMADO por uma pessoa no admin. A geração
    automática nunca muda um par já decidido.
    """

    class Status(models.TextChoices):
        CANDIDATO = "candidato", "Candidato (a conferir)"
        CONFIRMADO = "confirmado", "Confirmado: é a mesma obra"
        DESCARTADO = "descartado", "Descartado: obras diferentes"

    class Nivel(models.TextChoices):
        FORTE = "forte", "Forte"
        FRACO = "fraco", "Fraco"

    obra_tcepr = models.ForeignKey(ObraTCEPR, on_delete=models.PROTECT, related_name="vinculos", verbose_name="obra no TCE-PR")
    obra = models.ForeignKey(Obra, on_delete=models.PROTECT, related_name="vinculos_tcepr", verbose_name="obra no Obrasgov.br")
    nivel = models.CharField(max_length=8, choices=Nivel, db_index=True)
    criterio = models.CharField("por que é candidato", max_length=300)
    pontuacao = models.FloatField(default=0, help_text="Só para ordenar os candidatos.")
    status = models.CharField(max_length=12, choices=Status, default=Status.CANDIDATO, db_index=True)
    decidido_por = models.ForeignKey("auth.User", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    decidido_em = models.DateTimeField(null=True, blank=True)
    observacao = models.TextField("observação de quem conferiu", blank=True, help_text="Aparece na tela, junto com o nome de quem confirmou.")
    gerado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pontuacao"]
        verbose_name = "par TCE-PR × Obrasgov.br"
        verbose_name_plural = "pares TCE-PR × Obrasgov.br"
        constraints = [
            models.UniqueConstraint(fields=["obra_tcepr", "obra"], name="vinculo_tcepr_unico"),
            # Uma obra do PIT é uma obra: no máximo um par confirmado. Evita confirmar duas por engano.
            models.UniqueConstraint(fields=["obra_tcepr"], condition=models.Q(status="confirmado"), name="vinculo_tcepr_um_confirmado"),
        ]

    def __str__(self):
        return f"PIT {self.obra_tcepr_id} × {self.obra_id} ({self.get_status_display()})"
