"""Indícios para verificar: cadastro desatualizado e pago à frente da execução (30/11/2026)."""

from datetime import date, datetime
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from obras import indicios
from obras.models import Empenho, Municipio, Obra
from obras.sync.servico import sincronizar

from .fixtures import ClienteFalso, geometria, projeto

CONSULTADO = timezone.make_aware(datetime(2026, 11, 30, 10))


def execucao(pid, pct, data="2025-03-10"):
    return {"id_projeto_investimento": pid, "percentual_execucao_fisica": pct, "dt_atualizacao_execucao": data, "id_execucao_fisica": 1}


def nota(obra, numero, valor, pago=None, achada=True):
    """Empenho já conferido no Portal (pago=None: pagamento ainda não consultado)."""
    return Empenho.objects.create(
        obra_id=obra, ug=180006, numero=numero, valor_obrasgov=Decimal(valor),
        situacao_portal=Empenho.SituacaoPortal.ENCONTRADO if achada else Empenho.SituacaoPortal.NAO_ENCONTRADO,
        codigo_portal=f"18000600001{numero}" if achada else "", valor_portal=Decimal(valor) if achada else None,
        pago=None if pago is None else Decimal(pago), pagamentos_consultados_em=CONSULTADO if pago is not None else None,
    )


class IndiciosTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        Municipio.objects.create(cod_ibge=4128104, nome="Umuarama", nome_normalizado="umuarama", lat=-23.76, lon=-53.32)
        cad = {"situacao": "Cadastrada", "dt_final_prevista": "2024-01-01"}
        prev = lambda v: [{"vl_investimento_previsto": v}]  # noqa: E731
        projetos = [
            projeto("SI-EXEC", **cad),                      # sem início, órgão informa 100% de execução
            projeto("SI-PAGO", **cad),                      # sem início, já pago no Portal
            projeto("SI-ZERO", **cad),                      # sem início, execução 0% e só empenho: nada
            projeto("SI-NADA", **cad),                      # sem início sem nenhum sinal
            projeto("PARADA", situacao="Paralisada", investimentos_previstos=prev(1000000)),   # pago 100%, executado 0%
            projeto("ATRASADA", situacao="Em execução", dt_final_prevista="2025-01-01", investimentos_previstos=prev(1000000)),  # pago 60%, executado 55%
            projeto("LIMITE", situacao="Paralisada", investimentos_previstos=prev(80000)),     # pago 100%, executado 51%: 49 pontos
            projeto("PREV-VELHO", situacao="Paralisada", investimentos_previstos=prev(100000)),  # previsto menor que o empenhado
        ]
        execucoes = [execucao("SI-EXEC", 100), execucao("SI-ZERO", 0), execucao("PARADA", 0), execucao("ATRASADA", 55),
                     execucao("LIMITE", 51), execucao("PREV-VELHO", 40)]
        sincronizar(cliente=ClienteFalso(projetos, geometrias=[geometria(p["id_projeto_investimento"]) for p in projetos], execucoes=execucoes),
                    hoje=date(2026, 11, 30))
        nota("SI-PAGO", "2023NE000001", "500000", pago="250000")
        nota("SI-ZERO", "2023NE000002", "500000", pago="0")
        nota("PARADA", "2024NE000001", "600000", pago="600000")
        nota("PARADA", "2024NE000002", "400000", pago="400000")
        nota("ATRASADA", "2024NE000003", "1000000", pago="600000")
        nota("LIMITE", "2024NE000004", "80000", pago="80000")
        nota("PREV-VELHO", "2024NE000005", "1000000", pago="500000")

    def codigos(self):
        return {pk: [i.codigo for i in lista] for pk, lista in indicios.calcular().items()}

    def test_quem_tem_indicio(self):
        self.assertEqual(self.codigos(), {
            "SI-EXEC": [indicios.CADASTRO_DESATUALIZADO],
            "SI-PAGO": [indicios.CADASTRO_DESATUALIZADO],
            "PARADA": [indicios.PAGO_A_FRENTE],
        })

    def test_cadastro_desatualizado_explica_o_motivo_com_a_fonte(self):
        motivos = indicios.calcular()["SI-EXEC"][0].motivos
        self.assertEqual(motivos, ("O próprio órgão informa 100,0% de execução física em 10/03/2025 (Obrasgov.br).",))
        motivos = indicios.calcular()["SI-PAGO"][0].motivos
        self.assertEqual(motivos, ("Já foram pagos R$ 250.000,00 nas notas de empenho da obra (Portal da Transparência).",))

    def test_pago_parcialmente_consultado_ainda_conta_como_sinal_de_inicio(self):
        nota("SI-NADA", "2023NE000010", "100000", pago="1000")
        nota("SI-NADA", "2023NE000011", "100000")  # pagamento ainda não consultado
        self.assertEqual(indicios.calcular()["SI-NADA"][0].motivos, ("Já foram pagos pelo menos R$ 1.000,00 nas notas de empenho da obra (Portal da Transparência).",))

    def test_pago_a_frente_usa_o_maior_entre_previsto_e_empenhado(self):
        # PREV-VELHO: previsto R$ 100 mil, empenhado R$ 1 mi, pago R$ 500 mil. Sobre o previsto seriam 500%;
        # sobre o empenhado, 50% pago contra 40% executado: não é indício.
        self.assertNotIn("PREV-VELHO", self.codigos())
        motivos = indicios.calcular()["PARADA"][0].motivos
        self.assertIn("Foram pagos R$ 1.000.000,00, 100,0% do valor da obra (R$ 1.000.000,00", motivos[0])
        self.assertIn("0,0% de execução física", motivos[1])

    def test_pago_a_frente_no_limite(self):
        self.assertNotIn("LIMITE", self.codigos())
        Obra.objects.filter(pk="LIMITE").update(percentual_fisico=50)
        self.assertEqual(self.codigos()["LIMITE"], [indicios.PAGO_A_FRENTE])

    def test_pago_a_frente_explica_o_repasse_em_obra_de_prefeitura(self):
        html = self.client.get(reverse("obras:detalhe", args=["PARADA"])).content.decode()
        self.assertIn("o pago é o repasse federal para a conta do convênio", html)
        Obra.objects.filter(pk="PARADA").update(tipo_execucao=Obra.TipoExecucao.DIRETA)
        html = self.client.get(reverse("obras:detalhe", args=["PARADA"])).content.decode()
        self.assertNotIn("conta do convênio", html)
        self.assertIn("pagamento antecipado", html)

    def test_pago_a_frente_sem_teto_de_100(self):
        # Pago R$ 150 mil sobre base de R$ 100 mil (150%) contra 75% executado: 75 pontos.
        Obra.objects.filter(pk="LIMITE").update(percentual_fisico=75, valor_previsto=Decimal("100000"))
        Empenho.objects.filter(obra_id="LIMITE").update(valor_portal=Decimal("100000"), pago=Decimal("150000"))
        motivos = indicios.calcular()["LIMITE"][0].motivos
        self.assertIn("150,0% do valor da obra", motivos[0])

    def test_pago_a_frente_exige_todos_os_pagamentos_consultados(self):
        nota("PARADA", "2024NE000009", "10", pago=None)
        self.assertNotIn("PARADA", self.codigos())

    def test_pago_a_frente_sem_execucao_informada_nao_alerta(self):
        Obra.objects.filter(pk="PARADA").update(percentual_fisico=None)
        self.assertNotIn("PARADA", self.codigos())

    def test_empenho_fora_da_fonte_nao_conta(self):
        Empenho.objects.filter(obra_id="SI-PAGO").update(ativo_na_fonte=False)
        self.assertNotIn("SI-PAGO", self.codigos())

    def test_obra_removida_da_fonte_nao_tem_indicio(self):
        Obra.objects.filter(pk="SI-EXEC").update(ativa_na_fonte=False)
        self.assertNotIn("SI-EXEC", self.codigos())

    def test_da_obra_igual_ao_calculo_geral(self):
        for obra in Obra.objects.all():
            self.assertEqual(indicios.da_obra(obra), indicios.calcular().get(obra.pk, []))


