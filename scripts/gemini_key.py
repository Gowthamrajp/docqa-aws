"""Save a free Gemini key in .env, which git ignores, and check that it works. What you paste isn't shown.

python -m scripts.gemini_key               on this PC
python -m scripts.gemini_key aws [stage]   copies it from .env into the secret of the public demo, signed in to AWS
"""

import sys
from getpass import getpass
from typing import Any

from langchain_core.exceptions import ModelError

from app import gemini
from app.settings import GEMINI_MODEL_IDS, Settings


def save(key: str) -> None:
    lines = gemini.ENV_FILE.read_text(encoding="utf-8-sig").splitlines() if gemini.ENV_FILE.exists() else []
    kept = [line for line in lines if not line.startswith("GEMINI_API_KEY=")]
    gemini.ENV_FILE.write_text("\n".join([*kept, f"GEMINI_API_KEY={key}"]) + "\n", encoding="utf-8")


def copy_to_aws(cloudformation: Any, secrets: Any, stage: str) -> None:
    """The value is never printed, and neither is the secret's name, which contains the account number."""
    stack = cloudformation.describe_stacks(StackName=f"docqa-{stage}")["Stacks"][0]
    arn = next((o["OutputValue"] for o in stack["Outputs"] if o["OutputKey"] == "GeminiSecretArn"), None)
    if not arn:
        raise SystemExit(f"docqa-{stage} has no place for the key. Deploy it with -c demo=public first.")
    secrets.put_secret_value(SecretId=arn, SecretString=gemini.api_key())


def main() -> None:
    if sys.argv[1:2] == ["aws"]:
        import boto3

        stage = sys.argv[2] if len(sys.argv) > 2 else "dev"
        copy_to_aws(boto3.client("cloudformation"), boto3.client("secretsmanager"), stage)
        print(f"docqa-{stage} has the key now")
        return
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
