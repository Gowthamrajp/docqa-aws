"""Save a free Gemini key in .env, which git ignores, and check that it works. What you paste isn't shown.

python -m scripts.gemini_key
"""

from getpass import getpass

from langchain_core.exceptions import ModelError

from app import gemini
from app.settings import GEMINI_MODEL_IDS, Settings


def save(key: str) -> None:
    lines = gemini.ENV_FILE.read_text(encoding="utf-8-sig").splitlines() if gemini.ENV_FILE.exists() else []
    kept = [line for line in lines if not line.startswith("GEMINI_API_KEY=")]
    gemini.ENV_FILE.write_text("\n".join([*kept, f"GEMINI_API_KEY={key}"]) + "\n", encoding="utf-8")


def main() -> None:
    key = getpass("Paste the Gemini key here and press Enter (it stays hidden): ").strip()
    if len(key) < 20 or not key.isascii() or any(c.isspace() for c in key):
        raise SystemExit("That doesn't look like a key, so nothing was saved. Copy it again and rerun this.")
    settings = Settings(models="gemini", chat_model_id=GEMINI_MODEL_IDS[0], embedding_model_id=GEMINI_MODEL_IDS[1])
    try:
        gemini.gemini_chat(settings, google_api_key=key).invoke("Reply with one word: ready")
    except ModelError as error:
        raise SystemExit(f"Google didn't accept it, so nothing was saved: {type(error).__name__}") from None
    save(key)
    print("The key works and is saved in .env")


if __name__ == "__main__":
    main()
