"""Common analysis entry point for the interactive UI, CLI and experiment."""
import json
import math
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from time import monotonic
from urllib.parse import urlsplit

from . import catalog, contracts
from .backend import Backend, BudgetExceeded
from .catalog_client import fetch
from .database import Database
from .sql_guard import parse_diagnostic, validate
from .tools import make_report, query, statistics

PROMPT_VERSION = "analysis-v5"
CONFIG_VERSION = "analysis-config-v1"
PROMPTS = json.loads((Path(__file__).with_name("prompts") / (PROMPT_VERSION + ".json")).read_text(encoding="utf-8"))
VARIANTS = ("pipeline", "agent", "mas1", "mas2")
DATASETS = ("fixture", "olist")


@dataclass(frozen=True)
class Settings:
    model: str
    endpoint: str
    max_calls: int = 12
    max_tokens: int = 32000
    max_output_tokens: int = 1000
    max_seconds: float = 120
    max_attempts: int = 2
    input_price: float | None = None
    output_price: float | None = None
    currency: str = "USD"
    cancel: Event = field(default_factory=Event, repr=False, compare=False)


@dataclass
class Candidate:
    sql: str
    rows: list
    report: dict = field(default_factory=dict)

    def preview(self):
        return dict(sql=self.sql, rows=self.rows[:20], statistics=statistics(self.rows))


def settings_from_env():
    currency = os.getenv("LLM_CURRENCY", "USD")
    if currency not in ("USD", "RUB"):
        raise ValueError("LLM_CURRENCY must be USD or RUB")

    def tariff(direction):
        value = os.getenv(f"LLM_{direction}_PRICE_{currency}")
        if not value:
            return None
        rate = float(value)
        if not math.isfinite(rate) or rate < 0:
            raise ValueError("Tariffs must be finite and nonnegative")
        return rate

    settings = Settings(
        model=os.getenv("LLM_MODEL", ""),
        endpoint=os.getenv("LLM_ENDPOINT", "https://api.openai.com/v1"),
        input_price=tariff("INPUT"), output_price=tariff("OUTPUT"), currency=currency,
        max_calls=int(os.getenv("ANALYSIS_MAX_CALLS", "12")),
        max_tokens=int(os.getenv("ANALYSIS_MAX_TOKENS", "32000")),
        max_output_tokens=int(os.getenv("ANALYSIS_MAX_OUTPUT_TOKENS", "1000")),
        max_seconds=float(os.getenv("ANALYSIS_MAX_SECONDS", "120")),
        max_attempts=int(os.getenv("ANALYSIS_MAX_ATTEMPTS", "2")),
    )
    url = urlsplit(settings.endpoint)
    if not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError("Invalid LLM_ENDPOINT")
    if url.scheme != "https" and (url.scheme != "http" or url.hostname not in ("localhost", "127.0.0.1", "::1")):
        raise ValueError("LLM_ENDPOINT requires HTTPS except on loopback")
    limits = (settings.max_calls, settings.max_tokens, settings.max_output_tokens,
              settings.max_seconds, settings.max_attempts)
    if any(not math.isfinite(limit) or limit <= 0 for limit in limits):
        raise ValueError("Analysis limits must be finite and positive")
    return settings


def reader(dataset):
    if dataset == "fixture":
        return Database.from_env()
    dsn = os.getenv("OLIST_DATABASE_URL")
    if not dsn:
        raise ValueError("Укажите OLIST_DATABASE_URL")
    return Database(dsn, "olist")


def required_text(value, key, limit=1200):
    text = value.get(key)
    if not isinstance(text, str) or not text.strip() or len(text) > limit:
        raise ValueError(f"Некорректное поле JSON: {key}")
    return text


