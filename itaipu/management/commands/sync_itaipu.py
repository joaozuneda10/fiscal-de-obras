from django.core.management.base import BaseCommand, CommandError

from itaipu.sync.coleta import sincronizar_itaipu
from obras.sync.cliente import ErroFonte
from obras.sync.servico import DadoIncompleto, SincronizacaoEmAndamento


class Command(BaseCommand):
    help = (
        "Baixa os PDFs mensais de convênios e patrocínios da página de transparência da Itaipu e refaz os "
        "instrumentos. Rodar no Mac: a nuvem não alcança www.itaipu.gov.br."
    )

    def handle(self, *args, **opts):
        try:
            coleta = sincronizar_itaipu()
        except (ErroFonte, DadoIncompleto, SincronizacaoEmAndamento) as exc:
            raise CommandError(f"Coleta da Itaipu não concluída; o que já estava gravado continua valendo. {exc}") from exc
        t = coleta.totais
        self.stdout.write(self.style.SUCCESS(
            f"Itaipu {coleta.pk}: {t.get('pdfs_na_pagina', 0)} PDFs na página, {t.get('pdfs_novos_ou_mudados', 0)} novos ou mudados; "
            f"{t.get('convenio_instrumentos', 0)} convênios e {t.get('patrocinio_instrumentos', 0)} patrocínios."
        ))
        for aviso in coleta.avisos:
            self.stdout.write(self.style.WARNING(f"Aviso: {aviso}"))
