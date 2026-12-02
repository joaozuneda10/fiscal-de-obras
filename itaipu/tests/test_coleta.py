import shutil
import tempfile
from decimal import Decimal as D
from pathlib import Path

from django.test import TestCase, override_settings

from itaipu.models import Arquivo, Coleta, Conjunto, Instrumento, Publicacao
from itaipu.sync.coleta import (
    ALERTA_ADITAMENTO_SEM_DE_PARA, ALERTA_REPUBLICADO, ALERTA_SEM_ORIGINAL, ALERTA_VALOR_TOTAL, consolidar, sincronizar_itaipu,
)
from itaipu.sync.fonte import listar_pdfs
from obras.models import Municipio
from obras.sync.servico import DadoIncompleto

AMOSTRAS = Path(__file__).parent / "amostras"
BASE = "https://www.itaipu.gov.br/wp-content/uploads/"
LINKS = {
    BASE + "2026/10/Relatorio-de-Convenio-Setembro-2026.pdf": ("Convênios celebrados em Setembro de 2026", "convenio-2026-09"),
    BASE + "2026/11/Relatorio-de-Convenio-Outubro-2026.pdf": ("Convênios celebrados em Outubro de 2026", "convenio-2026-10"),
    BASE + "2026/10/Patrocinios-concedidos-setembro-de-2026.pdf": ("Setembro de 2026", "patrocinio-2026-09"),
}


def pagina(links=LINKS):
    return "<html>" + "".join(f'<a href="{u}">{rotulo}</a>' for u, (rotulo, _) in links.items()) + "</html>"


class Baixador:
    def __init__(self, trocas=None):
        self.trocas = trocas or {}
        self.chamadas = []

    def __call__(self, url):
        self.chamadas.append(url)
        nome = self.trocas.get(url) or LINKS[url][1]
        return (AMOSTRAS / f"{nome}.pdf").read_bytes()


class ListarPdfsTest(TestCase):
    def test_pagina_real(self):
        pdfs, avisos = listar_pdfs((AMOSTRAS / "transparencia-links.html").read_text())
        conv = [p for p in pdfs if p.conjunto == "convenio"]
        patr = [p for p in pdfs if p.conjunto == "patrocinio"]
        self.assertEqual((len(conv), len(patr)), (83, 79))
        self.assertEqual((min(p.ano * 100 + p.mes for p in conv), max(p.ano * 100 + p.mes for p in conv)), (201911, 202610))
        # O link de maio/2023 aponta para o arquivo de abril/2023: fica abril, com aviso.
        self.assertFalse(any(p.ano == 2023 and p.mes == 5 for p in conv))
        self.assertTrue(any(p.ano == 2023 and p.mes == 4 for p in conv))
        self.assertTrue(any("05/2023" in a for a in avisos))
        self.assertTrue(all(p.url.startswith("https://www.itaipu.gov.br/") for p in pdfs))


