"""Private reference set. The analysis service accepts only the question."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Task:
    id: str
    question: str
    sql: str = ""
    chart: str = "bar"
    scalar: bool = False
    expected_status: str = "answered"
    concepts: tuple[str, ...] = ()
