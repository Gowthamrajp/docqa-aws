"""What keeps a public page inside a free limit: so many questions a day and a minute, and so many seconds an answer.

Only the public demo sets these (infra/lib/public-demo.ts). Anywhere else nothing is counted and nothing is in a hurry.
"""

import math
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from app.db import Database

TODAY = "(now() AT TIME ZONE 'America/Los_Angeles')::date"  # Google counts its free questions from midnight there

# One statement, so two questions at the same moment can't both take the last place.
COUNT = f"""
    INSERT INTO question_counts AS c (day, questions, minute, this_minute)
    VALUES ({TODAY}, 1, date_trunc('minute', now()), 1)
    ON CONFLICT (day) DO UPDATE SET
        questions = c.questions + 1,
        minute = excluded.minute,
        this_minute = CASE WHEN c.minute = excluded.minute THEN c.this_minute + 1 ELSE 1 END
    WHERE c.questions < :a_day AND (c.minute <> excluded.minute OR c.this_minute < :a_minute)
    RETURNING questions
"""


class TooManyQuestions(RuntimeError):
    """The message is for the person who asked."""


def count_question(db: Database, *, a_day: int, a_minute: int) -> int:
    """How many questions are left today after this one."""
    if counted := db.execute(COUNT, {"a_day": a_day, "a_minute": a_minute}):
        return a_day - counted[0]["questions"]
    [today] = db.execute(f"SELECT questions FROM question_counts WHERE day = {TODAY}")
    if today["questions"] >= a_day:
        raise TooManyQuestions(
            f"This demo answers {a_day} questions a day, and today's are used up. "
            "It starts again early in the afternoon, Indian time."
        )
    raise TooManyQuestions("Many people are asking right now. Please try again in a minute.")


_end: ContextVar[float] = ContextVar("answer_by", default=math.inf)


@contextmanager
def answer_by(end: float) -> Iterator[None]:
    """AWS stops the Lambda after 29 seconds without a word, so calls to a model have to give up before that."""
    token = _end.set(end)
    try:
        yield
    finally:
        _end.reset(token)


def seconds_left() -> float:
    return _end.get() - time.monotonic()
