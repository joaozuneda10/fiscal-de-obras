from django.core.management.base import BaseCommand, CommandError

from obras.sync.cliente import ErroFonte
from obras.sync.servico import DadoIncompleto, SincronizacaoEmAndamento, sincronizar


class Command(BaseCommand):
    help = "Sincroniza as obras federais do Paraná com o Obrasgov.br (rodar uma vez por dia)."

    def handle(self, *args, **opts):
        try:
            sinc = sincronizar()
        except (ErroFonte, DadoIncompleto, SincronizacaoEmAndamento) as exc:
            raise CommandError(f"Sincronização não concluída; os dados anteriores continuam valendo. {exc}") from exc
        t = sinc.totais
        self.stdout.write(self.style.SUCCESS(
            f"Sincronização {sinc.pk} concluída: {t['obras']} obras ({t['novas']} novas, {t['atualizadas']} atualizadas, "
            f"{t['removidas_da_fonte']} removidas da fonte, {t['mudancas_registradas']} mudanças registradas)."
        ))
        for aviso in sinc.avisos:
            self.stdout.write(self.style.WARNING(f"Aviso: {aviso}"))
