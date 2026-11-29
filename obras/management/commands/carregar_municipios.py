from django.core.management.base import BaseCommand

from obras.sync.municipios import carregar_municipios


class Command(BaseCommand):
    help = "Carrega ou atualiza os 399 municípios do Paraná (malha do IBGE empacotada no app)."

    def handle(self, *args, **opts):
        self.stdout.write(self.style.SUCCESS(f"{carregar_municipios()} municípios carregados."))
