"""Получение кандидатов, повторное ранжирование и сборка четырёх карточек."""

import re
import sqlite3
from collections import defaultdict
from itertools import islice
from pathlib import Path

from .catalog import DATABASE, MODELS
from .market import PriceWatch
from .models import OnnxModel, VectorIndex, passage
from .presentation import product_presentation
from .query import ALIASES, compact, interpret, normalize

CANDIDATE_LIMIT = 50
RESULT_LIMIT = 4
RERANK_LIMIT = 20
SIMILARITY_FALLBACK = 0.87
PRIMARY_CATEGORIES = {
    "ноутбук": "Ноутбуки",
    "монитор": "Мониторы",
    "видеокарта": "Видеокарты",
    "ибп": "ИБП (Источники бесперебойного питания)",
}
PRIMARY_PRODUCTS = {"клавиатура", "мышь"} | PRIMARY_CATEGORIES.keys()
CATEGORY_MATCH = "(cards.category = ? OR cards.category LIKE ?)"
KIND_GROUPS = {
    "server_part": ("server_part", "server_power"),
    "hardware": ("hardware", "server", "server_part", "server_power"),
}


def matches_terms(words, terms):
    return all(
        term in words or len(term) > 4 and any(word.startswith(term) for word in words)
        for term in terms
    )


def fts_expression(terms):
    return " OR ".join('"' + term + '"' + ("*" if len(term) > 4 and term.isalpha() else "")
                       for term in dict.fromkeys(terms))


def primary_category(query):
    words = query.text.split()
    if query.kind or not query.focus:
        return None
    if len(query.focus) == 1 or words[:2] == [query.focus[0], "для"]:
        return PRIMARY_CATEGORIES.get(query.focus[0])
    return None


