"""Разрешённые инструменты агента. Аргументы проверяются до обращения к каталогу."""

from .query import normalize

SKU = {"type": "string", "description": "ID предложения из контекста или предыдущего вызова."}
FIELD = {"type": "string", "enum": ["overview", "price", "specs", "stock"]}
SKUS = {"type": "array", "items": SKU, "maxItems": 4}


def tool(name, description, **properties):
    return {
        "type": "function",
        "function": {
            "name": name, "description": description,
            "parameters": {
                "type": "object", "properties": properties,
                "required": list(properties), "additionalProperties": False,
            },
        },
    }


TOOLS = [
    tool("search_catalog", "Подбери товары, сохрани тип, модель, высоту, бюджет и другие условия.",
         query={"type": "string", "description": "Короткий поисковый запрос по-русски."}),
    tool("get_product", "Проверь цену, характеристики или наличие конкретного SKU.", sku=SKU, field=FIELD),
    tool("compare_products", "Сравни 2–4 известных SKU по цене или характеристикам.", skus=SKUS, field=FIELD),
    tool("get_promotions", "Покажи снижения цен Softline, подтверждённые текущим XML-снимком."),
    tool("compare_market_price", "Проверь цену известного SKU у конкурента по сопоставимой выгрузке.", sku=SKU),
    tool("get_related", "Найди похожие товары и условия совместимости для SKU.", sku=SKU),
    tool("verify_compatibility", "Проверь подтверждённые производителем условия для пары известных SKU.", skus=SKUS),
]
ACTIONS_BY_TOOL = dict(zip(
    [item["function"]["name"] for item in TOOLS],
    ("search", "details", "compare", "offers", "market", "related", "compatibility"),
))


def validated_call(function, known, fallback):
    name = function.get("name")
    action = ACTIONS_BY_TOOL.get(name) if isinstance(name, str) else None
    args = function.get("arguments")
    if action is None or not isinstance(args, dict):
        return None
    if fallback and fallback["action"] == action:
        return name, fallback
    refs = args.get("skus", [args.get("sku")])
    refs = list(dict.fromkeys(
        str(sku) for sku in refs[:4] if type(sku) in (str, int) and str(sku) in known
    )) if isinstance(refs, list) else []
    field = args.get("field")
    query = args.get("query")
    query = query.strip()[:220] if isinstance(query, str) else ""
    if action in ("details", "related", "market") and not refs:
        return None
    if action in ("compare", "compatibility") and len(refs) < 2:
        return None
    if action == "search" and not normalize(query):
        return None
    plan = {
        "action": action, "field": field if field in FIELD["enum"] else "overview",
        "skus": refs, "query": query,
    }
    return name, plan
