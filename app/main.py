"""FastAPI app for the document Q&A service. Runs locally with uvicorn and on AWS Lambda through Mangum."""

from fastapi import FastAPI
from pydantic import BaseModel

from app import __version__
from app.settings import get_settings


class Health(BaseModel):
    status: str
    stage: str
    version: str


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="docqa", version=__version__)

    @app.get("/health", response_model=Health)
    def health() -> Health:
        # Day 3 adds a database check (SELECT 1 through the RDS Data API).
        return Health(status="ok", stage=settings.stage, version=__version__)

    return app


app = create_app()
