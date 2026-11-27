"""Сравнение вариантов поиска на десяти примерах и проверка контракта выдачи."""

from argparse import ArgumentParser
from collections import defaultdict
from statistics import quantiles
from time import perf_counter

from openpyxl import load_workbook

from .catalog_probe import RAW, target_cards
from smart_search.engine import SearchEngine


def evaluate(mode, cases):
    engine = SearchEngine(mode=mode)
    try:
        vendor_cards = defaultdict(set)
        for row in engine.db.execute("SELECT key, vendor_path, category_id FROM cards WHERE available"):
            vendor_cards[row["vendor_path"], None].add(row["key"])
            vendor_cards[row["vendor_path"], row["category_id"]].add(row["key"])
        hit_1, hit_4 = 0, 0
        durations = []
        engine.search("сервер")
        for query, url in cases:
            start = perf_counter()
            response = engine.search(str(query))
            durations.append((perf_counter() - start) * 1000)
            results = response["results"]
            assert len(results) == len({item["key"] for item in results}) == 4, query
            expected = target_cards(url, vendor_cards)
            ranks = [
                i for i, item in enumerate(results, start=1)
                if item["role"] == "direct" and item["key"] in expected
            ]
            hit_1 += int(1 in ranks)
            hit_4 += int(bool(ranks))
            if not ranks or ranks[0] != 1:
                print(f"{mode} · {query} · первое место {results[0]['title']} · ранг цели {ranks[:1]}")
        checks = {
            "сервер": ("server", "server", "server", "server"),
            "сервре": ("server", "server", "server", "server"),
            "cthdth": ("server", "server", "server", "server"),
            "антивирь": ("antivirus",),
            "удалёнка": ("remote_access",) * 4,
            "созвон": ("online_meetings",) * 4,
            "ОС для сервера": ("server_os",),
            "серверное ПО": ("server_software",) * 4,
            "блок питания для сервера Dell": ("server_power",),
            "выдуманноеназваниетест": (),
        }
        for query, kinds in checks.items():
            items = engine.search(query)["results"]
            assert len({item["key"] for item in items}) == 4, query
            found = tuple(item["kind"] for item in items if item["role"] == "direct")
            assert found[:len(kinds)] == kinds and (bool(found) == bool(kinds)), (query, found)
            if kinds:
                assert set(found) == set(kinds), (query, found)
        for query in ("ноут", "нтоубук", "ноутбук для монтажа видео"):
            items = engine.search(query)["results"]
            assert len({item["key"] for item in items}) == 4
            assert all(item["category"].endswith("Ноутбуки") for item in items), query
        unknown = engine.search("выдуманноеназваниетест")["results"]
        assert all(item["role"] == "browse" for item in unknown)
        suggestions = engine.suggestions("vjybr")  # «моник» в английской раскладке.
        assert len(suggestions) == 4 and all(item["category"].endswith("Мониторы") for item in suggestions)
        first, *rest = engine.search("450-AKML")["results"]
        assert first["role"] == "direct" and first["sku"] == "441401"
        assert all(item["role"] != "direct" for item in rest)
        price_limited = engine.search("сервер до 700 тыс")["results"]
        assert len(price_limited) == 4 and any(item["role"] == "direct" for item in price_limited)
        assert all(item["price"] <= 700000 for item in price_limited if item["role"] == "direct")
        rack_servers = [
            item for item in engine.search("сервер 2U до 2 млн")["results"] if item["role"] == "direct"
        ]
        assert rack_servers and all(item["rack_height"] == 2 and item["price"] <= 2000000
                                    for item in rack_servers)
        mts = engine.search("мтс")["results"]
        assert mts[-1]["role"] == "alternative" and mts[-1]["title"] == "Контур.Толк"
        p95 = quantiles(durations, n=20, method="inclusive")[-1]
        print(f"{mode} · Hit@1 {hit_1}/{len(cases)} · Hit@4 {hit_4}/{len(cases)} · p95 {p95:.1f} мс")
    finally:
        engine.close()


def main():
    parser = ArgumentParser()
    parser.add_argument("mode", nargs="+", choices=["bm25", "hybrid", "rerank"])
    args = parser.parse_args()
    book = load_workbook(RAW / "Выборка поисковых запросов.xlsx", read_only=True)
    try:
        cases = list(book.active.values)[1:]
    finally:
        book.close()
    for mode in args.mode:
        evaluate(mode, cases)


if __name__ == "__main__":
    main()
