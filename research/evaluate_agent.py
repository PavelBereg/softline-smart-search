"""Сравнение моделей на одинаковых сценариях чата и одном снимке каталога."""

import argparse
from statistics import median
from threading import Lock
from time import perf_counter

from smart_search.assistant import CatalogAssistant
from smart_search.engine import SearchEngine
from smart_search.relations import related_products


def cases(engine):
    server = engine.search("сервер 2U до 2 млн")
    ids = [item["sku"] for item in server["results"]]
    server_ctx = {"query": server["query"], "visible": ids}
    astra = engine.search("астра линукс")["results"][0]["sku"]
    pair = next(edge["product"]["sku"] for edge in related_products(engine, astra)["relations"]
                if edge["type"] == "vendor_scope")
    power = engine.search("450-AKML")["results"][0]["sku"]

    return [
        (
            "подбор с условиями", "Посоветуйте сервер высотой 2U до 2 миллионов рублей.", {},
            lambda r: len(r["products"]) == 4 and all(
                p["role"] == "direct" and p["rack_height"] == 2 and p["price"] is not None
                and p["price"] <= 2_000_000 for p in r["products"]
            ),
        ),
        (
            "уточнение бюджета", "А до 1 млн?", server_ctx,
            lambda r: "1 млн" in r["query"] and "сервер" in r["query"]
            and not any(p["role"] == "direct" and p["price"] > 1_000_000 for p in r["products"]),
        ),
        (
            "сравнение по позициям", "А второй дешевле первого?", server_ctx,
            lambda r: [p["sku"] for p in r["products"]] == [ids[1], ids[0]] and "дешевле" in r["answer"],
        ),
        (
            "сравнение без контекста выдачи", "Сравни SUPERMICRO 621P-TRT и DEPO Storm 3470E2A по цене", {},
            lambda r: {p["sku"] for p in r["products"]} == {ids[0], ids[1]}
            and "дешевле" in r["answer"],
        ),
        (
            "цена выбранного", "Сколько он стоит?", {**server_ctx, "selected": ids[2]},
            lambda r: [p["sku"] for p in r["products"]] == [ids[2]] and "Цена" in r["answer"],
        ),
        (
            "снижения цен", "Какие сейчас есть скидки?", {},
            lambda r: len(r["products"]) == 4 and all(p["old_price"] > p["price"] for p in r["products"]),
        ),
        (
            "связанные решения", "Есть связанные решения для этого товара?", {"selected": astra},
            lambda r: len(r["products"]) == 4 and any(p.get("relation", {}).get("source") for p in r["products"]),
        ),
        (
            "подтверждённая совместимость", "Совместимы ли первый и второй?", {"visible": [astra, pair]},
            lambda r: "Вендор подтверждает связку версий" in r["answer"]
            and any(p.get("relation", {}).get("source") for p in r["products"]),
        ),
        (
            "неизвестная совместимость", "Совместимы ли первый и второй?", {"visible": [ids[0], power]},
            lambda r: "нет достаточного подтверждения" in r["answer"],
        ),
    ]


def evaluate(agent, model, scenarios):
    agent.models = (model,)
    agent.ollama(model, [{"role": "user", "content": "Ответь одним словом: готов."}])
    passed = tool_passed = 0
    durations = []
    for label, question, ctx, check in scenarios:
        start = perf_counter()
        answer = agent.reply({"message": question, "context": ctx})
        durations.append(perf_counter() - start)
        ok = bool(check(answer))
        passed += ok
        tool_passed += ok and answer["mode"] == "ollama" and bool(answer["tools"])
        trace = ", ".join(answer["tools"]) or "правила каталога"
        print(f"{model} | {label} | {'PASS' if ok else 'FAIL'} | {trace} | {durations[-1]:.1f} с", flush=True)
    print(f"{model}: {passed}/{len(scenarios)} корректно, {tool_passed}/{len(scenarios)} с инструментами модели, "
          f"медиана {median(durations):.1f} с", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("models", nargs="+")
    args = parser.parse_args()
    engine = SearchEngine(mode="hybrid")
    try:
        agent = CatalogAssistant(engine, Lock())
        scenarios = cases(engine)
        for model in args.models:
            evaluate(agent, model, scenarios)
    finally:
        engine.close()


if __name__ == "__main__":
    main()
