"""Regras de tratamento do dado do Obrasgov.br (funções puras, sem banco).

Cada correção feita aqui deixa um alerta na obra, para que a tela e a auditoria
mostrem o que veio da fonte e o que foi ajustado. As regras saíram do teste com as
6.798 obras do PR em 28/11/2026 (ver README, seção "Regras de tratamento").
"""

import re
import unicodedata
from datetime import date
from decimal import Decimal

# Ponto em que a fonte joga obras do SIMEC-FNDE sem coordenada própria (centro de Curitiba).
PONTO_GENERICO_FNDE = (-49.27306, -25.42778)
# Caixa envolvente do Paraná, com folga.
LIMITES_PR = {"lon": (-54.70, -47.95), "lat": (-26.75, -22.45)}
# Datas anteriores a isto são preenchimento da fonte (há prazos em 1900), não prazos reais.
DATA_MINIMA_VALIDA = date(1990, 1, 1)
# Valores simbólicos (o SIMEC-FNDE informa R$ 0,01) não são valor previsto.
VALOR_MINIMO_VALIDO = Decimal("1.00")
CENTAVOS = Decimal("0.01")

RE_EXECUTOR_MUNICIPAL = re.compile(r"\b(MUNIC[IÍ]PIO|PREFEITURA|FUNDO MUNICIPAL|C[AÂ]MARA MUNICIPAL|CONS[OÓ]RCIO)\b")
RE_EXECUTOR_ESTADUAL = re.compile(r"\b(ESTADO D[OE]|GOVERNO DO ESTADO|SECRETARIA DE ESTADO|ESTADUAL|SANEPAR|COMPANHIA DE SANEAMENTO DO PARAN[AÁ]|DEPARTAMENTO DE ESTRADAS DE RODAGEM)\b")
RE_PONTO_WKT = re.compile(r"POINT\s*\(\s*(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s*\)")


def normalizar_nome(texto):
    sem_acento = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", sem_acento.lower()).strip()


def data_iso(valor):
    if not valor:
        return None
    try:
        return date.fromisoformat(str(valor)[:10])
    except ValueError:
        return None


def ponto_wkt(pins):
    """Primeiro ponto válido do campo WKT `pin`.

    Os campos `latitude`/`longitude` da fonte vêm quebrados em parte dos registros
    (ex.: longitude "25.79)"), por isso a coordenada é lida do WKT.
    """
    for pin in pins or []:
        m = RE_PONTO_WKT.search(pin.get("pin") or "")
        if m:
            return float(m[1]), float(m[2])
    return None


def dentro_do_pr(lon, lat):
    return LIMITES_PR["lon"][0] <= lon <= LIMITES_PR["lon"][1] and LIMITES_PR["lat"][0] <= lat <= LIMITES_PR["lat"][1]


def municipio_pelo_nome(nome_obra, municipios_por_nome):
    """Município citado no fim do nome da obra ("Escola X - Cambira - PR", "CMEI - Fazenda Rio Grande").

    Procura o maior trecho final do nome (até 6 palavras) que seja o nome exato de um
    município, ignorando acentos e um "PR" final. Erros de digitação ("Ponta Grrossa") não casam.
    """
    palavras = normalizar_nome(nome_obra).split()
    if palavras and palavras[-1] == "pr":
        palavras = palavras[:-1]
    for tamanho in range(min(6, len(palavras)), 0, -1):
        achado = municipios_por_nome.get(" ".join(palavras[-tamanho:]))
        if achado:
            return achado
    return None


# Sistemas que só registram transferências (convênios, fundo a fundo, PAR/FNDE).
SISTEMAS_DE_TRANSFERENCIA = {"Transferegov.br", "SISMOB", "SIMEC-FNDE", "SIMEC-MCID"}


def tipo_execucao(projeto):
    """Separa obra executada por órgão federal de obra feita por convênio ou repasse.

    - Sistemas de transferência (Transferegov, SISMOB, SIMEC-FNDE, SIMEC-MCID): convênio ou repasse.
      No SIMEC-FNDE a fonte põe o próprio FNDE como executor, mas as obras são escolas e
      creches de redes municipais e estaduais.
    - Nos demais (CIPI, SUPRA, OPUS), decide o executor: município, consórcio ou estado é
      convênio ou repasse; órgão federal (universidade, DNIT, Exército...) é execução direta.
      O repassador não decide: no CIPI ele aparece também quando o executor é federal.
    """
    if projeto.get("sistema_resp") in SISTEMAS_DE_TRANSFERENCIA:
        return "transferencia"
    executores = " | ".join((e.get("organizacao_executor") or "") for e in projeto.get("executores") or []).upper()
    if RE_EXECUTOR_MUNICIPAL.search(executores) or RE_EXECUTOR_ESTADUAL.search(executores):
        return "transferencia"
    return "direta"


def categoria(situacao, dt_fim, hoje):
    """Categoria exibida no mapa. `dt_fim` já deve ter passado pela validação de data."""
    vencida = dt_fim is not None and dt_fim < hoje
    if situacao in ("Paralisada", "Inacabada"):
        return "parada"
    if situacao == "Em execução":
        return "atrasada" if vencida else "em_execucao"
    if situacao == "Cadastrada":
        return "sem_inicio" if vencida else "cadastrada"
    if situacao == "Concluída":
        return "concluida"
    if situacao == "Cancelada":
        return "cancelada"
    return "outra"


