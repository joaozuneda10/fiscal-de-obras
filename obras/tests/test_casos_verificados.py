"""Casos verificados à mão (30/11/2026): cadastro no admin, selo na obra e filtro."""

from datetime import date

from django.contrib import admin
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from obras.models import CasoVerificado, Municipio, Obra
from obras.sync.servico import sincronizar

from .fixtures import ClienteFalso, geometria, projeto


class CasosVerificadosTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        Municipio.objects.create(cod_ibge=4128104, nome="Umuarama", nome_normalizado="umuarama", lat=-23.76, lon=-53.32)
        projetos = [projeto("A", situacao="Paralisada"), projeto("D", situacao="Cadastrada", dt_final_prevista="2024-01-01")]
        sincronizar(cliente=ClienteFalso(projetos, geometrias=[geometria("A"), geometria("D")]), hoje=date(2026, 11, 30))
        CasoVerificado.objects.create(
            obra_id="D", conferido_em=date(2026, 12, 2), conferido_por="João Marcos", resultado=CasoVerificado.Resultado.CONFIRMADO,
            resumo="Notas pagas no Portal; obra parada segundo notícia local.",
            provas="https://portaldatransparencia.gov.br/despesas/empenho/X\nanotação sem link\nhttps://exemplo.gov.br/noticia",
        )

    def test_detalhe_mostra_o_caso_com_as_provas(self):
        html = self.client.get(reverse("obras:detalhe", args=["D"])).content.decode()
        self.assertIn("Caso verificado: indício confirmado", html)
        self.assertIn("Conferido à mão em 02/12/2026 por João Marcos", html)
        self.assertIn('href="https://exemplo.gov.br/noticia"', html)
        self.assertNotIn("anotação sem link</a>", html)
        # Sem login, nada de link para o admin.
        self.assertNotIn("Registrar verificação", html)
        self.assertNotIn("Caso verificado", self.client.get(reverse("obras:detalhe", args=["A"])).content.decode())

    def test_mostra_a_verificacao_mais_recente(self):
        CasoVerificado.objects.create(obra_id="D", conferido_em=date(2026, 12, 5), conferido_por="Ana", resultado=CasoVerificado.Resultado.EXPLICADO, resumo="Obra concluída; cadastro velho.")
        html = self.client.get(reverse("obras:detalhe", args=["D"])).content.decode()
        self.assertIn("Caso verificado: explicado: não é problema", html)
        self.assertNotIn("indício confirmado", html)

    def test_balao_e_lista(self):
        self.assertContains(self.client.get(reverse("obras:resumo", args=["D"])), "Caso verificado: indício confirmado")
        r = self.client.get(reverse("obras:lista"), {"categoria": "todas"})
        self.assertEqual({o.pk for o in r.context["page_obj"] if o.verificada}, {"D"})

    def test_filtro_so_casos_verificados_mostra_todas_as_situacoes(self):
        r = self.client.get(reverse("obras:lista"), {"verificado": "sim"})
        self.assertEqual([o.pk for o in r.context["page_obj"]], ["D"])
        self.assertContains(r, "Caso verificado: Só casos verificados")

    def test_admin_cadastra_e_detalhe_oferece_o_link(self):
        User.objects.create_superuser("chefe", "", "senha")
        self.client.login(username="chefe", password="senha")
        html = self.client.get(reverse("obras:detalhe", args=["A"])).content.decode()
        self.assertIn(reverse("admin:obras_casoverificado_add") + "?obra=A", html)
        r = self.client.get(reverse("admin:obras_casoverificado_add"), {"obra": "A"})
        self.assertEqual(r.status_code, 200)
        r = self.client.post(reverse("admin:obras_casoverificado_add"), {
            "obra": "A", "conferido_em": "03/12/2026", "conferido_por": "Chefe", "resultado": "inconclusivo", "resumo": "Sem notícia.", "provas": "",
        })
        self.assertEqual(r.status_code, 302, r.content.decode()[:2000])
        self.assertTrue(CasoVerificado.objects.filter(obra_id="A", resultado="inconclusivo").exists())
        # A obra continua fora do admin: é cópia da fonte.
        self.assertFalse(admin.site.is_registered(Obra))
