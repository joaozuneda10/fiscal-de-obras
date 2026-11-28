"""Filtros das telas (GET). A mesma regra serve o mapa, a lista e a exportação."""

from decimal import Decimal

from django import forms
from django.db.models import Q

from .models import Municipio, Obra

# Filtro padrão (decisão de 28/11/2026, auditoria de UI/UX): só paradas e atrasadas.
# "Sem início" fica a um clique, porque pode ser cadastro desatualizado.
PADRAO = [Obra.Categoria.PARADA, Obra.Categoria.ATRASADA]
PROBLEMATICAS = [Obra.Categoria.PARADA, Obra.Categoria.ATRASADA, Obra.Categoria.SEM_INICIO]

REGIOES = [("", "Todo o PR"), ("rmc", "Grande Curitiba"), ("curitiba", "Só Curitiba")]
CATEGORIAS = [
    ("problemas", "Paradas e atrasadas"),
    ("com_sem_inicio", "Com sem início"),
    ("todas", "Todas"),
] + list(Obra.Categoria.choices)
TIPOS = [("", "Todos"), *Obra.TipoExecucao.choices]
FAIXAS_VALOR = [
    ("", "Qualquer valor"),
    ("ate1", "Até R$ 1 milhão"),
    ("1a10", "De R$ 1 a 10 milhões"),
    ("10a50", "De R$ 10 a 50 milhões"),
    ("50mais", "Acima de R$ 50 milhões"),
    ("sem", "Valor não informado"),
]
MILHAO = Decimal("1000000")
LIMITES_VALOR = {"ate1": (None, MILHAO), "1a10": (MILHAO, 10 * MILHAO), "10a50": (10 * MILHAO, 50 * MILHAO), "50mais": (50 * MILHAO, None)}


class FiltroObras(forms.Form):
    # Linha principal da barra; os demais ficam em "Mais filtros".
    PRINCIPAIS = ("categoria", "regiao", "municipio", "tipo")
    SECUNDARIOS = ("orgao", "valor", "ano", "sistema")

    q = forms.CharField(label="Pesquisar", required=False)
    regiao = forms.ChoiceField(label="Região", choices=REGIOES, required=False)
    municipio = forms.TypedChoiceField(label="Município", required=False, coerce=int, empty_value=None)
    categoria = forms.ChoiceField(label="Situação", choices=CATEGORIAS, required=False)
    tipo = forms.ChoiceField(label="Quem executa", choices=TIPOS, required=False)
    orgao = forms.ChoiceField(label="Órgão responsável", required=False)
    valor = forms.ChoiceField(label="Valor previsto", choices=FAIXAS_VALOR, required=False)
    ano = forms.TypedChoiceField(label="Ano de cadastro", required=False, coerce=int, empty_value=None)
    sistema = forms.ChoiceField(label="Sistema de origem", required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        ativas = Obra.objects.filter(ativa_na_fonte=True)
        self.fields["municipio"].choices = [("", "Todos")] + [(m.cod_ibge, m.nome) for m in Municipio.objects.only("cod_ibge", "nome")]
        self.fields["orgao"].choices = [("", "Todos")] + [(o, o.title()) for o in ativas.order_by("orgao_responsavel").values_list("orgao_responsavel", flat=True).distinct()]
        self.fields["ano"].choices = [("", "Todos")] + [(a, a) for a in ativas.exclude(ano_cadastro=None).order_by("-ano_cadastro").values_list("ano_cadastro", flat=True).distinct()]
        self.fields["sistema"].choices = [("", "Todos")] + [(s, s) for s in ativas.order_by("sistema_origem").values_list("sistema_origem", flat=True).distinct()]

    def valores(self):
        """Filtros válidos. Um parâmetro inválido é ignorado em vez de derrubar a tela."""
        if not self.is_bound:
            return {}
        if self.is_valid():
            return self.cleaned_data
        return {k: v for k, v in self.cleaned_data.items() if k not in self.errors}

    def aplicar(self, qs):
        f = self.valores()
        if f.get("q"):
            qs = qs.filter(Q(nome__icontains=f["q"]) | Q(id_projeto__icontains=f["q"]) | Q(executor__icontains=f["q"]))
        if f.get("regiao") == "rmc":
            qs = qs.filter(municipios__rmc=True)
        elif f.get("regiao") == "curitiba":
            qs = qs.filter(municipios__nome="Curitiba")
        if f.get("municipio"):
            qs = qs.filter(municipios__cod_ibge=f["municipio"])
        cat = f.get("categoria") or "problemas"
        if cat == "problemas":
            qs = qs.filter(categoria__in=PADRAO)
        elif cat == "com_sem_inicio":
            qs = qs.filter(categoria__in=PROBLEMATICAS)
        elif cat != "todas":
            qs = qs.filter(categoria=cat)
        if f.get("tipo"):
            qs = qs.filter(tipo_execucao=f["tipo"])
        if f.get("orgao"):
            qs = qs.filter(orgao_responsavel=f["orgao"])
        if f.get("valor") == "sem":
            qs = qs.filter(valor_previsto=None)
        elif f.get("valor") in LIMITES_VALOR:
            minimo, maximo = LIMITES_VALOR[f["valor"]]
            if minimo is not None:
                qs = qs.filter(valor_previsto__gte=minimo)
            if maximo is not None:
                qs = qs.filter(valor_previsto__lt=maximo)
        if f.get("ano"):
            qs = qs.filter(ano_cadastro=f["ano"])
        if f.get("sistema"):
            qs = qs.filter(sistema_origem=f["sistema"])
        # Os filtros por município passam por uma relação muitos-para-muitos: evita obra repetida.
        return qs.distinct()

    def principais(self):
        return [self[n] for n in self.PRINCIPAIS]

    def secundarios(self):
        return [self[n] for n in self.SECUNDARIOS]

    def secundarios_ativos(self):
        f = self.valores()
        return any(f.get(n) not in (None, "") for n in self.SECUNDARIOS) or bool(f.get("q"))

    def ativos(self):
        """Rótulos dos filtros ativos, para os chips da barra de filtros."""
        f = self.valores()
        rotulos = []
        for nome, campo in self.fields.items():
            valor = f.get(nome)
            if nome == "categoria":
                valor = valor or "problemas"
            if valor in (None, ""):
                continue
            escolhas = dict(getattr(campo, "choices", []))
            rotulos.append(f"{campo.label}: {escolhas.get(valor, valor)}")
        return rotulos