class Analysis:
    def __init__(self, dataset, question, db, backend):
        self.dataset = dataset
        self.question = question
        self.db = db
        self.backend = backend
        self.events = []
        self.context = {}
        self.first = None
        self.scored_candidates = []
        self.candidate = None
        self.status = "incomplete"
        self.message = ""
        self.problem = ""

    def check(self):
        if self.backend.args.cancel.is_set():
            raise BudgetExceeded("canceled")
        if self.backend.elapsed() >= self.backend.args.max_seconds:
            raise BudgetExceeded("deadline")

    def call(self, role, **payload):
        self.check()
        context = self.context if role != "Analyst" else {}
        response = self.backend.call(
            role, dict(question=self.question, catalog=context, **payload),
            system=PROMPTS["common"] + "\n" + PROMPTS[role],
        )
        contracts.check(role, response)
        return response

    def disposition(self, body):
        action = body.get("action")
        if action in ("clarify", "unsupported"):
            self.message = required_text(body, "message")
            self.status = action
            return True
        return False

    def execute(self, body, role="SQL", *, track=True, round_number=None, primary=False):
        self.check()
        start = monotonic()
        event = dict(kind="sql", role=role, first_candidate=(self.first is None if track else primary))
        if round_number is not None:
            event["round"] = round_number
        candidate = None
        try:
            if body.get("action") != "sql":
                raise ValueError("Ожидалось действие sql")
            statement = required_text(body, "sql", 16000)
            event["sql"] = statement
            statement = validate(statement, self.db.schema, catalog.allowed_tables(self.dataset))
            remaining = self.backend.args.max_seconds - self.backend.elapsed()
            rows = query(self.db, statement, timeout=min(2, remaining), guarded=True)
            candidate = Candidate(statement, rows)
            self.scored_candidates.append(rows)
            event.update(rows=len(rows), result_rows=rows)
        except Exception as exc:
            code = getattr(exc, "sqlstate", None)
            event["error"] = code or type(exc).__name__
            diagnostic = parse_diagnostic(exc)
            if diagnostic:
                event["reason"] = diagnostic
            elif isinstance(exc, ValueError):
                event["reason"] = str(exc)
            raise
        finally:
            event["seconds"] = monotonic() - start
            self.events.append(event)
            if track and self.first is None:
                self.first = candidate or Candidate("", [])
        return candidate

    def deliver(self, candidate, body):
        self.check()
        if not isinstance(body.get("claim"), dict):
            raise ValueError("Некорректное числовое утверждение")
        if type(body["claim"].get("value")) not in (int, float):
            raise ValueError("Некорректное значение в числовом утверждении")
        candidate.report = make_report(candidate.rows, body)

    def pipeline(self):
        body = self.call("Pipeline")
        if self.disposition(body):
            return
        self.candidate = self.execute(body, "Pipeline")
        leader = statistics(self.candidate.rows)["leader"]
        self.deliver(self.candidate, dict(
            chart=body.get("chart"), claim=leader,
            summary=f"Наибольшее значение в таблице: {leader['label']} — {leader['value']:.6g}.",
        ))
        self.status = "answered"

    def agent(self):
        attempts = 0
        while self.backend.calls < self.backend.args.max_calls:
            try:
                payload = self.candidate.preview() if self.candidate else {}
                body = self.call("Single", last_error=self.problem, **payload)
                if self.disposition(body):
                    return
                action = body.get("action")
                if action == "sql":
                    if attempts >= self.backend.args.max_attempts:
                        raise BudgetExceeded("sql_attempt_limit")
                    attempts += 1
                    self.candidate = None
                    self.candidate = self.execute(body, "Single")
                    self.problem = ""
                elif action == "report" and self.candidate:
                    self.deliver(self.candidate, body)
                    self.status = "answered"
                    return
                else:
                    raise ValueError("Недопустимое действие агента")
            except BudgetExceeded:
                raise
            except Exception as exc:
                self.record_problem("Single", exc)
                if not self.backend.usage_known:
                    raise BudgetExceeded("usage_unknown") from None
        raise BudgetExceeded("call_limit")

    def record_problem(self, role, exc):
        code = getattr(exc, "sqlstate", None)
        message = parse_diagnostic(exc) or (str(exc) if type(exc) is ValueError else code or type(exc).__name__)
        if code in {"42703", "42702", "42803", "42804", "42883"}:
            message += ": " + exc.diag.message_primary
        self.problem = message[:400]
        self.events.append(dict(kind="error", role=role, message=self.problem))

    def mas1(self, critic):
        target = "SQL"
        for _ in range(self.backend.args.max_attempts):
            role = "Planner"
            try:
                if target == "SQL" or self.candidate is None:
                    plan = self.call(role, last_error=self.problem)
                    if self.disposition(plan):
                        return
                    if plan.get("action") != "plan":
                        raise ValueError("Ожидалось действие plan")
                    instruction = required_text(plan, "instruction")
                    self.events.append(dict(kind="plan", role=role, instruction=instruction))
                    role = "SQL"
                    self.candidate = None
                    self.candidate = self.execute(self.call(role, instruction=instruction, last_error=self.problem))
                role = "Analyst"
                self.deliver(self.candidate, self.call(role, last_error=self.problem, **self.candidate.preview()))
                if not critic:
                    self.status = "answered"
                    return
                role = "Critic"
                verdict = self.call(role, result=self.candidate.preview(), report=self.candidate.report)
                if verdict.get("ok") is True:
                    self.events.append(dict(kind="verification", role=role, accepted=True))
                    self.status = "answered"
                    return
                if verdict.get("ok") is not False or verdict.get("target") not in ("SQL", "Analyst"):
                    raise ValueError("Некорректный вердикт Critic")
                target = verdict["target"]
                evidence = required_text(verdict, "evidence")
                self.problem = required_text(verdict, "reason") + " (" + evidence + ")"
                self.events.append(dict(kind="verification", role=role, accepted=False,
                                        target=target, reason=self.problem))
            except BudgetExceeded:
                raise
            except Exception as exc:
                self.record_problem(role, exc)
                if not self.backend.usage_known:
                    raise BudgetExceeded("usage_unknown") from None
                target = "Analyst" if role in ("Analyst", "Critic") else "SQL"
        raise BudgetExceeded("repair_limit")

    def worker(self, instruction, lens, round_number, primary, last_error=""):
        try:
            return self.execute(
                self.call("SQL", instruction=instruction, independent_focus=lens, last_error=last_error),
                lens, track=False, round_number=round_number, primary=primary,
            )
        except BudgetExceeded as exc:
            self.events.append(dict(kind="error", role=lens, message=str(exc)))
        except Exception as exc:
            self.events.append(dict(kind="error", role=lens,
                                    message=parse_diagnostic(exc) or getattr(exc, "sqlstate", None) or type(exc).__name__))
        return None

    def mas2(self):
        plan = self.call("Coordinator")
        if self.disposition(plan):
            return
        if plan.get("action") != "coordinate" or type(plan.get("independent_check")) is not bool:
            raise ValueError("Некорректный план координатора")
        instruction = required_text(plan, "instruction")
        independent = plan["independent_check"]
        self.events.append(dict(kind="plan", role="Coordinator", instruction=instruction, parallel=independent))
        for attempt in range(self.backend.args.max_attempts):
            current = instruction if not self.problem else instruction + "\nИсправление: " + self.problem
            lenses = ("Основной SQL", "Независимый SQL, проверь зерно и альтернативный способ")
            if independent and attempt == 0:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    jobs = [pool.submit(self.worker, current, lens, 1, i == 0) for i, lens in enumerate(lenses)]
                    outcomes = [job.result() for job in jobs]
            else:
                outcomes = [self.worker(current, lenses[0], attempt + 1, attempt == 0, self.problem)]
            if self.first is None:
                self.first = outcomes[0] or Candidate("", [])
            candidates = [candidate for candidate in outcomes if candidate]
            if not candidates:
                diagnostics = [e for e in self.events if e.get("kind") == "sql"
                               and e.get("round") == attempt + 1 and e.get("error")]
                self.problem = "\n".join(
                    e["role"] + ": " + e.get("reason", e["error"])
                    for e in sorted(diagnostics, key=lambda e: e["role"])
                ) or "Не получен SQL, который выполняется"
                if not self.backend.usage_known:
                    raise BudgetExceeded("usage_unknown")
                if attempt + 1 < self.backend.args.max_attempts:
                    plan = self.call("Coordinator", last_error=self.problem)
                    if self.disposition(plan):
                        return
                    if plan.get("action") != "coordinate":
                        raise ValueError("Некорректный план координатора")
                    instruction = required_text(plan, "instruction")
                    self.events.append(dict(kind="plan", role="Coordinator", instruction=instruction,
                                            parallel=False, last_error=self.problem))
                continue
            self.candidate = candidates[0]
            candidates_preview = [candidate.preview() for candidate in candidates]
            signatures = [sorted((row["label"], row["value"]) for row in candidate.rows)
                          for candidate in candidates]
            comparisons = [signatures[0] == signature for signature in signatures[1:]]
            decision = self.call("Arbiter", candidates=candidates_preview, exact_table_agreement=comparisons)
            action = decision.get("action")
            reason = required_text(decision, "reason")
            if action == "repair":
                self.problem = reason
                self.events.append(dict(kind="arbitration", role="Arbiter", reason=reason, action=action))
                continue
            index = decision.get("index")
            if action != "select" or type(index) is not int or not 0 <= index < len(candidates):
                raise ValueError("Некорректный выбор арбитра")
            selected_role = [lens for lens, outcome in zip(lenses, outcomes) if outcome][index]
            self.events.append(dict(kind="arbitration", role="Arbiter", reason=reason, index=index,
                                    round=attempt + 1, selected_role=selected_role))
            self.candidate = candidates[index]
            self.deliver(self.candidate, self.call("Analyst", **self.candidate.preview()))
            self.status = "answered"
            return
        raise BudgetExceeded("repair_limit")


