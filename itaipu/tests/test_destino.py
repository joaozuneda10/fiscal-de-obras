from django.test import SimpleTestCase

from itaipu.sync.destino import classificar

MUNICIPIOS = {
    "ibema": 4109757, "foz do iguacu": 4108304, "araucaria": 4101804, "santa terezinha de itaipu": 4123501,
    "ramilandia": 4121356, "santa helena": 4123501 + 1, "assis chateaubriand": 4102000, "ouro verde do oeste": 4117453,
    "palmas": 4117602, "guaira": 4108809, "diamante d oeste": 4107157, "cascavel": 4104808,
}
FPTI = {"fundacao parque tecnologico itaipu": ("municipio_pr", 4108304), "secretaria de estado de obras publi": ("fora_pr", None)}


def c(beneficiario, objeto="", entidades=None):
    return classificar(beneficiario, objeto, MUNICIPIOS, entidades or {})


class DestinoTest(SimpleTestCase):
    def test_prefeitura_do_pr(self):
        l = c("MUNICÍPIO DE IBEMA.")
        self.assertEqual((l.destino, l.cod_ibge, l.regra, l.onde), ("municipio_pr", 4109757, "prefeitura", "conveniado"))
        self.assertIn("IBEMA", l.trecho)
        self.assertEqual(c("PREFEITURA MUNICIPAL DE FOZ DO IGUAÇU").cod_ibge, 4108304)
        self.assertEqual(c("MUNICIPIO DE DIAMANTE D'OESTE").cod_ibge, 4107157)

    def test_prefeitura_com_erro_de_grafia(self):
        l = c("MUNICÍPIO DE ASSIS CHATEUBRIAND")
        self.assertEqual((l.destino, l.cod_ibge), ("municipio_pr", 4102000))
        self.assertIn("aproximado", l.regra)
        self.assertEqual(c("MUNICÍPIO DE OURO VERDE").cod_ibge, 4117453)
        self.assertEqual(c("MUNICÍPIO DE GAUÍRA").cod_ibge, 4108809)
        self.assertEqual(c("MUNICÍPIO DE SANTA TEREZINHA - PR").cod_ibge, 4123501)
        self.assertEqual(c("MUNICÍPIO DE SÃO JORGINHO - PR").destino, "sem_local")

    def test_prefeitura_de_fora(self):
        for texto in ("MUNICIPIO DE BELEM", "MUNICÍPIO DE MUNDO NOVO",
                      "MUNICIPIO DE PONTA PORA. / SECRETARIA DE ESTADO DA CIDADANIA DO MATO GROSSO DO SUL."):
            with self.subTest(texto=texto):
                l = c(texto)
                self.assertEqual((l.destino, l.cod_ibge), ("fora_pr", None))

    def test_objeto_em_municipio_de_fora(self):
        l = c("SECRETARIA DE ESTADO DE INFRA", "IMPLANTAÇÃO DO PARQUE LINEAR DA DOCA NO MUNICÍPIO DE BELÉM (COP-30)")
        self.assertEqual((l.destino, l.onde), ("fora_pr", "objeto"))
        self.assertIn("BELÉM", l.trecho)
        self.assertEqual(c("COMPANHIA DOCAS DO PARA").destino, "fora_pr")
        self.assertEqual(c("INSTITUTO PEDRA", "Restauro do Palácio Itamaraty no Rio de Janeiro").destino, "fora_pr")
        ponte = c("ESTADO DO PARANÁ", "Nova ponte sobre o Rio Paraná, entre os estados do Paraná e do Mato Grosso do Sul")
        self.assertEqual(ponte.destino, "estado_pr")
        self.assertNotEqual(c("APMF", "zona rural do município de Sõo A'ligueido /guaçu/PR").destino, "fora_pr")

    def test_obra_da_cop30(self):
        l = c("SECRETARIA DE ESTADO DE OBRAS PUBLI", "Construção do complexo hoteleiro (Vila Líderes) para a COP 30")
        self.assertEqual((l.destino, l.regra), ("fora_pr", "obra para a COP 30 (Belém, PA)"))

    def test_estado_do_parana(self):
        self.assertEqual(c("ESTADO DO PARANÁ / DER").destino, "estado_pr")
        self.assertEqual(c("SECRETARIA DE ESTADO DE INFRAESTRUTURA E LOGÍSTICA -SEIL + DNIT + DER").destino, "estado_pr")
        l = c("ESTADO DO PARANÁ / DER", "Pavimentação da PR-495 em Ramilândia")
        self.assertEqual((l.destino, l.cod_ibge), ("estado_pr", 4121356))
        self.assertEqual(c("ESTADO DO PARANÁ", "Ponte entre Ramilândia e Santa Helena").cod_ibge, None)

    def test_nome_no_beneficiario_e_no_objeto(self):
        l = c("ASSOCIAÇÃO DE PAIS E AMIGOS DOS EXCEPCIONAIS DE FOZ DO IGUAÇU")
        self.assertEqual((l.destino, l.cod_ibge, l.regra), ("municipio_pr", 4108304, "nome no conveniado"))
        l = c("INSTITUTO PEDRA", "Restauro da catedral de Cascavel")
        self.assertEqual((l.cod_ibge, l.onde, l.regra), (4104808, "objeto", "nome no objeto"))

    def test_nome_contido_em_outro_maior(self):
        self.assertEqual(c("ASSOCIAÇÃO DE SANTA TEREZINHA DE ITAIPU").cod_ibge, 4123501)

    def test_ambiguos_so_com_municipio_de(self):
        self.assertEqual(c("FUNDAÇÃO ARAUCÁRIA").destino, "sem_local")
        self.assertEqual(c("MUNICÍPIO DE ARAUCÁRIA").cod_ibge, 4101804)
        self.assertEqual(c("APAE", "Construção em Palmas - PR").cod_ibge, 4117602)

    def test_mais_de_um_municipio(self):
        l = c("CONSÓRCIO", "Estradas de Guaíra e Cascavel")
        self.assertEqual((l.destino, l.regra), ("sem_local", "mais de um município"))

    def test_tabela_de_entidades_vence(self):
        l = c("FUNDAÇÃO PARQUE TECNOLÓGICO ITAIPU - FPTI BR", entidades=FPTI)
        self.assertEqual((l.destino, l.cod_ibge, l.regra), ("municipio_pr", 4108304, "tabela de entidades"))
        self.assertEqual(c("SECRETARIA DE ESTADO DE OBRAS PUBLI", entidades=FPTI).destino, "fora_pr")

    def test_sem_nada(self):
        l = c("INSTITUTO PEDRA", "Plano de trabalho")
        self.assertEqual((l.destino, l.cod_ibge, l.regra), ("sem_local", None, "nenhum município no texto"))
