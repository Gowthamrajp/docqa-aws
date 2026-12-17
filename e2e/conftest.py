"""Starts the real app with its example documents and opens it in a browser. Offline models, so no AWS and no cost.

pytest e2e                  hidden browser
pytest e2e --headed         watch it
"""

import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn
from playwright.sync_api import Page

from app.db import PostgresDatabase
from app.ingest.pipeline import ingest
from app.main import create_app, get_service
from app.offline import QuotingChat, WordCountEmbeddings
from app.service import DEMO_WORKSPACE, Service
from eval.corpus import build
from scripts.local_db import throwaway
from scripts.migrate import migrate


@pytest.fixture(scope="session")
def base_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """pytest-playwright reads this fixture, so tests can say page.goto("/")."""
    with throwaway(tmp_path_factory.mktemp("pg")) as url:
        db = PostgresDatabase.connect(url)
        migrate(db)
        embedder = WordCountEmbeddings()
        for pdf in build(tmp_path_factory.mktemp("pdf")):
            ingest(db, embedder, pdf, workspace_id=DEMO_WORKSPACE)

        app = create_app()
        service = Service(db, embedder, QuotingChat())
        app.dependency_overrides[get_service] = lambda: service
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="warning"))
        thread = threading.Thread(target=server.run)
        thread.start()
        while not server.started:
            assert thread.is_alive(), "the app didn't start"
            time.sleep(0.05)
        yield f"http://127.0.0.1:{port}"
        server.should_exit = True
        thread.join()


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args: dict) -> dict:
    """On a Windows PC, use the Chrome that's already there. The pipeline installs Playwright's own."""
    chrome = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")
    return {**browser_type_launch_args, "channel": "chrome"} if chrome.exists() else browser_type_launch_args


@pytest.fixture
def ask_page(page: Page) -> "AskPage":
    ask = AskPage(page)
    page.goto("/")
    return ask


class AskPage:
    """The page as a user sees it: labels and roles, no CSS classes."""

    def __init__(self, page: Page):
        self.page = page
        self.question = page.get_by_label("Question", exact=True)
        self.button = page.get_by_role("button", name="Ask")
        self.answer = page.get_by_role("region", name="Answer")
        self.quotes = self.answer.get_by_role("blockquote")
        self.error = page.get_by_role("alert")

    def ask(self, question: str) -> None:
        self.question.fill(question)
        self.button.click()
