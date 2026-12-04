"""Управляемое подключение модели для браузерной приёмки извлечения."""

import argparse
from http.server import BaseHTTPRequestHandler, HTTPServer
import json


RESULT = {
    "responsibilities": "Разрабатывать сервисы на Go",
    "requirements": "Go\nPostgreSQL",
    "nice_to_have": "Опыт с Docker",
}


class ExtractionModel(HTTPServer):
    def __init__(self, address):
        super().__init__(address, ModelRequest)
        self.requests = []


class ModelRequest(BaseHTTPRequestHandler):
    def respond(self, document):
        body = json.dumps(document, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path != "/requests":
            self.send_error(404)
            return
        self.respond({"requests": self.server.requests})

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            self.send_error(404)
            return
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.requests.append(json.loads(body))
        self.respond({"choices": [{"message": {"role": "assistant", "content": json.dumps(RESULT, ensure_ascii=False)}}]})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    with ExtractionModel((args.bind, args.port)) as model:
        print(f"Тестовая модель слушает {args.bind}:{model.server_port}", flush=True)
        model.serve_forever()


if __name__ == "__main__":
    main()
