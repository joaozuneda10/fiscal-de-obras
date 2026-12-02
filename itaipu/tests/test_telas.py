from decimal import Decimal as D

from django.test import TestCase
from django.urls import reverse

from apontamentos.models import Apontamento, Coleta as ColetaApontamentos, Fonte, Tipo
from itaipu.models import Arquivo, Coleta, Instrumento, Publicacao
from obras.models import Municipio


class TelasVaziasTest(TestCase):
    def test_abrem_sem_coleta(self):
        for nome in ("itaipu:painel", "itaipu:lista"):
            with self.subTest(nome=nome):
                self.assertContains(self.client.get(reverse(nome)), "python manage.py sync_itaipu")
        r = self.client.get(reverse("itaipu:mapa"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context["dados"]["municipios"], {})

    def test_menu_tem_a_itaipu(self):
        self.assertContains(self.client.get(reverse("obras:mapa")), reverse("itaipu:painel"))


class TelasTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.foz = Municipio.objects.create(cod_ibge=4108304, nome="Foz do Iguaçu", nome_normalizado="foz do iguacu", lat=-25.5, lon=-54.6)
        coleta = Coleta.objects.create(status=Coleta.Status.OK)
        arq = Arquivo.objects.create(conjunto="convenio", url="https://www.itaipu.gov.br/c.pdf", ano=2024, mes=5, sha256="a" * 64, caminho="a.pdf", coleta=coleta)
        parq = Arquivo.objects.create(conjunto="patrocinio", url="https://www.itaipu.gov.br/p.pdf", ano=2024, mes=6, sha256="b" * 64, caminho="b.pdf", coleta=coleta)
        n = iter(range(1, 100))

        def inst(numero, conjunto="convenio", **campos):
            a = arq if conjunto == "convenio" else parq
            p = Publicacao.objects.create(arquivo=a, pagina=2, linha=next(n), tipo="Convênio", categoria="original", numero=numero,
                                          valores={"itaipu": {"status": "valor", "valor": "1", "de": None, "para": None, "bruto": "R$ 1,00"}})
            padrao = {"soma": True, "ano": 2024, "mes": 5, "base_valor": "itaipu", "beneficiario": f"Entidade {numero}",
                      "beneficiario_normalizado": f"entidade {numero}", "objeto": "Objeto"}
            return Instrumento.objects.create(conjunto=conjunto, numero=numero, primeira_publicacao=p, **{**padrao, **campos})

        inst("1", valor_atual=D("1000000"), valor_original=D("900000"), destino="municipio_pr", municipio=cls.foz,
             evidencia={"onde": "conveniado", "trecho": "MUNICÍPIO DE FOZ DO IGUAÇU", "regra": "prefeitura"})
        inst("2", valor_atual=D("300000000"), destino="fora_pr", beneficiario="MUNICIPIO DE BELEM")
        inst("3", valor_atual=D("500"), soma=False, ano=None, destino="sem_local")  # aditamento sem original: não soma
        inst("4", conjunto="patrocinio", valor_atual=D("150000"), destino="municipio_pr", municipio=cls.foz, base_valor="valor")
        inst("5", valor_atual=None, valor_legivel=False, destino="sem_local")
        ca = ColetaApontamentos.objects.create(fonte=Fonte.TCEPR, status=ColetaApontamentos.Status.OK)
        Apontamento.objects.create(coleta=ca, chave="x", fonte=Fonte.TCEPR, tipo=Tipo.PARALISADA, municipio=cls.foz, municipio_nome="Foz do Iguaçu",
                                   titulo="Obra parada do Programa Mais que Energia", itaipu=True, url_fonte="https://exemplo.gov.br/x")

    def test_painel_soma_so_originais(self):
        r = self.client.get(reverse("itaipu:painel"))
        t = r.context["totais"]
        self.assertEqual((t["convenios"], t["n_convenios"], t["patrocinios"], t["sem_valor"]), (D("301000000"), 3, D("150000"), 1))
        fora = next(d for d in r.context["por_destino"] if d["destino"] == "fora_pr")
        self.assertEqual((fora["valor"], fora["n"]), (D("300000000"), 1))
        self.assertContains(r, "MUNICIPIO DE BELEM")

    def test_filtro_destino(self):
        r = self.client.get(reverse("itaipu:lista"), {"destino": "fora_pr"})
        self.assertEqual([i.numero for i in r.context["page_obj"]], ["2"])

    def test_mapa_por_municipio(self):
        r = self.client.get(reverse("itaipu:mapa"))
        self.assertEqual(r.context["dados"]["municipios"]["4108304"], {"nome": "Foz do Iguaçu", "lat": -25.5, "lon": -54.6, "valor": 1000000, "n": 1, "patrocinios": 1})

    def test_painel_do_municipio_liga_obras_do_tcepr(self):
        r = self.client.get(reverse("itaipu:municipio", args=[4108304]))
        self.assertContains(r, "Mais que Energia")
        self.assertContains(r, reverse("apontamentos:mapa") + "?municipio=4108304&amp;itaipu=1")
        self.assertContains(r, "prefeitura")  # evidência do local
        self.assertEqual(self.client.get(reverse("itaipu:municipio", args=[999])).status_code, 404)

    def test_detalhe_tem_link_do_pdf_com_pagina(self):
        r = self.client.get(reverse("itaipu:detalhe", args=["convenio", "1"]))
        self.assertContains(r, "https://www.itaipu.gov.br/c.pdf#page=2")
        self.assertContains(r, "R$ 900.000,00")
        self.assertEqual(self.client.get(reverse("itaipu:detalhe", args=["outro", "1"])).status_code, 404)

    def test_detalhe_de_numero_repetido_mostra_so_a_sua_publicacao(self):
        from itaipu.sync.coleta import consolidar

        arq = Arquivo.objects.get(conjunto="convenio")
        for linha, nome in ((50, "MUNICÍPIO DE CORBÉLIA"), (51, "MUNICÍPIO DE IVATUBA")):
            Publicacao.objects.create(arquivo=arq, pagina=7, linha=linha, tipo="Convênio", categoria="original", numero="4800003975",
                                      beneficiario=nome, valores={"itaipu": {"status": "valor", "valor": "1", "bruto": "R$ 1,00"}})
        consolidar()
        r = self.client.get(reverse("itaipu:detalhe", args=["convenio", "4800003975-2"]))
        self.assertEqual([p.beneficiario for p in r.context["publicacoes"]], ["MUNICÍPIO DE IVATUBA"])
        r = self.client.get(reverse("itaipu:detalhe", args=["convenio", "4800003975"]))
        self.assertEqual([p.beneficiario for p in r.context["publicacoes"]], ["MUNICÍPIO DE CORBÉLIA"])

    def test_avisos_da_ultima_coleta_aparecem(self):
        Coleta.objects.update(avisos=["O link de 05/2023 aponta para o mesmo arquivo de 04/2023"])
        self.assertContains(self.client.get(reverse("itaipu:painel")), "O link de 05/2023 aponta")

    def test_links_mantem_os_filtros(self):
        r = self.client.get(reverse("itaipu:mapa"), {"ano": "2024"})
        self.assertContains(r, "ano=2024")
        r = self.client.get(reverse("itaipu:municipio", args=[4108304]), {"ano": "2024", "conjunto": "convenio"})
        self.assertContains(r, "ano=2024")
        self.assertContains(r, "conjunto=convenio")

    def test_valor_sem_original_nao_e_ilegivel(self):
        self.assertContains(self.client.get(reverse("itaipu:detalhe", args=["convenio", "3"])), "Ilegível", count=0)
        Instrumento.objects.filter(numero="3").update(valor_atual=None, valor_legivel=True)
        r = self.client.get(reverse("itaipu:detalhe", args=["convenio", "3"]))
        self.assertNotContains(r, "Ilegível")
        self.assertContains(r, "Não informado")

    def test_filtros_invalidos_ignorados(self):
        r = self.client.get(reverse("itaipu:lista"), {"municipio": "²", "ano": "abc", "destino": "x"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context["f"], {})
