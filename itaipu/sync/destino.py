"""Para onde vai o dinheiro de um convênio ou patrocínio, a partir do texto do PDF.

Os PDFs da Itaipu não trazem município nem CNPJ. O destino sai do nome do beneficiário e do
objeto, sempre com a evidência (onde, trecho, regra), na ordem abaixo; a primeira que decidir vale:

0. Tabela de entidades (cadastro manual no admin): vence tudo.
1. Beneficiário é prefeitura ("Município de X", "Prefeitura Municipal de X"): X, se for do PR
   (aceita grafia aproximada); se não for, fora do Paraná.
2. O texto cita outro estado ou "município de X" com X fora do PR: fora do Paraná.
3. Beneficiário é o Estado do PR, secretaria de estado ou órgão estadual: Estado do Paraná (com o
   município, se o objeto citar um só).
4. Exatamente um município do PR no beneficiário; depois, no objeto.
5. Mais de um ou nenhum: sem local identificado.

Nomes ambíguos (Palmas, Araucária, Rondon…) só contam como "Município de X" ou "X - PR". Nome
contido em outro maior que também casou é descartado (Santa Terezinha de Itaipu não gera "Itaipu").
"""

import difflib
import re
import unicodedata
from typing import NamedTuple


class Local(NamedTuple):
    destino: str
    cod_ibge: int | None
    onde: str  # conveniado | objeto | ""
    trecho: str
    regra: str


AMBIGUOS = {
    "rondon", "nossa senhora das gracas", "ivai", "sertaneja", "fenix", "planalto", "araucaria", "sao joao",
    "floresta", "palmas", "colorado", "perola", "bom sucesso", "boa esperanca", "nova esperanca", "esperanca nova",
    "florida", "itambe", "saudade do iguacu", "cruzeiro do sul", "bandeirantes", "sao jose", "alvorada do sul",
    "sao pedro do parana", "nova america da colina", "campina da lagoa", "agua boa",
}
OUTROS_ESTADOS = (
    r"acre|alagoas|amapa|amazonas|bahia|ceara|distrito federal|espirito santo|goias|maranhao|mato grosso(?: do sul)?|"
    r"minas gerais|paraiba|pernambuco|piaui|rio de janeiro|rio grande do norte|rio grande do sul|rondonia|roraima|"
    r"santa catarina|sao paulo|sergipe|tocantins|estado do para|docas do para"
)
SIGLAS = r"ac|al|ap|am|ba|ce|df|es|go|ma|mt|ms|mg|pa|pb|pe|pi|rj|rn|rs|ro|rr|sc|sp|se|to"
_OUTRO_ESTADO = re.compile(rf"\b(?:{OUTROS_ESTADOS})\b|(?:\s-\s*|/)(?:{SIGLAS})\b")
# A COP 30 foi em Belém (PA): obra "para a COP 30" é fora do Paraná.
_COP30 = re.compile(r"\bcop\s*30\b")
_PREFEITURA = re.compile(r"^\W*(?:municipio|prefeitura municipal|prefeitura)\s+(?:de|do|da|dos|das)\s+([a-z ]+)")
_MUNICIPIO_DE = re.compile(r"\bmunicipio\s+(?:de|do|da|dos|das)\s+([a-z ]+)")
_ESTADO_PR = re.compile(
    r"\b(estado do parana|governo do parana|governo do estado|secretaria de estado|secretaria estadual|"
    r"departamento de estradas de rodagem|der|sesp|sanepar|copel|instituto agua e terra|iat|seil)\b"
)
GRAFIA_MINIMA = 0.8
_MARCA_PR = re.compile(r"\b(pr|parana)\b")
TRECHO = 70


def normalizar(texto):
    """Minúsculas sem acento, com cada caractere no mesmo lugar do original (para recortar o
    trecho do texto original pela posição achada no normalizado)."""
    saida = []
    for ch in texto or "":
        base = unicodedata.normalize("NFKD", ch)[:1].lower()
        saida.append(base if base.isascii() and base.isalnum() else " ")
    return "".join(saida)


def _compacto(t):
    """Espaços simples e "D'Oeste" (que vira "d oeste") como "do oeste"."""
    return re.sub(r"\bd oeste\b", "do oeste", " ".join(t.split()))


def _trecho(original, ini, fim):
    a, b = max(0, ini - TRECHO), min(len(original), fim + TRECHO)
    return ("…" if a else "") + " ".join(original[a:b].split()) + ("…" if b < len(original) else "")


def _padrao(nome):
    corpo = r"\s+".join(map(re.escape, nome.split())).replace(r"do\s+oeste", r"do?\s+oeste")
    return re.compile(r"(?<![a-z0-9])" + corpo + r"(?![a-z0-9])")


