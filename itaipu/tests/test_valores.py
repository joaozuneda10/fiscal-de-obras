from decimal import Decimal as D

from django.test import SimpleTestCase

from itaipu.sync.valores import Valor, ler_valor, ler_valor_patrocinio


class LerValorTest(SimpleTestCase):
    def test_espacos_espurios(self):
        self.assertEqual(ler_valor("R $ 1 . 6 5 4 . 7 0 0 , 0 0"), Valor("valor", D("1654700.00"), None, None))
        self.assertEqual(ler_valor("R$ 1 104 220,00"), Valor("valor", D("1104220.00"), None, None))
        self.assertEqual(ler_valor("R$ 6 4.764.190,00"), Valor("valor", D("64764190.00"), None, None))
        self.assertEqual(ler_valor("R$ 150.000,00"), Valor("valor", D("150000.00"), None, None))

    def test_sem_alteracao_com_valor(self):
        self.assertEqual(ler_valor("Sem alteração. Valor do Convênio 725.000,00").valor, D("725000.00"))
        self.assertEqual(ler_valor("R$ 2.999.940,12 (sem alteração)").valor, D("2999940.12"))
        self.assertEqual(ler_valor("De: R$ 1.734.519,98 Para RS 1.636.559,32").para, D("1636559.32"))
        self.assertEqual(ler_valor("R$ 9.143.571.89").status, "ambiguo")

    def test_de_para(self):
        self.assertEqual(
            ler_valor("De R$ 90.224.970,07 Para R$ 72.775.349,98"),
            Valor("de_para", D("72775349.98"), D("90224970.07"), D("72775349.98")),
        )
        self.assertEqual(ler_valor("De: R$ 1.000,00\nPara: R$ 2.000,00").para, D("2000.00"))
        self.assertEqual(ler_valor("D e Para R$ 493.150,00 R$ 160.547,88").de, D("493150.00"))

    def test_para_sem_de(self):
        self.assertEqual(ler_valor("Para R$ 1.130.615,25"), Valor("de_para", D("1130615.25"), None, D("1130615.25")))

    def test_ambiguos_nunca_viram_numero(self):
        for texto in (
            "De R$ 18.559,392,94 Para R$17.278.197,98",
            "De US$ 300,000,00 Para US$ 230.00,00",
            "US$ 1.000,00",
            "R$ 1.901.545,63 + R$ 970.000,00 rendimento",
            "FPTI De: 877.657,01 Para: R$890.402,99 UNILA R$ 2.460.568,00",
            "ADO DRO$ P8A0R.0A0N0Á, 0-0 FACIA",
        ):
            with self.subTest(texto=texto):
                v = ler_valor(texto)
                self.assertEqual(v.status, "ambiguo")
                self.assertIsNone(v.valor)

    def test_sem_valor_e_vazio(self):
        self.assertEqual(ler_valor("S e m a l t e r ação"), Valor("sem_valor", None, None, None))
        self.assertEqual(ler_valor("Não se aplica"), Valor("sem_valor", None, None, None))
        self.assertEqual(ler_valor(""), Valor("vazio", None, None, None))
        self.assertEqual(ler_valor(None), Valor("vazio", None, None, None))


class SinalTest(SimpleTestCase):
    def test_valor_negativo_e_ambiguo(self):
        for texto in ("R$ -1.000,00", "-R$ 1.000,00", "- RS 1.000,00", "RS -1.000,00", "De R$ 1.000,00 Para R$ -500,00"):
            with self.subTest(texto=texto):
                self.assertEqual(ler_valor(texto).status, "ambiguo")
        self.assertEqual(ler_valor_patrocinio("- R$ 1.000,00")[0].status, "ambiguo")
        self.assertEqual(ler_valor_patrocinio("JUF R$ 60.000,00")[0].valor, D("60000.00"))


class PatrocinioTest(SimpleTestCase):
    def test_letras_vazadas_antes_do_valor(self):
        self.assertEqual(ler_valor_patrocinio("JUF R$ 60.000,00"), (Valor("valor", D("60000.00"), None, None), True))
        self.assertEqual(ler_valor_patrocinio("R$ 60.000,00")[1], False)
        for texto in ("EDO - RA$F E3T5O.000,00", "ADO DRO$ P8A0R.0A0N0Á, 0-0 FACIA", "ASSOCIAÇÃO R$ 1.000,00"):
            with self.subTest(texto=texto):
                self.assertEqual(ler_valor_patrocinio(texto)[0].status, "ambiguo")
