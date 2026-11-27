"""Локальный API, витрина и встраиваемый режим поиска."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, urlsplit

from .assistant import CatalogAssistant
from .engine import SearchEngine
from .relations import related_products

WEB = Path(__file__).with_name("web")
ASSETS = {
    "/assets/search.css": ("search.css", "text/css; charset=utf-8"),
    "/assets/search.js": ("search.js", "text/javascript; charset=utf-8"),
    "/assets/catalog.js": ("catalog.js", "text/javascript; charset=utf-8"),
    "/assets/catalog.css": ("catalog.css", "text/css; charset=utf-8"),
    "/assets/chat.css": ("chat.css", "text/css; charset=utf-8"),
    "/assets/chat.js": ("chat.js", "text/javascript; charset=utf-8"),
    "/assets/servers.webp": ("servers.webp", "image/webp"),
    "/embed.js": ("embed.js", "text/javascript; charset=utf-8"),
}
PAGE_POLICY = (
    "default-src 'self'; img-src 'self' https://img.softline.com; "
    "object-src 'none'; base-uri 'none'; form-action 'self'"
)


def serve(database, mode, port):
    engine = SearchEngine(database, mode=mode, threaded=True)
    catalog_lock = Lock()
    assistant = CatalogAssistant(engine, catalog_lock)

    class Handler(BaseHTTPRequestHandler):
        timeout = 12

        def do_GET(self):
            route = urlsplit(self.path)
            if route.path in {"/", "/embed"}:
                page = (WEB / "index.html").read_bytes()
                policy = PAGE_POLICY
                if route.path == "/embed":
                    page = page.replace(b'data-embed="false"', b'data-embed="true"', 1)
                else:
                    policy += "; frame-ancestors 'self'"
                self.write_response(200, "text/html; charset=utf-8", page, policy)
            elif route.path in ASSETS:
                file, content_type = ASSETS[route.path]
                self.write_response(200, content_type, (WEB / file).read_bytes())
            elif route.path == "/health":
                self.write_json(200, {"mode": engine.mode, "snapshot": engine.snapshot})
            elif route.path in {"/search", "/suggest", "/offers", "/product"}:
                self.catalog_request(route)
            else:
                self.write_json(404, {"error": "Маршрут не найден."})

        def catalog_request(self, route):
            params = parse_qs(route.query, keep_blank_values=True)
            query = params.get("q", [""])[0]
            try:
                offset = int(params.get("offset", ["0"])[0])
                if not 0 <= offset <= 100_000:
                    raise ValueError("Некорректная позиция в каталоге.")
                with catalog_lock:
                    if route.path == "/search":
                        result = engine.search(query, offset=offset)
                    elif route.path == "/suggest":
                        result = {"results": engine.suggestions(query)}
                    elif route.path == "/offers":
                        result = engine.promotions(offset=offset)
                    else:
                        result = related_products(engine, params.get("sku", [""])[0])
            except ValueError as error:
                self.write_json(400, {"error": str(error)})
            else:
                if result is None:
                    self.write_json(404, {"error": "Карточка товара не найдена."})
                else:
                    self.write_json(200, result)

        def do_POST(self):
            if urlsplit(self.path).path != "/chat":
                self.write_json(404, {"error": "Маршрут не найден."})
                return
            if self.headers.get_content_type() != "application/json":
                self.write_json(415, {"error": "Отправьте вопрос в формате JSON."})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length > 16_384:
                    self.write_json(413, {"error": "История диалога слишком длинная."})
                    return
                if length < 1:
                    raise ValueError("Пустой запрос.")
                self.connection.settimeout(10)
                payload = json.loads(self.rfile.read(length))
            except (ValueError, OSError):
                self.write_json(400, {"error": "Не удалось прочитать вопрос."})
                return
            try:
                result = assistant.reply(payload)
            except ValueError as error:
                self.write_json(400, {"error": str(error)})
            else:
                self.write_json(200, result)

        def write_json(self, status, payload):
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.write_response(status, "application/json; charset=utf-8", data)

        def write_response(self, status, content_type, data, policy=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            if policy:
                self.send_header("Content-Security-Policy", policy)
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                # Клиент мог отменить запрос при переключении примера.
                pass

    try:
        with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
            server.daemon_threads = False
            print(f"http://127.0.0.1:{server.server_port} · {mode}", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        engine.close()
