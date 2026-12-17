"""Makes the page for GitHub Pages, which gives the public demo a short address to share. It is the app's own page,
but its questions go to the demo on AWS. .github/workflows/pages.yml runs this and publishes the folder.

DEMO_URL=https://... python -m scripts.build_site      writes site/
"""

import os
import re
import shutil
from html import escape
from pathlib import Path

from app.page import render
from app.settings import Settings, from_env

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
ADDRESS = "https://gowthamrajp.github.io/docqa-aws/"  # infra/lib/public-demo.ts lets this site ask
PREVIEW = ROOT / "docs" / "preview.png"

TITLE = "docqa: ask the documents"
SUMMARY = "Ask in plain words. Every answer comes with the quote and page it was found on."


def demo_settings() -> Settings:
    """The limits that the page shows, from the one place that sets them."""
    source = (ROOT / "infra" / "lib" / "public-demo.ts").read_text(encoding="utf-8")
    block = re.search(r"DEMO_ENVIRONMENT = \{(.*?)\n\}", source, re.DOTALL)
    if not block:
        raise ValueError("infra/lib/public-demo.ts has no DEMO_ENVIRONMENT")
    return from_env(dict(re.findall(r"^\s*(\w+): '([^']*)'", block[1], re.MULTILINE)))


def link_preview() -> str:
    """What LinkedIn, WhatsApp and Slack show when someone shares the link."""
    tags = {
        "og:type": "website",
        "og:title": TITLE,
        "og:description": SUMMARY,
        "og:url": ADDRESS,
        "og:image": f"{ADDRESS}{PREVIEW.name}",
    }
    return "\n".join(
        [
            *(f'<meta property="{name}" content="{escape(value)}">' for name, value in tags.items()),
            '<meta name="twitter:card" content="summary_large_image">',
            f'<link rel="canonical" href="{ADDRESS}">',
        ]
    )


def build(api: str, site: Path = SITE) -> None:
    if not api.startswith("https://"):
        raise SystemExit("Set DEMO_URL to the address of the public demo, starting with https://")
    site.mkdir(exist_ok=True)
    (site / "index.html").write_text(render(demo_settings(), api=api, head=link_preview()), encoding="utf-8")
    shutil.copy(PREVIEW, site / PREVIEW.name)


if __name__ == "__main__":
    build(os.environ.get("DEMO_URL", ""))
    print(f"{SITE} is ready")
