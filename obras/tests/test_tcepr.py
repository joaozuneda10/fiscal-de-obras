"""Obras paralisadas do TCE-PR (PIT): leitura do HTML, sincronização, pares e tela (30/11/2026)."""

from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest import mock

from bs4 import BeautifulSoup
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from obras.models import Municipio, Obra, ObraTCEPR, VinculoTCEPR
from obras.sync import tcepr
from obras.sync.pares_tcepr import gerar_pares, numeros_convenio, palavras
from obras.sync.servico import DadoIncompleto, sincronizar
from obras.tribunais import cnpj_formatado

from .fixtures import ClienteFalso, geometria, projeto

AMOSTRAS = Path(__file__).parent / "amostras_tcepr"


def amostra(nome):
    return (AMOSTRAS / nome).read_text(encoding="utf-8")


class PITFalso:
    """Imita o ClientePIT com as páginas gravadas no Mac em 30/11/2026."""

    def __init__(self, lista="lista_amostra.html"):
        self.lista = amostra(lista)
        self.chamadas = 0
        self.fichas = []

    def lista_paralisadas(self):
        self.chamadas += 1
        return self.lista

    def ficha(self, id_pit):
        self.chamadas += 1
        self.fichas.append(id_pit)
        return amostra(f"detalhe_{id_pit}.html")

    def aba(self, nome, id_pit):
        self.chamadas += 1
        return amostra(f"{nome.lower()}_{id_pit}.html")


class LeituraHTMLTest(TestCase):
    def test_lista_filtra_verba_federal_pela_coluna(self):
        todas, federais = tcepr.ler_lista(amostra("lista_amostra.html"))
        self.assertEqual(len(todas), 7)
        self.assertEqual({f["_id"] for f in federais}, {"151634", "128504", "137034", "145766"})
        cantagalo = next(f for f in federais if f["_id"] == "151634")
        self.assertEqual(cantagalo["Municipio"], "CANTAGALO")
        self.assertIn("Federal", cantagalo["Fonte de Recurso"])

    def test_ficha_e_abas_de_cantagalo(self):
        _, federais = tcepr.ler_lista(amostra("lista_amostra.html"))
        linha = next(f for f in federais if f["_id"] == "151634")
        c = tcepr.montar_campos(
            linha, tcepr.ler_ficha(amostra("detalhe_151634.html")),
            tcepr.ler_convenios(amostra("convenio_151634.html")), tcepr.ler_contratos(amostra("contrato_151634.html")),
        )
        self.assertEqual(c["municipio_nome"], "Cantagalo")
        self.assertEqual(c["valor"], Decimal("550999.91"))
        self.assertEqual(c["percentual_executado"], Decimal("11.31"))
        self.assertEqual(c["dt_ultima_medicao"], date(2026, 7, 3))
        self.assertEqual(c["motivo_paralisacao"], "Descumprimento de obrigações contratuais pela empresa contratada")
        self.assertEqual(c["numero_convenio"], "958150/2024")
        self.assertEqual(c["contratada"], "MARJON ARTEFATOS DE CONCRETO LTDA")
        self.assertEqual(c["cnpj_contratada"], "95404968000190")
        self.assertIn("LINHA JANJÃO", c["descricao"])

    def test_aba_so_vale_com_a_grade_esperada(self):
        self.assertEqual(len(tcepr.ler_contratos(amostra("contrato_151634.html"))), 1)
        # Grade da outra aba não vale: não pode apagar o convênio guardado.
        self.assertIsNone(tcepr.ler_convenios(amostra("contrato_151634.html")))
        self.assertIsNone(tcepr.ler_contratos(amostra("convenio_151634.html")))
        self.assertIsNone(tcepr.ler_contratos("<html><table><tr><th>Aviso</th></tr></table></html>"))
        self.assertIsNone(tcepr.ler_contratos("<html>Manutenção</html>"))
        self.assertEqual(tcepr.ler_convenios("<html><p>Nenhum registro encontrado</p></html>"), [])
        # Tabela de aviso antes da grade: lê a grade, não a primeira tabela.
        com_aviso = "<table><tr><th>Aviso</th></tr></table>" + amostra("contrato_151634.html")
        self.assertEqual(tcepr.ler_contratos(com_aviso)[0]["Contratados"], "MARJON ARTEFATOS DE CONCRETO LTDA (95.404.968/0001-90)")

    def test_numeros_e_textos(self):
        self.assertEqual(tcepr.numero_br("1.235.500,00"), Decimal("1235500.00"))
        self.assertIsNone(tcepr.numero_br(""))
        self.assertEqual(tcepr.texto("ModernizaÃ§Ã£o"), "Modernização")
        self.assertEqual(tcepr.texto("PONTE PÃŠNSIL E PAVIMENTAÃ‡ÃƒO"), "PONTE PÊNSIL E PAVIMENTAÇÃO")
        self.assertEqual(tcepr.texto("CONSTRUÇÃO EM SÃO JOÃO"), "CONSTRUÇÃO EM SÃO JOÃO")
        self.assertEqual(numeros_convenio("958150/2024", "TRANSFEREGOV Nº 005658/2024; contrato 1767/2012"), {"958150"})
        self.assertEqual(palavras("Pavimentação da Estrada Rural Linha Janjão - Cantagalo", excluir={"cantagalo"}), {"pavimentacao", "estrada", "rural", "linha", "janjao"})
        self.assertEqual(cnpj_formatado("95404968000190"), "95.404.968/0001-90")


class SincronizacaoTCEPRTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        for cod, nome in [(4104055, "Cantagalo"), (4126306, "Sertanópolis"), (4109401, "Guarapuava"), (4101507, "Arapongas")]:
            from obras.sync.normalizacao import normalizar_nome

            Municipio.objects.create(cod_ibge=cod, nome=nome, nome_normalizado=normalizar_nome(nome), lat=-25, lon=-52)
        projetos = [
            # Mesmo objeto e valor: par forte.
            projeto("CANT", desc_nome="Pavimentação poliédrica Linha Janjão", situacao="Em execução",
                    investimentos_previstos=[{"vl_investimento_previsto": 550999.91}], dt_final_prevista="2027-12-31"),
            # Mesmo município, objeto diferente: não é candidato.
            projeto("CANT2", desc_nome="Reforma da unidade de saúde", investimentos_previstos=[{"vl_investimento_previsto": 550000}]),
            # Guarapuava: valor muito diferente, duas palavras em comum -> não é forte, não vira par.
            projeto("GUA", desc_nome="Pavimentação poliédrica estrada rural Rio das Pedras", investimentos_previstos=[{"vl_investimento_previsto": 2800000}]),
            # Sertanópolis: convênio citado no texto do Obrasgov.br -> forte, mesmo sem palavras.
            projeto("SER", desc_nome="Barracão", desc_projeto="Contrato de repasse 914310/2021", investimentos_previstos=[{"vl_investimento_previsto": 100}]),
        ]
        geos = [geometria("CANT", 4104055, "Cantagalo"), geometria("CANT2", 4104055, "Cantagalo"),
                geometria("GUA", 4109401, "Guarapuava"), geometria("SER", 4126306, "Sertanópolis")]
        sincronizar(cliente=ClienteFalso(projetos, geometrias=geos), hoje=date(2026, 11, 30))

    def sincronizar(self, cliente=None, **kw):
        with mock.patch.object(tcepr, "MINIMO_PARALISADAS", 5):
            return tcepr.sincronizar_tcepr(cliente=cliente or PITFalso(), hoje=date(2026, 11, 30), **kw)

    def test_importa_as_federais_e_gera_pares(self):
        sinc = self.sincronizar()
        self.assertEqual(sinc.totais["federais"], 4)
        self.assertEqual(sinc.totais["novas"], 4)
        self.assertEqual(sinc.totais["chamadas_pit"], 1 + 4 * 3)
        cant = ObraTCEPR.objects.get(pk="151634")
        self.assertEqual(cant.municipio_id, 4104055)
        self.assertEqual(cant.url_detalhe, "https://pit.tce.pr.gov.br/Obra/ObraDetalhes/Detalhes/151634")
        pares = {(v.obra_tcepr_id, v.obra_id): v for v in VinculoTCEPR.objects.all()}
        self.assertEqual(pares[("151634", "CANT")].nivel, "forte")
        self.assertNotIn(("151634", "CANT2"), pares)
        self.assertNotIn(("137034", "GUA"), pares)
        self.assertIn("valor difere 0% (limite de 10%) e o objeto tem", pares[("151634", "CANT")].criterio)
        self.assertEqual(pares[("128504", "SER")].nivel, "forte")
        self.assertTrue(pares[("128504", "SER")].criterio.startswith("o nº de convênio ou repasse 914310 aparece nas duas bases"))
        self.assertTrue(all(v.status == "candidato" for v in pares.values()))

    def test_segunda_rodada_nao_reconsulta_fichas_e_preserva_decisao(self):
        self.sincronizar()
        v = VinculoTCEPR.objects.get(obra_tcepr="128504", obra="SER")
        v.status = VinculoTCEPR.Status.DESCARTADO
        v.save()
        cliente = PITFalso()
        sinc = self.sincronizar(cliente)
        self.assertEqual(cliente.fichas, [])
        self.assertEqual(sinc.totais["chamadas_pit"], 1)
        self.assertEqual(VinculoTCEPR.objects.get(pk=v.pk).status, "descartado")
        # A ficha guardada continua valendo.
        self.assertEqual(ObraTCEPR.objects.get(pk="151634").cnpj_contratada, "95404968000190")

    def test_obra_que_sai_da_lista_fica_marcada_e_nao_apagada(self):
        self.sincronizar()
        cliente = PITFalso()
        sopa = BeautifulSoup(cliente.lista, "html.parser")
        sopa.find("a", href="/Obra/ObraDetalhes/Detalhes/145766").find_parent("tr").decompose()
        cliente.lista = str(sopa)
        with mock.patch.object(tcepr, "QUEDA_MAXIMA", 0.9):
            self.sincronizar(cliente, gerar=False)
        arapongas = ObraTCEPR.objects.get(pk="145766")
        self.assertFalse(arapongas.ativa_na_fonte)
        self.assertEqual(arapongas.saiu_da_fonte_em, date(2026, 11, 30))

    def test_ficha_vazia_nao_apaga_o_que_estava_gravado(self):
        self.sincronizar()
        ObraTCEPR.objects.update(dados_fonte={**ObraTCEPR.objects.get(pk="151634").dados_fonte, "_fichas_em": "2000-01-01"})
        cliente = PITFalso()
        cliente.ficha = lambda id_pit: "<html><body>Erro</body></html>"
        sinc = self.sincronizar(cliente)
        self.assertIn("Ficha sem nome nem objeto em 4 obra(s)", sinc.avisos[0])
        self.assertEqual(ObraTCEPR.objects.get(pk="151634").motivo_paralisacao, "Descumprimento de obrigações contratuais pela empresa contratada")

    def test_aba_invalida_mantem_o_gravado_e_tenta_de_novo(self):
        self.sincronizar()
        ObraTCEPR.objects.update(dados_fonte={})  # força a releitura
        self.sincronizar()
        cliente = PITFalso()
        original = cliente.aba
        cliente.aba = lambda nome, id_pit: "<html>Manutenção</html>" if nome == "Contrato" else original(nome, id_pit)
        ObraTCEPR.objects.filter(pk="151634").update(dados_fonte={**ObraTCEPR.objects.get(pk="151634").dados_fonte, "_fichas_em": "2000-01-01"})
        sinc = self.sincronizar(cliente)
        self.assertTrue(any("Aba Convênio ou Contrato inválida em 1 obra" in a for a in sinc.avisos))
        cant = ObraTCEPR.objects.get(pk="151634")
        self.assertEqual(cant.cnpj_contratada, "95404968000190")
        self.assertNotIn("_fichas_em", cant.dados_fonte)
        self.assertIsNotNone(cant.ficha_lida_em)

    def test_valor_numerico_nao_passa_por_convenio(self):
        Obra.objects.filter(pk="CANT2").update(dados_fonte={"valor": 958150.0, "texto": "sem número"})
        self.sincronizar()
        self.assertFalse(VinculoTCEPR.objects.filter(obra_tcepr="151634", obra="CANT2").exists())

    def test_gerar_nao_apaga_par_decidido_depois_da_leitura(self):
        self.sincronizar()
        v = VinculoTCEPR.objects.get(obra_tcepr="151634", obra="CANT")
        Obra.objects.filter(pk="CANT").update(nome="Outra coisa", descricao="")
        original = VinculoTCEPR.objects.all

        def ler_e_decidir():
            lidos = list(original())
            VinculoTCEPR.objects.filter(pk=v.pk).update(status=VinculoTCEPR.Status.CONFIRMADO)
            return lidos

        with mock.patch.object(VinculoTCEPR.objects, "all", ler_e_decidir):
            gerar_pares()
        self.assertTrue(VinculoTCEPR.objects.filter(pk=v.pk, status="confirmado").exists())

    def test_lista_quebrada_nao_marca_ninguem_como_saido(self):
        self.sincronizar()
        cliente = PITFalso()
        cliente.lista = "<html><body>Manutenção</body></html>"
        with self.assertRaises(DadoIncompleto):
            self.sincronizar(cliente)
        self.assertEqual(ObraTCEPR.objects.filter(ativa_na_fonte=True).count(), 4)

    def test_candidato_que_deixa_de_ser_gerado_some_mas_decisao_fica(self):
        self.sincronizar()
        conf = VinculoTCEPR.objects.get(obra_tcepr="151634", obra="CANT")
        conf.status = VinculoTCEPR.Status.CONFIRMADO
        conf.save()
        Obra.objects.filter(pk__in=["CANT", "SER"]).update(nome="Outra coisa", descricao="", dados_fonte={})
        gerar_pares()
        self.assertTrue(VinculoTCEPR.objects.filter(pk=conf.pk, status="confirmado").exists())
        self.assertFalse(VinculoTCEPR.objects.filter(obra_tcepr="128504", obra="SER").exists())


class TelaTCEPRTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        Municipio.objects.create(cod_ibge=4104055, nome="Cantagalo", nome_normalizado="cantagalo", lat=-25, lon=-52)
        sincronizar(cliente=ClienteFalso(
            [projeto("CANT", desc_nome="Pavimentação poliédrica Linha Janjão", situacao="Em execução",
                     investimentos_previstos=[{"vl_investimento_previsto": 550999.91}], dt_final_prevista="2027-12-31")],
            geometrias=[geometria("CANT", 4104055, "Cantagalo")],
        ), hoje=date(2026, 11, 30))
        with mock.patch.object(tcepr, "MINIMO_PARALISADAS", 5):
            tcepr.sincronizar_tcepr(cliente=PITFalso(), hoje=date(2026, 11, 30))
        cls.par = VinculoTCEPR.objects.get(obra_tcepr="151634", obra="CANT")
        cls.chefe = User.objects.create_superuser("chefe", "", "senha", first_name="João", last_name="Marcos")

    def detalhe(self):
        return self.client.get(reverse("obras:detalhe", args=["CANT"])).content.decode()

    def test_candidato_nao_aparece_na_tela(self):
        html = self.detalhe()
        self.assertNotIn("TCE-PR: o município declara", html)
        r = self.client.get(reverse("obras:lista"), {"tcepr": "paralisada"})
        self.assertEqual(list(r.context["page_obj"]), [])
        # Os botões de pesquisa aparecem sempre: são busca, não afirmação.
        self.assertIn("Pesquisar no TCU", html)
        self.assertIn("Pesquisar no TCE-PR", html)
        self.assertIn('name="Municipio_idMunicipio" value="', html)
        self.assertIn("não indica que exista processo", html)

    def test_confirmacao_no_admin_mostra_o_bloco_com_autor_e_divergencia(self):
        self.client.force_login(self.chefe)
        url = reverse("admin:obras_vinculotcepr_change", args=[self.par.pk])
        r = self.client.get(url)
        self.assertContains(r, "Descumprimento de obrigações contratuais")
        r = self.client.post(url, {"status": "confirmado", "observacao": "Mesmo objeto, valor e convênio."})
        self.assertEqual(r.status_code, 302)
        par = VinculoTCEPR.objects.get(pk=self.par.pk)
        self.assertEqual(par.decidido_por, self.chefe)
        self.assertIsNotNone(par.decidido_em)
        self.client.logout()
        html = self.detalhe()
        self.assertIn("TCE-PR: o município declara esta obra paralisada", html)
        self.assertIn("aparece como “Em execução”", html)
        self.assertIn("conferida à mão por João Marcos", html)
        self.assertIn("Ver no TCE-PR", html)
        self.assertIn("Pesquisar a contratada no TCU", html)
        self.assertIn("95.404.968%252F0001-90", html)
        r = self.client.get(reverse("obras:lista"), {"tcepr": "paralisada"})
        self.assertEqual([o.pk for o in r.context["page_obj"]], ["CANT"])
        self.assertContains(r, "Paralisada no TCE-PR")
        self.assertContains(self.client.get(reverse("obras:resumo", args=["CANT"])), "TCE-PR: paralisada segundo o município")

    def test_admin_nao_deixa_confirmar_dois_pares_para_a_mesma_obra_do_pit(self):
        outra = projeto("CANT3", desc_nome="Pavimentação poliédrica Linha Janjão 2")
        sincronizar(cliente=ClienteFalso([projeto("CANT", desc_nome="Pavimentação poliédrica Linha Janjão", investimentos_previstos=[{"vl_investimento_previsto": 550999.91}]), outra],
                                         geometrias=[geometria("CANT", 4104055, "Cantagalo"), geometria("CANT3", 4104055, "Cantagalo")]), hoje=date(2026, 11, 30))
        segundo = VinculoTCEPR.objects.create(obra_tcepr_id="151634", obra_id="CANT3", nivel="fraco", criterio="teste")
        VinculoTCEPR.objects.filter(pk=self.par.pk).update(status="confirmado")
        self.client.force_login(self.chefe)
        r = self.client.post(reverse("admin:obras_vinculotcepr_change", args=[segundo.pk]), {"status": "confirmado", "observacao": ""})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "já tem par confirmado com a obra CANT")

    def test_obra_que_saiu_do_pit_mostra_aviso_e_sai_do_filtro(self):
        VinculoTCEPR.objects.filter(pk=self.par.pk).update(status="confirmado")
        ObraTCEPR.objects.filter(pk="151634").update(ativa_na_fonte=False, saiu_da_fonte_em=date(2026, 12, 3))
        html = self.detalhe()
        self.assertIn("saiu da lista de paralisadas com verba federal", html)
        self.assertIn("03/12/2026", html)
        self.assertNotIn("o município declara esta obra paralisada", html)
        r = self.client.get(reverse("obras:lista"), {"tcepr": "paralisada"})
        self.assertEqual(list(r.context["page_obj"]), [])

    def test_descarte_em_lote_fica_no_historico_e_exige_permissao_de_alterar(self):
        from django.contrib.admin.models import LogEntry
        from django.contrib.auth.models import Permission

        url = reverse("admin:obras_vinculotcepr_changelist")
        so_ver = User.objects.create_user("leitor", password="x", is_staff=True)
        so_ver.user_permissions.add(Permission.objects.get(codename="view_vinculotcepr"))
        self.client.force_login(so_ver)
        self.client.post(url, {"action": "descartar", "_selected_action": [self.par.pk]})
        self.assertEqual(VinculoTCEPR.objects.get(pk=self.par.pk).status, "candidato")
        self.client.force_login(self.chefe)
        self.client.post(url, {"action": "descartar", "_selected_action": [self.par.pk]})
        self.assertEqual(VinculoTCEPR.objects.get(pk=self.par.pk).status, "descartado")
        self.assertTrue(LogEntry.objects.filter(object_id=str(self.par.pk), change_message__contains="Descartado em lote").exists())

    def test_admin_nao_cria_nem_apaga_par(self):
        self.client.force_login(self.chefe)
        self.assertEqual(self.client.get(reverse("admin:obras_vinculotcepr_add")).status_code, 403)
        self.assertEqual(self.client.get(reverse("admin:obras_vinculotcepr_delete", args=[self.par.pk])).status_code, 403)
