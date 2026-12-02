"""Listas de responsáveis do TCU, no formato capturado no Mac em 02/12/2026."""

from datetime import date
from unittest import mock

from django.test import TestCase

from apontamentos.models import Apontamento, Coleta
from apontamentos.sync import tcu
from obras.models import Municipio


def registro(nome="EMPRESA X LTDA", tipo="CNPJ", numero="03.585.905/0001-69", municipio="PINHAIS", uf="PR", codigo="54389410", **extra):
    return {
        "numeroProcessoFormatado": "033.645/2015-9", "nome": nome, "tipoRegistro": tipo, "numeroRegistro": numero,
        "municipio": municipio, "uf": uf, "numeroAcordaoFormatado": "2486/2020-PL", "dataTransitoEmJulgado": "2026-01-23",
        "linkDeliberacoesProcesso": "https://contas.tcu.gov.br/pesquisaJurisprudencia/#/resultado/acordao-completo/03364520159.PROC",
        "linkAcompanhamentoProcesso": f"https://conecta-tcu.apps.tcu.gov.br/tvp/{codigo}", "codigoProcesso": int(codigo),
        "seProcessoGestao": False, **extra,
    }


class TCUFalso:
    def __init__(self, inidoneos=None, contas=None):
        self.dados = {
            "inidoneos": inidoneos if inidoneos is not None else [registro(dataFinalSancao="2031-01-23")],
            "contas-irregulares": contas if contas is not None else [
                registro("CONSTRUTORA EXEMPLO LTDA", numero="85.066.082/0001-20", municipio="CAMPO MOURÃO", codigo="4238070"),
                registro("CONSTRUTORA EXEMPLO LTDA", numero="85.066.082/0001-20", municipio="CAMPO MOURÃO", codigo="9999"),
                registro("FULANO DE TAL", tipo="CPF", numero="111.222.333-96", codigo="1"),
            ],
        }
        self.chamadas = 0
        self.pedidas = []

    def lista(self, nome):
        self.chamadas += 1
        self.pedidas.append(nome)
        return self.dados[nome]


class LeituraTest(TestCase):
    def test_so_cnpj_do_pr(self):
        itens = tcu.ler("contas-irregulares", [
            registro(), registro(tipo="CPF", numero="111.222.333-96"), registro(uf="SC", codigo="2"), registro(numero="123", codigo="3"),
        ])
        self.assertEqual(len(itens), 1)
        i = itens[0]
        self.assertEqual(i["cnpj"], "03585905000169")
        self.assertEqual(i["chave"], "contas_irregulares:54389410:03585905000169")
        self.assertEqual(i["municipio_nome"], "Pinhais")
        self.assertEqual(i["numero"], "Acórdão 2486/2020-PL")
        self.assertEqual(i["data_referencia"], date(2026, 1, 23))
        self.assertEqual(i["url_fonte"], "https://conecta-tcu.apps.tcu.gov.br/tvp/54389410")
        self.assertNotIn("111.222", str(itens))

    def test_sancao_dos_inidoneos(self):
        i = tcu.ler("inidoneos", [registro(dataFinalSancao="23/01/2031")])[0]
        self.assertEqual(i["tipo"], "inidonea")
        self.assertEqual(i["detalhe"], "Proibida de licitar com a União até 23/01/2031")

    def test_links_so_do_tcu(self):
        self.assertEqual(tcu.link_tcu("https://conecta-tcu.apps.tcu.gov.br/tvp/1"), "https://conecta-tcu.apps.tcu.gov.br/tvp/1")
        self.assertEqual(tcu.link_tcu("http://conecta-tcu.apps.tcu.gov.br/tvp/1"), "")
        self.assertEqual(tcu.link_tcu("https://tcu.gov.br.exemplo.com/x"), "")
        self.assertEqual(tcu.link_tcu("javascript:alert(1)"), "")
        self.assertEqual(tcu.link_tcu("https://atacante.example\\@contas.tcu.gov.br/x"), "")
        self.assertEqual(tcu.link_tcu("https://atacante.example@contas.tcu.gov.br/x"), "")
        self.assertEqual(tcu.link_tcu("https://contas.tcu.gov.br:8443/x"), "")
        self.assertEqual(tcu.link_tcu("https://contas.tcu.gov.br:abc/x"), "")
        self.assertEqual(tcu.link_tcu("https://contas.tcu.gov.br:99999/x"), "")
        i = tcu.ler("contas-irregulares", [registro(linkDeliberacoesProcesso="https://outro.site/x")])[0]
        self.assertEqual(i["url_extra"], "")

    def test_datas(self):
        self.assertEqual(tcu.data_tcu("2011-07-19T00:00:00"), date(2011, 7, 19))
        self.assertEqual(tcu.data_tcu("19/07/2011"), date(2011, 7, 19))
        self.assertIsNone(tcu.data_tcu(""))
        self.assertIsNone(tcu.data_tcu("31/02/2011"))

    def test_resposta_fora_do_formato(self):
        with self.assertRaises(tcu.DadoIncompleto):
            tcu.ler("inidoneos", {"erro": "manutenção"})
        renomeado = registro()
        renomeado["cnpj"] = renomeado.pop("numeroRegistro")
        with self.assertRaises(tcu.DadoIncompleto):
            tcu.ler("contas-irregulares", [renomeado])


class ColetaTCUTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        Municipio.objects.create(cod_ibge=4104303, nome="Campo Mourão", nome_normalizado="campo mourao", lat=-24, lon=-52)
        Municipio.objects.create(cod_ibge=4119152, nome="Pinhais", nome_normalizado="pinhais", lat=-25, lon=-49)

    def coletar(self, cliente=None):
        with mock.patch.object(tcu, "MINIMO_CONTAS_IRREGULARES", 1):
            return tcu.sincronizar_tcu(cliente=cliente or TCUFalso(), hoje=date(2026, 12, 2))

    def test_grava_sem_cpf_e_sem_inabilitados(self):
        cliente = TCUFalso()
        coleta = self.coletar(cliente)
        self.assertEqual(coleta.status, Coleta.Status.OK)
        self.assertEqual(cliente.pedidas, ["inidoneos", "contas-irregulares"])
        self.assertEqual(Apontamento.objects.count(), 3)
        self.assertFalse(Apontamento.objects.filter(cnpj="").exists())
        self.assertFalse(Apontamento.objects.filter(titulo__icontains="FULANO").exists())
        self.assertEqual(Apontamento.objects.filter(municipio_id=4104303).count(), 2)
        self.assertEqual(coleta.totais["contas-irregulares_no_pr"], 3)
        self.assertEqual(coleta.totais["contas-irregulares_cnpj"], 2)

    def test_lista_curta_nao_grava(self):
        with self.assertRaises(tcu.DadoIncompleto):
            tcu.sincronizar_tcu(cliente=TCUFalso(), hoje=date(2026, 12, 2))
        self.assertEqual(Apontamento.objects.count(), 0)
        self.assertEqual(Coleta.objects.get().status, Coleta.Status.FALHA)

    def test_nenhum_cnpj_de_contas_irregulares_falha(self):
        with self.assertRaises(tcu.DadoIncompleto):
            self.coletar(TCUFalso(contas=[registro(tipo="CPF", numero="111.222.333-96")]))
        self.assertEqual(Apontamento.objects.count(), 0)

    def test_link_de_fora_falha_sem_gravar(self):
        with self.assertRaises(tcu.DadoIncompleto):
            self.coletar(TCUFalso(contas=[registro(linkAcompanhamentoProcesso="https://outro.site/x")]))
        self.assertEqual(Apontamento.objects.count(), 0)

    def test_coleta_antiga_nao_publica_depois_de_uma_nova(self):
        from apontamentos.gravacao import abrir_coleta, publicar
        from obras.sync.servico import SincronizacaoEmAndamento

        velha = abrir_coleta("tcu")
        Coleta.objects.filter(pk=velha.pk).update(status=Coleta.Status.FALHA)  # a nova só abre se a velha não estiver "em execução"
        Coleta.objects.create(fonte="tcu")
        with self.assertRaises(SincronizacaoEmAndamento):
            publicar(velha, tcu.ler("contas-irregulares", [registro()]), {"contas_irregulares"}, date(2026, 12, 2), {}, [])
        self.assertEqual(Apontamento.objects.count(), 0)

    def test_sem_municipio_conhecido_fica_so_na_lista(self):
        coleta = self.coletar(TCUFalso(contas=[registro(municipio="CIDADE INEXISTENTE", codigo="7")]))
        self.assertIsNone(Apontamento.objects.get(chave__endswith=":7:03585905000169").municipio_id)
        self.assertIn("CIDADE INEXISTENTE".title(), coleta.avisos[0])
