"""Read a PDF into blocks that remember where they came from: page, section path, and whether they're text or a table.

    python -m app.ingest.extract file.pdf        prints the blocks, to check a new kind of document by eye

Section paths come from the PDF's own outline when it has one. Without an outline, a short line that is clearly larger
than the body text, or all bold, counts as a heading.
"""

import re
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from app.documents import Block, Extraction

pymupdf.no_recommend_layout()  # it prints an advert for a separate package on first use

SCANNED_BELOW_CHARS = 30  # a page with less text than this is an image of a page; it needs OCR (build day 5)
HEADING_SIZE_RATIO = 1.15
HEADING_MAX_CHARS = 150
MARGIN = 0.08  # running headers and footers sit in the top and bottom 8% of a page
# "Introduction ........ 2": a contents page names every topic and explains none, so it would match most questions.
CONTENTS_LINE = re.compile(r"(?:\.\s?){5,}\s*\d*\s*$")
BOLD = 16  # PyMuPDF's bold bit in a span's flags
UNREADABLE_SIZE = 3  # points; nobody can read this, but a model can


@dataclass
class _Raw:
    """A paragraph as PyMuPDF sees it, before we know which section it's in."""

    page: int
    bbox: tuple[float, float, float, float]
    text: str
    size: float
    bold: bool


def _norm(text: str) -> str:
    return re.sub(r"\W+", " ", text).strip().lower()


def _join_lines(lines: list[str]) -> str:
    """Undo line wrapping. A hyphen between two lowercase letters at a line end is a split word."""
    text = "\n".join(line.strip() for line in lines if line.strip())
    text = re.sub(r"(?<=[a-z])-\n(?=[a-z])", "", text)
    return re.sub(r"\s*\n\s*", " ", text)


class _Visible:
    """Tells text a reader can see from text planted for a machine: transparent, tiny, or white on white."""

    def __init__(self, page: pymupdf.Page):
        # A scan often carries its words as a transparent layer over the picture. That layer is honest, so keep it.
        self.images = [pymupdf.Rect(i["bbox"]) for i in page.get_image_info()]
        self.fills = [d["rect"] for d in page.get_drawings() if d.get("fill") and not _whitish(d["fill"])]
        self.hidden: list[pymupdf.Rect] = []  # where something was left out

    def __call__(self, span: dict) -> bool:
        middle = (pymupdf.Rect(span["bbox"]).tl + pymupdf.Rect(span["bbox"]).br) / 2
        over_image = any(middle in rect for rect in self.images)
        color = [(span["color"] >> shift & 255) / 255 for shift in (16, 8, 0)]
        seen = (
            span["size"] >= UNREADABLE_SIZE
            and (span["alpha"] > 0 or over_image)
            and (not _whitish(color) or over_image or any(middle in rect for rect in self.fills))
        )
        if not seen and span["text"].strip():
            self.hidden.append(pymupdf.Rect(span["bbox"]))
        return seen


def _whitish(color: Sequence[float]) -> bool:
    return min(color) > 0.94


def _raw_blocks(page: pymupdf.Page, visible: _Visible) -> list[_Raw]:
    out = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            line["spans"] = [s for s in line["spans"] if visible(s)]
        lines = [(line, "".join(s["text"] for s in line["spans"])) for line in block.get("lines", [])]
        lines = [(line, text) for line, text in lines if text.strip() and not CONTENTS_LINE.search(text)]
        text = _join_lines([text for _, text in lines])
        if not lines or CONTENTS_LINE.search(text):  # the dots can also be a line of their own
            continue
        spans = [s for line, _ in lines for s in line["spans"] if s["text"].strip()]
        size = max(s["size"] for s in spans)
        out.append(_Raw(page.number + 1, tuple(block["bbox"]), text, size, all(s["flags"] & BOLD for s in spans)))
    return out


def _running_lines(doc: pymupdf.Document, raws: list[_Raw]) -> set[str]:
    """Headers and footers: margin text that repeats on at least half the pages once page numbers are masked."""
    if doc.page_count < 3:
        return set()
    seen: Counter[str] = Counter()
    for raw in raws:
        if _in_margin(doc, raw):
            seen[_mask(raw.text)] += 1
    return {text for text, n in seen.items() if n >= max(3, doc.page_count / 2)}


def _in_margin(doc: pymupdf.Document, raw: _Raw) -> bool:
    height = doc[raw.page - 1].rect.height
    return raw.bbox[3] < height * MARGIN or raw.bbox[1] > height * (1 - MARGIN)


def _mask(text: str) -> str:
    return re.sub(r"\d+", "#", text.strip().lower())


def _body_size(raws: list[_Raw]) -> float:
    """The font size most characters use."""
    sizes: Counter[float] = Counter()
    for raw in raws:
        sizes[round(raw.size, 1)] += len(raw.text)
    return sizes.most_common(1)[0][0] if sizes else 0.0


