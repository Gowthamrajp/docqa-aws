"""What a document looks like inside the app. Kept free of PDF libraries: the API package doesn't have them."""

from dataclasses import dataclass, field
from typing import Literal

Strategy = Literal["fixed", "section"]
STRATEGIES: tuple[Strategy, ...] = ("fixed", "section")
Search = Literal["vector", "hybrid"]


@dataclass(frozen=True)
class Block:
    """A paragraph or a table, and where it came from."""

    page: int  # 1-based, as a reader sees it
    section_path: str  # "2 Coverage > 2.3 Exclusions", or "" before the first heading
    kind: Literal["text", "table"]
    text: str


@dataclass
class Extraction:
    title: str
    pages: int
    blocks: list[Block]
    scanned_pages: list[int] = field(default_factory=list)
    hidden_pages: list[int] = field(default_factory=list)  # pages with text a reader can't see; that text is left out


@dataclass(frozen=True)
class Chunk:
    """The unit that gets embedded and searched. It keeps its pages and section, because the answer has to cite them."""

    strategy: Strategy
    page_start: int
    page_end: int
    section_path: str
    kind: Literal["text", "table", "mixed"]
    text: str

    def embedding_text(self, title: str) -> str:
        """What gets embedded: the text with its address in front, so "the limit is 30 days" still says which limit."""
        one_page = self.page_start == self.page_end
        pages = f"p. {self.page_start}" if one_page else f"pp. {self.page_start}-{self.page_end}"
        return f"{title} > {self.section_path or 'no section'} ({pages})\n{self.text}"
