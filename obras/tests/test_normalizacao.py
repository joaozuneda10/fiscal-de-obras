from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

from obras.sync.limite_pr import dentro_do_pr
from obras.sync.normalizacao import categoria, municipio_pelo_nome, normalizar, normalizar_nome, ponto_wkt, tipo_execucao

from .fixtures import geometria, projeto

HOJE = date(2026, 11, 28)


def mun(cod, nome, lat=-25.0, lon=-50.0):
    return SimpleNamespace(cod_ibge=cod, nome=nome, nome_normalizado=normalizar_nome(nome), lat=lat, lon=lon)


UMUARAMA = mun(4128104, "Umuarama", -23.76, -53.32)
CURITIBA = mun(4106902, "Curitiba", -25.47, -49.27)
CAMBIRA = mun(4103909, "Cambira", -23.58, -51.58)
FAZENDA = mun(4107652, "Fazenda Rio Grande", -25.66, -49.31)
FOZ = mun(4108304, "Foz do Iguaçu", -25.54, -54.58)
MUNICIPIOS = {m.cod_ibge: m for m in (UMUARAMA, CURITIBA, CAMBIRA, FAZENDA, FOZ)}
POR_NOME = {m.nome_normalizado: m for m in MUNICIPIOS.values()}


def rodar(p, geos=None, execucao=None, paralisacao=None):
    geos = [geometria(p["id_projeto_investimento"])] if geos is None else geos
    return normalizar(p, geos, execucao, paralisacao, MUNICIPIOS, POR_NOME, HOJE)


class CoordenadaTest(SimpleTestCase):
    def test_le_o_wkt_e_ignora_campo_longitude_quebrado(self):
        pins = [{"pin": "POINT(-53.5286945488143 -25.7947675564672)", "latitude": "-25.79", "longitude": "25.7947675564672)"}]
        self.assertEqual(ponto_wkt(pins), (-53.5286945488143, -25.7947675564672))

    def test_sem_pin(self):
        self.assertIsNone(ponto_wkt([]))
        self.assertIsNone(ponto_wkt([{"pin": None}]))

    def test_coordenada_fora_do_pr_vai_para_o_centro_do_municipio(self):
        campos, _, alertas = rodar(projeto(pins=[{"pin": "POINT (-46.6 -23.5)"}]))
        self.assertEqual((campos["lat"], campos["lon"]), (UMUARAMA.lat, UMUARAMA.lon))
        self.assertEqual(campos["origem_localizacao"], "centro_municipio")
        self.assertTrue(any("fora do Paraná" in a for a in alertas))

    def test_coordenada_na_argentina_dentro_do_retangulo_do_pr_e_recusada(self):
        # Caso real (obra 48240.41-45): o ponto cai perto de Andresito, na Argentina, que
        # fica dentro do retângulo em volta do PR. Sem município, a obra sai do mapa.
        campos, _, alertas = rodar(projeto(pins=[{"pin": "POINT (-54.18326 -25.8358)"}]), geos=[])
        self.assertIsNone(campos["lat"])
        self.assertEqual(campos["origem_localizacao"], "sem")
        campos, _, alertas = rodar(projeto(pins=[{"pin": "POINT (-54.18326 -25.8358)"}]))
        self.assertEqual(campos["origem_localizacao"], "centro_municipio")
        self.assertTrue(any("fora do Paraná" in a for a in alertas))

    def test_limite_pelo_desenho_do_estado(self):
        self.assertTrue(dentro_do_pr(-49.27, -25.43))     # Curitiba
        self.assertTrue(dentro_do_pr(-54.588, -25.408))   # Itaipu, na divisa (tolerância)
        self.assertFalse(dentro_do_pr(-54.62, -25.51))    # Ciudad del Este, Paraguai
        self.assertFalse(dentro_do_pr(-48.85, -26.30))    # Joinville, SC
        self.assertFalse(dentro_do_pr(-53.98694, -25.71555))  # Argentina

    def test_sem_coordenada_nem_municipio_fica_fora_do_mapa(self):
        campos, codigos, _ = rodar(projeto(pins=[]), geos=[])
        self.assertIsNone(campos["lat"])
        self.assertEqual(campos["origem_localizacao"], "sem")
        self.assertEqual(codigos, [])


