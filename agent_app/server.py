import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import RLock
from urllib.parse import urlparse

from .model import ChatModel
from .tools import ToolRegistry
from .workflow import AnalyticsAgent


def make_server(database, checkpoint, port=8093, model=None):
    model = model or ChatModel()
    tools = ToolRegistry(database)
    lock = RLock()

    class Handler(BaseHTTPRequestHandler):
        def send(self, status, payload, mime="application/json; charset=utf-8"):
            data = payload.encode("utf-8") if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/":
                return self.send(200, Path(__file__).with_name("index.html").read_text(encoding="utf-8"), "text/html; charset=utf-8")
            if path == "/health":
                return self.send(200, {"status":"ok", "model":model.name, "synthetic_data":True})
            self.send(404, {"error":"not_found"})

        def do_POST(self):
            path = urlparse(self.path).path
            if path not in ("/api/ask", "/api/resume"):
                return self.send(404, {"error":"not_found"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 16000:
                    raise ValueError("Request body must contain 1-16000 bytes")
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict):
                    raise ValueError("JSON body must be an object")
                start = time.perf_counter()
                # A single local inference slot; preserve shared tool cache across requests.
                with lock, AnalyticsAgent(database, checkpoint, model, tools=tools) as agent:
                    if path == "/api/resume":
                        thread = payload.get("thread_id")
                        if not isinstance(thread, str) or not 1 <= len(thread) <= 100:
                            raise ValueError("Invalid thread_id")
                        result = agent.resume(thread)
                    else:
                        result = agent.run(payload.get("question", ""), pause_after_tool=bool(payload.get("pause", False)))
                result["elapsed_seconds"] = round(time.perf_counter() - start, 3)
            except (ValueError, TypeError, KeyError) as exc:
                return self.send(400, {"error":str(exc)})
            self.send(200, result)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(database, checkpoint, port=8093):
    server = make_server(database, checkpoint, port)
    print(f"Order Analytics Agent: http://127.0.0.1:{server.server_address[1]}", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
