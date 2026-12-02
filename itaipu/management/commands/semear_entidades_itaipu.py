from django.core.management.base import BaseCommand, CommandError

from itaipu.models import Destino, EntidadeLocal
from obras.models import Municipio
from obras.sync.normalizacao import normalizar_nome

# Entidades que mais aparecem nos convênios sem município no texto (levantamento de 02/12/2026).
# Cada uma vira um registro editável no admin, com autor "carga inicial".
INICIAIS = [
    ("Fundação Parque Tecnológico Itaipu", 4108304, "Sede no Parque Tecnológico Itaipu, Foz do Iguaçu."),
    ("Fundação Parque Tecnológico de Itaipu", 4108304, "Grafia alternativa da FPTI."),
    ("FPTI", 4108304, "Sigla da Fundação Parque Tecnológico Itaipu."),
    ("Itaipu Parquetec", 4108304, "Nome atual da FPTI."),
    ("Itaiguapy", 4108304, "Fundação de Saúde Itaiguapy (Hospital Ministro Costa Cavalcanti), Foz do Iguaçu."),
    ("Instituto Polo Internacional Iguassu", 4108304, "Sede em Foz do Iguaçu."),
]
AUTOR = "carga inicial (levantamento 02/12/2026)"


class Command(BaseCommand):
    help = "Cadastra os locais das entidades mais frequentes nos convênios da Itaipu (só as que ainda não existem)."

    def handle(self, *args, **opts):
        if not Municipio.objects.filter(pk=4108304).exists():
            raise CommandError("Carregue os municípios antes: python manage.py carregar_municipios")
        criadas = 0
        for nome, cod, obs in INICIAIS:
            e = EntidadeLocal(nome_exibicao=nome, destino=Destino.MUNICIPIO_PR, municipio_id=cod, observacao=obs, incluido_por=AUTOR)
            if not EntidadeLocal.objects.filter(nome_normalizado=normalizar_nome(nome)).exists():
                e.save()
                criadas += 1
        self.stdout.write(self.style.SUCCESS(f"{criadas} entidade(s) cadastrada(s). Rode sync_itaipu para aplicar."))
