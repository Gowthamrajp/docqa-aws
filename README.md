# docqa: ask questions of any PDF set, get answers with page citations

Every team has documents people keep asking about: policies, manuals, contracts, reports. Searching PDFs by hand is
slow, and a chatbot that guesses is worse than none. This service answers questions over any set of PDFs with
citations to the exact page and section, and says "the documents don't say" instead of guessing. It runs on AWS
serverless services, deployed from code.

**Status: build day 1 of 21.** The FastAPI app answers `GET /health` locally and is wired to an arm64 Lambda behind
an API Gateway HTTP API. The CDK app synthesizes clean under cdk-nag. Nothing is deployed yet.

## Where it's going

```mermaid
flowchart LR
  U[PDF upload] --> S3[(S3 uploads/)] --> EB[EventBridge] --> SF[Step Functions]
  SF --> EX[Extract: PyMuPDF] --> OCR[OCR: Textract, scanned pages only] --> CH[Chunk A and B] --> EM[Embed: Titan V2]
  EM --> DB[(Aurora Serverless v2 + pgvector)]
  Q[Question] --> API[API Gateway + Cognito] --> FN[Lambda: FastAPI]
  FN --> DB
  FN --> RR[Rerank] --> LLM[Bedrock answer + Guardrails] --> A[Answer with citations, or a refusal]
```

The results table (baseline first, then one row per change, on the same golden question sets) lands here from build
day 11. Every design choice, with the options and what it cost, is in [DECISIONS.md](DECISIONS.md).

## Stack

Python 3.13, FastAPI, Mangum, AWS Lambda (arm64), API Gateway HTTP API, AWS CDK in TypeScript, cdk-nag, pytest, Jest,
GitHub Actions. Coming: Step Functions, S3, Textract, Aurora PostgreSQL with pgvector, Bedrock (Titan embeddings,
Converse, Rerank, Guardrails, Knowledge Bases for comparison), Cognito, RAGAS.

## Repo layout

| Path | What |
|---|---|
| `app/` | The FastAPI app (`main.py`), and the Lambda entry point (`handler.py`) |
| `tests/` | pytest, including the app called the way API Gateway calls the Lambda |
| `scripts/build_lambda.py` | Builds the Lambda package with Linux arm64 wheels; no Docker needed |
| `infra/` | The CDK app: `lib/docqa-stack.ts` (resources), `lib/docqa-app.ts` (stage, tags, cdk-nag) |

## Run it locally

Needs Python 3.13 and Node.js 22 or newer.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m uvicorn app.main:app --reload
```

Then open http://127.0.0.1:8000/health or http://127.0.0.1:8000/docs. On macOS or Linux use `.venv/bin/python`.

Infrastructure checks, from `infra/`:

```powershell
npm ci
npm run build
npm test
npx cdk synth -q
```

## Deploy

You need an AWS account with MFA, an admin user in IAM Identity Center, the AWS CLI v2 signed in with
`aws configure sso`, and a budget alert. Then, from `infra/`:

```powershell
npx cdk bootstrap
npx cdk deploy
```

The stack prints `ApiUrl`; `<ApiUrl>health` should return `{"status":"ok","stage":"dev",...}`. A second stage is
`npx cdk deploy -c stage=prod`. Every resource is tagged `project=docqa` and `stage=<stage>`, so the project's own
cost shows in Cost Explorer once `project` is turned on as a cost allocation tag.
