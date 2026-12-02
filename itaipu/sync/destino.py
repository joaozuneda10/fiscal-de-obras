"""Para onde vai o dinheiro de um convênio ou patrocínio, a partir do texto do PDF.

Os PDFs da Itaipu não trazem município nem CNPJ. O destino sai do nome do beneficiário e do
objeto, sempre com a evidência (onde, trecho, regra), na ordem abaixo; a primeira que decidir vale:

1. Beneficiário é prefeitura ("Município de X", "Prefeitura Municipal de X"): X, se for do PR
   (aceita erro de grafia leve); nome que só lembra um do PR fica sem local; senão, fora do Paraná.
2. O texto cita outro estado, obra da COP 30 ou "município de X" com X fora do PR: fora do Paraná.
2b. Tabela de entidades (cadastro manual no admin), se a entidade está no nome do beneficiário
    e ele não é uma lista de entidades (com "+" ou "/").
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
# A sigla só casa no texto de `_com_separador`, que mantém "-" e "/" ("Cascavel - CE", "Cascavel/CE"):
# usado na prefeitura. No resto do texto só o nome do estado conta ("UTFPR/PB" é Pato Branco).
_OUTRO_ESTADO = re.compile(rf"\b(?:{OUTROS_ESTADOS})\b|(?:\s*-\s*|/)(?:{SIGLAS})\b")
# A COP 30 foi em Belém (PA): obra "para a COP 30" é fora do Paraná.
_COP30 = re.compile(r"\bcop\s*30\b")
_PREFEITURA = re.compile(r"^\W*(?:municipio|prefeitura municipal|prefeitura)\s+(?:de|do|da|dos|das)\s+([a-z ]+)")
_MUNICIPIO_DE = re.compile(r"\bmunicipio\s+(?:de|do|da|dos|das)\s+([a-z ]+)")
_ESTADO_PR = re.compile(
    r"\b(estado do parana|governo do parana|governo do estado|secretaria de estado|secretaria estadual|"
    r"departamento de estradas de rodagem|der|sesp|sanepar|copel|instituto agua e terra|iat|seil)\b"
)
GRAFIA_MINIMA = 0.9
PARECIDO_MINIMO = 0.75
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


def _com_separador(texto):
    """Como `normalizar`, mas mantém "-" e "/" (separam a sigla do estado), na mesma posição."""
    return "".join(ch if ch in "-/" else n for ch, n in zip(texto or "", normalizar(texto)))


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

    def prefeitura(self, norm, original, ini):
        """Município logo depois de "Município de", a partir da posição `ini` (a mesma no texto
        normalizado e no original). Devolve (cod, como): como = "exato", "aproximado" (erro de
        grafia: mesmo nº de palavras e quase igual), "parecido" (lembra um nome do PR mas não dá para
        afirmar) ou None (não é município do PR)."""
        exatos = []
        for nome, cod, rx in self.padroes:
            m = rx.match(norm, ini)
            if not m:
                continue
            resto = original[m.end() :].lstrip()
            # "Palmeira das Missões" e "Santa Helena de Goiás" não são do PR: o nome não pode seguir
            # com "de/do/da…". "Cascavel - Secretaria…" e "Foz do Iguaçu e região" valem.
            if not re.match(r"(de|do|da|dos|das)\b", resto, re.I):
                exatos.append((m.end() - m.start(), cod))
        if exatos:
            return max(exatos)[1], "exato"
        trecho = re.split(r"[.\-/(),;:]", original[ini:], maxsplit=1)[0]
        nome = re.sub(r"\s+(pr|parana)$", "", _compacto(normalizar(trecho)))
        if not nome:
            return None, None
        melhor = max(((difflib.SequenceMatcher(None, nome, n).ratio(), n) for n in self.municipios), default=(0, ""))
        if melhor[0] >= GRAFIA_MINIMA and len(melhor[1].split()) == len(nome.split()):
            return self.municipios[melhor[1]], "aproximado"
        juntos = {nome.replace(" ", ""), normalizar(trecho).replace(" ", "")}
        mesmo = [n for n in self.municipios if n.replace(" ", "") in juntos]  # "TR~ES BARRAS DO PARANÁ"
        if len(mesmo) == 1:
            return self.municipios[mesmo[0]], "aproximado"
        # Nome cortado pela coluna do PDF ("SANTA TEREZINHA - PR", "TRÊS BARRAS DO PA"): vale se só um
        # nome do PR começa assim e o corte caiu no meio de uma palavra ou o texto diz que é do PR.
        comeca = [n for n in self.municipios if n.startswith(nome) and n != nome]
        if len(comeca) == 1 and len(nome) >= 5:
            no_meio = not comeca[0].startswith(nome + " ")
            if no_meio or _MARCA_PR.search(norm[ini:]):
                return self.municipios[comeca[0]], "cortado"
        # Nome maior que contém um do PR inteiro ("Nova Alvorada do Sul", "Palmeira das Missões",
        # "Santa Helena de Goiás") é outro município, de fora.
        if any(n != nome and re.search(rf"(?<![a-z]){re.escape(n)}(?![a-z])", nome) for n in self.municipios):
            return None, None
        if melhor[0] >= PARECIDO_MINIMO or any(n.startswith(nome + " ") for n in self.municipios):
            return None, "parecido"
        return None, None


_cache = {}
# Lista de entidades: "+" ou "/" entre nomes. "FPTI/BR" é sigla, não lista.
_LISTA = re.compile(r"\+|/(?!\s*br\b)", re.I)


def _entidade(beneficiario, nb, entidades):
    if _LISTA.search(beneficiario):
        return None
    nb_c = _compacto(nb)
    casos = [k for k in entidades if re.search(rf"(?<![a-z0-9]){re.escape(k)}(?![a-z0-9])", nb_c)]
    if not casos:
        return None
    destino, cod = entidades[max(casos, key=len)]
    return Local(destino, cod, "conveniado", " ".join(beneficiario.split())[:200], "tabela de entidades")


def _indice(municipios):
    chave = id(municipios)
    if chave not in _cache or _cache[chave].original is not municipios:
        _cache.clear()
        _cache[chave] = _Indice(municipios)
    return _cache[chave]


def municipios_citados(texto, municipios):
    """{cod_ibge} dos municípios do PR citados no texto (mesmas regras de `classificar`)."""
    return {a[3] for a in _indice(municipios).achar(normalizar(texto))}


def entidade_citada(texto, entidades):
    """Nome normalizado da entidade da tabela citada no texto (a mais longa), ou None."""
    nb_c = _compacto(normalizar(texto))
    casos = [k for k in entidades if re.search(rf"(?<![a-z0-9]){re.escape(k)}(?![a-z0-9])", nb_c)]
    return max(casos, key=len) if casos else None


def classificar(beneficiario, objeto, municipios, entidades):
    """`municipios`: {nome normalizado: cod_ibge} do PR. `entidades`: {nome normalizado:
    (destino, cod_ibge)} da tabela manual."""
    indice = _indice(municipios)
    beneficiario, objeto = beneficiario or "", objeto or ""
    nb, no = normalizar(beneficiario), normalizar(objeto)

    # 1. Prefeitura.
    m = _PREFEITURA.match(nb)
    if m:
        cod, como = indice.prefeitura(nb, beneficiario, m.start(1))
        trecho = _trecho(beneficiario, m.start(1), m.end(1))
        # Estado explícito vem antes de tudo: "Rio Negrinho - SC", "Gauíra - CE" nunca viram PR.
        if _OUTRO_ESTADO.search(_com_separador(beneficiario)):
            return Local("fora_pr", None, "conveniado", trecho, "prefeitura de município que não é do PR")
        if cod:
            regra = {"aproximado": "prefeitura (nome aproximado)", "cortado": "prefeitura (nome cortado no PDF)"}.get(como, "prefeitura")
            return Local("municipio_pr", cod, "conveniado", trecho, regra)
        if como == "parecido" or (not cod and _MARCA_PR.search(nb[m.start(1) :])):
            # Quem conferiu pode cadastrar o nome na tabela de entidades ("MUNICÍPIO DE GAUÍRA" → Guaíra).
            return _entidade(beneficiario, nb, entidades) or Local(
                "sem_local", None, "conveniado", trecho, "prefeitura com nome não reconhecido: conferir"
            )
        return Local("fora_pr", None, "conveniado", trecho, "prefeitura de município que não é do PR")

    # 2. Outro estado, obra da COP 30 ou "município de X" fora do PR.
    for onde, original, norm in (("conveniado", beneficiario, nb), ("objeto", objeto, no)):
        m = _COP30.search(norm)
        if m:
            return Local("fora_pr", None, onde, _trecho(original, m.start(), m.end()), "obra para a COP 30 (Belém, PA)")
        m = _OUTRO_ESTADO.search(norm)
        # "Ponte entre os estados do Paraná e do Mato Grosso do Sul" não é fora do Paraná.
        if m and not _MARCA_PR.search(norm):
            return Local("fora_pr", None, onde, _trecho(original, m.start(), m.end()), "cita outro estado")
        for m in _MUNICIPIO_DE.finditer(norm):
            if _MARCA_PR.search(norm[m.start(1) : m.end(1) + 30]):
                continue
            cod, como = indice.prefeitura(norm, original, m.start(1))
            if cod is None and como is None:
                return Local("fora_pr", None, onde, _trecho(original, m.start(), m.end()), "cita município que não é do PR")

    # 2b. Tabela de entidades (admin): a entidade aparece no nome do beneficiário, que não pode ser
    # uma lista de entidades ("FPTI + SANEPAR", "BELÉM / FADESP / FPTI").
    local = _entidade(beneficiario, nb, entidades)
    if local:
        return local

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
