import argparse
import json
import sqlite3
from pathlib import Path

from .api import serve
from .catalog import DATABASE, FEED, build_index
from .engine import SearchEngine
from .models import build_topics, build_vectors, download_model


def main():
    cli = argparse.ArgumentParser(description="Прототип поиска Softline Store")
    cli.add_argument("--db", type=Path, default=DATABASE)
    commands = cli.add_subparsers(dest="command", required=True)
    catalog = commands.add_parser("index", help="Построить индекс каталога")
    catalog.add_argument("--feed", type=Path, default=FEED)
    models = commands.add_parser("download-models", help="Получить локальные веса ONNX")
    models.add_argument("model", choices=["e5", "reranker", "all"], default="all", nargs="?")
    commands.add_parser("embed", help="Рассчитать эмбеддинги каталога")
    commands.add_parser("cluster", help="Сгруппировать товары по эмбеддингам")
    search = commands.add_parser("search", help="Найти четыре товара")
    search.add_argument("query")
    search.add_argument("--mode", choices=["bm25", "hybrid", "rerank"], default="hybrid")
    server = commands.add_parser("serve", help="Запустить витрину, виджет и JSON API")
    server.add_argument("--mode", choices=["bm25", "hybrid", "rerank"], default="hybrid")
    server.add_argument("--host", default="127.0.0.1")
    server.add_argument("--port", type=int, default=8765)
    args = cli.parse_args()
    database = args.db.resolve()

    try:
        if args.command == "index":
            total, available = build_index(args.feed, database)
            print(f"Карточек в индексе {total}, доступно {available}")
        elif args.command == "download-models":
            for model in ("e5", "reranker") if args.model == "all" else (args.model,):
                download_model(model)
                print(f"Модель {model} готова")
        elif args.command == "embed":
            print(f"Векторов в индексе {build_vectors(database)}")
        elif args.command == "cluster":
            print(f"Тематических кластеров: {build_topics(database)}")
        elif args.command == "serve":
            serve(database, args.mode, args.port, host=args.host)
        else:
            engine = SearchEngine(database, mode=args.mode)
            try:
                print(json.dumps(engine.search(args.query), ensure_ascii=False, indent=2))
            finally:
                engine.close()
    except (OSError, ValueError, sqlite3.Error) as error:
        cli.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
