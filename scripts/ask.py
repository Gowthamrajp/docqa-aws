"""Ask the API on AWS a question. /ask only takes requests signed with your AWS sign-in, so a browser won't do.

python -m scripts.ask "How long is the waiting period?"    needs API_URL (python -m scripts.aws_env)
python -m scripts.ask --health                             is the database reachable?
"""

import json
import os
import sys
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSPreparedRequest, AWSRequest
from botocore.httpsession import URLLib3Session

TRIES = 5  # enough for an Aurora that has slept for more than a day, which can need over 30 seconds
Send = Callable[[AWSPreparedRequest], Any]


def signed(credentials: Any, method: str, url: str, body: dict | None = None) -> AWSPreparedRequest:
    region = (urlsplit(url).hostname or "").split(".")[2]  # <api id>.execute-api.<region>.amazonaws.com
    data = json.dumps(body) if body is not None else None
    request = AWSRequest(method=method, url=url, data=data, headers={"Content-Type": "application/json"})
    SigV4Auth(credentials, "execute-api", region).add_auth(request)
    return request.prepare()


def call(send: Send, credentials: Any, method: str, url: str, body: dict | None = None) -> tuple[int, Any]:
    """Waits and tries again on 503: the database is waking up, or the model is busy."""
    for attempt in range(1, TRIES + 1):
        reply = send(signed(credentials, method, url, body))  # signed again each time: a signature expires
        if reply.status_code != 503 or attempt == TRIES:
            break
        wait = int(reply.headers.get("retry-after", 5))
        print(f"Not ready yet. Trying again in {wait} seconds.", file=sys.stderr)
        time.sleep(wait)
    try:
        return reply.status_code, json.loads(reply.text)
    except ValueError:
        return reply.status_code, reply.text


def main() -> None:
    url = os.environ.get("API_URL")
    if not url or len(sys.argv) != 2:
        raise SystemExit(__doc__)
    credentials = boto3.Session().get_credentials()
    if credentials is None:
        raise SystemExit("Not signed in to AWS. Run: aws sso login")
    send = URLLib3Session(timeout=35).send
    base = url.rstrip("/")
    if sys.argv[1] == "--health":
        status, reply = call(send, credentials, "GET", f"{base}/health/db")
    else:
        status, reply = call(send, credentials, "POST", f"{base}/ask", {"question": sys.argv[1]})
    print(json.dumps(reply, indent=2, ensure_ascii=False))
    if status != 200:
        raise SystemExit(f"HTTP {status}")


if __name__ == "__main__":
    main()
