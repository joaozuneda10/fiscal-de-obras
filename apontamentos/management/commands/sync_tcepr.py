from django.core.management.base import BaseCommand, CommandError

from apontamentos.sync.tcepr import sincronizar_tcepr
from obras.sync.cliente import ErroFonte
from obras.sync.servico import DadoIncompleto, SincronizacaoEmAndamento


class Command(BaseCommand):
    help = (
        "Baixa as obras paralisadas com recurso federal declaradas ao TCE-PR (PIT) para o mapa de apontamentos. "
        "Rodar no Mac: a nuvem não alcança o PIT. A primeira rodada leva ~25 min (3 consultas por obra, 2,5 s entre elas)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--limite", type=int, help="Lê a ficha de no máximo N obras (para testes).")

    def handle(self, *args, limite=None, **opts):
        if limite is not None and limite < 0:
            raise CommandError("--limite não pode ser negativo.")
        try:
            coleta = sincronizar_tcepr(limite=limite)
        except (ErroFonte, DadoIncompleto, SincronizacaoEmAndamento) as exc:
            raise CommandError(f"Coleta do TCE-PR não concluída; o que já estava gravado continua valendo. {exc}") from exc
        t = coleta.totais
        self.stdout.write(self.style.SUCCESS(
            f"TCE-PR {coleta.pk}: {t['federais']} paralisadas com recurso federal de {t['paralisadas_no_pit']} no PIT "
            f"({t['novos']} novas, {t['sairam']} saíram da lista, {t['itaipu']} citam a Itaipu), "
            f"{t['fichas_consultadas']} fichas, {t['chamadas_pit']} consultas."
        ))
        for aviso in coleta.avisos:
            self.stdout.write(self.style.WARNING(f"Aviso: {aviso}"))