class SearchEngine:
    def __init__(self, database=DATABASE, mode="bm25", models=MODELS, *, threaded=False):
        if mode not in {"bm25", "hybrid", "rerank"}:
            raise ValueError(f"Неизвестный режим поиска {mode}")
        self.mode = mode
        self.snapshot = None
        self.vector = None
        self.reranker = None
        if mode in {"hybrid", "rerank"}:
            self.vector = VectorIndex(database, models)
        if mode == "rerank":
            self.reranker = OnnxModel(models / "reranker", 144)
        self.db = sqlite3.connect(Path(database).as_uri() + "?mode=ro", uri=True,
                                  check_same_thread=not threaded)
        self.db.row_factory = sqlite3.Row
        try:
            self.snapshot = self.db.execute("SELECT value FROM metadata WHERE key='snapshot'").fetchone()[0]
            self.market = PriceWatch(self.snapshot)
            self.db.execute("CREATE VIRTUAL TABLE temp.words USING fts5vocab(main, catalog_fts, col)")
            self.vocabulary = {
                row[0] for row in self.db.execute("SELECT term FROM temp.words WHERE col IN ('title', 'vendor')")
            }
            self.lexicon = defaultdict(list)
            for term in sorted(self.vocabulary):
                if term.isalpha() and len(term) >= 4:
                    for length in range(len(term) - 1, len(term) + 2):
                        self.lexicon[term[0], length].append(term)
        except BaseException:
            self.close()
            raise

    def close(self):
        self.db.close()

    @staticmethod
    def offer_conditions(query):
        clauses, args = [], []
        if query.max_price is not None:
            clauses.append("price <= ?")
            args.append(query.max_price)
        if query.rack_height is not None:
            clauses.append("rack_height = ?")
            args.append(query.rack_height)
        return clauses, args

    def eligible(self, query):
        clauses = ["available"]
        args = []
        if query.kind:
            kinds = KIND_GROUPS.get(query.kind, (query.kind,))
            placeholders = ",".join("?" for _ in kinds)
            clauses.append(f"kind IN ({placeholders})")
            args.extend(kinds)
        if category := primary_category(query):
            clauses.append(CATEGORY_MATCH)
            args.extend((category, "% / " + category))
        if query.vendor:
            clauses.append("vendor_path = ?")
            args.append("/" + query.vendor)
        offer_clauses, offer_args = self.offer_conditions(query)
        if offer_clauses:
            clauses.append(
                "EXISTS (SELECT 1 FROM offers WHERE card_id = cards.id AND available AND "
                + " AND ".join(offer_clauses) + ")"
            )
            args.extend(offer_args)
        if not args:
            return None
        rows = self.db.execute("SELECT id FROM cards WHERE " + " AND ".join(clauses), args)
        return {row[0] for row in rows}

    def exact_offer(self, raw):
        code = compact(raw)
        if len(code) < 4 or not any(c.isdigit() for c in code) or code.isdecimal() and len(code) < 5:
            return None
        candidates = self.db.execute(
            "SELECT * FROM offers WHERE available AND (code = ? OR id = ?) "
            "ORDER BY (id = ?) DESC, preferred DESC, id LIMIT 2", (code, code, code)
        ).fetchall()
        if not candidates or len(candidates) > 1 and candidates[0]["id"] != code:
            return None
        return candidates[0]

    def bm25(self, query, eligible):
        expression = fts_expression(query.tokens)
        if not expression:
            return {}
        rows = self.db.execute(
            "SELECT rowid, bm25(catalog_fts, 10, 5, 2, 0.6) AS score "
            "FROM catalog_fts WHERE catalog_fts MATCH ? ORDER BY score, rowid", (expression,)
        )
        result = {}
        for row in rows:
            if eligible is None or row["rowid"] in eligible:
                result[row["rowid"]] = -row["score"]
                if len(result) >= CANDIDATE_LIMIT:
                    break
        return result

    def load_cards(self, ids):
        return {
            i: self.db.execute("SELECT * FROM cards WHERE id = ?", (i,)).fetchone() for i in ids
        }

    def is_direct(self, card, query, lexical, similarity):
        if not query.focus and query.kind:
            return True
        if not lexical:
            return False
        content = normalize(passage(card)).split()
        if matches_terms(content, query.focus):
            return True
        # Смысловая близость сама по себе не подтверждает совпадение с требованиями.
        return (
            similarity >= 0.84 and len(query.focus) >= 3
            and sum(matches_terms(content, (word,)) for word in set(query.focus)) >= 2
        )

    def rank(self, query, lexical, semantic, cards):
        fused = defaultdict(float)
        for source in (lexical, semantic):
            for place, card_id in enumerate(source, 1):
                fused[card_id] += 1 / (60 + place)
        titles = {
            i for i in fused if query.focus
            and matches_terms(normalize(cards[i]["title"]).split(), query.focus)
        }
        primary = set()
        if len(query.focus) == 1 and query.focus[0] in PRIMARY_PRODUCTS:
            primary = {i for i in titles if normalize(cards[i]["title"]).split()[0] == query.focus[0]}
        result = sorted(fused, key=lambda i: (i in primary, i in titles, fused[i]), reverse=True)
        if self.reranker and result:
            top, rest = result[:RERANK_LIMIT], result[RERANK_LIMIT:]
            logits = self.reranker.score(query.text, [passage(cards[i]) for i in top])
            scored = sorted(zip(top, logits), key=lambda row: (row[0] in primary, row[0] in titles, row[1]), reverse=True)
            result = [i for i, _ in scored] + rest
        return result

    def select_offer(self, card, query=None):
        clauses, args = self.offer_conditions(query) if query else ([], [])
        if not clauses:
            return self.db.execute("SELECT * FROM offers WHERE id = ?", (card["offer_id"],)).fetchone()
        return self.db.execute(
            "SELECT * FROM offers WHERE card_id = ? AND available AND " + " AND ".join(clauses)
            + " ORDER BY preferred DESC, price, id LIMIT 1", (card["id"], *args)
        ).fetchone()

    def serialize(self, card, role, offer=None):
        if offer is None:
            offer = self.select_offer(card, None)
        price = offer["price"]
        old_price = offer["old_price"]
        return {
            "role": role, "key": card["key"], "title": card["title"], "vendor": card["vendor"],
            "category": card["category"], "kind": card["kind"],
            "sku": offer["id"], "offer_title": offer["title"],
            "vendor_code": offer["vendor_code"], "url": offer["url"],
            "price": price / 100 if price is not None else None,
            "old_price": old_price / 100 if price and old_price and old_price > price else None,
            "currency": offer["currency"], "description": offer["description"],
            "rack_height": offer["rack_height"],
            "discount_percent": (100 * (old_price - price) // old_price)
            if price and old_price and old_price > price else None,
            "image_url": offer["image_url"] if "image_url" in offer.keys() else None,
            "market_comparison": self.market.match(offer),
            **product_presentation(card["title"], card["kind"], card["category"],
                                   offer["rack_height"], offer["description"]),
        }

    def products_for_skus(self, ids):
        products = {}
        for sku in ids:
            offer = self.db.execute("SELECT * FROM offers WHERE id = ? AND available", (sku,)).fetchone()
            if offer is not None:
                card = self.load_cards([offer["card_id"]])[offer["card_id"]]
                products[sku] = self.serialize(card, "direct", offer)
        return products

    def alternatives(self, query, direct, excluded):
        if category := primary_category(query):
            condition, args = CATEGORY_MATCH, (category, "% / " + category)
        elif query.kind and query.kind != "server_os":
            condition, args = "kind = ?", (query.kind,)
        elif direct and direct[0]["kind"] in {"online_meetings", "remote_access", "server_power"}:
            condition, args = "kind = ?", (direct[0]["kind"],)
        elif direct:
            condition, args = "category_id = ?", (direct[0]["category_id"],)
        else:
            return
        rows = self.db.execute(
            f"SELECT * FROM cards WHERE available AND {condition} ORDER BY id", args
        )
        for row in rows:
            if row["id"] not in excluded:
                yield row

    def interpret_query(self, raw):
        return interpret(raw, self.vocabulary.__contains__, self.lexicon)

    def search(self, raw, offset=0, limit=RESULT_LIMIT):
        raw = raw.strip()
        if not raw or not normalize(raw):
            raise ValueError("Введите название, модель или описание товара.")
        if len(raw) > 220:
            raise ValueError("Поисковый запрос должен содержать до 220 символов.")
        query = self.interpret_query(raw)
        eligible = self.eligible(query)
        exact = self.exact_offer(raw)
        lexical = self.bm25(query, eligible)
        semantic = self.vector.retrieve(query.text, eligible, CANDIDATE_LIMIT) if self.vector else {}
        if query.kind and not query.focus and eligible is not None:
            for card_id in sorted(eligible)[:CANDIDATE_LIMIT]:
                lexical.setdefault(card_id, 0.0)
        cards = self.load_cards(dict.fromkeys([*lexical, *semantic, *([exact["card_id"]] if exact else [])]))
        ranked = self.rank(query, lexical, semantic, cards)
        named = {
            i for i in lexical if query.focus and query.kind in {None, "os"}
            and matches_terms(normalize(cards[i]["title"]).split(), query.focus)
        }
        direct = [
            cards[i] for i in ranked
            if (not exact or i != exact["card_id"])
            and (i in named if named else self.is_direct(cards[i], query, i in lexical, semantic.get(i, 0.0)))
        ]
        if exact:
            direct.insert(0, cards[exact["card_id"]])
        # E5 возвращает ближайшие векторы даже для бессмысленного ввода.
        # Текстовые кандидаты и достаточно близкие векторы остаются альтернативами.
        fallback = [] if direct else [
            cards[i] for i in ranked if i in lexical or semantic.get(i, 0.0) >= SIMILARITY_FALLBACK
        ]
        return self.search_page(raw, query, direct, exact, eligible, fallback, offset, limit)

    def search_page(self, raw, query, direct, exact, eligible, fallback, offset, limit):
        cursor = self.search_stream(query, direct, exact, eligible, fallback)
        page = list(islice(cursor, offset, offset + limit + 1))
        return {
            "query": raw, "normalized_query": query.text, "intent": query.kind,
            "snapshot": self.snapshot, "mode": self.mode,
            "direct_candidates": len(direct) if not query.kind or query.focus else len(eligible or []),
            "next_offset": offset + limit if len(page) > limit else None,
            "results": [self.search_result(*result, query) for result in page[:limit]],
        }

    def search_stream(self, query, direct, exact, eligible, fallback):
        excluded = set()
        for card in direct:
            excluded.add(card["id"])
            exact_offer = exact if exact and card["id"] == exact["card_id"] else None
            yield card, "direct", exact_offer
        if query.kind and not query.focus and eligible:
            for card_id in sorted(eligible - excluded):
                card = self.load_cards([card_id])[card_id]
                excluded.add(card_id)
                yield card, "direct", None
        for card in fallback:
            if card["id"] not in excluded:
                excluded.add(card["id"])
                yield card, "alternative", None
        for card in self.alternatives(query, direct, excluded):
            excluded.add(card["id"])
            yield card, "alternative", None
        rows = self.db.execute(
            "SELECT * FROM cards WHERE available ORDER BY "
            "(id NOT IN (SELECT min(id) FROM cards WHERE available GROUP BY category_id)), id"
        )
        for card in rows:
            if card["id"] not in excluded:
                yield card, "browse", None

    def search_result(self, card, role, offer, query):
        if role == "direct" and offer is None:
            offer = self.select_offer(card, query)
        item = self.serialize(card, role, offer)
        if role == "alternative":
            if query.rack_height is not None and item["rack_height"] != query.rack_height:
                item["note"] = "Другая высота корпуса или высоту нужно уточнить."
            elif query.max_price is not None and (
                item["price"] is None or item["price"] * 100 > query.max_price
            ):
                item["note"] = "Цена выше указанной или её нужно уточнить."
            elif query.vendor and card["vendor_path"] != "/" + query.vendor:
                item["note"] = "Другой производитель."
            else:
                item["note"] = "Товар из той же категории или с похожим назначением."
        return item

    def suggestions(self, raw, limit=4):
        text = normalize(raw)
        if len(raw) > 110 or len(text) < 2:
            return []
        query = self.interpret_query(raw)
        kind = query.kind
        if kind is None and len(text) >= 3 and "сервер".startswith(text):
            kind = "server"
        kinds = KIND_GROUPS.get(kind, (kind,)) if kind else ()
        condition = " AND cards.kind IN (" + ",".join("?" for _ in kinds) + ")" if kinds else ""
        args = kinds
        if category := primary_category(query):
            condition += " AND " + CATEGORY_MATCH
            args += (category, "% / " + category)
        aliases = [value for phrase, value in ALIASES.items()
                   if len(text) >= 4 and phrase.startswith(text)]
        ids = {}
        for prefix in dict.fromkeys((*aliases, text, query.text)):
            if not prefix:
                continue
            words = prefix.split()
            expression = " AND ".join(f'"{word}"' for word in words) + "*"
            rows = self.db.execute(
                "SELECT catalog_fts.rowid FROM catalog_fts JOIN cards ON cards.id=catalog_fts.rowid "
                "WHERE catalog_fts MATCH ?" + condition +
                " ORDER BY bm25(catalog_fts, 12, 5, 1.5, 0.1), catalog_fts.rowid LIMIT ?",
                (expression, *args, limit),
            )
            ids.update((row[0], None) for row in rows)
            if len(ids) >= limit:
                break
        if query.kind and not query.focus and len(ids) < limit:
            ids.update((card_id, None) for card_id in sorted(self.eligible(query) or ()))
        return [self.serialize(card, "direct")
                for card in self.load_cards(islice(ids, limit)).values()]

    def promotions(self, offset=0, limit=RESULT_LIMIT):
        rows = self.db.execute(
            "WITH discounted AS (SELECT id, card_id, old_price, price, "
            "row_number() OVER (PARTITION BY card_id ORDER BY 1.0 * price / old_price, id) AS n "
            "FROM offers WHERE available AND old_price > price AND price > 0) "
            "SELECT id FROM discounted WHERE n=1 ORDER BY 1.0 * price / old_price, id LIMIT ? OFFSET ?",
            (limit + 1, offset),
        ).fetchall()
        return {
            "snapshot": self.snapshot,
            "next_offset": offset + limit if len(rows) > limit else None,
            "results": list(self.products_for_skus([row["id"] for row in rows[:limit]]).values()),
        }
