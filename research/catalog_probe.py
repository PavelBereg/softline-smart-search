"""Проверка снимка Softline и BM25 по названиям. Запуск из любой директории."""

import re
import sqlite3
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from openpyxl import load_workbook


RAW = Path(__file__).resolve().parents[1] / "data" / "raw"

# Соответствия проверены по названию семейства и производителю в снимке.
# Используются только при оценке уже полученной выдачи.
TARGET_GROUPS = {
    "/astralinux/astra-linux-special-edition/": "121231",
    "/microsoft/microsoft-office-dlya-doma-i-biznesa-2024/": "391338",
    "/kaspersky/kaspersky-small-office-security/": "3761",
    "/kripto-pro/cryptopro-csp/": "22268",
    "/anydesk/anydesk/": "306539",
    "/npo-echelon/eshelon-skaner-vs/": "46421",
    "/positive-technologies/maxpatrol-endpoint-protection-platform/": "437421",
    "/microsoft/microsoft-365-for-family/": "165034",
}


def catalog(path):
    names, cards = {}, {}
    vendor_cards = defaultdict(set)
    stats = Counter()
    urls = set()
    for _, node in ET.iterparse(path, events=("end",)):
        if node.tag == "category":
            names[node.attrib["id"]] = node.text
        if node.tag != "offer":
            continue
        stats["offers"] += 1
        group = node.get("group_id")
        key = "group/" + group if group else "offer/" + node.attrib["id"]
        url = node.findtext("url")
        urls.add(url.rstrip("/"))
        price = Decimal(node.findtext("price") or "0")
        old_price = Decimal(node.findtext("oldprice") or "0")
        stats["zero_price"] += price == 0
        stats["without_vendor_code"] += not bool(node.findtext("vendorCode"))
        stats["without_group"] += not bool(group)
        if node.get("available") == "true":
            stats["available_offers"] += 1
            stats["available_with_reduction"] += old_price > price > 0
            title = names.get(group) or node.findtext("name")
            cards[key] = title
            vendor = urlsplit(node.findtext("vendorUrl")).path.rstrip("/")
            vendor_cards[vendor, None].add(key)
            vendor_cards[vendor, node.findtext("categoryId")].add(key)
        node.clear()
    return cards, vendor_cards, urls, stats


def target_cards(url, vendor_cards):
    target = urlsplit(url)
    if target.path in TARGET_GROUPS:
        return {"group/" + TARGET_GROUPS[target.path]}
    if target.path in {"/cyberprotect/", "/webinar/"}:
        category = parse_qs(target.query).get("filter[category][]", [None])[0]
        return vendor_cards[target.path.rstrip("/"), category]
    raise ValueError(f"Требуется разметить новую цель {url}")


def top_four(db, query):
    tokens = re.findall(r"[^\W_]+", str(query).casefold())
    expression = " OR ".join(f'"{token}"' for token in tokens)
    return db.execute(
        "SELECT id, title FROM titles WHERE titles MATCH ? "
        "ORDER BY bm25(titles), id LIMIT 4", (expression,)
    ).fetchall()


def main():
    cards, vendor_cards, urls, stats = catalog(RAW / "Mindbox.yml.gz.xml")
    print(dict(stats))
    print(f"Карточек с доступными предложениями: {len(cards)}")
    book = load_workbook(RAW / "Выборка поисковых запросов.xlsx", read_only=True)
    try:
        cases = list(book.active.values)[1:]
    finally:
        book.close()
    print("Совпадения целевых URL с offer.url:",
          sum(url.rstrip("/") in urls for _, url in cases), "/", len(cases))

    db = sqlite3.connect(":memory:")
    db.execute("CREATE VIRTUAL TABLE titles USING fts5(id UNINDEXED, title)")
    db.executemany("INSERT INTO titles VALUES (?, ?)", cards.items())
    totals = Counter()
    for query, url in cases:
        rows = top_four(db, query)
        valid = target_cards(url, vendor_cards)
        hits = [i for i, (key, _) in enumerate(rows, 1) if key in valid]
        totals["Hit@1"] += 1 in hits
        totals["Hit@4"] += bool(hits)
        first = rows[0][1] if rows else "пусто"
        print(f"{query} | {first} | цель в топ-4: {hits[:1]}")
    print(dict(totals), "/", len(cases))
    for query in ("сервер", "антивирь", "астра линукс"):
        print(query, [title for _, title in top_four(db, query)])
    print("Доступные карточки в разделах из разметки:",
          {vendor: len(vendor_cards[vendor, category])
           for vendor, category in [("/webinar", None), ("/cyberprotect", "1033")]})
    db.close()


if __name__ == "__main__":
    main()