class IndiciosTelasTest(IndiciosTest):
    def test_detalhe_mostra_o_indicio_como_verificar(self):
        html = self.client.get(reverse("obras:detalhe", args=["SI-EXEC"])).content.decode()
        self.assertIn("Cadastro possivelmente desatualizado: verificar", html)
        self.assertIn("O mais provável é que o órgão não tenha atualizado o cadastro", html)
        html = self.client.get(reverse("obras:detalhe", args=["PARADA"])).content.decode()
        self.assertIn("Pago à frente da execução: verificar", html)
        self.assertNotIn("Pago à frente da execução", self.client.get(reverse("obras:detalhe", args=["ATRASADA"])).content.decode())

    def test_balao_mostra_o_indicio(self):
        self.assertContains(self.client.get(reverse("obras:resumo", args=["SI-PAGO"])), "Cadastro possivelmente desatualizado: verificar")

    def test_filtro_por_indicio_mostra_todas_as_situacoes(self):
        # O padrão (paradas e atrasadas) esconderia as "sem início"; com indício escolhido, vale todas.
        r = self.client.get(reverse("obras:lista"), {"indicio": indicios.CADASTRO_DESATUALIZADO})
        self.assertEqual({o.pk for o in r.context["page_obj"]}, {"SI-EXEC", "SI-PAGO"})
        self.assertContains(r, "Situação: Todas")
        self.assertContains(r, '<option value="todas" selected>Todas</option>', html=False)
        self.assertContains(r, "Indício para verificar: Cadastro possivelmente desatualizado")
        r = self.client.get(reverse("obras:mapa"), {"indicio": indicios.PAGO_A_FRENTE})
        self.assertEqual({p["id"] for p in r.context["dados_mapa"]["pontos"]}, {"PARADA"})
        # O navegador envia a situação padrão (vazia) junto com o indício: continua valendo "todas".
        r = self.client.get(reverse("obras:lista"), {"indicio": indicios.CADASTRO_DESATUALIZADO, "categoria": ""})
        self.assertEqual({o.pk for o in r.context["page_obj"]}, {"SI-EXEC", "SI-PAGO"})
        # Endereço antigo com "problemas" se comporta como o padrão.
        r = self.client.get(reverse("obras:lista"), {"indicio": indicios.CADASTRO_DESATUALIZADO, "categoria": "problemas"})
        self.assertEqual({o.pk for o in r.context["page_obj"]}, {"SI-EXEC", "SI-PAGO"})
        # Indício inválido é ignorado e não muda a situação padrão.
        r = self.client.get(reverse("obras:lista"), {"indicio": "invalido"})
        self.assertEqual({o.pk for o in r.context["page_obj"]}, {"PARADA", "ATRASADA", "LIMITE", "PREV-VELHO"})
        self.assertContains(r, "Situação: Paradas e atrasadas")
        # Com situação escolhida, ela continua valendo.
        r = self.client.get(reverse("obras:lista"), {"indicio": indicios.CADASTRO_DESATUALIZADO, "categoria": "parada"})
        self.assertEqual(r.context["page_obj"].paginator.count, 0)

    def test_lista_marca_a_obra(self):
        r = self.client.get(reverse("obras:lista"), {"categoria": "todas"})
        marcadas = {o.pk: [i.codigo for i in o.indicios] for o in r.context["page_obj"] if o.indicios}
        self.assertEqual(marcadas, {"SI-EXEC": [indicios.CADASTRO_DESATUALIZADO], "SI-PAGO": [indicios.CADASTRO_DESATUALIZADO], "PARADA": [indicios.PAGO_A_FRENTE]})

    def test_indicador_sem_inicio_conta_os_desatualizados(self):
        r = self.client.get(reverse("obras:mapa"))
        self.assertEqual(r.context["ind"]["sem_inicio_desatualizadas"], 2)
        self.assertContains(r, "2 com sinal de que começaram")
