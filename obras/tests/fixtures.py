"""Registros no formato da API do Obrasgov.br, baseados em casos reais do PR (28/11/2026)."""

import copy


def projeto(id_projeto="1.41-1", **campos):
    base = {
        "id_projeto_investimento": id_projeto,
        "desc_nome": "Obra de teste",
        "desc_projeto": "Descrição",
        "dt_inicial_prevista": "2023-01-01",
        "dt_final_prevista": "2024-06-30",
        "ano_cadastro": 2023,
        "natureza_intervencao": "Obra",
        "situacao": "Em execução",
        "uf_principal": "PR",
        "organizacao_resp": "MINISTERIO DA ECONOMIA",
        "sistema_resp": "Transferegov.br",
        "repassadores": [{"organizacao_repassador": "MINISTÉRIO DA AGRICULTURA", "cnpj_repassador": "1"}],
        "executores": [{"organizacao_executor": "MUNICIPIO DE UMUARAMA", "cnpj_executor": "2"}],
        "investimentos_previstos": [{"vl_investimento_previsto": 289394.0, "desc_nome_fonte_recurso": "Federal"}],
        "eixos_tipos": [{"eixo": "Econômico"}],
        "pins": [{"pin": "POINT (-53.28595 -23.643)", "latitude": "-23.643", "longitude": "-53.28595"}],
    }
    base.update(campos)
    return copy.deepcopy(base)


def geometria(id_projeto, cod_ibge=4128104, municipio="Umuarama"):
    return {"id_projeto_investimento": id_projeto, "sg_uf": "PR", "no_municipio": municipio, "cod_ibge": cod_ibge}


class ClienteFalso:
    """Imita o ClienteObrasgov, sem rede."""

    def __init__(self, projetos, geometrias=(), execucoes=(), paralisacoes=(), falhar_em=None, total_informado=None):
        self.dados = {
            "projeto-investimento": list(projetos),
            "geometria": list(geometrias),
            "execucao-fisica": list(execucoes),
            "historico-situacao-cancelada-paralisada": list(paralisacoes),
        }
        self.falhar_em = falhar_em
        self.total_informado = total_informado or {}

    def data_atualizacao(self):
        return "2026-11-25T00:00:00"

    def listar(self, recurso, **filtros):
        if recurso == self.falhar_em:
            from obras.sync.cliente import ErroFonte

            raise ErroFonte(f"{recurso}: fora do ar")
        regs = self.dados[recurso]
        return list(regs), self.total_informado.get(recurso, len(regs))
