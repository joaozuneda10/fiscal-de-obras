"""Convênios e patrocínios da Itaipu Binacional, lidos dos PDFs mensais que ela publica.

Três camadas, da fonte para a tela:
- Arquivo: cada PDF baixado (URL + hash). Se o mesmo endereço passar a servir outro conteúdo,
  o anterior fica inativo e o novo entra; nada é apagado.
- Publicacao: cada linha de tabela de um PDF, guardada como veio. Nunca editada.
- Instrumento: o convênio ou patrocínio (pelo número), recalculado a cada coleta a partir das
  publicações ativas. É derivado: pode ser refeito a qualquer momento sem perder nada.
"""

from django.db import models

from obras.models import Municipio
from obras.sync.normalizacao import normalizar_nome


class Conjunto(models.TextChoices):
    CONVENIO = "convenio", "Convênio"
    PATROCINIO = "patrocinio", "Patrocínio"


class Destino(models.TextChoices):
    MUNICIPIO_PR = "municipio_pr", "Município do PR"
    ESTADO_PR = "estado_pr", "Estado do Paraná"
    FORA_PR = "fora_pr", "Fora do Paraná"
    SEM_LOCAL = "sem_local", "Sem local identificado"


class Coleta(models.Model):
    """Uma rodada de sync_itaipu."""

    class Status(models.TextChoices):
        EXECUTANDO = "executando", "Em execução"
        OK = "ok", "Concluída"
        FALHA = "falha", "Falhou"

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
        return f"Itaipu {self.pk} ({self.get_status_display()})"


class Arquivo(models.Model):
    conjunto = models.CharField(max_length=12, choices=Conjunto)
    url = models.URLField(max_length=400)
    rotulo = models.CharField("texto do link", max_length=200, blank=True)
    ano = models.PositiveSmallIntegerField()
    mes = models.PositiveSmallIntegerField()
    sha256 = models.CharField(max_length=64)
    caminho = models.CharField("cópia local", max_length=300, help_text="Relativo a ITAIPU_PDF_DIR.")
    ativo = models.BooleanField(default=True, db_index=True)
    coleta = models.ForeignKey(Coleta, on_delete=models.PROTECT, related_name="arquivos")
    baixado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["conjunto", "ano", "mes"]
        constraints = [models.UniqueConstraint(fields=["url", "sha256"], name="arquivo_unico_por_conteudo")]

    def __str__(self):
        return f"{self.get_conjunto_display()} {self.mes:02d}/{self.ano}"


class Publicacao(models.Model):
    """Uma linha de tabela de um PDF. O texto bruto (tipo, número, objeto, beneficiário, campos e o
    "bruto" de cada valor) fica como veio e nunca é editado; `categoria` e os valores lidos são
    derivados dele e relidos a cada consolidação."""

    class Categoria(models.TextChoices):
        ORIGINAL = "original", "Original"
        ADITAMENTO = "aditamento", "Aditamento"
        ENCERRAMENTO = "encerramento", "Encerramento"
        OUTRO = "outro", "Outro instrumento"

    arquivo = models.ForeignKey(Arquivo, on_delete=models.PROTECT, related_name="publicacoes")
    pagina = models.PositiveSmallIntegerField()
    linha = models.PositiveSmallIntegerField("ordem no arquivo")
    tipo = models.CharField("tipo na fonte", max_length=200, blank=True)
    categoria = models.CharField(max_length=12, choices=Categoria)
    numero = models.CharField(max_length=80, db_index=True)
    numeros_extra = models.JSONField(default=list, blank=True)
    objeto = models.TextField(blank=True)
    beneficiario = models.TextField(blank=True)
    prazo = models.CharField(max_length=300, blank=True)
    autorizacao = models.CharField(max_length=300, blank=True)
    campos = models.JSONField("células como vieram", default=dict)
    valores = models.JSONField("valores lidos", default=dict, help_text="coluna → {status, valor, de, para, bruto}")
    ativa = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ["arquivo__ano", "arquivo__mes", "linha"]
        constraints = [models.UniqueConstraint(fields=["arquivo", "pagina", "linha"], name="publicacao_unica_no_arquivo")]

    def __str__(self):
        return f"{self.tipo} {self.numero} ({self.arquivo})"

    @property
    def url_pdf(self):
        return f"{self.arquivo.url}#page={self.pagina}"


