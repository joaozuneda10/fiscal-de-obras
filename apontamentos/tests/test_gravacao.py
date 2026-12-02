from datetime import date

from django.test import TestCase

from apontamentos.gravacao import cita_itaipu, cod_municipio, gravar, trecho_itaipu
from apontamentos.models import Apontamento, Coleta, Fonte, Tipo
from obras.models import Municipio
from obras.sync.servico import DadoIncompleto

HOJE = date(2026, 12, 2)


def nova(fonte):
    return Coleta.objects.create(fonte=fonte, status=Coleta.Status.OK)


def item(chave, tipo=Tipo.CONTAS_IRREGULARES, **campos):
    return {"chave": chave, "tipo": tipo, "titulo": f"Entidade {chave}", "url_fonte": "https://exemplo.gov.br/" + chave, **campos}


class CitaItaipuTest(TestCase):
    def test_nome_da_binacional(self):
        self.assertTrue(cita_itaipu("Convênio com a ITAIPU BINACIONAL"))
        self.assertTrue(cita_itaipu("", "recurso Itaipu"))

    def test_municipios_com_itaipu_no_nome_nao_contam(self):
        self.assertFalse(cita_itaipu("Pavimentação em Santa Terezinha de Itaipu"))
        self.assertFalse(cita_itaipu("MUNICÍPIO DE ITAIPULÂNDIA"))
        self.assertFalse(cita_itaipu(None, ""))
        # Depois do nome do município, uma menção de verdade ainda conta.
        self.assertTrue(cita_itaipu("Santa Terezinha de Itaipu - convênio Itaipu Binacional"))

    def test_trecho_mostra_a_palavra_com_contexto(self):
        self.assertEqual(trecho_itaipu("PRGRAMA MAIS QUE ENERGIA ITAIPU BINACIONAL -"), ("PRGRAMA MAIS QUE ENERGIA ", "ITAIPU", " BINACIONAL -"))
        antes, palavra, depois = trecho_itaipu("x" * 100 + " Itaipu " + "y" * 100)
        self.assertEqual((antes[0], palavra, depois[-1]), ("…", "Itaipu", "…"))
        self.assertIsNone(trecho_itaipu("Itaipulândia"))


class MunicipioTest(TestCase):
    def test_alias_e_acentos(self):
        Municipio.objects.create(cod_ibge=4116109, nome="Munhoz de Melo", nome_normalizado="munhoz de melo", lat=0, lon=0)
        municipios = {"munhoz de melo": 4116109}
        self.assertEqual(cod_municipio("MUNHOZ DE MELLO", municipios), 4116109)
        self.assertIsNone(cod_municipio("Atlântida", municipios))


class GravarTest(TestCase):
    def test_grava_atualiza_e_marca_saida(self):
        c1 = nova(Fonte.TCU)
        r = gravar(c1, [item("a"), item("b")], {Tipo.CONTAS_IRREGULARES}, HOJE)
        self.assertEqual(r, {"novos": 2, "atualizados": 0, "sairam": 0})

        c2 = nova(Fonte.TCU)
        r = gravar(c2, [item("a", titulo="Novo nome"), item("b"), item("c")], {Tipo.CONTAS_IRREGULARES}, HOJE)
        self.assertEqual(r, {"novos": 1, "atualizados": 2, "sairam": 0})
        self.assertEqual(Apontamento.objects.get(chave="a").titulo, "Novo nome")
        self.assertEqual(Apontamento.objects.count(), 3)

        c3 = nova(Fonte.TCU)
        r = gravar(c3, [item("a"), item("b"), item("d")], {Tipo.CONTAS_IRREGULARES}, HOJE)
        self.assertEqual(r["sairam"], 1)
        c = Apontamento.objects.get(chave="c")
        self.assertFalse(c.ativo)
        self.assertEqual(c.saiu_da_fonte_em, HOJE)

        # Voltou à lista: reativado, não duplicado.
        gravar(nova(Fonte.TCU), [item("a"), item("b"), item("c"), item("d")], {Tipo.CONTAS_IRREGULARES}, HOJE)
        c.refresh_from_db()
        self.assertTrue(c.ativo)
        self.assertIsNone(c.saiu_da_fonte_em)

    def test_so_marca_saida_nos_tipos_lidos(self):
        gravar(nova(Fonte.TCU), [item("a"), item("x", tipo=Tipo.INIDONEA)], {Tipo.CONTAS_IRREGULARES, Tipo.INIDONEA}, HOJE)
        gravar(nova(Fonte.TCU), [item("a")], {Tipo.CONTAS_IRREGULARES}, HOJE)
        self.assertTrue(Apontamento.objects.get(chave="x").ativo)

    def test_mesma_chave_em_fontes_diferentes(self):
        gravar(nova(Fonte.TCU), [item("a")], {Tipo.CONTAS_IRREGULARES}, HOJE)
        gravar(nova(Fonte.TCEPR), [item("a", tipo=Tipo.PARALISADA)], {Tipo.PARALISADA}, HOJE)
        self.assertEqual(Apontamento.objects.filter(chave="a").count(), 2)

    def test_queda_grande_nao_grava_nada(self):
        gravar(nova(Fonte.TCU), [item(str(i)) for i in range(10)], {Tipo.CONTAS_IRREGULARES}, HOJE)
        with self.assertRaises(DadoIncompleto):
            gravar(nova(Fonte.TCU), [item("0", titulo="mudou"), item("1")], {Tipo.CONTAS_IRREGULARES}, HOJE)
        self.assertEqual(Apontamento.objects.filter(ativo=True).count(), 10)
        self.assertEqual(Apontamento.objects.get(chave="0").titulo, "Entidade 0")


class AbrirColetaTest(TestCase):
    def test_nao_abre_duas_da_mesma_fonte(self):
        from apontamentos.gravacao import abrir_coleta
        from obras.sync.servico import SincronizacaoEmAndamento

        abrir_coleta(Fonte.TCU)
        abrir_coleta(Fonte.TCEPR)  # outra fonte pode
        with self.assertRaises(SincronizacaoEmAndamento):
            abrir_coleta(Fonte.TCU)


class QuedaComChaveRepetidaTest(TestCase):
    def test_chave_repetida_nao_engana_a_trava(self):
        gravar(nova(Fonte.TCU), [item(str(i)) for i in range(10)], {Tipo.CONTAS_IRREGULARES}, HOJE)
        repetidos = [item("0") for _ in range(7)] + [item("1")]
        with self.assertRaises(DadoIncompleto):
            gravar(nova(Fonte.TCU), repetidos, {Tipo.CONTAS_IRREGULARES}, HOJE)
        self.assertEqual(Apontamento.objects.filter(ativo=True).count(), 10)
