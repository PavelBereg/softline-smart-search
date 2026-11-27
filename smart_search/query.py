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
    "винду": "windows",
    "винды": "windows",
    "виндовс": "windows",
    "сервак": "сервер",
    "серваки": "сервер",
    "офис": "office",
    "клава": "клавиатура",
    "клаву": "клавиатура",
    "ноут": "ноутбук",
    "ноуты": "ноутбук",
    "ноутбуки": "ноутбук",
    "переносной компьютер": "ноутбук",
    "моник": "монитор",
    "моники": "монитор",
    "мониторы": "монитор",
    "мышка": "мышь",
    "мышку": "мышь",
    "видюха": "видеокарта",
    "видюху": "видеокарта",
    "оперативка": "оперативная память",
    "озу": "оперативная память",
    "хард": "жесткий диск",
    "винчестер": "жесткий диск",
    "ссд": "ssd",
    "сетевуха": "сетевая карта",
    "бесперебойник": "ибп",
    "виртуалка": "виртуализация",
    "виртуалки": "виртуализация",
    "виртуальные машины": "виртуализация",
    "удаленка": "удаленный доступ",
    "удаленку": "удаленный доступ",
    "вкс": "видеоконференции",
    "созвон": "видеоконференции",
    "созвоны": "видеоконференции",
    "железо": "оборудование",
    "делл": "dell",
    "инферит": "inferit",
}
ALIAS_PATTERN = re.compile(r"\b(?:" + "|".join(map(re.escape, sorted(ALIASES, key=len, reverse=True))) + r")\b")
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
RACK_INSTALLATION = re.compile(r"\bв (?:серверную )?стойку\b")
VENDORS = {
    "dell": "dell", "делл": "dell", "depo": "depo", "supermicro": "supermicro",
    "inferit": "inferit", "инферит": "inferit", "hpe": "hewlett-packard",
}
OS_WORDS = {"ос", "windows", "linux", "линукс", "альт", "винда", "os"}
CATALOG_TERMS = {token for value in ALIASES.values() for token in value.split()}
DOMAIN_TERMS = STOP_WORDS | OS_WORDS | CATALOG_TERMS | {
    "сервер", "серверное", "серверный", "серверная", "бп", "стойку", "серверную",
}


def normalize(text):
    return " ".join(WORDS.findall(unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")))


def compact(text):
    return normalize(text).replace(" ", "")


def expand_aliases(text):
    return ALIAS_PATTERN.sub(lambda match: ALIASES[match[0]], text)


def correct_word(token, has_word, lexicon):
    if len(token) < 4 or not token.isalpha() or token in DOMAIN_TERMS or token in VENDORS or has_word(token):
        return token
    for keyboard in (TO_RUSSIAN, TO_LATIN):
        changed = normalize(token.translate(keyboard))
        if changed and (changed in ALIASES or changed in CATALOG_TERMS or has_word(changed)):
            return changed
    if token.startswith(("сервер", "операцион", "стоечн")):
        return token
    candidates = lexicon.get((token[0], len(token)), ())
    if len(token) >= 5:
        match = process.extractOne(token, candidates, scorer=DamerauLevenshtein.distance,
                                   score_cutoff=1 if len(token) <= 7 else 2)
        if match and (match[1] == 1 or token[:2] == match[0][:2]):
            return match[0]
    close = [word for word in CATALOG_TERMS if DamerauLevenshtein.distance(token, word, score_cutoff=1) <= 1]
    if len(close) == 1:
        return close[0]
    if not close and len(token) >= 7:
        close = [word for word in CATALOG_TERMS if word[0] == token[0]
                 and DamerauLevenshtein.distance(token, word, score_cutoff=2) <= 2]
        if len(close) == 1:
            return close[0]
    return token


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
    expanded = expand_aliases(normalize(raw))
    text = expand_aliases(" ".join(correct_word(word, has_word, lexicon) for word in expanded.split()))
    # Монтаж в стойку описывает сервер, который ищут. Сама стойка — отдельный товар.
    if re.search(r"\b(?:сервер(?:ы|а)?|server)\b", text):
        text = RACK_INSTALLATION.sub(" ", text)
    words = text.split()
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
    elif "удаленный доступ" in text:
        kind = "remote_access"
        ignored.update({"удаленный", "доступ"})
    elif "видеоконференции" in focused:
        kind = "online_meetings"
        ignored.add("видеоконференции")
    elif focused == ("оборудование",):
        kind = "hardware"
        ignored.add("оборудование")
    elif focused[:1] == ("windows",) and (len(focused) == 1 or focused[1].isdigit()):
        kind = "os"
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