class _Sections:
    """Keeps the current heading stack while the blocks are read in order."""

    def __init__(self, doc: pymupdf.Document, raws: list[_Raw]):
        self.outline = [(level, title.strip(), page) for level, title, page in doc.get_toc() if title.strip()]
        self.body = _body_size(raws)
        big = {
            round(r.size, 1) for r in raws if self._looks_like_heading(r) and r.size > self.body * HEADING_SIZE_RATIO
        }
        self.levels = {size: i + 1 for i, size in enumerate(sorted(big, reverse=True))}
        self.stack: list[tuple[int, str]] = []
        self.next_entry = 0

    @property
    def path(self) -> str:
        return " > ".join(title for _, title in self.stack)

    def _push(self, level: int, title: str) -> None:
        self.stack = [entry for entry in self.stack if entry[0] < level] + [(level, title)]

    def _looks_like_heading(self, raw: _Raw) -> bool:
        if (
            len(raw.text) > HEADING_MAX_CHARS
            or not re.search(r"[^\W\d_]", raw.text)
            or raw.text.endswith((".", ",", ";"))
        ):
            return False
        return raw.size > self.body * HEADING_SIZE_RATIO or raw.bold

    def start_page(self, page: int) -> None:
        """Outline entries from earlier pages that never matched a line still apply from here on."""
        while self.next_entry < len(self.outline) and self.outline[self.next_entry][2] < page:
            level, title, _ = self.outline[self.next_entry]
            self._push(level, title)
            self.next_entry += 1

    def see(self, raw: _Raw) -> bool:
        """Update the stack if this block is a heading. Returns True if it was one."""
        if self.outline:
            for i in range(self.next_entry, len(self.outline)):
                level, title, page = self.outline[i]
                if page > raw.page:
                    break
                if page == raw.page and len(raw.text) <= HEADING_MAX_CHARS and _same_heading(title, raw.text):
                    for skipped_level, skipped_title, _ in self.outline[self.next_entry : i]:
                        self._push(skipped_level, skipped_title)
                    self._push(level, title)
                    self.next_entry = i + 1
                    return True
            return False
        if not self._looks_like_heading(raw):
            return False
        # Bold lines at body size rank below every larger heading.
        self._push(self.levels.get(round(raw.size, 1), len(self.levels) + 1), raw.text)
        return True


def _same_heading(outline_title: str, line: str) -> bool:
    """Outlines often drop the numbering the page shows ("Exclusions" for "2.3 Exclusions"), or the other way round."""
    a, b = _norm(outline_title), _norm(line)
    return bool(a and b) and (a == b or re.sub(r"^[\d ]+", "", a) == re.sub(r"^[\d ]+", "", b) != "")


def _tables(page: pymupdf.Page, hidden: list[pymupdf.Rect]) -> list[tuple[pymupdf.Rect, str]]:
    if hidden:
        page = _without(page, hidden)
    found = []
    for table in page.find_tables().tables:
        if table.row_count >= 2 and table.col_count >= 2:
            found.append((pymupdf.Rect(table.bbox), table.to_markdown().strip()))
    return found


def _without(page: pymupdf.Page, hidden: list[pymupdf.Rect]) -> pymupdf.Page:
    """A copy of the page with the hidden text taken out, because PyMuPDF reads table cells by itself.

    By place, not by wording: removing a hidden "1" from the table's text would turn 510000 into 50000.
    """
    copy = pymupdf.open()
    copy.insert_pdf(page.parent, from_page=page.number, to_page=page.number)
    for box in hidden:
        # Only the middle of the line. Anything that touches the box goes, and the lines above and below are close.
        third = box.height / 3
        copy[0].add_redact_annot(pymupdf.Rect(box.x0, box.y0 + third, box.x1, box.y1 - third), fill=False)
    copy[0].apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    return copy[0]


def extract(path: str | Path) -> Extraction:
    with pymupdf.open(path) as doc:
        if doc.needs_pass:
            raise ValueError(f"{Path(path).name} is password-protected")
        visible = [_Visible(page) for page in doc]
        per_page = [_raw_blocks(page, v) for page, v in zip(doc, visible, strict=True)]
        raws = [raw for page in per_page for raw in page]
        running = _running_lines(doc, raws)
        sections = _Sections(doc, raws)
        blocks: list[Block] = []
        scanned = []

        for page, page_raws, seen in zip(doc, per_page, visible, strict=True):
            number = page.number + 1
            if sum(len(r.text) for r in page_raws) < SCANNED_BELOW_CHARS:
                # A blank page has no text either; only one with an image on it needs OCR.
                if page.get_images():
                    scanned.append(number)
                continue
            sections.start_page(number)
            tables = _tables(page, seen.hidden)
            placed: set[int] = set()
            for raw in page_raws:
                if _mask(raw.text) in running and _in_margin(doc, raw):
                    continue
                in_table = False
                for i, (rect, markdown) in enumerate(tables):
                    inside = pymupdf.Point((raw.bbox[0] + raw.bbox[2]) / 2, (raw.bbox[1] + raw.bbox[3]) / 2) in rect
                    just_above = rect.y1 <= raw.bbox[1] and raw.bbox[0] < rect.x1 and raw.bbox[2] > rect.x0
                    if i not in placed and (inside or just_above):
                        blocks.append(Block(number, sections.path, "table", markdown))
                        placed.add(i)
                    in_table = in_table or inside
                if not in_table and not sections.see(raw):
                    blocks.append(Block(number, sections.path, "text", raw.text))
            blocks += [Block(number, sections.path, "table", t[1]) for i, t in enumerate(tables) if i not in placed]

        title = (doc.metadata or {}).get("title") or ""
        hidden = [n for n, v in enumerate(visible, start=1) if v.hidden]
        return Extraction(title.strip() or Path(path).stem, doc.page_count, blocks, scanned, hidden)


if __name__ == "__main__":
    result = extract(sys.argv[1])
    sys.stdout.reconfigure(encoding="utf-8")
    scanned_pages = result.scanned_pages or "none"
    print(f"{result.title}: {result.pages} pages, {len(result.blocks)} blocks, scanned pages: {scanned_pages}")
    if result.hidden_pages:
        print(f"left out: text that readers can't see, on pages {', '.join(map(str, result.hidden_pages))}")
    for b in result.blocks:
        print(f"\n[p.{b.page}] [{b.kind}] {b.section_path or '(no section)'}\n{b.text[:400]}")
