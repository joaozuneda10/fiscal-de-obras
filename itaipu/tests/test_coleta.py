import shutil
import tempfile
from decimal import Decimal as D
from pathlib import Path

from django.test import TestCase, override_settings

from itaipu.models import Arquivo, Coleta, Conjunto, Instrumento, Publicacao
from itaipu.sync.coleta import (
    ALERTA_ADITAMENTO_OUTRO_BENEFICIARIO, ALERTA_ADITAMENTO_SEM_DE_PARA, ALERTA_ILEGIVEL, ALERTA_TOTAL_NAO_INFORMADO, ALERTA_TOTAL_SO_ITAIPU, ALERTA_NUMERO_REPETIDO, ALERTA_REPUBLICADO, ALERTA_RESCINDIDO, ALERTA_SEM_ORIGINAL, ALERTA_VALOR_TOTAL, consolidar, sincronizar_itaipu,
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

    def test_link_fora_do_site_e_ignorado(self):
        html = '<a href="https://outro.site/Convenios.pdf">Convênios celebrados em Março de 2024</a>'
        pdfs, avisos = listar_pdfs(html)
        self.assertEqual(pdfs, [])
        self.assertTrue(any("fora do site" in a for a in avisos))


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
        # Os números que a versão nova não traz mais ficam listados no aviso.
        self.assertTrue(any("não traz mais" in a and "4500058276" in a for a in coleta.avisos))
        # E se o site voltar ao conteúdo antigo, reativa sem duplicar.
        sincronizar_itaipu(baixar=Baixador(), html=pagina())
        self.assertEqual(Arquivo.objects.filter(url=url).count(), 2)
        self.assertEqual(Publicacao.objects.filter(arquivo__url=url, ativa=True).count(), 12)

    def test_pdf_do_mes_republicado_com_outra_url_substitui_o_anterior(self):
        sincronizar_itaipu(baixar=Baixador(), html=pagina())
        velha = BASE + "2026/10/Relatorio-de-Convenio-Setembro-2026.pdf"
        nova = BASE + "2026/12/Relatorio-de-Convenio-Setembro-2026-v2.pdf"
        links = {(nova if u == velha else u): v for u, v in LINKS.items()}
        coleta = sincronizar_itaipu(baixar=Baixador({nova: "convenio-2025-07"}), html=pagina(links))
        self.assertFalse(Arquivo.objects.get(url=velha).ativo)
        self.assertFalse(Publicacao.objects.filter(arquivo__url=velha, ativa=True).exists())
        self.assertTrue(Arquivo.objects.get(url=nova).ativo)
        self.assertTrue(any("09/2026" in a and "substitui" in a for a in coleta.avisos))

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
        for cod, nome, norm in ((4104808, "Cascavel", "cascavel"), (4106308, "Corbélia", "corbelia"), (4111704, "Ivatuba", "ivatuba")):
            Municipio.objects.create(cod_ibge=cod, nome=nome, nome_normalizado=norm, lat=-25, lon=-53)

    def arquivo(self, ano, mes, conjunto="convenio"):
        chave = (ano, mes, conjunto)
        if chave not in self.arquivos:
            self.arquivos[chave] = Arquivo.objects.create(
                conjunto=conjunto, url=f"https://www.itaipu.gov.br/{conjunto}-{ano}-{mes}.pdf", ano=ano, mes=mes,
                sha256=f"{ano}{mes}{conjunto}".ljust(64, "0"), caminho="x.pdf", coleta=self.coleta,
            )
        return self.arquivos[chave]

    TIPOS = {"original": "Convênio", "aditamento": "Aditamento 1", "encerramento": "Termo de encerramento"}

    def pub(self, ano, mes, numero, categoria, valores, linha=1, beneficiario="INSTITUTO X", tipo=None, conjunto="convenio"):
        return Publicacao.objects.create(
            arquivo=self.arquivo(ano, mes, conjunto), pagina=1, linha=linha, tipo=tipo or self.TIPOS[categoria], categoria=categoria,
            numero=numero, beneficiario=beneficiario, valores=valores,
        )

    @staticmethod
    def v(status, valor=None, de=None, para=None):
        """Valor já lido, com o texto bruto que o produziria (a consolidação relê o bruto)."""
        def br(x):
            inteiro, cent = f"{D(x):.2f}".split(".")
            return f"R$ {int(inteiro):,}".replace(",", ".") + f",{cent}"
        bruto = {"valor": lambda: br(valor), "de_para": lambda: (f"De {br(de)} " if de else "") + f"Para {br(para)}",
                 "sem_valor": lambda: "Não se aplica", "vazio": lambda: "", "ambiguo": lambda: "R$ 1.0,0,0 ???"}[status]()
        return {"status": status, "valor": valor, "de": de, "para": para, "bruto": bruto}

    def test_aditamento_troca_o_valor_e_nao_soma_como_novo(self):
        self.pub(2023, 3, "4500000001", "original", {"itaipu": self.v("valor", "1000.00")})
        self.pub(2024, 5, "4500000001", "aditamento", {"itaipu": self.v("de_para", "1500.00", "1000.00", "1500.00")})
        self.pub(2025, 1, "4500000001", "encerramento", {"itaipu": self.v("valor", "1400.00")})
        consolidar()
        i = Instrumento.objects.get()
        self.assertEqual((i.valor_original, i.valor_atual, i.ano, i.n_publicacoes), (D("1000.00"), D("1400.00"), 2023, 3))

    def test_formato_antigo_usa_valor_total_com_alerta(self):
        self.pub(2021, 4, "4500000002", "original", {"total": self.v("valor", "500.00")})
        self.pub(2022, 7, "4500000002", "aditamento", {"total": self.v("de_para", "700.00", "500.00", "700.00")})
        consolidar()
        i = Instrumento.objects.get()
        self.assertEqual((i.base_valor, i.valor_atual), ("total", D("700.00")))
        self.assertIn(ALERTA_VALOR_TOTAL, i.alertas)

    def test_aditamento_novo_traz_a_parte_da_itaipu(self):
        # Sanepar 4500059434: original de 2020 só com o total; aditamento de 2022 traz a parte da Itaipu.
        self.pub(2020, 12, "4500059434", "original", {"total": self.v("valor", "74404008.15")})
        self.pub(2022, 12, "4500059434", "aditamento", {"total": self.v("de_para", "184452853.74", "74404008.15", "184452853.74"),
                                                        "itaipu": self.v("de_para", "71327546.88", "32562280.49", "71327546.88")})
        consolidar()
        i = Instrumento.objects.get()
        self.assertEqual((i.base_valor, i.valor_atual, i.valor_original), ("itaipu", D("71327546.88"), D("74404008.15")))
        self.assertNotIn(ALERTA_VALOR_TOTAL, i.alertas)
        self.assertTrue(any("12/2022" in a for a in i.alertas))

    def test_encerramento_com_zero_e_rescisao(self):
        self.pub(2024, 9, "4500076716", "original", {"itaipu": self.v("valor", "217428385.59")})
        self.pub(2025, 7, "4500076716", "encerramento", {"itaipu": self.v("valor", "0.00")})
        consolidar()
        i = Instrumento.objects.get()
        self.assertEqual(i.valor_atual, D("0.00"))
        self.assertIn(ALERTA_RESCINDIDO, i.alertas)

    def test_regra_nova_vale_para_pdf_antigo(self):
        # Valor gravado como ambíguo por uma regra antiga é relido do texto bruto na consolidação.
        p = self.pub(2026, 1, "4800006941", "original", {"valor": {**self.v("ambiguo"), "bruto": "JUF R$ 60.000,00"}})
        p.arquivo.conjunto = "patrocinio"
        p.arquivo.save()
        consolidar()
        i = Instrumento.objects.get()
        self.assertEqual(i.valor_atual, D("60000.00"))
        p.refresh_from_db()
        self.assertEqual(p.valores["valor"]["status"], "valor")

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

    def test_mesmo_numero_com_beneficiarios_diferentes_vira_dois(self):
        # Convênio 4800003975: o PDF usa o mesmo número para Corbélia e Ivatuba.
        self.pub(2024, 3, "4800003975", "original", {"itaipu": self.v("valor", "100.00")}, linha=1, beneficiario="MUNICÍPIO DE CORBÉLIA")
        self.pub(2024, 3, "4800003975", "original", {"itaipu": self.v("valor", "250.00")}, linha=2, beneficiario="MUNICÍPIO DE IVATUBA")
        self.pub(2024, 8, "4800003975", "aditamento", {"itaipu": self.v("de_para", "300.00", "250.00", "300.00")}, beneficiario="MUNICÍPIO DE IVATUBA")
        # Patrocínio 4800005957: ANAUNI e DIEESE.
        self.pub(2025, 2, "4800005957", "original", {"valor": self.v("valor", "50.00")}, linha=1, beneficiario="ANAUNI", tipo="Patrocínio", conjunto="patrocinio")
        self.pub(2025, 2, "4800005957", "original", {"valor": self.v("valor", "70.00")}, linha=2, beneficiario="DIEESE", tipo="Patrocínio", conjunto="patrocinio")
        consolidar()
        conv = {i.numero: i for i in Instrumento.objects.filter(conjunto="convenio")}
        self.assertEqual(set(conv), {"4800003975", "4800003975-2"})
        self.assertEqual((conv["4800003975"].beneficiario, conv["4800003975"].valor_atual), ("MUNICÍPIO DE CORBÉLIA", D("100.00")))
        self.assertEqual((conv["4800003975-2"].beneficiario, conv["4800003975-2"].valor_atual), ("MUNICÍPIO DE IVATUBA", D("300.00")))
        self.assertTrue(all(i.soma and ALERTA_NUMERO_REPETIDO in i.alertas for i in conv.values()))
        self.assertNotIn(ALERTA_REPUBLICADO, conv["4800003975"].alertas)
        patr = {i.numero: i.valor_atual for i in Instrumento.objects.filter(conjunto="patrocinio")}
        self.assertEqual(patr, {"4800005957": D("50.00"), "4800005957-2": D("70.00")})

    def test_aditamento_de_beneficiario_que_nao_bate_fica_a_parte(self):
        self.pub(2024, 3, "4800000010", "original", {"itaipu": self.v("valor", "100.00")}, linha=1, beneficiario="ASSOCIAÇÃO A")
        self.pub(2024, 3, "4800000010", "original", {"itaipu": self.v("valor", "200.00")}, linha=2, beneficiario="FUNDAÇÃO B")
        self.pub(2024, 9, "4800000010", "aditamento", {"itaipu": self.v("de_para", "900.00", "100.00", "900.00")}, beneficiario="INSTITUTO C")
        consolidar()
        valores = {i.numero: (i.valor_atual, i.soma) for i in Instrumento.objects.all()}
        self.assertEqual(valores, {"4800000010": (D("100.00"), True), "4800000010-2": (D("200.00"), True),
                                   "4800000010-3": (D("900.00"), False)})

    def test_grafia_diferente_do_mesmo_beneficiario_nao_separa(self):
        self.pub(2019, 12, "4500000007", "original", {"total": self.v("valor", "100.00")}, beneficiario="ASSOCIAÇÃO DOS AMIGOS DE FOZ")
        self.pub(2020, 2, "4500000007", "original", {"total": self.v("valor", "100.00")}, beneficiario="ASSOCIACAO DOS AMIGOS DE FOZ DO IGUACU.")
        self.pub(2020, 5, "4500000007", "original", {"total": self.v("valor", "100.00")}, beneficiario="ASSOCIAÇÃO DOS AMIGO DE FOZ")
        consolidar()
        i = Instrumento.objects.get()
        self.assertIn(ALERTA_REPUBLICADO, i.alertas)
        self.assertNotIn(ALERTA_NUMERO_REPETIDO, i.alertas)

    def test_rerratificacao_conta_como_aditamento(self):
        # 4500056786: termo de rerratificação muda o valor.
        self.pub(2023, 1, "4500056786", "original", {"itaipu": self.v("valor", "1000.00")})
        self.pub(2023, 6, "4500056786", "outro", {"itaipu": self.v("de_para", "1200.00", "1000.00", "1200.00")}, tipo="Termo de Rerratificação")
        consolidar()
        i = Instrumento.objects.get()
        self.assertEqual(i.valor_atual, D("1200.00"))
        self.assertEqual(Publicacao.objects.get(tipo="Termo de Rerratificação").categoria, "aditamento")

    def test_grafias_da_mesma_entidade_nao_separam(self):
        # Casos reais da coleta: FPTI (4500059636) e SPVS (4500057292) republicadas com outra grafia.
        casos = [("4500059636", "FUNDAÇÃO PARQUE TECNOLOGICO ITAIPU - FPTI BR", "FUNDAÇÃO PARQUE TECNOLÓGICO ITAIPU - BR"),
                 ("4500057292", "INSTITUTO DE PESQUISA EM VIDA SELVAGEMN E EDUCAÇÃO AMBIENTAL",
                  "SOCIEDADE DE PESQUISA EM VIDA SELVAGEM E EDUCAÇÃO AMBIENTAL")]
        for linha, (numero, a, b) in enumerate(casos, 1):
            self.pub(2020, 12, numero, "original", {"total": self.v("valor", "100.00")}, linha=linha, beneficiario=a)
            self.pub(2021, 5, numero, "original", {"total": self.v("valor", "200.00")}, linha=linha, beneficiario=b)
            self.pub(2022, 7, numero, "aditamento", {"itaipu": self.v("de_para", "300.00", "200.00", "300.00")}, linha=linha,
                     beneficiario=b + " (ITAIPU PARQUETEC) - PR")
        consolidar()
        self.assertEqual(sorted(Instrumento.objects.values_list("numero", flat=True)), ["4500057292", "4500059636"])
        for i in Instrumento.objects.all():
            self.assertIn(ALERTA_REPUBLICADO, i.alertas)
            self.assertNotIn(ALERTA_ADITAMENTO_OUTRO_BENEFICIARIO, i.alertas)

    def test_nomes_parecidos_de_municipios_diferentes_nao_se_juntam(self):
        self.pub(2024, 3, "4800000020", "original", {"itaipu": self.v("valor", "100.00")}, linha=1,
                 beneficiario="ASSOCIAÇÃO DE PAIS E AMIGOS DOS EXCEPCIONAIS DE CASCAVEL")
        self.pub(2024, 3, "4800000020", "original", {"itaipu": self.v("valor", "200.00")}, linha=2,
                 beneficiario="ASSOCIAÇÃO DE PAIS E AMIGOS DOS EXCEPCIONAIS DE CORBÉLIA")
        consolidar()
        self.assertEqual({i.numero: i.valor_atual for i in Instrumento.objects.all()},
                         {"4800000020": D("100.00"), "4800000020-2": D("200.00")})

    def test_nome_generico_primeiro_nao_junta_municipios_diferentes(self):
        for linha, (nome, valor) in enumerate((("ASSOCIAÇÃO DE PAIS E AMIGOS DOS EXCEPCIONAIS", "50.00"),
                                                ("ASSOCIAÇÃO DE PAIS E AMIGOS DOS EXCEPCIONAIS DE CASCAVEL", "100.00"),
                                                ("ASSOCIAÇÃO DE PAIS E AMIGOS DOS EXCEPCIONAIS DE CORBÉLIA", "200.00")), 1):
            self.pub(2024, 3, "4800000022", "original", {"itaipu": self.v("valor", valor)}, linha=linha, beneficiario=nome)
        consolidar()
        self.assertEqual(Instrumento.objects.count(), 2)
        self.assertEqual(Instrumento.objects.get(numero="4800000022-2").valor_atual, D("200.00"))

    def test_aditamento_nao_entra_em_grupo_de_municipio_conflitante(self):
        for linha, (nome, valor) in enumerate((("ASSOCIAÇÃO DE PAIS E AMIGOS DOS EXCEPCIONAIS", "50.00"),
                                                ("ASSOCIAÇÃO DE PAIS E AMIGOS DOS EXCEPCIONAIS DE CASCAVEL", "100.00"),
                                                ("ASSOCIAÇÃO DE PAIS E AMIGOS DOS EXCEPCIONAIS DE CORBÉLIA", "200.00")), 1):
            self.pub(2024, 3, "4800000023", "original", {"itaipu": self.v("valor", valor)}, linha=linha, beneficiario=nome)
        self.pub(2024, 6, "4800000023", "aditamento", {"itaipu": self.v("de_para", "300.00", "200.00", "300.00")},
                 beneficiario="ASSOCIAÇÃO DE PAIS E AMIGOS DOS EXCEPCIONAIS DE CORBÉLIA - PR")
        consolidar()
        self.assertEqual(Instrumento.objects.get(numero="4800000023").valor_atual, D("50.00"))
        self.assertEqual(Instrumento.objects.get(numero="4800000023-2").valor_atual, D("300.00"))

    def test_redirecionamento_por_etapa(self):
        from itaipu.sync import fonte
        from obras.sync.cliente import ErroFonte
        import urllib.request

        pedido = urllib.request.Request("https://www.itaipu.gov.br/a.pdf")
        with self.assertRaises(ErroFonte):
            fonte._SoNoSite().redirect_request(pedido, None, 302, "Found", {}, "http://169.254.169.254/")

    def test_aditamento_de_outro_beneficiario_com_um_original_fica_com_alerta(self):
        self.pub(2024, 3, "4800000021", "original", {"itaipu": self.v("valor", "100.00")},
                 beneficiario="ASSOCIAÇÃO DOS PRODUTORES DE AGRICULTURA E PECUÁRIA DE SÃO MIGUEL")
        self.pub(2024, 9, "4800000021", "aditamento", {"itaipu": self.v("de_para", "900.00", "100.00", "900.00")},
                 beneficiario="FUNDAÇÃO PARQUE TECNOLÓGICO ITAIPU - FPTI - PR")
        consolidar()
        i = Instrumento.objects.get()
        self.assertIn(ALERTA_ADITAMENTO_OUTRO_BENEFICIARIO, i.alertas)

    def test_valor_ilegivel(self):
        self.pub(2024, 1, "4500000006", "original", {"itaipu": self.v("ambiguo")})
        consolidar()
        i = Instrumento.objects.get()
        self.assertEqual((i.soma, i.valor_atual, i.valor_legivel), (True, None, False))


    # Valor total: a medida que existe nos dois formatos do PDF (antes e depois de nov/2022).
    def test_valor_total_no_formato_antigo(self):
        self.pub(2021, 4, "4500000101", "original", {"total": self.v("valor", "1000.00")})
        self.pub(2021, 9, "4500000101", "aditamento", {"total": self.v("de_para", "1500.00", "1000.00", "1500.00")})
        consolidar()
        i = Instrumento.objects.get()
        self.assertEqual((i.valor_total_original, i.valor_total, i.valor_atual, i.base_valor), (D("1000.00"), D("1500.00"), D("1500.00"), "total"))

    def test_valor_total_no_formato_novo_e_a_parte_da_itaipu_a_parte(self):
        self.pub(2023, 3, "4500000102", "original", {"total": self.v("valor", "1200.00"), "itaipu": self.v("valor", "1000.00"),
                                                     "contrapartida": self.v("valor", "200.00")})
        self.pub(2024, 5, "4500000102", "aditamento", {"total": self.v("de_para", "1500.00", "1200.00", "1500.00"),
                                                       "itaipu": self.v("de_para", "1250.00", "1000.00", "1250.00")})
        self.pub(2025, 1, "4500000102", "encerramento", {"total": self.v("valor", "1400.00"), "itaipu": self.v("valor", "1150.00")})
        consolidar()
        i = Instrumento.objects.get()
        self.assertEqual((i.valor_total_original, i.valor_total), (D("1200.00"), D("1400.00")))
        self.assertEqual((i.valor_original, i.valor_atual, i.base_valor), (D("1000.00"), D("1150.00"), "itaipu"))
        self.assertTrue(i.valor_legivel)

    def test_aditamento_novo_de_instrumento_antigo_atualiza_o_total(self):
        # Sanepar 4500059434: o aditamento de 2022 traz De/Para do total e da parte da Itaipu.
        self.pub(2020, 12, "4500059434", "original", {"total": self.v("valor", "74404008.15")})
        self.pub(2022, 12, "4500059434", "aditamento", {"total": self.v("de_para", "184452853.74", "74404008.15", "184452853.74"),
                                                        "itaipu": self.v("de_para", "71327546.88", "32562280.49", "71327546.88")})
        consolidar()
        i = Instrumento.objects.get()
        self.assertEqual((i.valor_total_original, i.valor_total), (D("74404008.15"), D("184452853.74")))

    def test_aditamento_so_com_a_parte_da_itaipu_deixa_o_total_sem_numero(self):
        self.pub(2020, 6, "4500000103", "original", {"total": self.v("valor", "1000.00")})
        self.pub(2023, 2, "4500000103", "aditamento", {"total": self.v("vazio"), "itaipu": self.v("de_para", "900.00", "800.00", "900.00")})
        consolidar()
        i = Instrumento.objects.get()
        self.assertEqual((i.soma, i.valor_total, i.valor_legivel), (True, None, False))
        self.assertIn(ALERTA_TOTAL_SO_ITAIPU, i.alertas)

    def test_de_para_do_total_depois_devolve_o_numero(self):
        self.pub(2020, 6, "4500000104", "original", {"total": self.v("valor", "1000.00")})
        self.pub(2023, 2, "4500000104", "aditamento", {"total": self.v("vazio"), "itaipu": self.v("de_para", "900.00", "800.00", "900.00")})
        self.pub(2024, 2, "4500000104", "aditamento", {"total": self.v("de_para", "1300.00", "1100.00", "1300.00"),
                                                       "itaipu": self.v("de_para", "950.00", "900.00", "950.00")})
        consolidar()
        i = Instrumento.objects.get()
        self.assertEqual((i.valor_total, i.valor_legivel), (D("1300.00"), True))
        self.assertNotIn(ALERTA_TOTAL_SO_ITAIPU, i.alertas)

    def test_total_sem_alteracao_fica_quando_so_a_parte_da_itaipu_muda(self):
        self.pub(2023, 3, "4500000105", "original", {"total": self.v("valor", "1200.00"), "itaipu": self.v("valor", "1000.00"),
                                                     "contrapartida": self.v("valor", "200.00")})
        self.pub(2024, 5, "4500000105", "aditamento", {"total": self.v("sem_valor"), "itaipu": self.v("de_para", "1100.00", "1000.00", "1100.00"),
                                                       "contrapartida": self.v("de_para", "100.00", "200.00", "100.00")})
        consolidar()
        i = Instrumento.objects.get()
        self.assertEqual((i.valor_total, i.valor_atual), (D("1200.00"), D("1100.00")))

    def test_total_ilegivel_no_original_fica_sem_numero_mesmo_com_a_parte_da_itaipu(self):
        self.pub(2026, 10, "4500085963", "original", {"total": self.v("ambiguo"), "itaipu": self.v("valor", "27000.00")})
        consolidar()
        i = Instrumento.objects.get()
        self.assertEqual((i.soma, i.valor_total, i.valor_atual, i.valor_legivel), (True, None, D("27000.00"), False))
        self.assertIn(ALERTA_ILEGIVEL, i.alertas)

    def test_total_em_branco_com_parte_da_itaipu_soma_sem_numero(self):
        # 4500075195 (05/2024): o PDF traz "-" no total e na contrapartida, e R$ 5.050.000,00 na parte da Itaipu.
        self.pub(2024, 5, "4500075195", "original", {"total": self.v("sem_valor"), "itaipu": self.v("valor", "5050000.00"),
                                                     "contrapartida": self.v("sem_valor")})
        consolidar()
        i = Instrumento.objects.get()
        self.assertEqual((i.soma, i.valor_total, i.valor_atual, i.valor_legivel), (True, None, D("5050000.00"), False))
        self.assertIn(ALERTA_TOTAL_NAO_INFORMADO, i.alertas)

    def test_patrocinio_tem_valor_total_igual_ao_valor(self):
        self.pub(2024, 6, "4800000101", "original", {"valor": self.v("valor", "50000.00")}, conjunto="patrocinio", tipo="Termo de Patrocínio")
        consolidar()
        i = Instrumento.objects.get()
        self.assertEqual((i.valor_total_original, i.valor_total, i.valor_atual), (D("50000.00"), D("50000.00"), D("50000.00")))


class BaixarTest(TestCase):
    def test_url_com_acento_e_espaco(self):
        from itaipu.sync.fonte import url_segura

        self.assertEqual(
            url_segura("https://www.itaipu.gov.br/sites/default/files/u93/Convênios - Julho 2022.pdf"),
            "https://www.itaipu.gov.br/sites/default/files/u93/Conv%C3%AAnios%20-%20Julho%202022.pdf",
        )
        self.assertEqual(url_segura("https://www.itaipu.gov.br/a%20b.pdf"), "https://www.itaipu.gov.br/a%20b.pdf")

    def test_redirecionamento_para_fora_do_site_e_recusado(self):
        from unittest import mock

        from itaipu.sync import fonte
        from obras.sync.cliente import ErroFonte

        class Resposta:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def geturl(self):
                return "https://outro.site/x.pdf"

            def read(self):
                return b"%PDF"

        with mock.patch.object(fonte._abridor, "open", return_value=Resposta()), mock.patch.object(fonte.time, "sleep"):
            with self.assertRaises(ErroFonte):
                fonte.baixar("https://www.itaipu.gov.br/a.pdf")


class GuardarTest(TestCase):
    def test_arquivo_parcial_e_reescrito(self):
        import hashlib

        from itaipu.sync.coleta import _guardar

        pasta = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, pasta)
        conteudo = b"%PDF-1.4 completo"
        sha = hashlib.sha256(conteudo).hexdigest()
        (pasta / f"{sha}.pdf").write_bytes(b"%PDF-1.4 cor")  # escrita interrompida numa coleta anterior
        with override_settings(ITAIPU_PDF_DIR=pasta):
            _guardar(conteudo, sha)
        self.assertEqual((pasta / f"{sha}.pdf").read_bytes(), conteudo)
        self.assertEqual(list(pasta.glob("*.tmp")), [])


class DestravarTest(TestCase):
    def test_coleta_interrompida_pode_ser_liberada(self):
        from django.core.management import call_command

        Coleta.objects.create()
        call_command("sync_itaipu", "--liberar-travada", stdout=open("/dev/null", "w"))
        self.assertEqual(Coleta.objects.get().status, Coleta.Status.FALHA)
