from datetime import date

from django.test import TestCase
from django.urls import reverse

from apontamentos.models import Apontamento, Coleta, Fonte, Tipo
from obras.models import Municipio


def criar(coleta, chave, fonte, tipo, municipio=None, **campos):
    return Apontamento.objects.create(
        coleta=coleta, chave=chave, fonte=fonte, tipo=tipo, municipio=municipio,
        municipio_nome=municipio.nome if municipio else "Atlântida", titulo=f"Apontamento {chave}",
        cnpj="03585905000169", url_fonte=f"https://exemplo.gov.br/{chave}", **campos,
    )


class TelasVaziasTest(TestCase):
    def test_abrem_sem_coleta(self):
        r = self.client.get(reverse("apontamentos:mapa"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context["dados"]["municipios"], {})
        r = self.client.get(reverse("apontamentos:lista"))
        self.assertContains(r, "Ainda não há apontamentos coletados")

    def test_menu_tem_os_apontamentos(self):
        self.assertContains(self.client.get(reverse("obras:mapa")), reverse("apontamentos:mapa"))


class TelasTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.cant = Municipio.objects.create(cod_ibge=4104055, nome="Cantagalo", nome_normalizado="cantagalo", lat=-25.37, lon=-52.12)
        cls.pin = Municipio.objects.create(cod_ibge=4119152, nome="Pinhais", nome_normalizado="pinhais", lat=-25.44, lon=-49.19)
        t = Coleta.objects.create(fonte=Fonte.TCEPR, status=Coleta.Status.OK)
        u = Coleta.objects.create(fonte=Fonte.TCU, status=Coleta.Status.OK)
        criar(t, "1", Fonte.TCEPR, Tipo.PARALISADA, cls.cant, itaipu=True, numero="958150/2024", data_referencia=date(2026, 7, 3),
              dados_fonte={"convenios": [{"N° Convênio": "958150/2024", "Objeto": "Programa Mais que Energia Itaipu Binacional"}]})
        criar(t, "2", Fonte.TCEPR, Tipo.PARALISADA, cls.pin)
        criar(t, "3", Fonte.TCEPR, Tipo.PARALISADA, cls.pin, ativo=False)
        criar(u, "4", Fonte.TCU, Tipo.CONTAS_IRREGULARES, cls.pin, processo="033.645/2015-9", url_extra="https://exemplo.gov.br/acordao")
        criar(u, "5", Fonte.TCU, Tipo.INIDONEA, None)

    def dados(self, **params):
        r = self.client.get(reverse("apontamentos:mapa"), params)
        self.assertEqual(r.status_code, 200)
        return r.context["dados"], r.context["totais"]

    def test_mapa_conta_por_municipio_e_ignora_inativos(self):
        dados, totais = self.dados()
        self.assertEqual(dados["municipios"]["4119152"], {"nome": "Pinhais", "lat": -25.44, "lon": -49.19, "tcepr": 1, "tcu": 1})
        self.assertEqual(dados["municipios"]["4104055"]["tcepr"], 1)
        self.assertEqual(totais["total"], 4)
        self.assertEqual(totais["sem_municipio"], 1)
        self.assertEqual(totais["municipios"], 2)

    def test_filtros(self):
        dados, totais = self.dados(fonte="tcu")
        self.assertEqual(totais["total"], 2)
        self.assertEqual(list(dados["municipios"]), ["4119152"])
        self.assertEqual(dados["filtros"], {"fonte": "tcu"})
        _, totais = self.dados(itaipu="1")
        self.assertEqual(totais["total"], 1)
        _, totais = self.dados(fonte="invalida")
        self.assertEqual(totais["total"], 4)
        dados, _ = self.dados(municipio="²")
        self.assertIsNone(dados["aberto"])
        self.assertEqual(self.client.get(reverse("apontamentos:lista"), {"municipio": "²"}).status_code, 200)

    def test_municipio_aberto_nao_esconde_os_outros_do_mapa(self):
        dados, totais = self.dados(municipio="4119152")
        self.assertEqual(len(dados["municipios"]), 2)
        self.assertEqual(dados["aberto"], "4119152")
        self.assertEqual(totais["total"], 4)  # o resumo acima do mapa vale para o mapa inteiro

    def test_painel_do_municipio_tem_link_da_fonte(self):
        r = self.client.get(reverse("apontamentos:municipio", args=[4119152]))
        self.assertContains(r, "https://exemplo.gov.br/2")
        self.assertContains(r, "https://exemplo.gov.br/4")
        self.assertContains(r, "https://exemplo.gov.br/acordao")
        self.assertNotContains(r, "https://exemplo.gov.br/3")  # inativo
        self.assertContains(r, "03.585.905/0001-69")
        r = self.client.get(reverse("apontamentos:municipio", args=[4119152]), {"fonte": "tcepr"})
        self.assertNotContains(r, "https://exemplo.gov.br/4")
        self.assertEqual(self.client.get(reverse("apontamentos:municipio", args=[1])).status_code, 404)

    def test_lista_agrupa_por_municipio_e_mostra_sem_municipio(self):
        r = self.client.get(reverse("apontamentos:lista"))
        self.assertContains(r, "Cita a Itaipu")
        self.assertContains(r, "Aba Convênio, Objeto (convênio 958150/2024):")
        self.assertContains(r, "<mark")
        self.assertContains(r, "Município não reconhecido")
        self.assertContains(r, "Convênio federal")
        self.assertContains(r, "Município na fonte")
        # Grafias diferentes do mesmo município ficam no mesmo grupo, com o nome do IBGE.
        Apontamento.objects.filter(chave="2").update(municipio_nome="PINHAIS ")
        r = self.client.get(reverse("apontamentos:lista"))
        self.assertEqual(r.content.decode().count(">Pinhais</a></h2>"), 1)
        r = self.client.get(reverse("apontamentos:lista"), {"municipio": "4104055"})
        self.assertContains(r, "Apontamentos em Cantagalo")
        self.assertNotContains(r, "https://exemplo.gov.br/2")
