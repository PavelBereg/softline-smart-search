"""Сборка локального индекса из YML-снимка Softline."""

import gzip
import re
import sqlite3
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import astuple, dataclass
from decimal import Decimal, InvalidOperation
from html import unescape
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from .query import compact, normalize

ROOT = Path(__file__).resolve().parents[1]
FEED = ROOT / "data/raw/Mindbox.yml.gz.xml"
DATABASE = ROOT / "data/index/catalog.sqlite3"
MODELS = ROOT / "data/models"

SCHEMA = """
CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE offers (
    id TEXT PRIMARY KEY, card_id INTEGER NOT NULL, title TEXT NOT NULL,
    vendor_code TEXT NOT NULL, code TEXT NOT NULL, url TEXT NOT NULL,
    price INTEGER, old_price INTEGER, currency TEXT NOT NULL,
    description TEXT NOT NULL, rack_height INTEGER, preferred INTEGER NOT NULL,
    available INTEGER NOT NULL, image_url TEXT NOT NULL
);
CREATE INDEX by_card ON offers (card_id, available, preferred DESC, price, id);
CREATE INDEX by_code ON offers (code, available);
CREATE TABLE cards (
    id INTEGER PRIMARY KEY, key TEXT UNIQUE NOT NULL, title TEXT NOT NULL,
    vendor TEXT NOT NULL, vendor_path TEXT NOT NULL, category_id TEXT NOT NULL,
    category TEXT NOT NULL, kind TEXT NOT NULL, attributes TEXT NOT NULL,
    offer_id TEXT NOT NULL REFERENCES offers(id), available INTEGER NOT NULL
);
CREATE INDEX by_kind ON cards (kind, available);
CREATE VIRTUAL TABLE catalog_fts USING fts5(
    title, vendor, category, attributes, tokenize='unicode61'
);
"""

SERVER_CATEGORIES = {"86563", "87093", "87268", "87276"}
SERVER_PARTS = {"87317", "87324", "87417", "87956"}
ATTRIBUTES = (
    "Высота Rackmount", "Оперативная память", "Тип лицензии", "Версия",
    "Назначение", "Совместимая архитектура/платформа", "Срок действия",
    "Тип организации", "Модель лицензирования", "Номер записи в реестре отечественного ПО",
)


@dataclass
class Offer:
    id: str
    card_id: int
    title: str
    vendor_code: str
    code: str
    url: str
    price: int | None
    old_price: int | None
    currency: str
    description: str
    rack_height: int | None
    preferred: int
    available: bool
    image_url: str


def feed_events(path: Path):
    with path.open("rb") as source:
        magic = source.read(2)
        source.seek(0)
        stream = gzip.GzipFile(fileobj=source) if magic == b"\x1f\x8b" else source
        with stream:
            yield from ET.iterparse(stream, events=("start", "end"))


def clean(text):
    return " ".join(re.sub(r"<[^>]*>", " ", unescape(text or "")).split())


def price_in_kopeks(value):
    try:
        amount = Decimal(value or "0")
        return int(amount * 100) if amount.is_finite() and amount > 0 else None
    except (InvalidOperation, ValueError):
        return None


def category_path(category_id, categories):
    names = []
    while category_id in categories:
        title, category_id = categories[category_id]
        names.append(title)
    return " / ".join(reversed(names))


def product_kind(category_id, title, category, product_type):
    name = normalize(title)
    section = normalize(category)
    if product_type == "электроника":
        if category_id in SERVER_CATEGORIES and re.search(r"\b(?:\w*сервер\w*|superserver)\b", name):
            return "server"
        if category_id in SERVER_PARTS:
            if "блок питания" in name or "power supply" in name:
                return "server_power"
            return "server_part"
        return "hardware"
    if ("сервер" in name and "операционн" in section) or "server os" in name:
        return "server_os"
    if name.startswith("мтс линк") or name == "контур толк":
        return "online_meetings"
    if "удаленного доступа" in section:
        return "remote_access"
    if category_id == "369":
        return "server_software"
    security = re.search(
        r"\b(?:антивирус\w*|antivirus|dr web|endpoint (?:security|protection)|small office security|"
        r"kaspersky (?:standard|plus|premium|internet security|total security))\b", name
    )
    if security and "антивирус" in section and "почтов" not in name:
        return "antivirus"
    if "операционн" in section:
        return "os"
    return "software"


