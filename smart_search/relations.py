"""Связи между карточками и проверяемые условия из источников вендоров."""

from .models import passage

ASTRA = "group/121231"
CYBER_BACKUP = "group/173614"
CRYPTOPRO = "group/22268"
EVIDENCE = (
    (ASTRA, CYBER_BACKUP, "Astra Linux Special Edition 1.8 ↔ Кибер Бэкап 17.1",
     "https://astra.ru/ready-for-astra/compatible-software/versions/38258/"),
    (ASTRA, CRYPTOPRO, "Astra Linux Special Edition 1.8 ↔ КриптоПро CSP 5.0 R4",
     "https://astra.ru/ready-for-astra/compatible-software/"),
)


def verified_edges(key):
    for left, right, condition, source in EVIDENCE:
        if key in (left, right):
            yield right if key == left else left, condition, source


def related_products(engine, sku, limit=6):
    offer = engine.db.execute("SELECT card_id FROM offers WHERE id=? AND available", (sku,)).fetchone()
    if not offer:
        return None
    card = engine.load_cards([offer[0]])[offer[0]]
    anchor = engine.products_for_skus([sku])[sku]
    related = []
    used = {card["id"]}
    for key, condition, source in verified_edges(card["key"]):
        target = engine.db.execute("SELECT * FROM cards WHERE key=? AND available", (key,)).fetchone()
        if target:
            related.append({"type": "vendor_scope", "label": "Совместимость по версии",
                            "condition": condition, "source": source,
                            "product": engine.serialize(target, "alternative")})
            used.add(target["id"])

    scopes = engine.db.execute(
        "SELECT id FROM cards WHERE available AND (category_id=? OR kind=?)",
        (card["category_id"], card["kind"]),
    )
    candidates = {row[0] for row in scopes} - used
    topic = engine.vector.topics.get(card["id"]) if engine.vector else None
    if engine.vector:
        matches = engine.vector.neighbors(card["id"], passage(card), candidates, 60)
    else:
        matches = dict.fromkeys(sorted(candidates)[:limit + 8], 0)
    rows = engine.load_cards(matches)
    def same_topic(item):
        return topic is not None and engine.vector.topics.get(item) == topic

    def rank(item):
        same_section = rows[item]["category_id"] == card["category_id"]
        return 0.72 * matches[item] + 0.20 * same_section + 0.08 * same_topic(item)

    ordered = sorted(matches, key=rank, reverse=True)
    for item in ordered[:max(0, limit - len(related))]:
        target = rows[item]
        same_category = target["category_id"] == card["category_id"]
        related.append({
            "type": "similar", "label": "Похожее назначение",
            "condition": "Тот же раздел каталога" if same_category else "Близкое описание в каталоге",
            "same_topic": same_topic(item), "similarity": round(matches[item], 3) if engine.vector else None,
            "product": engine.serialize(target, "alternative"),
        })
    return {"product": anchor, "relations": related, "snapshot": engine.snapshot}
