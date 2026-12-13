"""Interchangeable scripted demonstration and real JSON LLM adapter."""
import json
import os
import time
from pathlib import Path
from threading import Lock
import urllib.error
import urllib.request
from .templates import TEMPLATES, intent
from .tools import statistics

PROMPTS = json.loads((Path(__file__).with_name("prompts") / "fixture-v1.json").read_text(encoding="utf-8"))



class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


LIVE_HTTP = urllib.request.build_opener(NoRedirect())


class BudgetExceeded(RuntimeError):
    pass


class Backend:
    def __init__(self, mode, args):
        self.mode=mode
        self.args=args
        self.started=time.monotonic()
        self.calls=0
        self.input_tokens=0
        self.output_tokens=0
        self.usage_known=True
        self.events=[]
        self.lock=Lock()
        self.pending=0
        self.cancel=getattr(args, "cancel", None)

    def elapsed(self):
        return time.monotonic()-self.started

    def call(self, role, board, *, system=None):
        text = json.dumps(board, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        versioned = system is not None
        system = (system or PROMPTS[role]) + "\nОтвет только в формате JSON."
        chars = len(system) + len(text)
        estimate = max(chars // 2, len((system + text).encode("utf-8")) // 3) if versioned else len((system + text).encode("utf-8"))
        reserve = estimate + 256 + self.args.max_output_tokens
        with self.lock:
            if self.cancel is not None and self.cancel.is_set():
                raise BudgetExceeded("canceled")
            if self.calls >= self.args.max_calls or self.elapsed() >= self.args.max_seconds:
                raise BudgetExceeded("Лимит вызовов или времени")
            if self.mode == "live" and (
                not self.usage_known
                or self.input_tokens + self.output_tokens + self.pending + reserve > self.args.max_tokens
            ):
                raise BudgetExceeded("Недостаточно общего токен-бюджета для следующего вызова")
            self.calls += 1
            self.pending += reserve
            event = dict(kind="llm", role=role, call=self.calls, model=self.args.model)
        if not versioned:
            event["request"] = json.loads(text)
        start=time.monotonic()
        usage_pair = (None, None)
        try:
            if self.mode=='demo':
                result=self.scripted(role,board)
                event['usage']=dict(input_tokens=0,output_tokens=0)
            else:
                payload = dict(
                    model=self.args.model,
                    messages=[
                        dict(role="system", content=system),
                        dict(role="user", content=text),
                    ],
                    response_format=dict(type="json_object"),
                    max_completion_tokens=self.args.max_output_tokens,
                )

                if (
                    self.args.model == "qwen/qwen3.6-flash"
                    and self.args.endpoint.rstrip("/")
                    == "https://polza.ai/api/v1"
                ):
                    payload["reasoning"] = {"enabled": False}
                    event["reasoning_requested"] = False

                request = urllib.request.Request(
                    self.args.endpoint.rstrip("/") + "/chat/completions",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": "Bearer " + os.environ["OPENAI_API_KEY"],
                    },
                    method="POST",
                )
                timeout=min(45,max(0.1,self.args.max_seconds-self.elapsed()))
                open_request = LIVE_HTTP.open if versioned else urllib.request.urlopen
                with open_request(request, timeout=timeout) as response:
                    body=json.load(response)
                usage=body.get('usage') or {}
                inp,out=usage.get('prompt_tokens'),usage.get('completion_tokens')
                usage_pair = tuple(value if type(value) is int and value >= 0 else None for value in (inp, out))
                event["usage"] = dict(zip(("input_tokens", "output_tokens"), usage_pair))
                if versioned:
                    for field in ("model", "provider", "system_fingerprint"):
                        if isinstance(body.get(field), str):
                            event[f"reported_{field}"] = body[field][:200]
                choice = body["choices"][0]
                event["finish_reason"] = choice.get("finish_reason")

                details = usage.get("completion_tokens_details") or {}
                reasoning_tokens = details.get("reasoning_tokens")

                if type(reasoning_tokens) is int:
                    event["reasoning_tokens"] = reasoning_tokens

                content = choice["message"].get("content")

                event["content_length"] = (
                    len(content) if isinstance(content, str) else 0
                )

                result = json.loads(content or "")
            if not isinstance(result,dict):
                raise ValueError('Модель вернула не JSON-объект')
            if not versioned:
                event["response"] = result
            return result
        except urllib.error.HTTPError as exc:
            # Do not persist headers, API key or provider response body.
            event['error']=f'HTTP {exc.code}'
            raise RuntimeError(event['error']) from None
        except Exception as exc:
            event['error']=type(exc).__name__ if versioned else str(exc)
            raise
        finally:
            event['seconds']=time.monotonic()-start
            with self.lock:
                self.pending -= reserve
                if self.mode == "live":
                    if None in usage_pair:
                        self.usage_known = False
                    self.input_tokens += usage_pair[0] or 0
                    self.output_tokens += usage_pair[1] or 0
                self.events.append(event)

    def scripted(self, role, board):
        """Fixed responses are intentional teaching fixtures, not LLM reasoning."""
        name=intent(board['question'])
        if role=='Planner':
            return dict(subquestions=['Определить фильтры и группировку','Выполнить SQL','Сформировать и проверить отчёт'],steps=[dict(role=r,instruction=i) for r,i in [('SQL','Верни итоговую таблицу с учётом ошибок'),('Analyst','Посчитай статистику и выбери график'),('Critic','Проверь правила учёта продаж')]])
        if role in ('SQL','Single') and (role=='SQL' or not board.get('rows')):
            sql=TEMPLATES[name]
            if not board.get('errors'):
                if name=='average':
                    sql=sql.replace('AVG(o.total)','AVG(o.amount)')
                elif name=='total':
                    sql=sql.replace(" WHERE status='completed'",'')
            return dict(action='sql',sql=sql)
        if role in ('Analyst','Single'):
            leader=statistics(board['rows'])['leader']
            return dict(action='report',chart='line' if name=='monthly' else 'bar',summary=f"Наибольшее значение: {leader['label']} = {leader['value']:.3f}. Число групп: {len(board['rows'])}.",claim=leader)
        if role=='Critic':
            if "status='completed'" not in board['sql']:
                return dict(ok=False,target='SQL',reason='Нет фильтра завершённых заказов, в выручку попали отмены')
            return dict(ok=True,target='SQL',reason='Проверка демонстрационного правила пройдена')
        raise ValueError('Неизвестная роль')

    def metrics(self):
        known=self.usage_known
        cost=0.0 if self.mode=='demo' else None
        if self.mode=='live' and known and self.args.input_price is not None and self.args.output_price is not None:
            cost=(self.input_tokens*self.args.input_price+self.output_tokens*self.args.output_price)/1_000_000
        rates = (
            (self.args.input_price, self.input_tokens),
            (self.args.output_price, self.output_tokens),
        )
        known_rates = [rate * tokens for rate, tokens in rates if rate is not None]
        lower = sum(known_rates) / 1_000_000 if known_rates else None
        if self.mode == "demo":
            lower = 0.0
        currency = getattr(self.args, "currency", "USD")
        return dict(currency=currency, cost=cost, known_cost=lower,
                    known_cost_usd=lower if currency == "USD" else None,calls=self.calls,input_tokens=self.input_tokens if known else None,output_tokens=self.output_tokens if known else None,known_input_tokens=self.input_tokens,known_output_tokens=self.output_tokens,usage_complete=known,cost_usd=cost if currency == "USD" else None,seconds=self.elapsed())
