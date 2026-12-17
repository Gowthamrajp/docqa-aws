"""The page for GitHub Pages: a short address for the public demo."""

from pathlib import Path

import pytest

from app.page import render
from app.settings import Settings
from scripts import build_site

DEMO = "https://abc123.execute-api.ap-southeast-2.amazonaws.com/"


def test_the_shared_page_asks_the_demo_and_keeps_every_promise_of_the_apps_own_page(tmp_path: Path) -> None:
    build_site.build(DEMO, tmp_path)
    page = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert f'<meta name="api" content="{DEMO.rstrip("/")}">' in page
    assert '<body class="gemini">' in page  # says where the questions go
    assert "200 questions a day and 5 a minute" in page  # the numbers of infra/lib/public-demo.ts


def test_a_shared_link_shows_a_title_and_a_picture_that_exists(tmp_path: Path) -> None:
    build_site.build(DEMO, tmp_path)
    page = (tmp_path / "index.html").read_text(encoding="utf-8")
    picture = "https://gowthamrajp.github.io/docqa-aws/preview.png"
    assert f'<meta property="og:image" content="{picture}">' in page
    assert (tmp_path / "preview.png").stat().st_size > 1000


def test_without_the_demos_address_nothing_is_made(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="DEMO_URL"):
        build_site.build("", tmp_path / "site")
    assert not (tmp_path / "site").exists()


def test_the_apps_own_page_asks_the_address_it_came_from() -> None:
    assert '<meta name="api" content="">' in render(Settings())


def test_a_changed_page_that_would_lose_its_notice_is_refused(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "page.html").write_text("<head></head>", encoding="utf-8")
    monkeypatch.setattr("app.page.TEMPLATE", tmp_path / "page.html")
    with pytest.raises(ValueError, match="exactly once"):
        render(Settings(models="gemini"))
