"""Model output contracts for prompt version analysis-v2."""
from jsonschema import Draft202012Validator


def fixed(value):
    return {"const": value}


def choice(*values):
    return {"enum": values}


def text(limit=1200):
    return {"type": "string", "minLength": 1, "maxLength": limit}


def record(**fields):
    return {"type": "object", "required": list(fields), "properties": fields, "additionalProperties": False}


def either(*schemas):
    return {"oneOf": list(schemas)}


CHART = choice("bar", "line")
DISPOSITION = record(action=choice("clarify", "unsupported"), message=text())
SQL = record(action=fixed("sql"), sql=text(16000))
REPORT = {
    "chart": CHART, "summary": text(1200),
    "claim": record(label=text(4000), value={"type": "number"}),
}
VALIDATORS = {
    role: Draft202012Validator(schema) for role, schema in {
        "Pipeline": either(record(action=fixed("sql"), sql=text(16000), chart=CHART), DISPOSITION),
        "Single": either(SQL, record(action=fixed("report"), **REPORT), DISPOSITION),
        "Planner": either(record(action=fixed("plan"), instruction=text()), DISPOSITION),
        "SQL": SQL,
        "Analyst": record(**REPORT),
        "Critic": either(record(ok=fixed(True)),
                         record(ok=fixed(False), target=choice("SQL", "Analyst"), reason=text(), evidence=text())),
        "Coordinator": either(record(action=fixed("coordinate"), instruction=text(),
                                     independent_check={"type": "boolean"}), DISPOSITION),
        "Arbiter": either(record(action=fixed("select"), index={"type": "integer", "minimum": 0}, reason=text()),
                          record(action=fixed("repair"), reason=text())),
    }.items()
}


def check(role, response):
    if not VALIDATORS[role].is_valid(response):
        raise ValueError(f"{role}: ответ не соответствует JSON-контракту роли")
