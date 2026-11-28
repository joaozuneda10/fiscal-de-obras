from datetime import date

from django.test import TestCase

from obras.models import Municipio, Obra, ObraHistorico, Sincronizacao
from obras.sync.cliente import ErroFonte
from obras.sync.servico import DadoIncompleto, SincronizacaoEmAndamento, sincronizar

from .fixtures import ClienteFalso, geometria, projeto

HOJE = date(2026, 11, 28)


class SincronizacaoTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        Municipio.objects.create(cod_ibge=4128104, nome="Umuarama", nome_normalizado="umuarama", lat=-23.76, lon=-53.32)
        Municipio.objects.create(cod_ibge=4106902, nome="Curitiba", nome_normalizado="curitiba", rmc=True, lat=-25.47, lon=-49.27)

    def cliente(self, projetos, **kw):
        geos = [geometria(p["id_projeto_investimento"]) for p in projetos]
        return ClienteFalso(projetos, geometrias=geos, **kw)

    def test_primeira_carga(self):
        sinc = sincronizar(cliente=self.cliente([projeto("A"), projeto("B", situacao="Paralisada")]), hoje=HOJE)
        self.assertEqual(sinc.status, Sincronizacao.Status.OK)
        self.assertEqual(sinc.totais["novas"], 2)
        self.assertEqual(Obra.objects.get(pk="B").categoria, "parada")
        self.assertEqual(list(Obra.objects.get(pk="A").municipios.values_list("nome", flat=True)), ["Umuarama"])
        self.assertEqual(Obra.objects.get(pk="A").dados_fonte["desc_nome"], "Obra de teste")

    def test_mudanca_entre_sincronizacoes_fica_no_historico(self):
        sincronizar(cliente=self.cliente([projeto("A")]), hoje=HOJE)
        segunda = sincronizar(cliente=self.cliente([projeto("A", situacao="Paralisada")]), hoje=HOJE)
        mudancas = {h.campo: (h.valor_anterior, h.valor_novo) for h in ObraHistorico.objects.filter(sincronizacao=segunda)}
        self.assertEqual(mudancas["situacao_fonte"], ("Em execução", "Paralisada"))
        self.assertEqual(mudancas["categoria"], ("atrasada", "parada"))

    def test_sem_mudanca_nao_gera_historico(self):
        execucao = [{"id_projeto_investimento": "A", "percentual_execucao_fisica": 28.6, "dt_atualizacao_execucao": "2026-11-04"}]
        sincronizar(cliente=self.cliente([projeto("A")], execucoes=execucao), hoje=HOJE)
        segunda = sincronizar(cliente=self.cliente([projeto("A")], execucoes=execucao), hoje=HOJE)
        self.assertEqual(segunda.totais["mudancas_registradas"], 0)

    def test_obra_que_some_da_fonte_e_marcada_e_nao_apagada(self):
        sincronizar(cliente=self.cliente([projeto("A"), projeto("B")]), hoje=HOJE)
        segunda = sincronizar(cliente=self.cliente([projeto("A")]), hoje=HOJE)
        b = Obra.objects.get(pk="B")
        self.assertFalse(b.ativa_na_fonte)
        self.assertEqual(segunda.totais["removidas_da_fonte"], 1)
        self.assertTrue(ObraHistorico.objects.filter(obra=b, campo="ativa_na_fonte").exists())

    def test_falha_da_fonte_mantem_os_dados_anteriores(self):
        sincronizar(cliente=self.cliente([projeto("A")]), hoje=HOJE)
        with self.assertRaises(ErroFonte):
            sincronizar(cliente=self.cliente([projeto("A", situacao="Paralisada")], falhar_em="execucao-fisica"), hoje=HOJE)
        self.assertEqual(Obra.objects.get(pk="A").situacao_fonte, "Em execução")
        falha = Sincronizacao.objects.latest()
        self.assertEqual(falha.status, Sincronizacao.Status.FALHA)
        self.assertIn("fora do ar", falha.erro)

    def test_download_incompleto_aborta(self):
        with self.assertRaises(DadoIncompleto):
            sincronizar(cliente=self.cliente([projeto("A")], total_informado={"projeto-investimento": 500}), hoje=HOJE)
        self.assertFalse(Obra.objects.exists())

    def test_diferenca_pequena_vira_aviso(self):
        projetos = [projeto(str(i)) for i in range(300)]
        sinc = sincronizar(cliente=self.cliente(projetos, total_informado={"projeto-investimento": 301}), hoje=HOJE)
        self.assertEqual(sinc.status, Sincronizacao.Status.OK)
        self.assertTrue(any("301" in a for a in sinc.avisos))

    def test_nao_roda_duas_ao_mesmo_tempo(self):
        Sincronizacao.objects.create(data_referencia=HOJE)
        with self.assertRaises(SincronizacaoEmAndamento):
            sincronizar(cliente=self.cliente([projeto("A")]), hoje=HOJE)
