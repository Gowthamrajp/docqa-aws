"""The page where people ask. The app serves it, and scripts/build_site.py makes the same one for GitHub Pages."""

from html import escape
from pathlib import Path

from app.settings import Settings

TEMPLATE = Path(__file__).with_name("page.html")


def render(settings: Settings, *, api: str = "", head: str = "") -> str:
    """`api` is where the page sends its questions: nothing means the address it came from. `head` is extra HTML."""
    html = TEMPLATE.read_text(encoding="utf-8")
    if api:
        html = _swap(html, '<meta name="api" content="">', f'<meta name="api" content="{escape(api.rstrip("/"))}">')
    if head:
        html = _swap(html, "</head>", f"{head}\n</head>")
    if settings.models == "gemini":  # then what is typed goes to Google, so the page has to say it
        html = _swap(html, "<body>", '<body class="gemini">')
    if settings.questions_a_day:  # only the limits: reading today's count would wake the database for every visitor
        limits = f"{settings.questions_a_day} questions a day and {settings.questions_a_minute} a minute"
        shared = f'<p id="limits"><span>Free demo for visitors in India: {limits}, shared by everyone.'
        html = _swap(html, '<p id="limits" hidden><span>', shared)
    return html


def _swap(html: str, old: str, new: str) -> str:
    if html.count(old) != 1:  # a page that forgets to say where questions go must not go out
        raise ValueError(f"page.html should have this exactly once: {old}")
    return html.replace(old, new)
