"""Bounded arithmetic for a complete, explicitly requested calculation."""

from decimal import Decimal, ROUND_HALF_EVEN, localcontext
import re


_WORDS = "ноль один два три четыре пять шесть семь восемь девять десять".split()
_WORD_NUMBERS = {word: Decimal(index) for index, word in enumerate(_WORDS)}
_NUMBER = r"(?:[-−]?[0-9]{1,10}(?:[.,][0-9]{1,6})?|" + "|".join(_WORDS) + ")"
_REQUEST = re.compile(
    rf"(?:сколько будет|посчитай) (?P<left>{_NUMBER})\s*"
    r"(?P<op>\+|[-−]|[×*]|[÷/]|плюс|минус|умножить на|(?:раз)?делить на)\s*"
    rf"(?P<right>{_NUMBER})[?!.]?"
)
_SCALE = Decimal("0.000000000001")


def _number(text):
    if text in _WORD_NUMBERS:
        return _WORD_NUMBERS[text]
    return Decimal(text.replace(",", ".").replace("−", "-"))


def answer(text):
    if len(text) > 128:
        return None
    match = _REQUEST.fullmatch(" ".join(text.lower().split()))
    if match is None:
        return None
    left, right = _number(match["left"]), _number(match["right"])
    operation = match["op"]
    approximate = False
    with localcontext() as context:
        context.prec = 48
        if operation in ("+", "плюс"):
            result = left + right
        elif operation in ("-", "−", "минус"):
            result = left - right
        elif operation in ("*", "×", "умножить на"):
            result = left * right
        else:
            if right == 0:
                return "Деление на ноль не определено."
            result = (left / right).quantize(_SCALE, rounding=ROUND_HALF_EVEN)
            approximate = result * right != left
        formatted = format(result.normalize() if result else Decimal(0), "f").replace(".", ",")
    return "Приблизительно " + formatted + "." if approximate else formatted