def normalizar(projeto, geometrias, execucao, paralisacao, municipios, municipios_por_nome, hoje):
    """Converte um projeto da fonte nos campos do modelo `Obra`.

    `geometrias`: registros de /geometria do projeto. `execucao`: registro mais recente de
    /execucao-fisica (ou None). `paralisacao`: registro mais recente do histórico de
    paralisação (ou None). `municipios`: {cod_ibge: Municipio}.
    Devolve (campos, codigos_ibge, alertas).
    """
    alertas = []
    nome = (projeto.get("desc_nome") or "").strip() or f"Projeto {projeto['id_projeto_investimento']}"

    # Município: pela geometria (código IBGE); no FNDE com ponto genérico, pelo nome da obra.
    codigos = []
    for g in geometrias:
        cod = g.get("cod_ibge")
        if cod in municipios and cod not in codigos:
            codigos.append(cod)

    ponto = ponto_wkt(projeto.get("pins"))
    ponto_generico = ponto is not None and (round(ponto[0], 5), round(ponto[1], 5)) == PONTO_GENERICO_FNDE
    if ponto_generico and projeto.get("sistema_resp") == "SIMEC-FNDE":
        pelo_nome = municipio_pelo_nome(nome, municipios_por_nome)
        if pelo_nome:
            if codigos != [pelo_nome.cod_ibge]:
                alertas.append(f"Município corrigido pelo nome da obra: a fonte indica {', '.join(municipios[c].nome for c in codigos) or 'nenhum'}.")
            codigos = [pelo_nome.cod_ibge]
        else:
            alertas.append("A fonte usa um ponto genérico em Curitiba e o nome da obra não indica o município.")
            codigos = []

    if len(codigos) > 1:
        alertas.append(f"Obra em {len(codigos)} municípios.")
    principal = municipios.get(codigos[0]) if codigos else None

    # Localização exibida.
    if ponto and not ponto_generico and dentro_do_pr(*ponto):
        lon, lat = ponto
        origem = "fonte"
    elif principal:
        lon, lat = principal.lon, principal.lat
        origem = "centro_municipio"
        if not ponto:
            alertas.append("A fonte não informa coordenada; a obra aparece no centro do município.")
        elif not ponto_generico:
            alertas.append("A coordenada da fonte fica fora do Paraná; a obra aparece no centro do município.")
        else:
            alertas.append("A coordenada da fonte é genérica; a obra aparece no centro do município.")
    else:
        lon = lat = None
        origem = "sem"
        alertas.append("Sem localização confiável: a obra não aparece no mapa.")

    # Prazos.
    dt_fim = data_iso(projeto.get("dt_final_prevista"))
    if dt_fim and dt_fim < DATA_MINIMA_VALIDA:
        alertas.append(f"Prazo final inválido na fonte ({dt_fim:%d/%m/%Y}); a obra fica sem cálculo de atraso.")
        dt_fim = None
    dt_inicio = data_iso(projeto.get("dt_inicial_prevista"))
    if dt_inicio and dt_inicio < DATA_MINIMA_VALIDA:
        dt_inicio = None

    # Valor previsto.
    valor = sum((Decimal(str(i.get("vl_investimento_previsto") or 0)) for i in projeto.get("investimentos_previstos") or []), Decimal("0"))
    if valor < VALOR_MINIMO_VALIDO:
        if projeto.get("investimentos_previstos"):
            alertas.append(f"Valor previsto simbólico na fonte (R$ {valor:.2f}); tratado como não informado.")
        valor = None
    else:
        valor = valor.quantize(CENTAVOS)

    situacao = projeto.get("situacao") or ""
    cat = categoria(situacao, dt_fim, hoje)
    dias = (hoje - dt_fim).days if dt_fim and dt_fim < hoje and cat in ("parada", "atrasada", "sem_inicio") else None

    dt_fim_exec = data_iso(execucao.get("dt_final_execucao")) if execucao else None
    if cat == "atrasada" and dt_fim_exec and dt_fim_exec >= hoje:
        alertas.append(f"O prazo previsto venceu, mas a execução física informa prazo até {dt_fim_exec:%d/%m/%Y} (possível prorrogação).")

    percentual = execucao.get("percentual_execucao_fisica") if execucao else None
    eixos = projeto.get("eixos_tipos") or []

    campos = {
        "nome": nome,
        "descricao": projeto.get("desc_projeto") or "",
        "situacao_fonte": situacao,
        "categoria": cat,
        "tipo_execucao": tipo_execucao(projeto),
        "sistema_origem": projeto.get("sistema_resp") or "",
        "orgao_responsavel": (projeto.get("organizacao_resp") or "Não informado").strip(),
        "executor": " | ".join(e.get("organizacao_executor") or "" for e in projeto.get("executores") or []),
        "repassador": " | ".join(r.get("organizacao_repassador") or "" for r in projeto.get("repassadores") or []),
        "natureza": projeto.get("natureza_intervencao") or "",
        "eixo": eixos[0].get("eixo", "") if eixos else "",
        "municipio": principal,
        "lat": lat,
        "lon": lon,
        "origem_localizacao": origem,
        "valor_previsto": valor,
        "dt_inicio_prevista": dt_inicio,
        "dt_fim_prevista": dt_fim,
        "dt_fim_execucao": dt_fim_exec,
        "ano_cadastro": projeto.get("ano_cadastro"),
        "percentual_fisico": Decimal(str(percentual)).quantize(CENTAVOS) if percentual is not None else None,
        "dt_atualizacao_fisico": data_iso(execucao.get("dt_atualizacao_execucao")) if execucao else None,
        "dias_atraso": dias,
        "justificativa_paralisacao": (paralisacao or {}).get("justificativa_cancelada_paralisada") or "",
        "alertas": alertas,
    }
    return campos, codigos, alertas
