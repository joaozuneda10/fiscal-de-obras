from datetime import date

from django.test import TestCase
from django.urls import reverse

from obras.models import CasoVerificado, Municipio, Obra
from obras.sync.servico import sincronizar

from .fixtures import ClienteFalso, geometria, projeto


class TelasTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        Municipio.objects.create(cod_ibge=4128104, nome="Umuarama", nome_normalizado="umuarama", lat=-23.76, lon=-53.32)
        Municipio.objects.create(cod_ibge=4106902, nome="Curitiba", nome_normalizado="curitiba", rmc=True, lat=-25.47, lon=-49.27)
        projetos = [
            projeto("A", situacao="Paralisada"),
            projeto("B", situacao="Em execução", dt_final_prevista="2025-01-01"),
            projeto("C", situacao="Concluída"),
            projeto("D", situacao="Cadastrada", dt_final_prevista="2024-01-01", pins=[{"pin": "POINT (-49.27 -25.43)"}]),
        ]
        geos = [geometria(p["id_projeto_investimento"]) for p in projetos[:3]] + [geometria("D", 4106902, "Curitiba")]
        sincronizar(cliente=ClienteFalso(projetos, geometrias=geos), hoje=date(2026, 11, 28))

    def test_mapa_mostra_indicadores_e_so_problemas_por_padrao(self):
        r = self.client.get(reverse("obras:mapa"))
        self.assertEqual(r.status_code, 200)
        ids = {p["id"] for p in r.context["dados_mapa"]["pontos"]}
        # Padrão de 28/11/2026: só paradas e atrasadas; "sem início" continua contado no indicador.
        self.assertEqual(ids, {"A", "B"})
        self.assertEqual((r.context["ind"]["paradas"], r.context["ind"]["atrasadas"], r.context["ind"]["sem_inicio"]), (1, 1, 1))
        self.assertContains(r, "Sem início (a confirmar)")
        # Selo de confiabilidade nos indicadores: tudo vem do Obrasgov.br, informado pelo órgão, com a data da base.
        self.assertContains(r, "Obrasgov.br · informado pelo órgão · 25/11/2026", count=4)
        self.assertNotContains(r, "SAEP")
        self.assertContains(r, "Espaço para o logotipo")

    def test_filtro_rmc(self):
        r = self.client.get(reverse("obras:mapa"), {"regiao": "rmc", "categoria": "com_sem_inicio"})
        self.assertEqual({p["id"] for p in r.context["dados_mapa"]["pontos"]}, {"D"})

    def test_htmx_devolve_so_o_fragmento(self):
        r = self.client.get(reverse("obras:mapa"), {"categoria": "todas"}, headers={"HX-Request": "true"})
        self.assertNotContains(r, "<html")
        self.assertContains(r, 'id="mapa-resultados"')
        self.assertContains(r, 'hx-swap-oob="true"')
        self.assertEqual(len(r.context["dados_mapa"]["pontos"]), 4)

    def test_parametro_invalido_e_ignorado(self):
        r = self.client.get(reverse("obras:mapa"), {"municipio": "abc", "ano": "xyz"})
        self.assertEqual(r.status_code, 200)

    def test_lista_ordenada_por_atraso(self):
        r = self.client.get(reverse("obras:lista"), {"categoria": "todas"})
        self.assertEqual(r.status_code, 200)
        ids = [o.id_projeto for o in r.context["page_obj"]]
        self.assertEqual(ids[0], "D")  # maior atraso primeiro
        self.assertEqual(len(ids), 4)

    def test_lista_ordem_invalida_usa_padrao(self):
        r = self.client.get(reverse("obras:lista"), {"ordem": "dados_fonte"})
        self.assertEqual(r.context["ordering"], "-dias_atraso")

    def test_detalhe(self):
        r = self.client.get(reverse("obras:detalhe", args=["A"]))
        self.assertContains(r, "Parada")
        self.assertEqual(self.client.get(reverse("obras:detalhe", args=["nao-existe"])).status_code, 404)

    def test_sobre(self):
        r = self.client.get(reverse("obras:sobre"))
        self.assertContains(r, "Obrasgov.br")
        self.assertContains(r, "Quanto confiar em cada número")

    def test_obra_removida_da_fonte_some_das_telas(self):
        Obra.objects.filter(pk="A").update(ativa_na_fonte=False)
        r = self.client.get(reverse("obras:mapa"))
        self.assertNotIn("A", {p["id"] for p in r.context["dados_mapa"]["pontos"]})

    def test_opcoes_de_municipio_e_ano_sem_separador_de_milhar(self):
        r = self.client.get(reverse("obras:mapa"))
        self.assertContains(r, 'value="4128104"')
        self.assertNotContains(r, "4.128.104")
        self.assertContains(r, ">2023</option>")

    def test_filtro_por_municipio(self):
        r = self.client.get(reverse("obras:mapa"), {"municipio": "4106902", "categoria": "com_sem_inicio"})
        self.assertEqual({p["id"] for p in r.context["dados_mapa"]["pontos"]}, {"D"})

    def test_htmx_atualiza_os_filtros_ativos(self):
        for nome in ("obras:mapa", "obras:lista"):
            r = self.client.get(reverse(nome), {"regiao": "rmc"}, headers={"HX-Request": "true"})
            self.assertRegex(r.content.decode(), r'<span id="filtros-ativos"[^>]*hx-swap-oob="true"')
            self.assertContains(r, "Região: Grande Curitiba")

    def test_com_sem_inicio_inclui_as_tres_categorias(self):
        r = self.client.get(reverse("obras:mapa"), {"categoria": "com_sem_inicio"})
        self.assertEqual({p["id"] for p in r.context["dados_mapa"]["pontos"]}, {"A", "B", "D"})

    def test_municipio_ativo_e_legenda(self):
        r = self.client.get(reverse("obras:mapa"), {"municipio": "4106902", "categoria": "todas"})
        self.assertEqual(r.context["dados_mapa"]["municipio_ativo"], "Curitiba")
        self.assertEqual([i["c"] for i in r.context["dados_mapa"]["legenda"]], ["sem_inicio"])

    def test_mapa_traz_a_quebra_por_municipio_e_situacao(self):
        r = self.client.get(reverse("obras:mapa"), {"categoria": "todas"})
        dados = r.context["dados_mapa"]
        # Umuarama: A (parada), B (atrasada), C (concluída), todas com o mesmo valor previsto.
        umuarama = dados["municipios"]["4128104"]
        self.assertEqual(umuarama["c"], {"parada": 1, "atrasada": 1, "concluida": 1})
        self.assertEqual(umuarama["v"], {"parada": 289394, "atrasada": 289394, "concluida": 289394})
        self.assertEqual(dados["municipios"]["4106902"]["c"], {"sem_inicio": 1})
        self.assertIsNone(dados["municipio_ativo_cod"])

    def test_obra_com_dois_casos_verificados_conta_o_valor_uma_vez(self):
        # O filtro "verificado" junta com os casos: duas verificações não podem dobrar o valor.
        for dia in (1, 2):
            CasoVerificado.objects.create(obra_id="A", conferido_em=date(2026, 12, dia), conferido_por="Teste",
                                          resultado=CasoVerificado.Resultado.INCONCLUSIVO, resumo="x")
        r = self.client.get(reverse("obras:mapa"), {"verificado": "sim"})
        dados = r.context["dados_mapa"]
        self.assertEqual(dados["municipios"]["4128104"], {"c": {"parada": 1}, "v": {"parada": 289394}})
        self.assertEqual(len(dados["pontos"]), 1)
        self.assertEqual((r.context["ind"]["total"], r.context["ind"]["valor"]), (1, 289394))

    def test_mapa_marca_localizacao_aproximada(self):
        Obra.objects.filter(pk="A").update(origem_localizacao=Obra.OrigemLocalizacao.CENTRO_MUNICIPIO)
        r = self.client.get(reverse("obras:mapa"))
        pontos = {p["id"]: p for p in r.context["dados_mapa"]["pontos"]}
        self.assertEqual(pontos["A"].get("a"), 1)
        self.assertNotIn("a", pontos["B"])  # só vai no JSON quando é aproximada

    def test_ranking_com_partes_por_situacao(self):
        r = self.client.get(reverse("obras:mapa"), {"categoria": "todas"})
        primeiro = r.context["ranking"][0]
        self.assertEqual((primeiro["nome"], primeiro["n"]), ("Umuarama", 3))
        # Na ordem de gravidade, para a barra empilhada da lateral.
        self.assertEqual([p["c"] for p in primeiro["partes"]], ["parada", "atrasada", "concluida"])
        self.assertContains(r, 'data-municipio="4128104"')

    def test_municipio_ativo_manda_o_codigo(self):
        r = self.client.get(reverse("obras:mapa"), {"municipio": "4106902"})
        self.assertEqual(r.context["dados_mapa"]["municipio_ativo_cod"], 4106902)

    def test_resumo_do_balao(self):
        r = self.client.get(reverse("obras:resumo", args=["A"]))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "<html")
        self.assertContains(r, "Parada")
        self.assertContains(r, reverse("obras:detalhe", args=["A"]))
        self.assertContains(r, "Obrasgov.br · informado pelo órgão")
        self.assertEqual(self.client.get(reverse("obras:resumo", args=["nao-existe"])).status_code, 404)

    def test_htmx_anuncia_so_um_resumo(self):
        r = self.client.get(reverse("obras:mapa"), {"categoria": "todas"}, headers={"HX-Request": "true"})
        self.assertContains(r, 'id="mapa-anuncio" hx-swap-oob="innerHTML">Mostrando 4 obras com estes filtros.')
        self.assertContains(r, 'id="mapa-rodape"')

    def test_lista_pagina_mantem_os_filtros(self):
        r = self.client.get(reverse("obras:lista"), {"categoria": "todas", "por_pagina": 20, "regiao": "rmc"})
        self.assertContains(r, "Linhas por página")
        # Cabeçalho ordenável preserva os filtros e volta à página 1.
        self.assertContains(r, "regiao=rmc")
        self.assertNotContains(r, "SAEP")

    def test_telas_sem_marca_e_com_espaco_do_logotipo(self):
        for nome, args in (("obras:lista", []), ("obras:sobre", []), ("obras:detalhe", ["A"])):
            r = self.client.get(reverse(nome, args=args))
            self.assertEqual(r.status_code, 200)
            self.assertContains(r, "Espaço para o logotipo")
            self.assertNotContains(r, "saep")

    def test_filtro_usa_caixa_propria_com_select_nativo_por_baixo(self):
        r = self.client.get(reverse("obras:mapa"), {"municipio": "4106902"})
        self.assertContains(r, 'x-data="fiscalSelect"')
        # Sem JS, o select nativo continua no formulário com o valor certo.
        self.assertContains(r, '<option value="4106902" selected>Curitiba</option>', html=False)