class Instrumento(models.Model):
    conjunto = models.CharField(max_length=12, choices=Conjunto, db_index=True)
    numero = models.CharField(max_length=80, help_text="o do PDF; com “-2”, “-3”… quando o PDF repete o número")
    numero_fonte = models.CharField("número no PDF", max_length=80, blank=True, db_index=True)
    publicacoes = models.JSONField("ids das publicações ativas", default=list, blank=True)
    tipo = models.CharField(max_length=200, blank=True)
    soma = models.BooleanField("entra nos totais", default=False, db_index=True)
    objeto = models.TextField(blank=True)
    beneficiario = models.TextField(blank=True)
    beneficiario_normalizado = models.CharField(max_length=300, blank=True, db_index=True)
    ano = models.PositiveSmallIntegerField(null=True, blank=True, db_index=True)
    mes = models.PositiveSmallIntegerField(null=True, blank=True)
    # Valor total (com a contrapartida): existe nos dois formatos do PDF, então é a medida das
    # somas, comparações entre anos e rankings. No patrocínio é o próprio valor.
    valor_total_original = models.DecimalField(max_digits=16, decimal_places=2, null=True, blank=True)
    valor_total = models.DecimalField("valor total atual", max_digits=16, decimal_places=2, null=True, blank=True)
    # Valor na coluna de `base_valor`: a parte da Itaipu quando o PDF a informa (nov/2022 em diante),
    # senão o total. Nunca somar com `valor_total`.
    valor_original = models.DecimalField(max_digits=16, decimal_places=2, null=True, blank=True)
    valor_atual = models.DecimalField(max_digits=16, decimal_places=2, null=True, blank=True)
    base_valor = models.CharField(max_length=8, blank=True, help_text="itaipu, total ou vazio")
    valor_legivel = models.BooleanField(default=True, help_text="falso quando entra nos totais mas o valor total ficou sem número")
    alertas = models.JSONField(default=list, blank=True)
    destino = models.CharField(max_length=12, choices=Destino, default=Destino.SEM_LOCAL, db_index=True)
    municipio = models.ForeignKey(Municipio, null=True, blank=True, on_delete=models.PROTECT, related_name="instrumentos_itaipu")
    evidencia = models.JSONField("de onde saiu o local", default=dict, blank=True)
    primeira_publicacao = models.ForeignKey(Publicacao, on_delete=models.PROTECT, related_name="+")
    n_publicacoes = models.PositiveSmallIntegerField(default=1)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-ano", "-mes", "numero"]
        constraints = [models.UniqueConstraint(fields=["conjunto", "numero"], name="instrumento_unico")]

    def __str__(self):
        return f"{self.get_conjunto_display()} {self.numero}"


class EntidadeLocal(models.Model):
    """Onde fica uma entidade que o PDF não localiza (ex.: FPTI-BR → Foz do Iguaçu). Cadastro
    manual, com autor e data; vale a partir da próxima coleta."""

    nome_exibicao = models.CharField("nome como aparece no PDF", max_length=300)
    nome_normalizado = models.CharField(max_length=300, unique=True, editable=False)
    destino = models.CharField(max_length=12, choices=Destino, default=Destino.MUNICIPIO_PR)
    municipio = models.ForeignKey(Municipio, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    observacao = models.TextField("de onde veio a informação", blank=True)
    incluido_por = models.CharField(max_length=150, editable=False)
    incluido_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["nome_exibicao"]
        verbose_name = "local de entidade"
        verbose_name_plural = "locais de entidades"

    def clean(self):
        from django.core.exceptions import ValidationError

        repetido = EntidadeLocal.objects.filter(nome_normalizado=normalizar_nome(self.nome_exibicao)).exclude(pk=self.pk)
        if repetido.exists():
            raise ValidationError({"nome_exibicao": f"Já existe uma entidade com este nome: {repetido.first().nome_exibicao}."})
        if self.destino == Destino.MUNICIPIO_PR and not self.municipio_id:
            raise ValidationError({"municipio": "Informe o município."})
        if self.destino != Destino.MUNICIPIO_PR and self.municipio_id:
            raise ValidationError({"municipio": "Município só vale com o destino \"Município do PR\"."})

    def save(self, *args, **kwargs):
        self.nome_normalizado = normalizar_nome(self.nome_exibicao)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.nome_exibicao} → {self.municipio or self.get_destino_display()}"