class SincronizarTest(TestCase):
    def setUp(self):
        self.pasta = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.pasta)
        self.cfg = override_settings(ITAIPU_PDF_DIR=Path(self.pasta))
        self.cfg.enable()
        self.addCleanup(self.cfg.disable)
        Municipio.objects.create(cod_ibge=4109757, nome="Ibema", nome_normalizado="ibema", lat=-25.1, lon=-53.0)

    def test_primeira_coleta(self):
        coleta = sincronizar_itaipu(baixar=Baixador(), html=pagina())
        self.assertEqual(coleta.status, Coleta.Status.OK)
        self.assertEqual(Arquivo.objects.count(), 3)
        self.assertEqual(Publicacao.objects.count(), 12 + 19 + 6)
        self.assertEqual(len(list(Path(self.pasta).glob("*.pdf"))), 3)
        ibema = Instrumento.objects.get(numero="4500070204")
        self.assertEqual((ibema.destino, ibema.municipio_id), ("municipio_pr", 4109757))
        self.assertIn(ALERTA_SEM_ORIGINAL, ibema.alertas)  # só o encerramento está no recorte
        self.assertFalse(ibema.soma)
        coopavel = Instrumento.objects.get(numero="4500085739")
        self.assertEqual((coopavel.soma, coopavel.base_valor, coopavel.valor_atual, coopavel.ano, coopavel.mes),
                         (True, "itaipu", D("1901545.63"), 2026, 10))
        amb = Instrumento.objects.get(conjunto=Conjunto.PATROCINIO, numero="4800007581")
        self.assertEqual((amb.valor_atual, amb.base_valor), (D("150000.00"), "valor"))

    def test_segunda_coleta_igual_nao_grava_nada(self):
        sincronizar_itaipu(baixar=Baixador(), html=pagina())
        n = Publicacao.objects.count()
        coleta = sincronizar_itaipu(baixar=Baixador(), html=pagina())
        self.assertEqual(coleta.totais["pdfs_novos_ou_mudados"], 0)
        self.assertEqual(Publicacao.objects.count(), n)

    def test_pdf_trocado_no_site_desativa_o_anterior(self):
        sincronizar_itaipu(baixar=Baixador(), html=pagina())
        url = BASE + "2026/10/Relatorio-de-Convenio-Setembro-2026.pdf"
        coleta = sincronizar_itaipu(baixar=Baixador({url: "convenio-2025-07"}), html=pagina())
        self.assertEqual(Arquivo.objects.filter(url=url).count(), 2)
        self.assertEqual(Arquivo.objects.filter(url=url, ativo=True).count(), 1)
        self.assertEqual(Publicacao.objects.filter(arquivo__url=url, ativa=True).count(), 20)
        self.assertEqual(Publicacao.objects.filter(arquivo__url=url, ativa=False).count(), 12)
        self.assertTrue(any("mudaram de conteúdo" in a for a in coleta.avisos))
        # E se o site voltar ao conteúdo antigo, reativa sem duplicar.
        sincronizar_itaipu(baixar=Baixador(), html=pagina())
        self.assertEqual(Arquivo.objects.filter(url=url).count(), 2)
        self.assertEqual(Publicacao.objects.filter(arquivo__url=url, ativa=True).count(), 12)

    def test_lista_que_encolhe_aborta_sem_mudar_nada(self):
        sincronizar_itaipu(baixar=Baixador(), html=pagina())
        n = Instrumento.objects.count()
        so_um = dict(list(LINKS.items())[:1])
        with self.assertRaises(DadoIncompleto):
            sincronizar_itaipu(baixar=Baixador(), html=pagina(so_um))
        self.assertEqual(Instrumento.objects.count(), n)
        self.assertEqual(Coleta.objects.first().status, Coleta.Status.FALHA)


