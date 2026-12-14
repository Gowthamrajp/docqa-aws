# Decisions

One entry per decision, added the day it's made: the options, the choice, why, and what it cost.

## Day 1 (scaffolded 14 Dec 2026)

### 1. Infrastructure as code: AWS CDK in TypeScript

- **Options:** CDK in TypeScript, CDK in Python, Terraform, SAM.
- **Choice:** CDK in TypeScript.
- **Why:** CDK gives typed constructs, `grant*` calls for least-privilege IAM, and cdk-nag. TypeScript is CDK's
  first-class language and the one most examples use; the app code stays in Python.
- **Cost:** two languages and two test runners (pytest and Jest) in one repo.

### 2. API: FastAPI on Lambda through Mangum, behind an API Gateway HTTP API

- **Options:** FastAPI + Mangum on Lambda; Powertools' own event handler on Lambda; a FastAPI container on App Runner or
  ECS Fargate.
- **Choice:** FastAPI + Mangum on Lambda.
- **Why:** the same app runs locally with uvicorn and tests with TestClient, and Lambda costs nothing when idle. A
  container service bills every hour it runs.
- **Cost:** cold starts on the first request (to be measured), and the 30-second HTTP API integration limit, so long
  work (ingestion) has to run elsewhere, in Step Functions.

### 3. HTTP API rather than REST API

- **Options:** API Gateway HTTP API; API Gateway REST API.
- **Choice:** HTTP API.
- **Why:** cheaper per request, simpler, and it has a built-in JWT authorizer for Cognito (build day 15).
- **Cost:** no usage plans or API keys, and no direct WAF attachment. Throttling is per stage (10 requests a second,
  burst 20, for now); a per-user daily cap will need its own counter (build day 19).

### 4. Lambda packaging without Docker; arm64

- **Options:** Docker-based bundling (the CDK default for Python); a container image; pip downloading prebuilt
  wheels for Lambda's platform. And x86_64 or arm64.
- **Choice:** `pip install --platform manylinux…_aarch64 --only-binary=:all:` run from CDK's local bundling
  (`scripts/build_lambda.py`), on arm64.
- **Why:** no Docker Desktop on the dev machine, and the same command works on Windows and the Linux CI runner. arm64
  (Graviton) Lambdas cost less per GB-second.
- **Cost:** every dependency must ship a prebuilt Linux arm64 wheel; one that doesn't will fail the build (which is
  the point: we find out at synth, not in production). Today's package: about 10 MB unzipped.

### 5. Python 3.13 runtime, not the newest

- **Options:** match the local and CI interpreter (3.13), or the newest Lambda runtime.
- **Choice:** 3.13, with cdk-nag's AwsSolutions-L1 ("not the latest runtime") acknowledged with that reason.
- **Why:** tests run on the same Python version Lambda runs, and the wheels are built for it.
- **Cost:** an acknowledged cdk-nag finding to revisit when the local Python moves up.

### 6. Region (to decide on day 1)

- Pick one region that has Titan Text Embeddings V2, one small text model, one rerank model and Textract, after
  checking Bedrock's model-by-region table. Write it here with what you compared.