class _Indice:
    def __init__(self, municipios):
        self.original = municipios
        self.municipios = {_compacto(nome): cod for nome, cod in municipios.items()}
        self.padroes = [(nome, cod, _padrao(nome)) for nome, cod in self.municipios.items()]

    def achar(self, norm):
        """[(ini, fim, nome, cod)] dos municípios do PR no texto normalizado."""
        achados = []
        for nome, cod, rx in self.padroes:
            for m in rx.finditer(norm):
                if nome in AMBIGUOS and not self._contexto_claro(norm, m):
                    continue
                achados.append((m.start(), m.end(), nome, cod))
        return [a for a in achados if not any(o is not a and o[0] <= a[0] and a[1] <= o[1] and o[1] - o[0] > a[1] - a[0] for o in achados)]

    @staticmethod
    def _contexto_claro(norm, m):
        antes = _compacto(norm[: m.start()])
        depois = norm[m.end() :]
        return bool(re.search(r"(municipio|prefeitura|cidade)( municipal)? (de|do|da)$", antes) or re.match(r"\s*(-\s*)?(pr|parana)\b", depois))

    def prefeitura(self, nome):
        """(cod, aproximado) da prefeitura pelo nome logo depois de "Município de"."""
        nome = re.sub(r"\s+(pr|parana)$", "", _compacto(nome))
        candidatos = [n for n in self.municipios if nome == n or nome.startswith(n + " ")]
        if candidatos:
            n = max(candidatos, key=len)
            return self.municipios[n], False
        prefixo = [n for n in self.municipios if n.startswith(nome + " ")]
        if len(prefixo) == 1:  # "Ouro Verde" → "Ouro Verde do Oeste"
            return self.municipios[prefixo[0]], True
        palavras = nome.split()
        melhor = None
        for n in self.municipios:
            alvo = " ".join(palavras[: len(n.split())])
            r = max(difflib.SequenceMatcher(None, alvo, n).ratio(), difflib.SequenceMatcher(None, nome, n).ratio())
            if r >= GRAFIA_MINIMA and (melhor is None or r > melhor[0]):
                melhor = (r, n)
        return (self.municipios[melhor[1]], True) if melhor else (None, False)


_cache = {}


def classificar(beneficiario, objeto, municipios, entidades):
    """`municipios`: {nome normalizado: cod_ibge} do PR. `entidades`: {nome normalizado:
    (destino, cod_ibge)} da tabela manual."""
    chave = id(municipios)
    if chave not in _cache or _cache[chave].original is not municipios:
        _cache.clear()
        _cache[chave] = _Indice(municipios)
    indice = _cache[chave]
    beneficiario, objeto = beneficiario or "", objeto or ""
    nb, no = normalizar(beneficiario), normalizar(objeto)

    # 0. Tabela de entidades (o nome mais longo que aparecer no beneficiário).
    nb_c = _compacto(nb)
    casos = [k for k in entidades if re.search(rf"(?<![a-z0-9]){re.escape(k)}(?![a-z0-9])", nb_c)]
    if casos:
        k = max(casos, key=len)
        destino, cod = entidades[k]
        return Local(destino, cod, "conveniado", " ".join(beneficiario.split())[:200], "tabela de entidades")

    # 1. Prefeitura.
    m = _PREFEITURA.match(nb)
    if m:
        cod, aproximado = indice.prefeitura(m.group(1))
        trecho = _trecho(beneficiario, m.start(1), m.end(1))
        if cod and not _OUTRO_ESTADO.search(nb):
            return Local("municipio_pr", cod, "conveniado", trecho, "prefeitura (nome aproximado)" if aproximado else "prefeitura")
        if not cod and _MARCA_PR.search(nb[m.start(1) :]):
            return Local("sem_local", None, "conveniado", trecho, "prefeitura do PR com nome não reconhecido")
        return Local("fora_pr", None, "conveniado", trecho, "prefeitura de município que não é do PR")

    # 2. Outro estado, ou "município de X" fora do PR.
    for onde, original, norm in (("conveniado", beneficiario, nb), ("objeto", objeto, no)):
        m = _COP30.search(norm)
        if m:
            return Local("fora_pr", None, onde, _trecho(original, m.start(), m.end()), "obra para a COP 30 (Belém, PA)")
        m = _OUTRO_ESTADO.search(norm)
        # "Ponte entre os estados do Paraná e do Mato Grosso do Sul" não é fora do Paraná.
        if m and not (_MARCA_PR.search(norm) or indice.achar(norm)):
            return Local("fora_pr", None, onde, _trecho(original, m.start(), m.end()), "cita outro estado")
        for m in _MUNICIPIO_DE.finditer(norm):
            if _MARCA_PR.search(norm[m.start(1) : m.end(1) + 30]):
                continue
            if indice.prefeitura(m.group(1))[0] is None:
                return Local("fora_pr", None, onde, _trecho(original, m.start(), m.end()), "cita município que não é do PR")

    no_objeto = indice.achar(no)

    # 3. Estado do Paraná.
    m = _ESTADO_PR.search(nb)
    if m:
        cods = {a[3] for a in no_objeto}
        if len(cods) == 1:
            a = no_objeto[0]
            return Local("estado_pr", a[3], "objeto", _trecho(objeto, a[0], a[1]), "órgão estadual, município no objeto")
        return Local("estado_pr", None, "conveniado", _trecho(beneficiario, m.start(), m.end()), "órgão estadual")

    # 4. Município pelo nome.
    for onde, original, achados in (("conveniado", beneficiario, indice.achar(nb)), ("objeto", objeto, no_objeto)):
        cods = {a[3] for a in achados}
        if len(cods) == 1:
            a = achados[0]
            return Local("municipio_pr", a[3], onde, _trecho(original, a[0], a[1]), f"nome no {onde}")
        if len(cods) > 1:
            return Local("sem_local", None, onde, _trecho(original, achados[0][0], achados[-1][1]), "mais de um município")
    return Local("sem_local", None, "", "", "nenhum município no texto")
