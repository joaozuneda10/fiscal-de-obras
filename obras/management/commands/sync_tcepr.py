from django.core.management.base import BaseCommand, CommandError

from obras.sync.cliente import ErroFonte
from obras.sync.servico import DadoIncompleto, SincronizacaoEmAndamento
from obras.sync.tcepr import sincronizar_tcepr


class Command(BaseCommand):
    help = (
        "Baixa as obras paralisadas com verba federal declaradas ao TCE-PR (PIT) e gera os pares candidatos "
        "com o Obrasgov.br (rodar depois do sync_obras, no Mac: a nuvem não alcança o PIT). Os pares só aparecem "
        "na tela depois de confirmados no admin."
    )

    def add_arguments(self, parser):
        parser.add_argument("--limite", type=int, help="Consulta a ficha de no máximo N obras (para testes).")
        parser.add_argument("--sem-pares", action="store_true", help="Só atualiza as obras do PIT, sem gerar pares.")

    def handle(self, *args, limite=None, sem_pares=False, **opts):
        if limite is not None and limite < 0:
            raise CommandError("--limite não pode ser negativo.")
        try:
            sinc = sincronizar_tcepr(limite=limite, gerar=not sem_pares)
        except (ErroFonte, DadoIncompleto, SincronizacaoEmAndamento) as exc:
            raise CommandError(f"Sincronização do TCE-PR não concluída; o que já foi gravado continua valendo. {exc}") from exc
        t = sinc.totais
        self.stdout.write(self.style.SUCCESS(
            f"TCE-PR {sinc.pk}: {t['federais']} paralisadas com verba federal de {t['paralisadas_no_pit']} no PIT "
            f"({t['novas']} novas, {t['sairam_da_lista']} saíram da lista), {t['fichas_consultadas']} fichas, {t['chamadas_pit']} consultas. "
            f"Pares: {t.get('pares', 'não gerados')}"
        ))
        for aviso in sinc.avisos:
            self.stdout.write(self.style.WARNING(f"Aviso: {aviso}"))
