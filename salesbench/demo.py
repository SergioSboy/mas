"""Deterministic responses for exercising the shared analysis flow without an LLM."""
import re
from dataclasses import replace

from .backend import Backend
from .service import run

TOTAL = "SELECT 'Всего заказов' label, COUNT(*) value FROM orders"
TOTAL_QUESTIONS = {
    "сколько всего заказов", "сколько заказов", "сколько всего заказов в olist",
    "сколько всего заказов с любым статусом", "сколько всего заказов в olist с любым статусом",
}
GROUP_QUESTIONS = {"сколько заказов по статусам", "покажи число заказов по статусам"}
MONTH_QUESTION = "сколько заказов по месяцам"


class DemoBackend(Backend):
    def __init__(self, dataset, settings):
        super().__init__("demo", settings)
        self.status_field = "order_status" if dataset == "olist" else "status"
        self.date_field = "order_purchase_timestamp" if dataset == "olist" else "date"

    def scripted(self, role, board):
        question = " ".join(re.sub(r"[?!.]", "", board["question"].lower()).split())
        chart = "bar"
        if question in TOTAL_QUESTIONS:
            statement = TOTAL
        elif question in GROUP_QUESTIONS or question == MONTH_QUESTION:
            group = self.status_field
            order = "2 DESC, 1"
            if question == MONTH_QUESTION:
                group = f"to_char({self.date_field}, 'YYYY-MM')"
                order = "1"
                chart = "line"
            statement = f"SELECT {group} label, COUNT(*) value FROM orders GROUP BY 1 ORDER BY {order}"
        else:
            return dict(action="clarify",
                        message="В демо доступны заказы всего, по статусам и по месяцам. Выберите пример под полем вопроса.")

        if role == "Planner":
            return dict(action="plan", instruction="Посчитать записи таблицы заказов.")
        if role == "Coordinator":
            return dict(action="coordinate", instruction="Посчитать записи таблицы заказов.", independent_check=True)
        if role == "Arbiter":
            return dict(action="select", index=0, reason="Кандидаты считают записи таблицы заказов.")
        if role == "Critic":
            return dict(ok=True)
        if role == "Analyst" or (role == "Single" and board.get("rows")):
            leader = board["statistics"]["leader"]
            summary = (
                f"Всего заказов: {leader['value']}." if question in TOTAL_QUESTIONS
                else f"Больше всего заказов со статусом «{leader['label']}»: {leader['value']}."
            )
            if question == MONTH_QUESTION:
                summary = f"Максимум за месяц — {leader['value']} заказов ({leader['label']})."
            result = dict(chart=chart, summary=summary, claim=leader)
            if role == "Single":
                result["action"] = "report"
            return result
        if role == "Pipeline":
            return dict(action="sql", sql=statement, chart=chart)
        if "Независимый SQL" in board.get("independent_focus", ""):
            if statement == TOTAL:
                statement = "SELECT 'Всего заказов' label, COALESCE(SUM(1), 0) value FROM orders"
            else:
                statement = (
                    f"WITH grouped AS (SELECT {group} label, SUM(1) value FROM orders GROUP BY 1) "
                    f"SELECT label, value FROM grouped ORDER BY {order}"
                )
        return dict(action="sql", sql=statement)


def run_demo(question, variant, dataset, settings):
    settings = replace(settings, model="demo-scripted-v1")
    result = run(question, variant, dataset, settings, backend=DemoBackend(dataset, settings))
    metrics = result["metrics"]
    metrics["demo_steps"] = metrics["calls"]
    metrics["calls"] = 0
    return dict(result, demo=True)
