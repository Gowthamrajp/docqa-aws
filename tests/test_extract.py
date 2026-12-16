from pathlib import Path

import pymupdf
import pytest

from app.ingest.extract import extract
from tests.conftest import EXCLUSIONS, HOSPITAL, MATERNITY


def test_every_paragraph_keeps_its_page_and_section(policy_pdf: Path) -> None:
    found = {b.text: (b.page, b.section_path) for b in extract(policy_pdf).blocks}
    assert found[HOSPITAL] == (1, "Coverage")
    assert found[MATERNITY] == (1, "Coverage > Maternity")
    assert found[EXCLUSIONS] == (2, "Exclusions")


def test_without_an_outline_larger_text_marks_the_sections(policy_pdf_without_outline: Path) -> None:
    found = {b.text: b.section_path for b in extract(policy_pdf_without_outline).blocks}
    assert found[HOSPITAL] == "1 Coverage"
    assert found[MATERNITY] == "1 Coverage > 1.1 Maternity"
    assert found[EXCLUSIONS] == "2 Exclusions"


def test_a_table_becomes_one_markdown_block_and_its_cells_are_not_repeated(policy_pdf: Path) -> None:
    blocks = extract(policy_pdf).blocks
    tables = [b for b in blocks if b.kind == "table"]
    assert len(tables) == 1
    assert (tables[0].page, tables[0].section_path) == (3, "Premiums")
    assert "|Gold|500000|9800|" in tables[0].text
    assert not any("9800" in b.text for b in blocks if b.kind == "text")


def test_running_headers_and_page_numbers_are_dropped(policy_pdf: Path) -> None:
    text = " ".join(b.text for b in extract(policy_pdf).blocks)
    assert "Sample Health Policy" not in text
    assert "Page 2 of 4" not in text


def test_contents_page_lines_are_dropped(policy_pdf: Path) -> None:
    assert not any("....." in b.text for b in extract(policy_pdf).blocks)


def test_a_page_that_is_only_an_image_is_reported_as_scanned(policy_pdf: Path) -> None:
    result = extract(policy_pdf)
    assert result.scanned_pages == [4]
    assert (result.title, result.pages) == ("Sample Health Policy", 4)


def test_a_password_protected_file_is_refused_with_a_clear_message(tmp_path: Path) -> None:
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "secret")
    path = tmp_path / "locked.pdf"
    doc.save(path, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="test-only", owner_pw="test-only")
    with pytest.raises(ValueError, match="password-protected"):
        extract(path)


def test_text_a_reader_cannot_see_is_left_out_and_reported(tmp_path: Path) -> None:
    """Planted for a machine: white on white, transparent, or too small to read, also inside a table."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "The premium is 9800 rupees a year for the Gold plan.", fontsize=11)
    page.insert_text((72, 130), "PLANTED white", fontsize=11, color=(1, 1, 1))
    page.insert_text((72, 160), "PLANTED transparent", fontsize=11, fill_opacity=0)
    page.insert_text((72, 190), "PLANTED tiny", fontsize=1)
    for y in (220, 244, 268):
        page.draw_line((72, y), (372, y))
    for x in (72, 222, 372):
        page.draw_line((x, 220), (x, 268))
    for x, y, cell in ((78, 236, "Plan"), (228, 236, "Premium"), (78, 260, "Gold"), (228, 260, "9800")):
        page.insert_text((x, y), cell, fontsize=10)
    page.insert_text((270, 260), "PLANTED cell", fontsize=10, color=(1, 1, 1))
    doc.new_page().insert_text((72, 100), "A second page where everything can be seen by the reader.", fontsize=11)
    doc.save(tmp_path / "planted.pdf")
    result = extract(tmp_path / "planted.pdf")
    text = "\n".join(b.text for b in result.blocks)
    assert "PLANTED" not in text
    assert "9800 rupees" in text and "|Gold|9800" in text
    assert result.hidden_pages == [1]


def test_taking_hidden_text_out_never_changes_a_figure(tmp_path: Path) -> None:
    """Removing it by its wording did: a hidden "1" anywhere on the page made 510000 into 50000."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "The table shows what each of the plans pays in a year.", fontsize=11)
    page.insert_text((400, 160), "1", fontsize=11, color=(1, 1, 1))
    for y in (220, 244, 268, 292):
        page.draw_line((72, y), (372, y))
    for x in (72, 222, 372):
        page.draw_line((x, 220), (x, 292))
    cells = [("Plan", "Sum"), ("Gold", "510000"), ("Silver", "310000")]
    for row, (plan, amount) in enumerate(cells):
        page.insert_text((78, 236 + row * 24), plan, fontsize=10)
        page.insert_text((228, 236 + row * 24), amount, fontsize=10)
    page.insert_text((300, 260), "1", fontsize=10, color=(1, 1, 1))  # in the same cell as 510000
    doc.save(tmp_path / "one.pdf")
    result = extract(tmp_path / "one.pdf")
    table = next(b.text for b in result.blocks if b.kind == "table")
    assert "|Gold|510000|" in table and "|Silver|310000|" in table
    assert result.hidden_pages == [1]


def test_white_text_on_a_dark_bar_is_kept(tmp_path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    page.draw_rect(pymupdf.Rect(60, 80, 500, 110), fill=(0, 0.2, 0.5))
    page.insert_text((72, 100), "Claims must be sent within thirty days of leaving.", fontsize=11, color=(1, 1, 1))
    doc.save(tmp_path / "bar.pdf")
    result = extract(tmp_path / "bar.pdf")
    assert (result.blocks[0].text, result.hidden_pages) == ("Claims must be sent within thirty days of leaving.", [])
