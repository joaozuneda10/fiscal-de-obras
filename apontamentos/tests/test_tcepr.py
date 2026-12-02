"""Paralisadas com recurso federal do TCE-PR (PIT), com as páginas gravadas no Mac em 30/11/2026."""

from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest import mock

from bs4 import BeautifulSoup
from django.test import TestCase

from apontamentos.models import Apontamento, Coleta
from apontamentos.sync import tcepr
from obras.models import Municipio
from obras.sync.normalizacao import normalizar_nome

AMOSTRAS = Path(__file__).parent / "amostras_tcepr"


def amostra(nome):
    return (AMOSTRAS / nome).read_text(encoding="utf-8")


class PITFalso:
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

    def test_item_de_cantagalo(self):
        _, federais = tcepr.ler_lista(amostra("lista_amostra.html"))
        linha = next(f for f in federais if f["_id"] == "151634")
        brutos = {
            "ficha": tcepr.ler_ficha(amostra("detalhe_151634.html")),
            "convenios": tcepr.ler_convenios(amostra("convenio_151634.html")),
            "contratos": tcepr.ler_contratos(amostra("contrato_151634.html")),
        }
        i = tcepr.montar_item(linha, brutos)
        self.assertEqual(i["chave"], "151634")
        self.assertEqual(i["tipo"], "paralisada")
        self.assertEqual(i["municipio_nome"], "Cantagalo")
        self.assertEqual(i["valor"], Decimal("550999.91"))
        self.assertEqual(i["data_referencia"], date(2026, 7, 3))
        self.assertEqual(i["numero"], "958150/2024")
        self.assertEqual(i["entidade"], "MARJON ARTEFATOS DE CONCRETO LTDA")
        self.assertEqual(i["cnpj"], "95404968000190")
        self.assertEqual(i["detalhe"], "Descumprimento de obrigações contratuais pela empresa contratada · executado declarado: 11.31%")
        self.assertIn("LINHA JANJÃO", i["titulo"])
        self.assertFalse(i["itaipu"])
        self.assertEqual(i["url_fonte"], "https://pit.tce.pr.gov.br/Obra/ObraDetalhes/Detalhes/151634")

    def test_itaipu_no_objeto(self):
        _, federais = tcepr.ler_lista(amostra("lista_amostra.html"))
        i = tcepr.montar_item(federais[0], {"ficha": {"Descrição do Objeto": "Recurso do convênio com a Itaipu Binacional"}})
        self.assertTrue(i["itaipu"])

    def test_itaipu_so_na_aba_convenio_mostra_onde(self):
        # Caso real (obra 133052): a ficha não cita a Itaipu; só o objeto do convênio.
        _, federais = tcepr.ler_lista(amostra("lista_amostra.html"))
        brutos = {"ficha": {"Nome da Obra": "Pavimentação TST"}, "convenios": [
            {"N° Convênio": "1083/2023 - Federal", "Objeto": "PRGRAMA MAIS QUE ENERGIA ITAIPU BINACIONAL -", "Termo": "4103040"},
        ], "lista": federais[0]}
        i = tcepr.montar_item(federais[0], brutos)
        self.assertTrue(i["itaipu"])
        a = Apontamento(fonte="tcepr", titulo=i["titulo"], itaipu=True, dados_fonte=brutos)
        self.assertEqual(a.onde_cita_itaipu(), [
            ("Aba Convênio, Objeto (convênio 1083/2023 - Federal)", "PRGRAMA MAIS QUE ENERGIA ", "ITAIPU", " BINACIONAL -"),
        ])

    def test_aba_so_vale_com_a_grade_esperada(self):
        self.assertIsNone(tcepr.ler_convenios(amostra("contrato_151634.html")))
        self.assertIsNone(tcepr.ler_contratos("<html>Manutenção</html>"))
        self.assertEqual(tcepr.ler_convenios("<html><p>Nenhum registro encontrado</p></html>"), [])
        # Grade vazia da aba errada não vale como "sem convênio".
        aba_errada = "<table><thead><tr><th>Contratados</th></tr></thead><tbody></tbody></table><p>Nenhum registro encontrado</p>"
        self.assertIsNone(tcepr.ler_convenios(aba_errada))

    def test_textos(self):
        self.assertEqual(tcepr.numero_br("1.235.500,00"), Decimal("1235500.00"))
        self.assertEqual(tcepr.texto("ModernizaÃ§Ã£o"), "Modernização")


class ColetaTCEPRTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        for cod, nome in [(4104055, "Cantagalo"), (4126306, "Sertanópolis"), (4109401, "Guarapuava"), (4101507, "Arapongas")]:
            Municipio.objects.create(cod_ibge=cod, nome=nome, nome_normalizado=normalizar_nome(nome), lat=-25, lon=-52)

    def coletar(self, cliente=None, **kw):
        with mock.patch.object(tcepr, "MINIMO_PARALISADAS", 5):
            return tcepr.sincronizar_tcepr(cliente=cliente or PITFalso(), hoje=date(2026, 12, 2), **kw)

    def test_importa_as_federais(self):
        coleta = self.coletar()
        self.assertEqual(coleta.status, Coleta.Status.OK)
        self.assertEqual(coleta.totais["federais"], 4)
        self.assertEqual(coleta.totais["novos"], 4)
        self.assertEqual(coleta.totais["chamadas_pit"], 1 + 4 * 3)
        cant = Apontamento.objects.get(fonte="tcepr", chave="151634")
        self.assertEqual(cant.municipio_id, 4104055)
        self.assertTrue(cant.ativo)

    def test_segunda_rodada_nao_reconsulta_fichas(self):
        self.coletar()
        cliente = PITFalso()
        coleta = self.coletar(cliente)
        self.assertEqual(cliente.fichas, [])
        self.assertEqual(coleta.totais["chamadas_pit"], 1)
        self.assertEqual(Apontamento.objects.get(chave="151634").cnpj, "95404968000190")

    def test_obra_que_sai_da_lista_fica_marcada(self):
        self.coletar()
        cliente = PITFalso()
        sopa = BeautifulSoup(cliente.lista, "html.parser")
        sopa.find("a", href="/Obra/ObraDetalhes/Detalhes/145766").find_parent("tr").decompose()
        cliente.lista = str(sopa)
        self.coletar(cliente)
        arapongas = Apontamento.objects.get(chave="145766")
        self.assertFalse(arapongas.ativo)
        self.assertEqual(arapongas.saiu_da_fonte_em, date(2026, 12, 2))

    def test_ficha_vazia_mantem_o_gravado(self):
        self.coletar()
        a = Apontamento.objects.get(chave="151634")
        Apontamento.objects.filter(pk=a.pk).update(dados_fonte={**a.dados_fonte, "_fichas_em": "2000-01-01"})
        cliente = PITFalso()
        cliente.ficha = lambda id_pit: "<html><body>Erro</body></html>"
        coleta = self.coletar(cliente)
        self.assertIn("Ficha sem nome nem objeto em 1 obra(s)", coleta.avisos[0])
        self.assertIn("Descumprimento", Apontamento.objects.get(chave="151634").detalhe)

    def test_lista_curta_falha_sem_mexer_no_gravado(self):
        self.coletar()
        cliente = PITFalso()
        with mock.patch.object(tcepr, "MINIMO_PARALISADAS", 500), self.assertRaises(tcepr.DadoIncompleto):
            tcepr.sincronizar_tcepr(cliente=cliente, hoje=date(2026, 12, 3))
        self.assertEqual(Apontamento.objects.filter(ativo=True).count(), 4)
        self.assertEqual(Coleta.objects.first().status, Coleta.Status.FALHA)

    def test_municipio_desconhecido_vira_aviso(self):
        Municipio.objects.filter(cod_ibge=4101507).delete()
        coleta = self.coletar()
        self.assertTrue(any("ARAPONGAS" in a for a in coleta.avisos))
        self.assertIsNone(Apontamento.objects.get(chave="145766").municipio_id)