def server_model(title):
    inferit = re.match(r"(Сервер INFERIT RS\d+)\b", title, re.IGNORECASE)
    return inferit[1] if inferit else title


def attributes_from(params):
    return list(dict.fromkeys(
        f"{key} {value}"
        for key in ATTRIBUTES
        for value in params[key]
        if normalize(value) not in {"другое или отсутствует", "не определено"}
    ))


def read_catalog(db, path):
    categories = {}
    cards = {}
    batch = []
    parent = None
    date = None
    for event, node in feed_events(path):
        if event == "start":
            if node.tag == "yml_catalog":
                date = node.get("date")
            if node.tag == "offers":
                parent = node
            continue
        if node.tag == "category":
            categories[node.attrib["id"]] = (clean(node.text), node.get("parentId"))
        if node.tag != "offer":
            continue
        offer_id = node.attrib["id"]
        group = node.get("group_id") or node.findtext("group_id")
        title = clean(node.findtext("name"))
        vendor = clean(node.findtext("vendor"))
        vendor_path = urlsplit(node.findtext("vendorUrl") or "").path.rstrip("/")
        category_id = node.findtext("categoryId") or ""
        params = defaultdict(list)
        for param in node.findall("param"):
            if param.text:
                params[param.get("name")].append(clean(param.text))
        category = category_path(category_id, categories)
        card_title = categories.get(group, (title, None))[0]
        kind = product_kind(category_id, card_title, category, next(iter(params["Тип продукта"]), None))
        model = server_model(title) if kind == "server" and not group else None
        key = f"group/{group}" if group else f"offer/{offer_id}"
        if model:
            key = f"model/{normalize(vendor)}/{normalize(model)}"
            card_title = model
        available = node.get("available") == "true"
        price = price_in_kopeks(node.findtext("price"))
        offer_title = normalize(title)
        preferred = 0
        if group:
            preferred = ("Полная версия" in params["Тип лицензии"]) - any(
                word in offer_title for word in ("продление", "техподдержк", "техническ", "обновление")
            )
        if key not in cards:
            card_id = len(cards) + 1
            cards[key] = ((False, -2, False), (card_id, key, card_title, vendor, vendor_path,
                          category_id, category, kind, "", offer_id, False))
        old_rank, card = cards[key]
        code = clean(node.findtext("vendorCode"))
        description = clean(node.findtext("description"))[:600]
        height = re.search(r"\b([1-9]\d?)\s*[uу]\b", normalize(
            " ".join([*params["Высота Rackmount"], description, title])
        )) if kind == "server" else None
        offer = Offer(
            offer_id, card[0], title, code, compact(code), node.findtext("url") or "",
            price, price_in_kopeks(node.findtext("oldprice")), node.findtext("currencyId") or "",
            description, int(height[1]) if height else None, preferred, available,
            node.findtext("picture") or "",
        )
        rank = (available, preferred, price is not None)
        if rank > old_rank:
            attrs = " ".join([description, *attributes_from(params)])[:850]
            cards[key] = (rank, (card[0], key, card_title, vendor, vendor_path, category_id,
                                 category, kind, attrs, offer_id, available))
        batch.append(astuple(offer))
        if len(batch) == 2000:
            db.executemany("INSERT INTO offers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", batch)
            batch.clear()
        if parent is not None:
            parent.remove(node)
    db.executemany("INSERT INTO offers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", batch)
    rows = [row for _, row in cards.values()]
    if not date or not rows:
        raise ValueError("Фид должен содержать дату снимка и предложения.")
    db.executemany("INSERT INTO cards VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    db.executemany(
        "INSERT INTO catalog_fts(rowid, title, vendor, category, attributes) VALUES (?, ?, ?, ?, ?)",
        [(r[0], normalize(r[2]), normalize(r[3]), normalize(r[6]), normalize(r[8])) for r in rows if r[10]],
    )
    db.execute("INSERT INTO metadata VALUES ('snapshot', ?)", (date,))
    return len(rows), sum(row[10] for row in rows)


def build_index(source, output):
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as directory:
        temp = Path(directory) / output.name
        db = sqlite3.connect(temp)
        try:
            db.executescript(SCHEMA)
            with db:
                counts = read_catalog(db, source)
        finally:
            db.close()
        temp.replace(output)
    return counts
