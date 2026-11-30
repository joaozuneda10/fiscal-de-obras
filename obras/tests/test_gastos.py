from datetime import date, timedelta
from decimal import Decimal

from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from obras.models import Empenho, Municipio, Sincronizacao, SincronizacaoGastos, UnidadeGestora
from obras.sync.cliente import ErroFonte
from obras.sync.gastos import consultar_documentos, consultar_pagamentos, gravar_empenhos, sincronizar_gastos
from obras.sync.portal import reais
from obras.sync.servico import SincronizacaoEmAndamento, sincronizar

from .fixtures import ClienteFalso, geometria, projeto

HOJE = date(2026, 11, 29)


def empenho(pid, numero="2025NE000001", ug=180006, valor=1000.0, **extra):
    return {"id_projeto_investimento": pid, "nr_empenho": numero, "ug_emitente": ug, "valor_empenho": valor, **extra}


def doc(codigo, valor="1.000,00", data="31/10/2025", favorecido="MUNICIPIO DE UMUARAMA"):
    return {"documento": codigo, "valor": valor, "data": data, "favorecido": favorecido, "observacao": "Obra"}


class PortalFalso:
    """Imita o ClientePortal, sem rede. Casos montados a partir das respostas reais de 29/11/2026."""

    def __init__(self, documentos=(), gestoes=None, relacionados=None, impactados=None, falhar_pagamentos=False):
        self.documentos = {d["documento"]: d for d in documentos}
        self.gestoes = gestoes or {}
        self._relacionados = relacionados or {}
        self._impactados = impactados or {}
        self.falhar_pagamentos = falhar_pagamentos
        self.chamadas = 0
        self.gestoes_consultadas = []

    def documento(self, codigo):
        self.chamadas += 1
        return self.documentos.get(codigo)

    def descobrir_gestao(self, ug, hoje=None):
        self.chamadas += 1
        self.gestoes_consultadas.append(ug)
        return self.gestoes.get(ug, (None, ""))

    def pagamentos(self, codigo):
        from obras.sync.portal import ClientePortal

        if self.falhar_pagamentos:
            raise ErroFonte("Portal fora do ar")
        cliente = ClientePortal.__new__(ClientePortal)
        cliente.relacionados = lambda c: self._relacionados.get(c, [])
        cliente.impactados = lambda c, fase: self._impactados.get(c, [])
        return ClientePortal.pagamentos(cliente, codigo)


class ValoresTest(SimpleTestCase):
    def test_reais(self):
        self.assertEqual(reais("1.234.408,72"), Decimal("1234408.72"))
        self.assertEqual(reais("0,00"), Decimal("0"))
        self.assertIsNone(reais("-"))
        self.assertIsNone(reais(None))


def preparar_obras():
    """Obra A parada (previsto R$ 1.500), obra B concluída."""
    Municipio.objects.create(cod_ibge=4128104, nome="Umuarama", nome_normalizado="umuarama", lat=-23.76, lon=-53.32)
    projetos = [projeto("A", situacao="Paralisada", investimentos_previstos=[{"vl_investimento_previsto": 1500}]), projeto("B", situacao="Concluída")]
    sincronizar(cliente=ClienteFalso(projetos, geometrias=[geometria(p["id_projeto_investimento"]) for p in projetos]), hoje=HOJE)


class PaginacaoPortalTest(SimpleTestCase):
    def cliente(self, paginas):
        from obras.sync.portal import ClientePortal

        c = ClientePortal(chave="x", intervalo=0)
        c._get = lambda recurso, params=None: paginas(params["pagina"])
        return c

    def test_le_todas_as_paginas_ate_a_curta(self):
        # O empenho procurado está na página 22: não pode sair como pago zero.
        def paginas(n):
            if n < 22:
                return [{"empenho": f"OUTRO{n}-{i}", "valorPago": "1,00"} for i in range(15)]
            return [{"empenho": "NE", "valorPago": "500,00", "valorRestoPago": "0,00"}]

        c = self.cliente(paginas)
        c.relacionados = lambda codigo: [{"fase": "Pagamento", "documento": "OB1"}]
        self.assertEqual(c.pagamentos("NE")[1], Decimal("500.00"))

    def test_trava_de_seguranca_levanta_erro_em_vez_de_resultado_parcial(self):
        c = self.cliente(lambda n: [{"empenho": "X", "valorPago": "1,00"}] * 15)
        with self.assertRaises(ErroFonte):
            c.impactados("OB1", 3)


class GastosTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        preparar_obras()

    def test_grava_so_empenhos_das_obras_do_pr_e_marca_os_que_somem(self):
        totais, _ = gravar_empenhos([empenho("A"), empenho("B", "2025NE000002"), empenho("SP-1", "2025NE000003")])
        self.assertEqual(totais["empenhos"], 2)
        totais, _ = gravar_empenhos([empenho("A")])
        self.assertEqual(totais["sumidos_da_fonte"], 1)
        self.assertFalse(Empenho.objects.get(numero="2025NE000002").ativo_na_fonte)

    def test_mesmo_empenho_em_duas_obras_nao_e_somado_duas_vezes(self):
        _, avisos = gravar_empenhos([empenho("A"), empenho("B")])
        self.assertEqual(Empenho.objects.count(), 1)
        self.assertTrue(any("aparece nas obras" in a for a in avisos))

    def test_acha_com_gestao_padrao(self):
        gravar_empenhos([empenho("A")])
        portal = PortalFalso([doc("180006000012025NE000001")])
        self.assertEqual(consultar_documentos(portal, HOJE), {"encontrado": 1})
        e = Empenho.objects.get()
        self.assertEqual((e.valor_portal, e.data_emissao, e.codigo_portal), (Decimal("1000.00"), date(2025, 10, 31), "180006000012025NE000001"))
        self.assertEqual(portal.gestoes_consultadas, [])

    def test_descobre_a_gestao_propria_e_guarda(self):
        # Caso real: DNIT, UG 393003, gestão 39252.
        gravar_empenhos([empenho("A", "2025NE001640", 393003), empenho("A", "2025NE003695", 393003)])
        portal = PortalFalso([doc("393003392522025NE001640"), doc("393003392522025NE003695")], gestoes={393003: ("39252", "DNIT")})
        consultar_documentos(portal, HOJE)
        self.assertEqual(Empenho.objects.filter(situacao_portal="encontrado").count(), 2)
        self.assertEqual(portal.gestoes_consultadas, [393003])
        self.assertEqual(UnidadeGestora.objects.get(pk=393003).gestao, "39252")

    def test_gestao_nao_achada_e_procurada_de_novo_depois_do_prazo(self):
        gravar_empenhos([empenho("A", "2025NE001640", 393003)])
        consultar_documentos(PortalFalso(), HOJE)
        self.assertEqual(UnidadeGestora.objects.get(pk=393003).gestao, "")
        Empenho.objects.update(consultado_em=timezone.now() - timedelta(days=8))
        portal = PortalFalso([doc("393003392522025NE001640")], gestoes={393003: ("39252", "DNIT")})
        consultar_documentos(portal, HOJE)
        self.assertEqual(portal.gestoes_consultadas, [], "antes do prazo, a gestão vazia não é procurada de novo")
        UnidadeGestora.objects.update(consultada_em=timezone.now() - timedelta(days=8))
        Empenho.objects.update(consultado_em=timezone.now() - timedelta(days=8))
        consultar_documentos(portal, HOJE)
        self.assertEqual(UnidadeGestora.objects.get(pk=393003).gestao, "39252")
        self.assertEqual(Empenho.objects.get().situacao_portal, "encontrado")

    def test_limite_zero_nao_consulta_nada(self):
        gravar_empenhos([empenho("A")])
        portal = PortalFalso([doc("180006000012025NE000001")])
        self.assertEqual(consultar_documentos(portal, HOJE, limite=0), {})
        self.assertEqual(portal.chamadas, 0)

    def test_nao_encontrado_fica_marcado_e_usa_o_valor_do_obrasgov(self):
        gravar_empenhos([empenho("A", ug=560006, valor=700)])
        consultar_documentos(PortalFalso(), HOJE)
        e = Empenho.objects.get()
        self.assertEqual(e.situacao_portal, "nao_encontrado")
        self.assertEqual(e.valor, Decimal("700.00"))

    def test_divergencia_entre_fontes(self):
        gravar_empenhos([empenho("A", valor=500000)])
        consultar_documentos(PortalFalso([doc("180006000012025NE000001", valor="145.323,58")]), HOJE)
        e = Empenho.objects.get()
        self.assertTrue(e.divergente)
        self.assertEqual(e.valor_obrasgov, Decimal("500000.00"))

    def test_pago_so_e_reconsultado_depois_de_7_dias(self):
        gravar_empenhos([empenho("A")])
        ne = "180006000012025NE000001"
        portal = PortalFalso([doc(ne)], relacionados={ne: [{"fase": "Pagamento", "documento": "OB1"}]},
                             impactados={"OB1": [{"empenho": ne, "valorPago": "100,00", "valorRestoPago": "0,00"}]})
        consultar_documentos(portal, HOJE)
        self.assertEqual(consultar_pagamentos(portal), 1)
        self.assertEqual(consultar_pagamentos(portal), 0, "pago consultado hoje não é consultado de novo")
        Empenho.objects.update(pagamentos_consultados_em=timezone.now() - timedelta(days=8))
        self.assertEqual(consultar_pagamentos(portal), 1)

    def test_pagamentos_somam_so_este_empenho_e_so_no_foco(self):
        gravar_empenhos([empenho("A"), empenho("B", "2025NE000002")])
        ne_a, ne_b = "180006000012025NE000001", "180006000012025NE000002"
        portal = PortalFalso(
            [doc(ne_a), doc(ne_b)],
            relacionados={ne_a: [{"fase": "Liquidação", "documento": "NS1"}, {"fase": "Pagamento", "documento": "OB1"}, {"fase": "Pagamento", "documento": "DF1"}]},
            impactados={
                "NS1": [{"empenho": ne_a, "valorLiquidado": "800,00"}],
                # Uma ordem bancária pode pagar vários empenhos: só a parte deste conta.
                "OB1": [{"empenho": ne_a, "valorPago": "500,00", "valorRestoPago": "100,00"}, {"empenho": "OUTRO", "valorPago": "9.999,00"}],
                "DF1": [{"empenho": ne_a, "valorPago": "50,00", "valorRestoPago": "0,00"}],
            },
        )
        consultar_documentos(portal, HOJE)
        self.assertEqual(consultar_pagamentos(portal), 1)
        a = Empenho.objects.get(obra_id="A")
        self.assertEqual((a.liquidado, a.pago), (Decimal("800.00"), Decimal("650.00")))
        self.assertIsNone(Empenho.objects.get(obra_id="B").pagamentos_consultados_em)

    def test_falha_nos_pagamentos_nao_grava_total_parcial(self):
        gravar_empenhos([empenho("A")])
        consultar_documentos(PortalFalso([doc("180006000012025NE000001")]), HOJE)
        with self.assertRaises(ErroFonte):
            consultar_pagamentos(PortalFalso(falhar_pagamentos=True))
        e = Empenho.objects.get()
        self.assertIsNone(e.pago)
        self.assertIsNone(e.pagamentos_consultados_em)

    def test_sincronizacao_completa_e_falha_registrada(self):
        obrasgov = ClienteFalso([])
        obrasgov.dados["empenho"] = [empenho("A")]
        sinc = sincronizar_gastos(obrasgov=obrasgov, portal=PortalFalso([doc("180006000012025NE000001")]), hoje=HOJE)
        self.assertEqual(sinc.status, Sincronizacao.Status.OK)
        self.assertEqual(sinc.totais["portal"], {"encontrado": 1})
        obrasgov.falhar_em = "empenho"
        with self.assertRaises(ErroFonte):
            sincronizar_gastos(obrasgov=obrasgov, portal=PortalFalso(), hoje=HOJE)
        self.assertEqual(SincronizacaoGastos.objects.latest().status, Sincronizacao.Status.FALHA)
        self.assertEqual(Empenho.objects.get().situacao_portal, "encontrado")

    def test_exige_obras_sincronizadas(self):
        Sincronizacao.objects.update(status=Sincronizacao.Status.FALHA)
        with self.assertRaises(SincronizacaoEmAndamento):
            sincronizar_gastos(obrasgov=ClienteFalso([]), portal=PortalFalso(), hoje=HOJE)


class TelaGastosTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        preparar_obras()

    def test_obra_parada_mostra_pago_e_alerta_acima_do_previsto(self):
        gravar_empenhos([empenho("A", valor=2000)])
        ne = "180006000012025NE000001"
        portal = PortalFalso([doc(ne, valor="2.000,00")], relacionados={ne: [{"fase": "Pagamento", "documento": "OB1"}]},
                             impactados={"OB1": [{"empenho": ne, "valorPago": "500,00", "valorRestoPago": "0,00"}]})
        consultar_documentos(portal, HOJE)
        consultar_pagamentos(portal)
        html = self.client.get(reverse("obras:detalhe", args=["A"])).content.decode()
        # Linguagem de indício (30/11/2026): o previsto é informado pelo órgão e pode estar desatualizado.
        self.assertIn("Empenho acima do previsto: verificar", html)
        self.assertIn("1,3 vezes o valor previsto", html)
        self.assertIn("É um indício, não uma conclusão", html)
        self.assertNotIn("mais caro", html)
        self.assertIn("R$ 500,00", html)
        # Selos: empenhado e pago conferíveis no Portal; previsto informado pelo órgão.
        self.assertIn("Portal da Transparência · conferível", html)
        self.assertIn("Obrasgov.br · informado pelo órgão", html)
        self.assertIn("25,0% do empenhado", html)
        self.assertIn("portaldatransparencia.gov.br/despesas/empenho/" + ne, html)

    def test_obra_fora_do_foco_avisa_que_pago_nao_foi_consultado(self):
        gravar_empenhos([empenho("B")])
        consultar_documentos(PortalFalso([doc("180006000012025NE000001")]), HOJE)
        html = self.client.get(reverse("obras:detalhe", args=["B"])).content.decode()
        self.assertIn("Consultado só para obras paradas, atrasadas e sem início", html)

    def test_nota_nao_achada_no_portal_deixa_selo_misto(self):
        gravar_empenhos([empenho("A"), empenho("A", numero="2025NE000002")])
        consultar_documentos(PortalFalso([doc("180006000012025NE000001")]), HOJE)
        html = self.client.get(reverse("obras:detalhe", args=["A"])).content.decode()
        self.assertIn("parte informada pelo órgão", html)

    def test_nota_achada_sem_valor_no_portal_nao_e_conferivel(self):
        gravar_empenhos([empenho("A")])
        consultar_documentos(PortalFalso([doc("180006000012025NE000001", valor=None)]), HOJE)
        html = self.client.get(reverse("obras:detalhe", args=["A"])).content.decode()
        self.assertNotIn("Portal da Transparência · conferível", html)

    def test_cobertura_dos_gastos_no_mapa_e_na_lista(self):
        # Duas notas na mesma obra: a obra conta uma vez só.
        gravar_empenhos([empenho("A"), empenho("A", numero="2025NE000002")])
        SincronizacaoGastos.objects.create(status=Sincronizacao.Status.OK, concluida_em=timezone.now())
        for nome in ("obras:mapa", "obras:lista"):
            r = self.client.get(reverse(nome), {"categoria": "todas"})
            self.assertEqual((r.context["cobertura"]["com_empenho"], r.context["cobertura"]["total"]), (1, 2))
            self.assertContains(r, "Gastos disponíveis para 1 de 2 obras mostradas (cerca de 1 em cada 2).")
            self.assertContains(r, "Não ter alerta de gasto não quer dizer que a obra esteja em ordem.")
        # Segue o filtro: só a obra parada, que tem empenho.
        r = self.client.get(reverse("obras:mapa"))
        self.assertEqual((r.context["cobertura"]["com_empenho"], r.context["cobertura"]["total"]), (1, 1))
        self.assertContains(r, "Gastos disponíveis para 1 de 1 obra mostrada (100%).")
        self.assertContains(self.client.get(reverse("obras:sobre")), "Hoje são 1 de 2 obras (cerca de 1 em cada 2).")

    def test_sem_carga_de_gastos_a_tela_avisa(self):
        r = self.client.get(reverse("obras:mapa"))
        self.assertIsNone(r.context["cobertura"])
        self.assertContains(r, "ainda não foram carregados")

    def test_obra_sem_empenho(self):
        SincronizacaoGastos.objects.create(status=Sincronizacao.Status.OK)
        html = self.client.get(reverse("obras:detalhe", args=["B"])).content.decode()
        self.assertIn("não registra empenho", html)
