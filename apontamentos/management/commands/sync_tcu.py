from django.core.management.base import BaseCommand, CommandError

from apontamentos.sync.tcu import sincronizar_tcu
from obras.sync.cliente import ErroFonte
from obras.sync.servico import DadoIncompleto, SincronizacaoEmAndamento


class Command(BaseCommand):
    help = (
        "Baixa do TCU as empresas e entidades do PR (só CNPJ) declaradas inidôneas ou com contas julgadas "
        "irregulares, para o mapa de apontamentos. Rodar no Mac: a nuvem não alcança o TCU."
    )

    def handle(self, *args, **opts):
        try:
            coleta = sincronizar_tcu()
        except (ErroFonte, DadoIncompleto, SincronizacaoEmAndamento) as exc:
            raise CommandError(f"Coleta do TCU não concluída; o que já estava gravado continua valendo. {exc}") from exc
        t = coleta.totais
        self.stdout.write(self.style.SUCCESS(
            f"TCU {coleta.pk}: {t['inidoneos_cnpj']} inidôneas e {t['contas-irregulares_cnpj']} registros de contas irregulares "
            f"com CNPJ no PR ({t['novos']} novos, {t['sairam']} saíram das listas)."
        ))
        for aviso in coleta.avisos:
            self.stdout.write(self.style.WARNING(f"Aviso: {aviso}"))
