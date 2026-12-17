"""Point this terminal at the stack on AWS, so migrate, ingest and ask use it instead of the local database.

python -m scripts.aws_env                        prints the PowerShell lines to run (stage dev)
python -m scripts.aws_env | Invoke-Expression    runs them
python -m scripts.aws_env prod                   another stage
"""

import sys
from typing import Any

import boto3
from botocore.exceptions import ClientError

# The stack's outputs (infra/lib/docqa-stack.ts) and the variables app/settings.py and scripts/ask.py read.
VARIABLES = {
    "ApiUrl": "API_URL",
    "DbClusterArn": "DB_CLUSTER_ARN",
    "DbSecretArn": "DB_SECRET_ARN",
    "DocumentsBucket": "DOCUMENTS_BUCKET",
    "GuardrailId": "GUARDRAIL_ID",
    "GuardrailVersion": "GUARDRAIL_VERSION",
}
# Only some stacks have these.
OPTIONAL = {"Models": "MODELS"}
# Left over from a local run, these would win over the AWS settings without a word.
LOCAL_ONLY = ["DATABASE_URL", "MODELS"]


def lines(cloudformation: Any, stage: str) -> list[str]:
    stack = cloudformation.describe_stacks(StackName=f"docqa-{stage}")["Stacks"][0]
    outputs = {o["OutputKey"]: o["OutputValue"] for o in stack.get("Outputs", [])}
    missing = VARIABLES.keys() - outputs.keys()
    if missing:
        raise SystemExit(f"docqa-{stage} has no output {', '.join(sorted(missing))}. Deploy the current code first.")
    unset = [f'$env:{name} = ""' for name in LOCAL_ONLY]
    region = f'$env:AWS_REGION = "{cloudformation.meta.region_name}"'
    found = {name: outputs[key] for key, name in (VARIABLES | OPTIONAL).items() if key in outputs}
    return [*unset, region, *(f'$env:{name} = "{value}"' for name, value in found.items())]


def main() -> None:
    stage = sys.argv[1] if len(sys.argv) > 1 else "dev"
    try:
        print("\n".join(lines(boto3.client("cloudformation"), stage)))
    except ClientError as error:
        raise SystemExit(f"Couldn't read docqa-{stage}: {error.response['Error']['Message']}") from error


if __name__ == "__main__":
    main()
