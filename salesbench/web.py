"""Small single-process web application with isolated browser histories."""
import argparse
import json
import os
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Lock
from urllib.parse import urlsplit
from uuid import uuid4

from .config import load_environment
from .demo import run_demo
from .service import DATASETS, VARIANTS, run, settings_from_env

HERE = Path(__file__).with_name("web_static")
CAPACITY = 3
HISTORY_LIMIT = 48


@dataclass
class Job:
    owner: str
    question: str
    variant: str
    dataset: str
    demo: bool
    cancel: Event = field(default_factory=Event)
    result: dict | None = None

    def snapshot(self):
        state = ("stopping" if self.cancel.is_set() else "running") if self.result is None else self.result["status"]
        return dict(question=self.question, variant=self.variant, dataset=self.dataset, demo=self.demo, state=state, result=self.result)


class Jobs:
    def __init__(self, settings):
        self.items = OrderedDict()
        self.lock = Lock()
        self.pool = ThreadPoolExecutor(max_workers=CAPACITY)
        self.settings = settings

    def start(self, owner, body):
        question = body.get("question")
        variant, dataset = body.get("variant"), body.get("dataset")
        if not isinstance(question, str) or not question.strip() or len(question) > 4000:
            raise ValueError("Введите вопрос до 4000 символов.")
        if variant not in VARIANTS or dataset not in DATASETS:
            raise ValueError("Выберите архитектуру и датасет.")
        demo = body.get("demo", False)
        if type(demo) is not bool:
            raise ValueError("Выберите режим запуска.")
        if not demo and (not self.settings.model or not os.getenv("OPENAI_API_KEY")):
            raise ValueError("На сервере нужны OPENAI_API_KEY и LLM_MODEL.")
        if dataset == "olist" and not os.getenv("OLIST_DATABASE_URL"):
            raise ValueError("На сервере нужен OLIST_DATABASE_URL.")
        job = Job(owner, question, variant, dataset, demo)
        with self.lock:
            if sum(item.result is None for item in self.items.values()) >= CAPACITY:
                raise RuntimeError("Все слоты заняты. Повторите после завершения запроса.")
            while len(self.items) >= HISTORY_LIMIT:
                finished = next(key for key, item in self.items.items() if item.result is not None)
                del self.items[finished]
            key = uuid4().hex
            self.items[key] = job
            self.pool.submit(self._run, job)
        return key

    def _run(self, job):
        try:
            settings = replace(self.settings, cancel=job.cancel)
            execute = run_demo if job.demo else run
            result = execute(job.question, job.variant, job.dataset, settings)
            for internal in ("first_rows", "intermediate_rows", "llm_trace"):
                result.pop(internal, None)
        except Exception:
            result = {"status": "incomplete", "reason": "Ошибка настройки сервера.", "rows": [], "sql": "", "steps": []}
        with self.lock:
            job.result = result


class Handler(BaseHTTPRequestHandler):
    def send(self, raw, mime, *, status=HTTPStatus.OK, **headers):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        for key, value in headers.items():
            self.send_header(key.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(raw)

    def send_json(self, body, status=HTTPStatus.OK, **headers):
        self.send(json.dumps(body, ensure_ascii=False).encode(), "application/json; charset=utf-8",
                  status=status, **headers)

    def owner(self):
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        entry = cookie.get("salesbench_session")
        return entry.value if entry and len(entry.value) == 32 else ""

    def do_GET(self):
        path = urlsplit(self.path).path
        owner = self.owner()
        if path == "/":
            response = {} if owner else {"Set_Cookie": f"salesbench_session={uuid4().hex}; Path=/; HttpOnly; SameSite=Strict"}
            self.send((HERE / "index.html").read_bytes(), "text/html; charset=utf-8", **response)
            return
        if path in ("/app.css", "/app.js"):
            mime = "text/css" if path.endswith(".css") else "application/javascript"
            self.send((HERE / path[1:]).read_bytes(), mime + "; charset=utf-8")
            return
        jobs = self.server.jobs
        parts = path.strip("/").split("/")
        with jobs.lock:
            if path == "/api/jobs":
                history = [dict(id=key, question=job.question, state=job.snapshot()["state"])
                           for key, job in reversed(jobs.items.items()) if job.owner == owner]
            else:
                history = None
            job = jobs.items.get(parts[2]) if len(parts) in (3, 4) and parts[:2] == ["api", "jobs"] else None
            snapshot = job.snapshot() if job and job.owner == owner else None
        if history is not None:
            self.send_json(history)
        elif snapshot and len(parts) == 3:
            self.send_json(snapshot)
        elif snapshot and parts[-1] == "download" and snapshot["result"]:
            self.send_json(snapshot["result"], Content_Disposition='attachment; filename="salesbench.json"')
        else:
            self.send_json({"error": "Запрос не найден."}, HTTPStatus.NOT_FOUND)

    def do_POST(self):
        owner = self.owner()
        if not owner or self.headers.get("X-Salesbench") != "1":
            self.send_json({"error": "Откройте приложение в той же вкладке."}, HTTPStatus.FORBIDDEN)
            return
        path = urlsplit(self.path).path
        jobs = self.server.jobs
        if path == "/api/jobs":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 32000:
                    raise ValueError("Некорректный размер запроса.")
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise ValueError("Ожидался объект JSON.")
                key = jobs.start(owner, body)
            except ValueError as exc:
                self.send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except RuntimeError as exc:
                self.send_json({"error": str(exc)}, HTTPStatus.TOO_MANY_REQUESTS)
            else:
                self.send_json({"id": key}, HTTPStatus.ACCEPTED)
            return
        parts = path.strip("/").split("/")
        if len(parts) == 4 and parts[:2] == ["api", "jobs"] and parts[-1] == "cancel":
            with jobs.lock:
                job = jobs.items.get(parts[2])
                if job and job.owner == owner:
                    if job.result is None:
                        job.cancel.set()
                    accepted = True
                else:
                    accepted = False
            if accepted:
                self.send_json({"accepted": True}, HTTPStatus.ACCEPTED)
                return
        self.send_json({"error": "Запрос не найден."}, HTTPStatus.NOT_FOUND)


def main():
    load_environment()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    with ThreadingHTTPServer((args.host, args.port), Handler) as server:
        server.jobs = Jobs(settings_from_env())
        print(f"Salesbench: http://{args.host}:{args.port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            with server.jobs.lock:
                for job in server.jobs.items.values():
                    job.cancel.set()
            server.jobs.pool.shutdown()


if __name__ == "__main__":
    main()