def run(question, variant, dataset, settings, *, critic=True, semantic=True, db=None, backend=None):
    if variant not in VARIANTS or dataset not in DATASETS:
        raise ValueError("Неизвестная архитектура или датасет")
    if not isinstance(question, str) or not question.strip() or len(question) > 4000:
        raise ValueError("Введите вопрос до 4000 символов")
    backend = backend or Backend("live", settings)
    analysis = Analysis(dataset, question, db or reader(dataset), backend)
    stop = None
    try:
        analysis.check()
        analysis.context = fetch(dataset, semantic, analysis.events, min(10, settings.max_seconds))
        if variant == "mas1":
            analysis.mas1(critic)
        else:
            getattr(analysis, variant)()
    except BudgetExceeded as exc:
        stop = str(exc)
    except Exception as exc:
        analysis.record_problem(variant, exc)
        stop = "error"
    if settings.cancel.is_set():
        analysis.status = "canceled"
        analysis.message = ""
        stop = "canceled"
    metrics = backend.metrics()
    metrics.update(sql_calls=sum(e["kind"] == "sql" for e in analysis.events),
                   mcp_calls=sum(e["kind"] == "mcp" for e in analysis.events))
    candidate = analysis.candidate
    completed = analysis.status == "answered"
    return dict(
        question=question, variant=variant, dataset=dataset, model=settings.model,
        prompt_version=PROMPT_VERSION, catalog_version=catalog.VERSION, config_version=CONFIG_VERSION,
        critic=critic, semantic_catalog=semantic, status=analysis.status,
        reason=stop or analysis.status, message=analysis.message,
        sql=candidate.sql if candidate else "", rows=candidate.rows if completed else [],
        report=candidate.report if completed else {}, metrics=metrics, steps=analysis.events,
        llm_trace=sorted(backend.events, key=lambda event: event["call"]),
        first_rows=analysis.first.rows if analysis.first else None,
        intermediate_rows=analysis.scored_candidates,
    )
