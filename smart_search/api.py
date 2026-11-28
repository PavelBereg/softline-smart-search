"""Локальный API, витрина и встраиваемый режим поиска."""

import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from subprocess import SubprocessError
from threading import BoundedSemaphore, Lock
from urllib.parse import parse_qs, urlsplit

from .assistant import CatalogAssistant
from .engine import SearchEngine
from .images import fetch_thumbnail
from .relations import related_products

WEB = Path(__file__).with_name("web")
ASSETS = {
    "/assets/search.css": ("search.css", "text/css; charset=utf-8"),
    "/assets/search.js": ("search.js", "text/javascript; charset=utf-8"),
    "/assets/catalog.js": ("catalog.js", "text/javascript; charset=utf-8"),
    "/assets/catalog.css": ("catalog.css", "text/css; charset=utf-8"),
    "/assets/chat.css": ("chat.css", "text/css; charset=utf-8"),
    "/assets/chat.js": ("chat.js", "text/javascript; charset=utf-8"),
    "/assets/beaver.js": ("beaver.js", "text/javascript; charset=utf-8"),
    "/assets/beaver/face.png": ("beaver/face.png", "image/png"),
    "/assets/beaver/portrait.webp": ("beaver/portrait.webp", "image/webp"),
    "/assets/servers.webp": ("servers.webp", "image/webp"),
    "/embed.js": ("embed.js", "text/javascript; charset=utf-8"),
}
VIDEO_ASSETS = {
    f"/assets/beaver/{state}.mp4": WEB / "beaver" / f"{state}.mp4"
    for state in ("greeting", "idle", "talking", "goodbye")
}
PAGE_POLICY = (
    "default-src 'self'; img-src 'self' blob: https://img.softline.com; "
    "object-src 'none'; base-uri 'none'; form-action 'self'"
)


def serve(database, mode, port, *, host="127.0.0.1"):
    engine = SearchEngine(database, mode=mode, threaded=True)
    catalog_lock = Lock()
    image_slots = BoundedSemaphore(8)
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
            elif route.path in VIDEO_ASSETS:
                self.write_video(VIDEO_ASSETS[route.path])
            elif route.path == "/health":
                self.write_json(200, {"mode": engine.mode, "snapshot": engine.snapshot})
            elif route.path in {"/search", "/suggest", "/offers", "/product"}:
                self.catalog_request(route)
            elif route.path == "/image":
                self.catalog_image(parse_qs(route.query).get("sku", [""])[0])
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

        def catalog_image(self, sku):
            with catalog_lock:
                product = engine.products_for_skus([sku]).get(sku)
            source = product.get("image_url") if product else None
            if not source:
                self.write_json(404, {"error": "Фото товара отсутствует."})
                return
            if not image_slots.acquire(timeout=1):
                self.write_json(503, {"error": "Фото временно недоступно."})
                return
            try:
                thumbnail = fetch_thumbnail(source)
            except (OSError, SubprocessError, ValueError):
                self.write_json(502, {"error": "Фото временно недоступно."})
                return
            finally:
                image_slots.release()
            if thumbnail is None:
                self.write_json(404, {"error": "Фото товара отсутствует."})
                return
            content_type, data = thumbnail
            self.write_response(200, content_type, data, headers={"Cache-Control": "public, max-age=3600"})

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

        def write_video(self, path):
            requested = self.headers.get("Range")
            headers = {"Accept-Ranges": "bytes", "Cache-Control": "public, max-age=3600"}
            with path.open("rb") as video:
                size = path.stat().st_size
                if requested is None:
                    self.write_response(200, "video/mp4", video.read(), headers=headers)
                    return
                match = re.fullmatch(r"bytes=([0-9]{0,18})-([0-9]{0,18})", requested)
                if match and (match[1] or match[2]):
                    start = int(match[1]) if match[1] else max(0, size - int(match[2]))
                    end = min(int(match[2]), size - 1) if match[1] and match[2] else size - 1
                    if start <= end:
                        video.seek(start)
                        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
                        self.write_response(206, "video/mp4", video.read(end - start + 1), headers=headers)
                        return
                headers["Content-Range"] = f"bytes */{size}"
                self.write_response(416, "video/mp4", b"", headers=headers)

        def write_response(self, status, content_type, data, policy=None, *, headers=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            extra_headers = {"Cache-Control": "no-store", **(headers or {})}
            for name, value in extra_headers.items():
                self.send_header(name, value)
            if policy:
                self.send_header("Content-Security-Policy", policy)
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                # Клиент мог отменить запрос при переключении примера.
                pass

    try:
        with ThreadingHTTPServer((host, port), Handler) as server:
            server.daemon_threads = False
            print(f"http://{host}:{server.server_port} · {mode}", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        engine.close()
