"""Leitura das tabelas dos PDFs mensais de convênios e patrocínios da Itaipu.

Formatos vistos de nov/2019 a out/2026 (levantamento de 02/12/2026):
- Convênios até out/2022: 7 colunas (Tipo, Nº do Convênio, Objeto, Prazo, Conveniado(a), Valor,
  Autorização). De nov/2022 em diante: Valor Total, Valor ITAIPU e Valor de Contrapartida, às vezes
  com a célula "De/Para" partida em duas colunas sob o mesmo cabeçalho.
- Página sem cabeçalho com uma coluna a menos (jul/2025, p. 2): realinhada pelo conteúdo.
- Patrocínios: 5 colunas. Abr–jul/2026 vêm com fonte sem mapa de caracteres: "(cid:68)" = chr(68).

Só lê: cada linha sai com o texto das células como veio (espaços normalizados). Valores são lidos
depois, por `valores.ler_valor`.
"""

import io
import itertools
import re

import pdfplumber

from obras.sync.normalizacao import normalizar_nome


class FormatoDesconhecido(Exception):
    """O PDF não tem nenhuma tabela com cabeçalho reconhecível."""


_CID = re.compile(r"\(cid:(\d+)\)")
NUMERO_LONGO = re.compile(r"\d{10}")

# (campo, prefixos do cabeçalho normalizado). A ordem importa: "valor itaipu" antes de "valor".
CAMPOS_CONVENIO = [
    ("tipo", ("tipo",)),
    ("numero", ("n do convenio", "no do convenio", "n do conv")),
    ("objeto", ("objeto",)),
    ("prazo", ("prazo",)),
    ("beneficiario", ("conveniad",)),
    ("valor_itaipu", ("valor itaipu",)),
    ("valor_contrapartida", ("valor de contrapartida", "contrapartida")),
    ("valor_total", ("valor total", "valor")),
    ("autorizacao", ("autoriza",)),
]
CAMPOS_PATROCINIO = [
    ("numero", ("numero do instrumento",)),
    ("objeto", ("objeto",)),
    ("beneficiario", ("patrocinad",)),
    ("valor", ("valor do patrocinio", "valor")),
    ("autorizacao", ("decisao",)),
]
COLUNAS_VALOR = {"valor_total": "total", "valor_itaipu": "itaipu", "valor_contrapartida": "contrapartida", "valor": "valor"}

_AUTORIZACAO = re.compile(r"\b(DET|RDE|RCA|AUT|RD)\b|n[aã]o se aplica|diretor", re.I)
_DINHEIRO = re.compile(r"R\s?\$|sem altera|n[aã]o se aplica|de\s*/?\s*para|^\s*$", re.I)


def texto(celula):
    """Célula do pdfplumber → texto numa linha só, com os (cid:N) decodificados."""
    return " ".join(_CID.sub(lambda m: chr(int(m.group(1))), celula or "").split())


def _cabecalho(linha, campos):
    """[campo por coluna] se a linha for um cabeçalho, senão None. Coluna de cabeçalho vazia
    continua o campo da coluna anterior (célula mesclada)."""
    celulas = [normalizar_nome(texto(c)) for c in linha]
    preenchidas = [c for c in celulas if c]
    if not preenchidas or "objeto" not in " ".join(preenchidas) or len(" ".join(preenchidas)) > 400:
        return None
    mapa, atual = [], None
    for c in celulas:
        if c:
            atual = next((nome for nome, prefixos in campos if any(c.startswith(p) for p in prefixos)), "?" + c)
        mapa.append(atual)
    return mapa if mapa[0] in ("tipo", "numero") else None


def _realinhar(cabecalho, linhas):
    """Para uma tabela com menos colunas que o cabeçalho: tira colunas de continuação (as que
    repetem o campo da anterior) até bater, escolhendo a combinação que melhor casa com o conteúdo."""
    n = len(linhas[0])
    continuacoes = [i for i in range(1, len(cabecalho)) if cabecalho[i] == cabecalho[i - 1]]
    sobra = len(cabecalho) - n
    if sobra <= 0 or sobra > len(continuacoes):
        return None
    melhor = None
    for tirar in itertools.combinations(continuacoes, sobra):
        candidato = [c for i, c in enumerate(cabecalho) if i not in tirar]
        nota = 0
        for linha in linhas:
            for celula, campo in zip(linha, candidato):
                v = texto(celula)
                if not v:
                    continue
                if campo == "numero":
                    nota += 1 if re.search(r"\d{10}|JD", v) else -1
                elif campo == "autorizacao":
                    nota += 1 if _AUTORIZACAO.search(v) else -1
                elif campo and campo.startswith("valor"):
                    nota += 1 if _DINHEIRO.search(v) else -1
                elif campo == "beneficiario":
                    nota += -1 if re.search(r"R\s?\$", v) else 1
        if melhor is None or nota > melhor[0]:
            melhor = (nota, candidato)
    return melhor[1]


def _registro(linha, mapa, pagina, ordem, conjunto):
    campos, valores = {}, {}
    for celula, campo in zip(linha, mapa):
        v = texto(celula)
        if campo is None or not v:
            continue
        campos[campo] = f"{campos[campo]} {v}" if campo in campos else v
    numero_bruto = campos.get("numero", "")
    numeros = NUMERO_LONGO.findall(numero_bruto)
    if conjunto == "patrocinio":
        tipo = NUMERO_LONGO.sub("", numero_bruto).strip(" /-") or "Termo de Patrocínio"
    else:
        tipo = campos.get("tipo", "")
    for campo, coluna in COLUNAS_VALOR.items():
        if campo in mapa:
            valores[coluna] = campos.get(campo, "")
    return {
        "pagina": pagina,
        "linha": ordem,
        "tipo": tipo,
        "numero": numeros[0] if numeros else numero_bruto,
        "numeros_extra": numeros[1:],
        "objeto": campos.get("objeto", ""),
        "beneficiario": campos.get("beneficiario", ""),
        "prazo": campos.get("prazo", ""),
        "autorizacao": campos.get("autorizacao", ""),
        "campos": campos,
        "colunas_valor": valores,
    }


def _linhas(pdf, campos, conjunto):
    saida, ultimo, ordem = [], None, 0
    with pdfplumber.open(io.BytesIO(pdf)) as doc:
        for pagina, pg in enumerate(doc.pages, start=1):
            for tabela in pg.extract_tables():
                dados = []
                for linha in tabela:
                    if sum(1 for c in linha if texto(c)) <= 1:
                        continue  # título ("CONVÊNIOS OUTUBRO 2026") ou linha vazia
                    mapa = _cabecalho(linha, campos)
                    if mapa:
                        ultimo = mapa
                        continue
                    dados.append(linha)
                if not dados:
                    continue
                if ultimo is None:
                    raise FormatoDesconhecido(f"Tabela sem cabeçalho na página {pagina}.")
                mapa = ultimo if len(dados[0]) == len(ultimo) else _realinhar(ultimo, dados)
                if mapa is None:
                    raise FormatoDesconhecido(f"Página {pagina}: {len(dados[0])} colunas, cabeçalho com {len(ultimo)}.")
                for linha in dados:
                    ordem += 1
                    saida.append(_registro(linha, mapa, pagina, ordem, conjunto))
    if ultimo is None:
        raise FormatoDesconhecido("Nenhuma tabela com cabeçalho reconhecível.")
    return saida


def linhas_convenios(pdf):
    return _linhas(pdf, CAMPOS_CONVENIO, "convenio")


def linhas_patrocinios(pdf):
    return _linhas(pdf, CAMPOS_PATROCINIO, "patrocinio")