class FndeTest(SimpleTestCase):
    def fnde(self, nome):
        return projeto(
            sistema_resp="SIMEC-FNDE", desc_nome=nome, repassadores=[],
            executores=[{"organizacao_executor": "FUNDO NACIONAL DE DESENVOLVIMENTO DA EDUCAÇÃO"}],
            investimentos_previstos=[{"vl_investimento_previsto": 0.01}],
            pins=[{"pin": "POINT (-49.27306 -25.42778)"}],
        )

    def test_ponto_generico_em_curitiba_vai_para_o_municipio_do_nome(self):
        p = self.fnde("157/158-A-1/REM-1-B - Cambira - PR")
        campos, codigos, alertas = rodar(p, geos=[geometria(p["id_projeto_investimento"], 4106902, "Curitiba")])
        self.assertEqual(codigos, [CAMBIRA.cod_ibge])
        self.assertIs(campos["municipio"], CAMBIRA)
        self.assertEqual((campos["lat"], campos["lon"]), (CAMBIRA.lat, CAMBIRA.lon))
        self.assertTrue(any("corrigido pelo nome" in a for a in alertas))

    def test_variacoes_de_nome(self):
        self.assertIs(municipio_pelo_nome("CONSTRUÇÃO DE UM NOVO CMEI - Fazenda Rio Grande", POR_NOME), FAZENDA)
        self.assertIs(municipio_pelo_nome("SALA MULTIUSO NO CAMPOS DE FOZ DO IGUAÇU - PR", POR_NOME), FOZ)
        self.assertIs(municipio_pelo_nome("Escola X - Cambira/PR", POR_NOME), CAMBIRA)
        self.assertIsNone(municipio_pelo_nome("EE Infantil - Ponta Grrossa/PR", POR_NOME))
        self.assertIsNone(municipio_pelo_nome("PAC 2 - CRECHE/PRÉ-ESCOLA 002", POR_NOME))

    def test_sem_municipio_no_nome_nao_fica_em_curitiba(self):
        p = self.fnde("CMEI DA VILA CRISTINA")
        campos, codigos, _ = rodar(p, geos=[geometria(p["id_projeto_investimento"], 4106902, "Curitiba")])
        self.assertEqual(codigos, [])
        self.assertIsNone(campos["municipio"])
        self.assertEqual(campos["origem_localizacao"], "sem")

    def test_valor_simbolico_vira_nao_informado(self):
        campos, _, alertas = rodar(self.fnde("Escola - Cambira - PR"))
        self.assertIsNone(campos["valor_previsto"])
        self.assertTrue(any("simbólico" in a for a in alertas))

    def test_fnde_e_convenio(self):
        self.assertEqual(tipo_execucao(self.fnde("x")), "transferencia")


class TipoExecucaoTest(SimpleTestCase):
    def test_cipi_com_executor_federal_e_direta_mesmo_com_repassador(self):
        p = projeto(sistema_resp="CIPI", executores=[{"organizacao_executor": "UNIVERSIDADE FEDERAL DO PARANA"}])
        self.assertEqual(tipo_execucao(p), "direta")

    def test_cipi_com_executor_municipal_ou_estadual_e_convenio(self):
        for executor in ("MUNICIPIO DE BITURUNA", "ESTADO DO PARANA", "UNIVERSIDADE ESTADUAL DE LONDRINA", "FUNDO MUNICIPAL DE SAUDE"):
            with self.subTest(executor):
                self.assertEqual(tipo_execucao(projeto(sistema_resp="CIPI", repassadores=[], executores=[{"organizacao_executor": executor}])), "transferencia")

    def test_sistemas_de_transferencia(self):
        for sistema in ("Transferegov.br", "SISMOB", "SIMEC-MCID"):
            self.assertEqual(tipo_execucao(projeto(sistema_resp=sistema, executores=[{"organizacao_executor": "DNIT"}])), "transferencia")


