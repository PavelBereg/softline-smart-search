"""Обработка поискового запроса с сохранением значимых идентификаторов."""

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal

from rapidfuzz import process
from rapidfuzz.distance import DamerauLevenshtein

WORDS = re.compile(r"[^\W_]+", re.UNICODE)
ALIASES = {
    "астра линукс": "astra linux",
    "астра linux": "astra linux",
    "макс патрол": "maxpatrol",
    "max patrol": "maxpatrol",
    "крипто про": "криптопро",
    "мдаемон": "mdaemon",
    "антивирь": "антивирус",
    "винда": "windows",
    "виндовс": "windows",
    "сервак": "сервер",
    "серваки": "сервер",
    "офис": "office",
    "клава": "клавиатура",
}
LAYOUT_FROM = "qwertyuiop[]asdfghjkl;'zxcvbnm,."
LAYOUT_TO = "йцукенгшщзхъфывапролджэячсмитьбю"
TO_RUSSIAN = str.maketrans(LAYOUT_FROM, LAYOUT_TO)
TO_LATIN = str.maketrans(LAYOUT_TO, LAYOUT_FROM)
STOP_WORDS = {
    "для", "на", "с", "в", "до", "от", "и", "по", "под", "купить", "нужен", "нужна",
    "подбери", "подберите", "посоветуйте", "посоветуй", "порекомендуй", "порекомендуйте",
    "пожалуйста", "покажи", "покажите", "найди", "найдите",
}
BUDGET = re.compile(
    r"\b(?:до|не дороже)\s+(\d+(?: \d{3})*(?:[,.]\d{1,2})?)"
    r"(?:\s*(тыс\b|тысяч\w*|млн\b|миллион\w*)\.?(?:\s*(?:руб\w*|₽)\.?)?"
    r"|\s*(?:руб\w*|₽)\.?|(?=\s*[!?.,]?\s*$))"
)
RACK_HEIGHT = re.compile(r"\b([1-9]\d?)\s*[uу]\b")
VENDORS = {
    "dell": "dell", "делл": "dell", "depo": "depo", "supermicro": "supermicro",
    "inferit": "inferit", "инферит": "inferit", "hpe": "hewlett-packard",
}
OS_WORDS = {"ос", "windows", "linux", "линукс", "альт", "винда", "os"}
DOMAIN_TERMS = STOP_WORDS | OS_WORDS | {"сервер", "серверное", "серверный", "серверная", "бп", "антивирус"}


def normalize(text):
    return " ".join(WORDS.findall(unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")))


def compact(text):
    return normalize(text).replace(" ", "")


@dataclass(frozen=True)
class Query:
    text: str
    tokens: tuple[str, ...]
    focus: tuple[str, ...]
    kind: str | None
    vendor: str | None
    max_price: int | None
    rack_height: int | None


def interpret(raw, has_word, lexicon):
    raw = unicodedata.normalize("NFKC", raw).casefold()
    budget = BUDGET.search(raw)
    max_price = None
    if budget:
        suffix = budget.group(2) or ""
        multiplier = 1_000_000 if suffix.startswith(("млн", "миллион")) else 1000 if suffix.startswith("тыс") else 1
        amount = Decimal(budget.group(1).replace(" ", "").replace(",", "."))
        max_price = min(int(amount * multiplier * 100), 2**63 - 1)
        raw = raw[:budget.start()] + " " + raw[budget.end():]
    text = normalize(raw)
    for alias, replacement in ALIASES.items():
        text = re.sub(rf"\b{re.escape(alias)}\b", replacement, text)
    words = []
    for token in text.split():
        if len(token) >= 4 and token.isalpha() and token not in DOMAIN_TERMS and token not in VENDORS and not has_word(token):
            for keyboard in (TO_RUSSIAN, TO_LATIN):
                changed = normalize(token.translate(keyboard))
                if changed and has_word(changed):
                    token = changed
                    break
            else:
                if len(token) >= 5 and not token.startswith(("сервер", "операцион", "стоечн")):
                    short = len(token) <= 7
                    candidates = lexicon.get((token[0], len(token)), ())
                    match = process.extractOne(
                        token, candidates, scorer=DamerauLevenshtein.distance, score_cutoff=1 if short else 2
                    )
                    if match and (match[1] == 1 or token[:2] == match[0][:2]):
                        token = match[0]
        words.append(token)
    tokens = tuple(w for w in words if w not in STOP_WORDS)
    text = " ".join(words)
    vendor = next((VENDORS[w] for w in tokens if w in VENDORS), None)
    focused = tuple(w for w in tokens if w not in VENDORS)
    has_server = any(w.startswith(("сервер", "стоечн")) or w in {"server", "rack"} for w in focused)
    kind = None
    ignored = set()
    if has_server:
        if "блок питания" in text or "power supply" in text or "бп" in focused:
            kind = "server_power"
            ignored.update({"блок", "бп", "питания", "power", "supply"})
        elif any(w.startswith(("шасси", "рельс", "комплектующ", "компонент", "стойк")) for w in focused):
            kind = "server_part"
        elif any(w in OS_WORDS or w.startswith("операцион") for w in focused):
            kind = "server_os"
            ignored.update({"ос", "операционная", "система"})
        elif "по" in words or "программное обеспечение" in text:
            kind = "server_software"
            ignored.update({"программное", "обеспечение"})
        elif any(w.startswith(("антивирус", "защит", "резерв", "бэкап", "почтов", "виртуальн", "облачн")) for w in focused):
            kind = None
        else:
            kind = "server"
        if kind:
            ignored.update(w for w in focused if w.startswith(("сервер", "стоечн")) or w in {"server", "rack"})
    elif "антивирус" in focused:
        kind = "antivirus"
        ignored.add("антивирус")
    height = RACK_HEIGHT.search(text) if kind == "server" else None
    if max_price is not None:
        ignored.update({"бюджет", "бюджетом", "бюджета", "пределах"})
    if height:
        ignored.update(height[0].split())
        ignored.update({"высота", "высотой", "высоты", "формат", "формата"})
    return Query(
        text, tokens, tuple(w for w in focused if w not in ignored), kind, vendor,
        max_price, int(height[1]) if height else None,
    )
