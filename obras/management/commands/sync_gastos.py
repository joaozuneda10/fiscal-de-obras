from django.core.management.base import BaseCommand, CommandError

from obras.sync.cliente import ErroFonte
from obras.sync.gastos import sincronizar_gastos
from obras.sync.portal import ChaveAusente
from obras.sync.servico import DadoIncompleto, SincronizacaoEmAndamento


class Command(BaseCommand):
    help = "Liga as obras aos empenhos do Obrasgov.br e confere valores e pagamentos no Portal da Transparência (rodar depois do sync_obras)."

    def add_arguments(self, parser):
        parser.add_argument("--limite", type=int, help="Consulta no máximo N empenhos no Portal (para testes).")
        parser.add_argument("--so-obrasgov", action="store_true", help="Atualiza só a lista de empenhos, sem consultar o Portal.")

    def handle(self, *args, limite=None, so_obrasgov=False, **opts):
        if limite is not None and limite < 0:
            raise CommandError("--limite não pode ser negativo.")
        try:
            sinc = sincronizar_gastos(limite=limite, so_obrasgov=so_obrasgov)
        except (ErroFonte, DadoIncompleto, SincronizacaoEmAndamento, ChaveAusente) as exc:
            raise CommandError(f"Sincronização de gastos não concluída; o que já foi consultado continua gravado. {exc}") from exc
        t = sinc.totais
        self.stdout.write(self.style.SUCCESS(
            f"Gastos {sinc.pk}: {t['empenhos']} empenhos das obras do PR ({t['novos']} novos, {t['sumidos_da_fonte']} saíram da fonte). "
            f"Portal: {t.get('portal', {})}, pagamentos atualizados em {t.get('pagamentos_consultados', 0)} empenhos, {t.get('chamadas_portal', 0)} consultas."
        ))
        for aviso in sinc.avisos:
            self.stdout.write(self.style.WARNING(f"Aviso: {aviso}"))
