"""Shared fixtures: a small PDF built on the fly, so the tests need no downloaded documents."""

from collections.abc import Iterator
from pathlib import Path

import pymupdf
import pytest

from app.db import PostgresDatabase
from scripts.migrate import migrate

A4 = pymupdf.paper_rect("a4")

HOSPITAL = (
    "The policy pays for a hospital stay of at least twenty-four hours. Room rent is limited to one percent of the sum "
    "insured for each day. Claims must reach the insurer within thirty days of discharge."
)
EXCLUSIONS = (
    "Cosmetic surgery is not covered unless it follows an accident. Treatment outside India is not covered. "
    "Experimental treatment is never covered."
)
MATERNITY = "Maternity costs are covered after a waiting period of nine months from the start date of the policy."
ROWS = [["Plan", "Sum insured", "Premium"], ["Silver", "300000", "6500"], ["Gold", "500000", "9800"]]


def _page(doc: pymupdf.Document, number: int) -> pymupdf.Page:
    page = doc.new_page(width=A4.width, height=A4.height)
    page.insert_text((72, 40), "Sample Health Policy", fontsize=8)
    page.insert_text((280, 815), f"Page {number} of 4", fontsize=8)
    return page


def _paragraph(page: pymupdf.Page, y: float, text: str) -> None:
    page.insert_textbox(pymupdf.Rect(72, y, 520, y + 90), text, fontsize=11)


def _table(page: pymupdf.Page, top: float) -> None:
    for r in range(len(ROWS) + 1):
        page.draw_line((72, top + r * 24), (432, top + r * 24))
    for c in range(len(ROWS[0]) + 1):
        page.draw_line((72 + c * 120, top), (72 + c * 120, top + len(ROWS) * 24))
    for r, row in enumerate(ROWS):
        for c, cell in enumerate(row):
            page.insert_text((78 + c * 120, top + r * 24 + 16), cell, fontsize=10)


def build_policy(path: Path, outline: bool = True) -> Path:
    """Four pages: two sections with text, one with a table, and a page that is only an image (scanned)."""
    doc = pymupdf.open()
    page = _page(doc, 1)
    page.insert_text((72, 66), "Exclusions ...................................... 2", fontsize=11)
    page.insert_text((72, 90), "1 Coverage", fontsize=18)
    _paragraph(page, 110, HOSPITAL)
    page.insert_text((72, 230), "1.1 Maternity", fontsize=14)
    _paragraph(page, 250, MATERNITY)
    page = _page(doc, 2)
    page.insert_text((72, 90), "2 Exclusions", fontsize=18)
    _paragraph(page, 110, EXCLUSIONS)
    page = _page(doc, 3)
    page.insert_text((72, 90), "3 Premiums", fontsize=18)
    _paragraph(page, 110, "The yearly premium depends on the plan you choose.")
    _table(page, 170)
    page = doc.new_page(width=A4.width, height=A4.height)
    pix = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 60, 60))
    pix.clear_with(200)
    page.insert_image(pymupdf.Rect(72, 72, 400, 600), pixmap=pix)
    doc.set_metadata({"title": "Sample Health Policy"})
    if outline:
        doc.set_toc([[1, "Coverage", 1], [2, "Maternity", 1], [1, "Exclusions", 2], [1, "Premiums", 3]])
    doc.save(path)
    doc.close()
    return path


@pytest.fixture(scope="session")
def policy_pdf(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_policy(tmp_path_factory.mktemp("pdf") / "policy.pdf")


@pytest.fixture(scope="session")
def policy_pdf_without_outline(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_policy(tmp_path_factory.mktemp("pdf") / "plain.pdf", outline=False)


@pytest.fixture(scope="session")
def database_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """A throwaway PostgreSQL with pgvector, so the tests run the same SQL that Aurora will."""
    import pixeltable_pgserver

    server = pixeltable_pgserver.get_server(tmp_path_factory.mktemp("pg"), cleanup_mode="delete")
    yield server.get_uri()
    server.cleanup()


@pytest.fixture(scope="session")
def migrated(database_url: str) -> PostgresDatabase:
    db = PostgresDatabase.connect(database_url)
    migrate(db)
    return db


@pytest.fixture
def db(migrated: PostgresDatabase) -> PostgresDatabase:
    migrated.execute("TRUNCATE documents CASCADE")
    return migrated
