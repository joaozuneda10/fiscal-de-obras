from pathlib import Path

from django.test import SimpleTestCase

from itaipu.sync.pdf import FormatoDesconhecido, linhas_convenios, linhas_patrocinios
from itaipu.sync.valores import ler_valor

AMOSTRAS = Path(__file__).parent / "amostras"


def ler(nome):
    return (AMOSTRAS / f"{nome}.pdf").read_bytes()


class ConveniosTest(SimpleTestCase):
    def test_quantidade_de_linhas_por_amostra(self):
        # Conferido contra a extração do levantamento (convenios.csv, 02/12/2026).
        for nome, n in [("convenio-2019-11", 6), ("convenio-2022-10", 6), ("convenio-2022-11", 9),
                        ("convenio-2025-07", 20), ("convenio-2026-09", 12), ("convenio-2026-10", 19)]:
            with self.subTest(nome=nome):
                self.assertEqual(len(linhas_convenios(ler(nome))), n)

    def test_formato_novo(self):
        linhas = linhas_convenios(ler("convenio-2026-10"))
        ibema = linhas[0]
        self.assertEqual(ibema["numero"], "4500070204")
        self.assertEqual(ibema["tipo"], "Termo de encerramento")
        self.assertEqual(ibema["beneficiario"], "MUNICÍPIO DE IBEMA.")
        self.assertEqual(set(ibema["colunas_valor"]), {"total", "itaipu", "contrapartida"})
        v = ler_valor(ibema["colunas_valor"]["itaipu"])
        self.assertEqual((v.status, str(v.de), str(v.para)), ("de_para", "1458400.00", "757702.12"))
        coopavel = next(l for l in linhas if l["numero"] == "4500085739")
        self.assertEqual(coopavel["tipo"], "Convênio")
        self.assertIn("COOPAVEL", coopavel["beneficiario"])
        self.assertEqual(str(ler_valor(coopavel["colunas_valor"]["itaipu"]).valor), "1901545.63")
        # Cabeçalho repetido na página 2 não vira linha.
        self.assertFalse(any(l["tipo"] == "Tipo" for l in linhas))
        self.assertEqual({l["pagina"] for l in linhas}, {1, 2})

    def test_dois_numeros_na_celula(self):
        dupla = next(l for l in linhas_convenios(ler("convenio-2026-10")) if l["numero"] == "4500085963")
        self.assertEqual(dupla["numeros_extra"], ["4500085964"])

    def test_formato_antigo_so_tem_valor_total(self):
        linhas = linhas_convenios(ler("convenio-2019-11"))
        self.assertEqual(set(linhas[0]["colunas_valor"]), {"total"})
        self.assertEqual(str(ler_valor(linhas[0]["colunas_valor"]["total"]).valor), "6288517.92")
        self.assertEqual(linhas[0]["beneficiario"], "MUNICÍPIO DE FOZ DO IGUAÇU")

    def test_pagina_sem_cabecalho_realinhada(self):
        linhas = [l for l in linhas_convenios(ler("convenio-2025-07")) if l["pagina"] == 2]
        docas = linhas[0]
        self.assertEqual(docas["numero"], "4500076716")
        self.assertIn("DOCAS", docas["beneficiario"])
        self.assertEqual(docas["autorizacao"], "RCA-017/2025")
        formosa = linhas[1]
        v = ler_valor(formosa["colunas_valor"]["itaipu"])
        self.assertEqual((v.status, str(v.de)), ("de_para", "2739625.00"))

    def test_pdf_sem_tabela(self):
        with self.assertRaises(FormatoDesconhecido):
            linhas_convenios(ler("patrocinio-2026-09"))


class PatrociniosTest(SimpleTestCase):
    def test_quantidade_de_linhas_por_amostra(self):
        for nome, n in [("patrocinio-2019-10", 3), ("patrocinio-2024-09", 14), ("patrocinio-2026-01", 13),
                        ("patrocinio-2026-04", 40), ("patrocinio-2026-09", 6)]:
            with self.subTest(nome=nome):
                self.assertEqual(len(linhas_patrocinios(ler(nome))), n)

    def test_campos(self):
        amb = linhas_patrocinios(ler("patrocinio-2026-09"))[0]
        self.assertEqual(amb["numero"], "4800007581")
        self.assertEqual(amb["tipo"], "Termo de Patrocínio")
        self.assertIn("MAGISTRADOS", amb["beneficiario"])
        self.assertEqual(str(ler_valor(amb["colunas_valor"]["valor"]).valor), "150000.00")

    def test_fonte_sem_mapa_de_caracteres(self):
        primeira = linhas_patrocinios(ler("patrocinio-2026-04"))[0]
        self.assertEqual(primeira["numero"], "4800006843")
        self.assertIn("ASSOCIAÇÃO", primeira["beneficiario"])
        self.assertEqual(str(ler_valor(primeira["colunas_valor"]["valor"]).valor), "55000.00")
