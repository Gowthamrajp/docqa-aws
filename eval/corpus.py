"""Turns the three made-up documents in eval/corpus into PDFs, so the evaluation needs no downloads and no licences.

python -m eval.corpus [folder]      default: build/corpus
"""

import re
import sys
from pathlib import Path

import pymupdf

SOURCES = Path(__file__).parent / "corpus"
FOLDER = Path(__file__).resolve().parent.parent / "build" / "corpus"
A4 = pymupdf.paper_rect("a4")
LEFT, RIGHT, TOP, BOTTOM = 72, A4.width - 72, 80, A4.height - 80
ROW = 22


class _Writer:
    def __init__(self, title: str):
        self.doc, self.title, self.outline = pymupdf.open(), title, []
        self._new_page()

    def _new_page(self) -> None:
        self.page = self.doc.new_page(width=A4.width, height=A4.height)
        self.page.insert_text((LEFT, 40), self.title, fontsize=8)
        self.page.insert_text((LEFT, A4.height - 30), f"Page {self.doc.page_count}", fontsize=8)
        self.y = TOP

    def _room_for(self, height: float) -> None:
        if self.y + height > BOTTOM:
            self._new_page()

    def heading(self, text: str, level: int) -> None:
        size = {1: 20, 2: 15, 3: 12.5}[level]
        self._room_for(size + 60)  # never leave a heading alone at the bottom of a page
        self.page.insert_text((LEFT, self.y + size), text, fontsize=size, fontname="hebo")
        self.y += size + 14
        if level > 1:
            self.outline.append([level - 1, text, self.doc.page_count])

    def paragraph(self, text: str) -> None:
        box = pymupdf.Rect(LEFT, 0, RIGHT, 400)
        height = 400 - self.page.new_shape().insert_textbox(box, text, fontsize=10.5)
        self._room_for(height)
        self.page.insert_textbox(pymupdf.Rect(LEFT, self.y, RIGHT, self.y + height + 4), text, fontsize=10.5)
        self.y += height + 10

    def table(self, rows: list[list[str]]) -> None:
        longest = [max(len(row[c]) for row in rows) + 3 for c in range(len(rows[0]))]
        edges = [LEFT + (RIGHT - LEFT) * sum(longest[:c]) / sum(longest) for c in range(len(longest) + 1)]
        self._room_for(len(rows) * ROW)
        for r in range(len(rows) + 1):
            self.page.draw_line((LEFT, self.y + r * ROW), (RIGHT, self.y + r * ROW))
        for x in edges:
            self.page.draw_line((x, self.y), (x, self.y + len(rows) * ROW))
        for r, row in enumerate(rows):
            for x, cell in zip(edges, row, strict=False):
                self.page.insert_text((x + 4, self.y + r * ROW + 15), cell, fontsize=8.5)
        self.y += len(rows) * ROW + 14

    def save(self, path: Path) -> None:
        self.doc.set_metadata({"title": self.title})
        self.doc.set_toc(self.outline)
        self.doc.save(path)


def build(folder: Path = FOLDER) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    made = []
    for source in sorted(SOURCES.glob("*.md")):
        lines = source.read_text(encoding="utf-8").splitlines()
        writer = _Writer(lines[0].removeprefix("# "))
        rows: list[list[str]] = []
        for line in [*lines, ""]:
            if line.startswith("|"):
                cells = [c.strip() for c in line.strip("|").split("|")]
                if not all(re.fullmatch(r":?-+:?", c) for c in cells):
                    rows.append(cells)
                continue
            if rows:
                writer.table(rows)
                rows = []
            if heading := re.match(r"(#{1,3}) (.+)", line):
                writer.heading(heading[2], len(heading[1]))
            elif line.strip():
                writer.paragraph(line)
        path = folder / f"{source.stem}.pdf"
        writer.save(path)
        made.append(path)
    return made


if __name__ == "__main__":
    for pdf in build(Path(sys.argv[1]) if sys.argv[1:] else FOLDER):
        print(pdf)