class CategoriaTest(SimpleTestCase):
    def test_regras(self):
        vencida, futura = date(2024, 1, 1), date(2027, 1, 1)
        casos = [
            ("Paralisada", futura, "parada"), ("Inacabada", None, "parada"),
            ("Em execução", vencida, "atrasada"), ("Em execução", futura, "em_execucao"), ("Em execução", None, "em_execucao"),
            ("Cadastrada", vencida, "sem_inicio"), ("Cadastrada", futura, "cadastrada"),
            ("Concluída", vencida, "concluida"), ("Cancelada", vencida, "cancelada"), ("Outra", None, "outra"),
        ]
        for situacao, prazo, esperado in casos:
            with self.subTest(situacao=situacao, prazo=prazo):
                self.assertEqual(categoria(situacao, prazo, HOJE), esperado)

    def test_vence_hoje_ainda_nao_esta_atrasada(self):
        self.assertEqual(categoria("Em execução", HOJE, HOJE), "em_execucao")

    def test_dias_de_atraso(self):
        campos, _, _ = rodar(projeto(dt_final_prevista="2026-11-18"))
        self.assertEqual(campos["categoria"], "atrasada")
        self.assertEqual(campos["dias_atraso"], 10)

    def test_prazo_de_1900_nao_gera_atraso(self):
        campos, _, alertas = rodar(projeto(dt_final_prevista="1900-01-01"))
        self.assertIsNone(campos["dt_fim_prevista"])
        self.assertIsNone(campos["dias_atraso"])
        self.assertEqual(campos["categoria"], "em_execucao")
        self.assertTrue(any("Prazo final inválido" in a for a in alertas))

    def test_concluida_nao_tem_atraso(self):
        campos, _, _ = rodar(projeto(situacao="Concluída", dt_final_prevista="2020-01-01"))
        self.assertIsNone(campos["dias_atraso"])


class ValoresTest(SimpleTestCase):
    def test_soma_fontes_e_arredonda_em_centavos(self):
        p = projeto(investimentos_previstos=[{"vl_investimento_previsto": 100.105}, {"vl_investimento_previsto": 50}])
        campos, _, _ = rodar(p)
        self.assertEqual(campos["valor_previsto"], Decimal("150.10"))

    def test_percentual_fisico_mais_recente(self):
        campos, _, _ = rodar(projeto(), execucao={"percentual_execucao_fisica": 28.6, "dt_atualizacao_execucao": "2026-11-04", "dt_final_execucao": "2027-02-28T00:00:00"})
        self.assertEqual(campos["percentual_fisico"], Decimal("28.60"))
        self.assertEqual(campos["dt_atualizacao_fisico"], date(2026, 11, 4))

    def test_alerta_de_prorrogacao_na_execucao_fisica(self):
        _, _, alertas = rodar(projeto(), execucao={"percentual_execucao_fisica": 50, "dt_final_execucao": "2027-02-28T00:00:00"})
        self.assertTrue(any("prorrogação" in a for a in alertas))

    def test_obra_em_varios_municipios(self):
        p = projeto()
        campos, codigos, alertas = rodar(p, geos=[geometria(p["id_projeto_investimento"]), geometria(p["id_projeto_investimento"], 4103909, "Cambira")])
        self.assertEqual(codigos, [UMUARAMA.cod_ibge, CAMBIRA.cod_ibge])
        self.assertIs(campos["municipio"], UMUARAMA)
        self.assertTrue(any("2 municípios" in a for a in alertas))
