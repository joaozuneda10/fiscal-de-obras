"""Leitura das células de valor dos PDFs da Itaipu.

O texto vem sujo (espaços no meio dos números, "De X Para Y" na mesma célula, vírgula no lugar de
ponto, dólar, várias conveniadas numa célula). Regra: só vira número o que tem uma leitura única.
Qualquer dígito que sobre fora de um valor bem formado torna a célula ambígua, e ambígua fica sem
número (o texto bruto continua guardado na publicação).
"""

import re
from decimal import Decimal
from typing import NamedTuple

from obras.sync.normalizacao import normalizar_nome


class Valor(NamedTuple):
    status: str  # valor | de_para | sem_valor | vazio | ambiguo
    valor: Decimal | None
    de: Decimal | None
    para: Decimal | None


_ESPACO_NO_NUMERO = re.compile(r"(?<=[\d.,])\s+(?=[\d.,])")
# 1.234.567,89 ou 1234567,89; não pode estar colado a outro dígito ou separador seguido de dígito.
_VALOR = re.compile(r"(?<![\d.,])(?:\d{1,3}(?:\.\d{3})+|\d+),\d{2}(?![\d]|[.,]\d)")
_DE_PARTIDO = re.compile(r"\bD\s+e\b")  # "D e/Para" (espaço espúrio do PDF)
_NEGATIVO = re.compile(r"-\s*(?:R\s*[$S]\s*)?\d", re.I)  # sinal de menos: nunca vira valor positivo
_DOLAR = re.compile(r"U\s*S?\s*\$|d[oó]lar", re.I)
VAZIO = Valor("vazio", None, None, None)
SEM_VALOR = Valor("sem_valor", None, None, None)
AMBIGUO = Valor("ambiguo", None, None, None)
PALAVRAS_ACEITAS = {"r", "rs", "de", "para", "sem", "alteracao", "valor", "do", "convenio"}


def _decimal(texto):
    return Decimal(texto.replace(".", "").replace(",", "."))


def ler_valor(texto):
    bruto = " ".join(str(texto or "").split())
    if not bruto:
        return VAZIO
    if not re.search(r"\d", bruto):
        return SEM_VALOR
    if _DOLAR.search(bruto) or _NEGATIVO.search(bruto):
        return AMBIGUO
    limpo = _ESPACO_NO_NUMERO.sub("", _DE_PARTIDO.sub("De", bruto))
    achados = list(_VALOR.finditer(limpo))
    resto = _VALOR.sub(" ", limpo)
    if not achados or re.search(r"\d", resto):
        return AMBIGUO
    palavras = normalizar_nome(resto.replace("$", " ")).split()
    # Fora os valores, a célula só pode ter "R$" (ou "RS"), "De", "Para" e "sem alteração".
    if set(palavras) - PALAVRAS_ACEITAS:
        return AMBIGUO
    numeros = [_decimal(m.group()) for m in achados]
    tem_de, tem_para = "de" in palavras, "para" in palavras
    if not tem_de and not tem_para and len(numeros) == 1:
        return Valor("valor", numeros[0], None, None)
    if tem_para and len(numeros) == 2 and tem_de:
        de_pos = normalizar_nome(limpo).find("de ")
        para_pos = normalizar_nome(limpo).find("para")
        if de_pos < para_pos:
            return Valor("de_para", numeros[1], numeros[0], numeros[1])
    if tem_para and not tem_de and len(numeros) == 1:
        return Valor("de_para", numeros[0], None, numeros[0])
    return AMBIGUO


# "JUF R$ 60.000,00": letras da coluna vizinha (patrocinada) vazadas antes do valor, no PDF de patrocínios.
_VAZADO = re.compile(r"^[A-ZÀ-Ü/. ]{1,6}\s*(R\s*\$\s*[\d.,\s]+)$")


def ler_valor_patrocinio(texto):
    """(Valor, descartou_letras). Como ler_valor; se a célula for ambígua só por até 6 letras antes
    de um "R$ valor" limpo, lê o valor e avisa."""
    v = ler_valor(texto)
    if v.status != "ambiguo":
        return v, False
    m = _VAZADO.match(" ".join(str(texto or "").split()))
    if m:
        limpo = ler_valor(m.group(1))
        if limpo.status == "valor":
            return limpo, True
    return v, False
