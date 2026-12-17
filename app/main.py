"""FastAPI app for the document Q&A service. Runs locally with uvicorn and on AWS Lambda through Mangum."""

import logging
import time
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, StringConstraints

from app import __version__
from app.db import DatabaseStarting
from app.documents import Search, Strategy
from app.settings import get_settings

if TYPE_CHECKING:
    from app.service import Service

log = logging.getLogger("docqa")

BUSY = {"ThrottlingException", "ServiceUnavailableException", "ModelNotReadyException", "ModelTimeoutException"}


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


@lru_cache
def get_service() -> "Service":
    # Imported on the first question: LangChain takes a while to load, and /health doesn't need it.
    from app.service import Service

    return Service.from_settings(get_settings())


ServiceDep = Annotated["Service", Depends(get_service)]


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="docqa", version=__version__)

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

    if settings.stage == "local":  # on AWS, /ask takes only signed requests, which a plain page can't make

        @app.get("/", include_in_schema=False)
        def page() -> FileResponse:
            return FileResponse(Path(__file__).with_name("page.html"))

    @app.post("/ask", response_model=AskResponse)
    def ask(request: AskRequest, service: ServiceDep) -> AskResponse:
        from langchain_core.exceptions import ModelRateLimitError

        from app.answer import ModelOutputError
        from app.service import DEMO_WORKSPACE

        started = time.monotonic()
        try:
            answer = service.ask(
                request.question,
                workspace_id=DEMO_WORKSPACE,
                strategy=request.strategy,
                search=request.search,
                k=request.k,
            )
        except DatabaseStarting as error:
            raise HTTPException(503, "The database is waking up. Try again shortly.", {"Retry-After": "10"}) from error
        except ModelOutputError as error:
            log.warning("model output unusable: %s", error)
            raise HTTPException(502, "The model's reply couldn't be used. Try again.") from error
        except ModelRateLimitError as error:
            log.warning("model limit reached")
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
        return AskResponse.model_validate(answer, from_attributes=True)

    return app


def _ms(started: float) -> int:
    return round((time.monotonic() - started) * 1000)


app = create_app()