class ConsolidarTest(TestCase):
    """Regras de valor com publicações montadas à mão."""

    def setUp(self):
        self.coleta = Coleta.objects.create()
        self.arquivos = {}

    def arquivo(self, ano, mes, conjunto="convenio"):
        chave = (ano, mes, conjunto)
        if chave not in self.arquivos:
            self.arquivos[chave] = Arquivo.objects.create(
                conjunto=conjunto, url=f"https://www.itaipu.gov.br/{conjunto}-{ano}-{mes}.pdf", ano=ano, mes=mes,
                sha256=f"{ano}{mes}{conjunto}".ljust(64, "0"), caminho="x.pdf", coleta=self.coleta,
            )
        return self.arquivos[chave]

    def pub(self, ano, mes, numero, categoria, valores, linha=1, beneficiario="INSTITUTO X", tipo=None):
        return Publicacao.objects.create(
            arquivo=self.arquivo(ano, mes), pagina=1, linha=linha, tipo=tipo or categoria, categoria=categoria,
            numero=numero, beneficiario=beneficiario, valores=valores,
        )

    @staticmethod
    def v(status, valor=None, de=None, para=None):
        return {"status": status, "valor": valor, "de": de, "para": para, "bruto": ""}

    def test_aditamento_troca_o_valor_e_nao_soma_como_novo(self):
        self.pub(2023, 3, "4500000001", "original", {"itaipu": self.v("valor", "1000.00")})
        self.pub(2024, 5, "4500000001", "aditamento", {"itaipu": self.v("de_para", "1500.00", "1000.00", "1500.00")})
        self.pub(2025, 1, "4500000001", "encerramento", {"itaipu": self.v("valor", "1400.00")})
        consolidar()
        i = Instrumento.objects.get()
        self.assertEqual((i.valor_original, i.valor_atual, i.ano, i.n_publicacoes), (D("1000.00"), D("1400.00"), 2023, 3))

    def test_formato_antigo_usa_valor_total_com_alerta(self):
        self.pub(2021, 4, "4500000002", "original", {"total": self.v("valor", "500.00")})
        self.pub(2023, 2, "4500000002", "aditamento", {"total": self.v("de_para", "700.00", "500.00", "700.00"),
                                                       "itaipu": self.v("de_para", "600.00", "400.00", "600.00")})
        consolidar()
        i = Instrumento.objects.get()
        self.assertEqual((i.base_valor, i.valor_atual), ("total", D("700.00")))
        self.assertIn(ALERTA_VALOR_TOTAL, i.alertas)

    def test_republicado_conta_uma_vez(self):
        self.pub(2019, 12, "4500000003", "original", {"total": self.v("valor", "100.00")})
        self.pub(2020, 2, "4500000003", "original", {"total": self.v("valor", "100.00")})
        consolidar()
        i = Instrumento.objects.get()
        self.assertEqual((i.ano, i.mes, i.valor_atual), (2019, 12, D("100.00")))
        self.assertIn(ALERTA_REPUBLICADO, i.alertas)

    def test_aditamento_sem_original_nao_soma(self):
        self.pub(2024, 1, "4500000004", "aditamento", {"itaipu": self.v("de_para", "900.00", "800.00", "900.00")})
        consolidar()
        i = Instrumento.objects.get()
        self.assertEqual((i.soma, i.ano, i.valor_atual), (False, None, D("900.00")))
        self.assertIn(ALERTA_SEM_ORIGINAL, i.alertas)

    def test_aditamento_com_valor_solto_nao_muda_o_valor(self):
        self.pub(2024, 1, "4500000005", "original", {"itaipu": self.v("valor", "800.00")})
        self.pub(2024, 6, "4500000005", "aditamento", {"itaipu": self.v("valor", "200.00")})
        consolidar()
        i = Instrumento.objects.get()
        self.assertEqual(i.valor_atual, D("800.00"))
        self.assertIn(ALERTA_ADITAMENTO_SEM_DE_PARA, i.alertas)

    def test_acordo_de_cooperacao_nao_soma(self):
        self.pub(2024, 1, "JD-JE/0006/17", "outro", {"itaipu": self.v("sem_valor")}, tipo="Acordo de Cooperação")
        consolidar()
        self.assertFalse(Instrumento.objects.get().soma)

    def test_original_sem_valor_nao_soma_nem_e_ilegivel(self):
        self.pub(2026, 3, "JD-JE/0024/26", "original", {"itaipu": self.v("sem_valor"), "total": self.v("sem_valor")}, tipo="Convênio")
        consolidar()
        i = Instrumento.objects.get()
        self.assertEqual((i.soma, i.valor_legivel), (False, True))

    def test_valor_ilegivel(self):
        self.pub(2024, 1, "4500000006", "original", {"itaipu": self.v("ambiguo")})
        consolidar()
        i = Instrumento.objects.get()
        self.assertEqual((i.soma, i.valor_atual, i.valor_legivel), (True, None, False))


class BaixarTest(TestCase):
    def test_url_com_acento_e_espaco(self):
        from itaipu.sync.fonte import url_segura

        self.assertEqual(
            url_segura("https://www.itaipu.gov.br/sites/default/files/u93/Convênios - Julho 2022.pdf"),
            "https://www.itaipu.gov.br/sites/default/files/u93/Conv%C3%AAnios%20-%20Julho%202022.pdf",
        )
        self.assertEqual(url_segura("https://www.itaipu.gov.br/a%20b.pdf"), "https://www.itaipu.gov.br/a%20b.pdf")
