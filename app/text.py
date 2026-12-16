"""Comparing text that a PDF, a table and a model each write slightly differently."""

import re

_UP_TO_19 = (
    "two three four five six seven eight nine ten eleven twelve "
    "thirteen fourteen fifteen sixteen seventeen eighteen nineteen"
).split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_NUMBER_WORDS = {w: n for n, w in enumerate(_UP_TO_19, 2)} | {w: 10 * n for n, w in enumerate(_TENS, 2)}
_MEASURE = re.compile(r"(?:day|week|month|year|hour|minute|percent|rupee|lakh|crore)s?")


def plain(text: str) -> str:
    """Lower case with punctuation, line breaks and table bars reduced to single spaces.

    A dot or comma between two digits stays. Without it, "50,000" would be found inside "1,50,000", and "5" in "0.5".
    """
    return re.sub(r"(?:[^\w.,]|_|(?<!\d)[.,]|[.,](?!\d))+", " ", text).strip().lower()


def contains(text: str, quote: str) -> bool:
    """True if the quote's words appear in the text, in order and on word boundaries."""
    return f" {plain(quote)} " in f" {plain(text)} "


def numbers(text: str, *, loose: bool = False) -> set[str]:
    """The figures in a text. "3,00,000" is the same as "300000", and "thirty days" the same as "30 days".

    A number word counts only in front of a measure, because "two plans" or "ten of them" is ordinary English. With
    `loose`, every number word counts. That's for the text an answer is compared with.
    """
    found = {n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}
    words = plain(text).split()
    for i, word in enumerate(words):
        value = _NUMBER_WORDS.get(word)
        if value is None:
            continue
        after = words[i + 1 : i + 3]
        if value >= 20 and after and (unit := _NUMBER_WORDS.get(after[0], 10)) < 10:  # twenty-four
            value, after = value + unit, after[1:]
        elif value < 10 and i and _NUMBER_WORDS.get(words[i - 1], 0) >= 20:
            continue  # the "four" of twenty-four
        if loose or (after and _MEASURE.fullmatch(after[0])):
            found.add(str(value))
    return found
