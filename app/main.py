"""FastAPI app for the document Q&A service. Runs locally with uvicorn and on AWS Lambda through Mangum."""

import logging
import math
import time
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, StringConstraints

from app import __version__
from app.country import in_india
from app.db import DatabaseStarting
from app.documents import Search, Strategy
from app.limits import TooManyQuestions, answer_by, count_question
from app.settings import get_settings

if TYPE_CHECKING:
    from app.service import Service

log = logging.getLogger("docqa")

BUSY = {"ThrottlingException", "ServiceUnavailableException", "ModelNotReadyException", "ModelTimeoutException"}


# The browser keeps the page for 5 minutes, and no other site can show it inside its own.
PAGE_HEADERS = {
    "Cache-Control": "max-age=300",
    "Content-Security-Policy": "frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}

NO_NUL = r"^[^\x00]*$"  # PostgreSQL can't store or compare that character


class Health(BaseModel):
    status: str
    stage: str
    version: str
    database: str | None = None


class AskRequest(BaseModel):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000, pattern=NO_NUL)]
    strategy: Strategy = "fixed"
    search: Search = "vector"
    k: int = Field(default=5, ge=1, le=20, description="How many chunks the model gets to read")


class CitationOut(BaseModel):
    document: str
    page: int
    section: str
    quote: str


class AskResponse(BaseModel):
    answer: str
    citations: list[CitationOut]
    confidence: Literal["high", "medium", "low"] | None
    refused: bool
    reason: Literal["blocked", "not_found", "not_verified"] | None = None
    words_only: bool = False  # today's search by meaning is used up, so this answer had to do without it
    questions_left: int | None = None  # today, for everyone together. Only the public demo counts them.


@lru_cache
def get_service() -> "Service":
    # Imported on the first question: LangChain takes a while to load, and /health doesn't need it.
    from app.service import Service

    return Service.from_settings(get_settings())


async def only_from_india(request: Request) -> None:
    # API Gateway fills in the address itself, so a visitor can't make one up with a header.
    if not request.client or not in_india(request.client.host):
        raise HTTPException(403, "This demo is open to visitors in India only.")


async def now() -> float:
    return time.monotonic()


ServiceDep = Annotated["Service", Depends(get_service)]
# Stands before the service in /ask, so it also counts the seconds that the first question needs to load everything.
Started = Annotated[float, Depends(now)]


def create_app() -> FastAPI:
    settings = get_settings()
    # No pages about the API where everyone can look: the page is all they need.
    public = {"openapi_url": None, "dependencies": [Depends(only_from_india)]} if settings.public_page else {}
    app = FastAPI(title="docqa", version=__version__, **public)

    @app.get("/health", response_model=Health, response_model_exclude_none=True)
    def health() -> Health:
        """Open to everyone, so it stays cheap: no database, no model."""
        return Health(status="ok", stage=settings.stage, version=__version__)

    @app.get("/health/db", response_model=Health)
    def health_db() -> Health:
        """Runs one query. On AWS it needs a signed request: each call wakes Aurora up, and Aurora bills while awake."""
        result = Health(status="ok", stage=settings.stage, version=__version__, database="ok")
        try:
            get_service().db.execute("SELECT 1 AS one")
        except DatabaseStarting:
            result.database = "starting"
        except Exception:
            log.exception("database check failed")
            result.status, result.database = "degraded", "unavailable"
        return result

    # On AWS /ask takes only signed requests, which a plain page can't make. Only the public demo leaves it open.
    if settings.stage == "local" or settings.public_page:
        html = Path(__file__).with_name("page.html").read_text(encoding="utf-8")
        if settings.models == "gemini":  # then what is typed goes to Google, so the page has to say it
            html = html.replace('<aside id="gemini" hidden>', '<aside id="gemini">')
        if settings.questions_a_day:  # only the limits: reading today's count would wake the database for every visitor
            limits = f"{settings.questions_a_day} questions a day and {settings.questions_a_minute} a minute"
            html = html.replace(
                '<p id="limits" hidden><span>', f'<p id="limits"><span>Free demo: {limits}, shared by everyone.'
            )

        @app.get("/", include_in_schema=False)
        def page() -> HTMLResponse:
            return HTMLResponse(html, headers=PAGE_HEADERS)

    @app.post("/ask", response_model=AskResponse)
    def ask(request: AskRequest, started: Started, service: ServiceDep) -> AskResponse:
        from app.answer import MODEL_BUSY, ModelOutputError
        from app.service import DEMO_WORKSPACE

        left = None
        try:
            if settings.questions_a_day:
                left = count_question(service.db, a_day=settings.questions_a_day, a_minute=settings.questions_a_minute)
            with answer_by(started + (settings.answer_seconds or math.inf)):
                answer = service.ask(
                    request.question,
                    workspace_id=DEMO_WORKSPACE,
                    strategy=request.strategy,
                    search=request.search,
                    k=request.k,
                )
        except TooManyQuestions as error:
            raise HTTPException(429, str(error)) from error
        except DatabaseStarting as error:
            raise HTTPException(503, "The database is waking up. Try again shortly.", {"Retry-After": "10"}) from error
        except ModelOutputError as error:
            log.warning("model output unusable: %s", error)
            raise HTTPException(502, "The model's reply couldn't be used. Try again.") from error
        except MODEL_BUSY as error:
            log.warning("model busy: %s", type(error).__name__)
            raise HTTPException(503, "The model is busy. Try again shortly.", {"Retry-After": "30"}) from error
        except (BotoCoreError, ClientError) as error:
            code = error.response["Error"]["Code"] if isinstance(error, ClientError) else type(error).__name__
            log.exception("AWS call failed: %s", code)
            if code in BUSY:
                raise HTTPException(503, "The model is busy. Try again shortly.", {"Retry-After": "5"}) from error
            raise HTTPException(502, "A service this depends on failed.") from error
        # The question itself stays out of the logs: it may be private.
        log.info(
            "ask refused=%s reason=%s citations=%d ms=%d",
            answer.refused,
            answer.reason,
            len(answer.citations),
            _ms(started),
        )
        return AskResponse.model_validate(answer, from_attributes=True).model_copy(update={"questions_left": left})

    return app


def _ms(started: float) -> int:
    return round((time.monotonic() - started) * 1000)


app = create_app()
