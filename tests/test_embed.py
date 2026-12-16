import io
import json

import boto3
from botocore.response import StreamingBody
from botocore.stub import Stubber

from app.embed import DIMENSIONS, Embedded, TitanEmbeddings


def test_titan_is_asked_for_normalized_vectors_and_its_token_count_is_kept() -> None:
    client = boto3.client("bedrock-runtime", region_name="ap-south-1", aws_access_key_id="x", aws_secret_access_key="x")
    body = json.dumps({"embedding": [0.6, 0.8], "inputTextTokenCount": 7}).encode()
    expected = {
        "modelId": "amazon.titan-embed-text-v2:0",
        "body": json.dumps({"inputText": "hello", "dimensions": DIMENSIONS, "normalize": True}),
        "contentType": "application/json",
        "accept": "application/json",
    }
    with Stubber(client) as stub:
        reply = {"body": StreamingBody(io.BytesIO(body), len(body)), "contentType": "application/json"}
        stub.add_response("invoke_model", reply, expected)
        titan = TitanEmbeddings(client, "amazon.titan-embed-text-v2:0")
        assert titan.embed(["hello"]) == [Embedded([0.6, 0.8], 7)]


def test_parallel_calls_keep_the_order() -> None:
    class Echo:
        def invoke_model(self, body: str, **_: object) -> dict[str, io.BytesIO]:
            n = int(json.loads(body)["inputText"])
            return {"body": io.BytesIO(json.dumps({"embedding": [n], "inputTextTokenCount": n}).encode())}

    assert TitanEmbeddings(Echo(), "m").embed_documents([str(i) for i in range(40)]) == [[i] for i in range(40)]
