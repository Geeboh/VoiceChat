"""Conservative, opt-in English rendering for a small, explicit speech corpus.

Supported corpus: valid YYYY-MM-DD dates; whitespace-separated quantities
using mg, g, kg, mm, cm, m, km, ms, s, Hz, kHz, MB, or GB; the exact
uppercase acronyms API, CPU, GPU, HTTP, HTTPS, JSON, LLM, RAM, STT, TTS,
URL, and USB; and the technical names OpenAI, PyTorch, and NumPy. Unknown
spellings, ambiguous dates, identifiers, paths, URLs, and inline code stay
unchanged. This is not a general text normalizer.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation


_MAX_TEXT = 4000
_MONTHS = ("January", "February", "March", "April", "May", "June",
           "July", "August", "September", "October", "November", "December")
_ACRONYMS = {
    "API": "A P I", "CPU": "C P U", "GPU": "G P U", "HTTP": "H T T P",
    "HTTPS": "H T T P S", "JSON": "J S O N", "LLM": "L L M", "RAM": "R A M",
    "STT": "S T T", "TTS": "T T S", "URL": "U R L", "USB": "U S B",
}
_TECHNICAL_NAMES = {"OpenAI": "Open A I", "PyTorch": "Pie torch", "NumPy": "Num pie"}
_UNITS = {
    "mg": ("milligram", "milligrams"), "g": ("gram", "grams"),
    "kg": ("kilogram", "kilograms"), "mm": ("millimeter", "millimeters"),
    "cm": ("centimeter", "centimeters"), "m": ("meter", "meters"),
    "km": ("kilometer", "kilometers"), "ms": ("millisecond", "milliseconds"),
    "s": ("second", "seconds"), "Hz": ("hertz", "hertz"),
    "kHz": ("kilohertz", "kilohertz"), "MB": ("megabyte", "megabytes"),
    "GB": ("gigabyte", "gigabytes"),
}
_PROTECTED = re.compile(
    r"```[\s\S]*?```|`[^`\r\n]*`|(?:https?://|www\.)[^\s<>]+|"
    r"\b[\w.-]+/[\w./-]+|\b[\w-]+\.[A-Za-z0-9]{1,8}\b|"
    r"\b[A-Za-z0-9]+_[A-Za-z0-9_]+\b|"
    r"\b(?=[A-Za-z0-9-]*[A-Za-z])[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+\b|"
    r"\b[A-Za-z_]\w*\([^()\r\n]*\)"
)
_CODE_LINE = re.compile(
    r"^\s*(?:def|class|import|from|return|const|let|var)\b|"
    r"(?:=>|==|!=|:=|&&|\|\||[{}])|\w+\s*=\s*\S|"
    r"\w+\s*[+*<>]\s*\w+",
    re.MULTILINE,
)
_DATE = re.compile(r"(?<![\w./-])(\d{4})-(\d{2})-(\d{2})(?![\w./-])")
_QUANTITY = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s+(mg|g|kg|mm|cm|m|km|ms|s|Hz|kHz|MB|GB)(?!\w)")
_WORD = re.compile(r"(?<!\w)([A-Za-z]+)(?!\w)")


def _english(language: str) -> bool:
    value = language.strip().casefold()
    return value == "english" or value == "en" or value.startswith("en-")


def _date(match: re.Match) -> str:
    try:
        parsed = date.fromisoformat(match.group(0))
    except ValueError:
        return match.group(0)
    return f"{_MONTHS[parsed.month - 1]} {parsed.day}, {parsed.year}"


def _quantity(match: re.Match) -> str:
    number, unit = match.groups()
    singular, plural = _UNITS[unit]
    try:
        one = Decimal(number) == 1
    except InvalidOperation:
        one = False
    return f"{number} {singular if one else plural}"


def _render_segment(text: str) -> str:
    text = _DATE.sub(_date, text)
    text = _QUANTITY.sub(_quantity, text)

    def replace_word(match: re.Match) -> str:
        word = match.group(1)
        return _ACRONYMS.get(word, _TECHNICAL_NAMES.get(word, word))

    return _WORD.sub(replace_word, text)


def render_spoken_text(text: str, language: str) -> str:
    """Render safe corpus entries for English speech without mutating source text."""
    if (not isinstance(text, str) or not isinstance(language, str)
            or not _english(language) or len(text) > _MAX_TEXT):
        return text
    if _CODE_LINE.search(text):
        return text

    output = []
    cursor = 0
    for protected in _PROTECTED.finditer(text):
        output.append(_render_segment(text[cursor:protected.start()]))
        output.append(protected.group(0))
        cursor = protected.end()
    output.append(_render_segment(text[cursor:]))

    return "".join(output)
