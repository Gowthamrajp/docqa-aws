"""Build the Lambda package without Docker: Linux arm64 wheels from PyPI, plus the app/ package.

    python scripts/build_lambda.py               builds into build/lambda/
    python scripts/build_lambda.py <empty dir>   builds there (CDK's local bundling passes its own folder)
    add --gemini                                 with Google's client too, for the public demo

pip downloads wheels made for Lambda's platform instead of this machine's, so the same command works on Windows,
macOS and the Linux CI runner. It fails if a dependency has no prebuilt arm64 wheel, which is what we want to know.
"""

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "build" / "lambda"
PYTHON_VERSION = "3.13"  # must match lambda.Runtime.PYTHON_3_13 in infra/lib/docqa-stack.ts
# Lambda's Amazon Linux 2023 has glibc 2.34, so manylinux wheels up to 2_34 run there.
PLATFORMS = ["manylinux_2_34_aarch64", "manylinux_2_28_aarch64", "manylinux2014_aarch64"]


def build(out: Path, gemini: bool = False) -> None:
    if out == DEFAULT_OUT and out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        sys.exit(f"{out} is not empty; give an empty folder")

    cmd = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--quiet",
        "--disable-pip-version-check",
        "--no-compile",
        "--target",
        str(out),
        "--implementation",
        "cp",
        "--python-version",
        PYTHON_VERSION,
        "--only-binary=:all:",
        "-r",
        str(ROOT / "requirements.txt"),
    ]
    if gemini:
        cmd += ["-r", str(ROOT / "requirements-gemini.txt")]
    for platform in PLATFORMS:
        cmd += ["--platform", platform]
    subprocess.run(cmd, check=True)
    # Console-script launchers are built for this machine (.exe on Windows); Lambda never runs them.
    shutil.rmtree(out / "bin", ignore_errors=True)

    shutil.copytree(ROOT / "app", out / "app", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
    print(f"Lambda package: {out} ({size / 1_000_000:.1f} MB unzipped)", file=sys.stderr)


if __name__ == "__main__":
    folders = [arg for arg in sys.argv[1:] if arg != "--gemini"]
    build(Path(folders[0]).resolve() if folders else DEFAULT_OUT, gemini="--gemini" in sys.argv)
