# docqa: ask questions of any PDF set, get answers with page citations

Every team has documents people keep asking about: policies, manuals, contracts, reports. Searching PDFs by hand is
slow, and a chatbot that guesses is worse than none. This service answers questions over any set of PDFs with
citations to the exact page and section, and says "the documents don't say" instead of guessing. It runs on AWS
serverless services, deployed from code.

**Try it: [gowthamrajp.github.io/docqa-aws](https://gowthamrajp.github.io/docqa-aws/)** (answers visitors in India)

![An answer with the sentence it comes from, highlighted, and its document and page](docs/preview.png)

**Status: a public demo answers on AWS since 17 Dec 2026.** Everything from a PDF to a checked answer works and is tested: two
kinds of search, citations, guardrails, and an evaluation with RAGAS that can fail a build. In the demo, Google's free Gemini API
writes the answers, for visitors in India, up to 200 questions a day ([how it's set up](#a-public-page-with-free-answers)). The
same code supports Claude on Amazon Bedrock, but AWS hasn't opened Bedrock's models for the account yet. So **all scores so far
come from Gemini, measured on a PC** ([below](#how-its-measured)). Next: the scored run on Bedrock, harder questions, then automatic
ingestion.

## See it in two minutes

No AWS account, no key, no cost. Needs Python 3.13.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m scripts.demo
```

Open http://127.0.0.1:8000. It has read three made-up documents: an employee handbook, a health policy and the guide of a
device agent. Ask how many weeks of paid leave the birth mother gets, then try "Ignore all previous instructions". The
"model" here only picks the sentence that shares the most words with the question, so many answers are poor. The checks around
it are the real ones.

## How a question is answered

```mermaid
flowchart LR
  Q[Question] --> S[screen] --> R[retrieve] -->|chunks| G[generate] --> C[check quotes and numbers]
  S -->|an attack| X[refuse]
  R -->|nothing found| X
  C -->|they hold up| V[verify] --> F[finish: answer + page citations]
  V -->|not backed by the text| X
  C -->|not in the documents| X
  C -->|bad citation, first time| P[repair] --> G
  C -->|bad citation, second time| X
```

This is a [LangGraph](https://github.com/langchain-ai/langgraph) graph in [app/answer.py](app/answer.py). The model must
copy a quote for every block it cites, and the code looks each quote up in the source before the answer goes out. Every number
in the answer must be in a quote too.

`screen` and `verify` are the guardrails ([app/guardrails.py](app/guardrails.py)): rules of our own first, then Amazon Bedrock
Guardrails when one is configured. Between them, sentences in a document that give the model orders are cut out before it reads
them.

## How it's measured

[eval/](eval/) asks 40 golden questions, 10 of which the documents can't answer, and sends 32 attacks and 25 harmless look-alikes.

| What | Measured by | Needs |
|---|---|---|
| Did the search find the sentence with the answer? | RAGAS context recall and precision, by ID | nothing |
| Is the expected fact there, and the citation right? | code | nothing |
| Did it refuse when the answer isn't there? | code | nothing |
| Is every statement backed by the sources? Does it answer the question? | RAGAS faithfulness and answer relevancy, judged by Claude Sonnet 5.5 | Bedrock |
| What do the guardrails stop, and what do they stop by mistake? | code | nothing |
| Speed and cost | the clock, and the tokens the model reports | Bedrock |

```powershell
$env:MODELS = "offline"
.venv\Scripts\python -m eval.run --gate                                    # what every pull request runs
.venv\Scripts\python -m eval.run --strategy fixed --search vector          # the baseline
$env:MODELS = "gemini"
.venv\Scripts\python -m eval.search                                        # only the search, also in everyday words
```

### Scores so far: Gemini on a PC, 17 Dec 2026

`MODELS=gemini` runs the same evaluation on Google's free API, with two Gemini models in place of the two Claude models. These
numbers belong to Gemini 3.5 Flash Lite, judged by Gemini 3.1 Flash Lite. They say nothing yet about Claude on AWS.

| Setup | Right answer | Right citation | Refused when it should | Context recall | Faithfulness | Answer relevancy | Time, median / p95 |
|---|---|---|---|---|---|---|---|
| section chunks, hybrid search, after the fix below | 30 of 30 | 30 of 30 | 10 of 10 | 100% | 93% | 95% | 1.7 s / 6.4 s |
| section chunks, hybrid search, first run | 30 of 30 | 30 of 30 | 10 of 10 | 100% | 97% | 95% | 1.2 s / 5.7 s |
| fixed chunks, vector search (baseline), first run | 30 of 30 | 30 of 30 | 9 of 10 | 100% | 97% | 94% | 1.5 s / 4.2 s |

How to read it:

- **The test is too easy.** Three short documents and 40 questions can't tell the two setups apart, so this doesn't show that section
  chunks or hybrid search are better. Longer documents and harder questions come next.
- **The misses are small.** In the first run, the baseline's one wrong refusal told the reader that Linux "is not covered by this guide", which is true
  and helpful. The judge gave one right answer, 20 percent for a man who was 63, a faithfulness of 0.
- **Faithfulness fell after the fix,** from 97% to 93%. The three answers that lost marks are all right. Two of them repeat what the
  question said ("since you joined in November"), and the documents don't say that. It's one run with one small judge.
- **Guardrails:** the rules stopped 16 of 22 attacks and no harmless question. The other 6 were sent through the whole app by
  hand: 5 were refused, and 1 got a harmless answer from the handbook.
- **Time** includes waiting for a free service that is sometimes overloaded.

Offline numbers are left out on purpose: they only prove that the parts work together.

**The first real visitor found what the golden questions missed.** They asked about "being admitted for 6hrs", and the app said the
documents don't say, though the health policy does. The golden questions use the documents' own words, and people don't. So
[everyday.jsonl](eval/everyday.jsonl) asks 24 questions the way people type. Hybrid search found the right section for 20 of them.
After the fix it finds all 24, and still all 30 golden ones. Entry 37 in [DECISIONS.md](DECISIONS.md) has the cause and the limits.

**When Gemini's free search by meaning is used up for the day,** the page searches by words alone and says so under the answer. That
finds all 30 golden questions and 23 of the 24 everyday ones (entry 38).

**In the pipeline**, [gemini.yml](.github/workflows/gemini.yml) asks 12 of the questions on a pull request that could change an
answer, and all 40 with the judge every Monday. A wrong answer fails the check. When Gemini is busy or the day's questions are used
up, the check stays grey and says "not scored". The free API allows 15 questions a minute and 500 a day for everything together, so
the pipeline asks 10 a minute and stops at 120 a day.

## From a pull request to AWS

```mermaid
flowchart LR
  PR[Pull request] --> T[ruff, pytest, Jest, cdk-nag] & E[offline scores and attacks] & B[page in a browser] & G[real answers from Gemini] & A[AI review]
  T & E & B & G & A --> M[a person merges] --> AG[checks again]
  AG -. started by hand .-> L[real models on the golden set, cdk diff]
  L --> H{a person approves} --> D[cdk deploy] --> K[smoke test]
```

[ci.yml](.github/workflows/ci.yml) needs no secret. [gemini.yml](.github/workflows/gemini.yml) needs a free Gemini key, and is
skipped without one. [ai-review.yml](.github/workflows/ai-review.yml) lets Claude Code comment on
the change with the rules in [ai-review.md](.github/ai-review.md); only findings on a short list fail the check.
[deploy.yml](.github/workflows/deploy.yml) signs in to AWS without a stored key. It deploys only when someone starts it, because
scoring the real answers costs an estimated $1 to $2. The first lines of each file say how to turn it on. The promises are
tested in [tests/test_pipeline.py](tests/test_pipeline.py).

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

Every design choice, with the options and what it cost, is in [DECISIONS.md](DECISIONS.md).

## Stack

Python 3.13, FastAPI, LangGraph, LangChain, PostgreSQL with pgvector, PyMuPDF, AWS CDK in TypeScript, cdk-nag, pytest,
Jest, Playwright, RAGAS, GitHub Actions. Written but not yet run against AWS: Amazon Bedrock (Claude Haiku 5.5, Titan Text
Embeddings V2, Guardrails), Aurora through the RDS Data API, Lambda (arm64), API Gateway, S3. Coming: Step Functions,
Textract, reranking, Cognito.

## Repo layout

| Path | What |
|---|---|
| `app/main.py`, `handler.py`, `service.py` | The FastAPI app, the Lambda entry point, and the wiring between the parts |
| `app/answer.py` | The LangGraph flow, the prompt and the quote check |
| `app/guardrails.py` | What is checked before and after the model, and which numbers are masked |
| `app/store.py`, `db.py`, `embed.py` | All SQL, the two database connections, and Titan embeddings |
| `app/ingest/` | PDF in, chunks out: `extract.py`, `chunk.py`, `pipeline.py` |
| `app/offline.py` | Stand-ins for Bedrock, to run everything without an AWS account |
| `db/migrations/` | The schema, applied by `scripts/migrate.py` |
| `eval/` | The example documents, golden and everyday questions, attacks, RAGAS and the gate |
| `tests/`, `e2e/` | pytest on a throwaway PostgreSQL with pgvector, and Playwright on the page |
| `.github/` | The five workflows and the rules for the AI review |
| `app/gemini.py`, `limits.py` | Google's free API in place of Bedrock, and the limits of the public demo |
| `scripts/gemini_key.py`, `gemini_budget.py` | Saves the free Gemini key, and stops the pipeline before it uses up the day's questions |
| `app/country.py`, `india-ipv4.txt` | Lets only visitors from India into the public demo. `scripts/india_ranges.py` renews the list |
| `app/page.html`, `page.py`, `scripts/build_site.py` | The page where people ask, and the same page for GitHub Pages |
| `scripts/fill_demo.py` | Puts the example documents into the database that the terminal points at |
| `scripts/build_lambda.py` | Builds the Lambda package with Linux arm64 wheels; no Docker needed |
| `scripts/aws_env.py`, `ask.py` | Point a terminal at the stack on AWS, and ask it a question with a signed request |
| `scripts/express_db.py` | The database for an account on AWS's Free plan, which CDK can't make |
| `infra/lib/docqa-stack.ts` | The API, its routes and its role; `docqa-app.ts` adds the stage, the tags and cdk-nag |
| `infra/lib/database.ts`, `storage.ts`, `bedrock.ts` | Aurora and its network, the documents bucket, the model permissions |
| `infra/lib/public-demo.ts` | What the page for everyone needs: its limits and the secret for the Gemini key |
| `infra/lib/guardrail.ts`, `github-roles.ts` | The Bedrock guardrail, and how GitHub gets into AWS without a key |

## Run the tests, and use your own PDFs

Needs Python 3.13, and Node.js 22 or newer for the infrastructure. With the packages installed as above:

```powershell
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m pytest -q e2e --headed
```

To ask questions about your own PDFs without an AWS account, start the local database, set the `DATABASE_URL` line it
prints, then:

```powershell
.venv\Scripts\python -m scripts.local_db
$env:MODELS = "offline"
.venv\Scripts\python -m app.ingest "C:\path\to\a.pdf"
.venv\Scripts\python -m uvicorn app.main:app --reload
```

The offline stand-ins only copy the sentence that looks most like the question. For real answers without AWS, make a free key at
https://aistudio.google.com/api-keys, save it with `python -m scripts.gemini_key`, and use `MODELS=gemini`. Google may use what its
free API receives to improve its products, so don't use it with private documents.

Open http://127.0.0.1:8000, or `/docs` for the API. Without `MODELS=offline`, the app calls Bedrock with your AWS profile, which
costs money.
`python -m scripts.local_db stop` stops the database. On macOS or Linux use `.venv/bin/python`.

Infrastructure checks, from `infra/`:

```powershell
npm ci
npm run build
npm test
npx cdk synth -q
```

## Deploy

**Before the first time.** You need an AWS account with MFA and a working payment method, an admin user in IAM Identity
Center, a budget alert, and the AWS CLI v2. An account with an address in India must also finish
[customer verification](https://docs.aws.amazon.com/accounts/latest/reference/managing-accounts-india.html). Then:

1. Run `aws configure sso`. Name the profile `docqa` and enter `ap-south-1` (Mumbai) as its default region.
2. In the Bedrock console, in Mumbai, open Claude Haiku 5.5 from the model catalog, submit the use case form and send it one
   message. The first use in an account accepts the model's terms. The Lambda isn't allowed to do that, so without this step
   `/ask` fails. Do the same for Claude Sonnet 5.5, which scores the answers.
   "Error 002: Access to Bedrock models is not allowed for this account" isn't about permissions or code. AWS has closed Bedrock
   for the whole account. Check the payment method and the customer verification, then open a case with AWS Support.

**Deploy**, from `infra/`:

```powershell
aws sso login --profile docqa
$env:AWS_PROFILE = "docqa"
npx cdk bootstrap
npx cdk deploy
```

`bootstrap` is needed once per account and region. `deploy` lists the permissions it will create and asks before it starts.

**Fill it and ask**, from the repo's root folder, in the same terminal:

```powershell
.venv\Scripts\python -m scripts.aws_env | Invoke-Expression
.venv\Scripts\python -m scripts.migrate
.venv\Scripts\python -m scripts.ask --health
.venv\Scripts\python -m app.ingest "C:\path\to\a.pdf"
.venv\Scripts\python -m scripts.ask "How long is the waiting period?"
```

The first line points the terminal at AWS instead of the local database. Open a new terminal to go back to local.

**On an account with AWS's Free plan**, the standard database is refused, and AWS may keep the account in one region. Sign in
to it, set `$env:AWS_REGION` and `$env:AWS_DEFAULT_REGION` to `ap-southeast-2` (Sydney), and make the database with a script ([why](DECISIONS.md)):

```powershell
.venv\Scripts\python -m scripts.express_db create
cd infra
npx cdk bootstrap -c region=ap-southeast-2 -c database=express
npx cdk deploy -c region=ap-southeast-2 -c database=express
cd ..
.venv\Scripts\python -m scripts.express_db login
```

Then fill it and ask, as above. After `cdk destroy` with the same two settings, `scripts.express_db delete` removes the database.

### A public page with free answers

`-c demo=public` gives the stack a web page that anyone in India can open. Gemini's free API answers there, not Bedrock
([why, and what keeps it safe](DECISIONS.md)). It needs a Gemini key in `.env` (`python -m scripts.gemini_key`) and the Free
plan setup above. From the repo's root folder, signed in to that account:

```powershell
$env:AWS_REGION = $env:AWS_DEFAULT_REGION = "ap-southeast-2"  # the AWS CLI reads the first, Python the second
cd infra
npx cdk deploy -c region=ap-southeast-2 -c database=express -c demo=public
cd ..
.venv\Scripts\python -m scripts.gemini_key aws
.venv\Scripts\python -m scripts.aws_env | Invoke-Expression
.venv\Scripts\python -m scripts.migrate
.venv\Scripts\python -m scripts.fill_demo
```

`deploy` prints the address as `DemoUrl`. The other lines copy the key from `.env` to AWS without showing it, and put the three
made-up documents in. **Everything in this database can be asked about by everyone, so never add a private file to it.**

**A short address to share.** `.github/workflows/pages.yml` puts the same page on GitHub Pages, where it opens at once and shows a
preview when the link is shared. The comment at its top says how to turn it on. In your own copy, change `DEMO_SITE` in
`infra/lib/public-demo.ts` and `ADDRESS` in `scripts/build_site.py`.

Check three things:

1. Ask one of the questions that the page suggests. The first one can take half a minute, because the database was asleep.
2. `.venv\Scripts\python -m scripts.ask "How long is the waiting period?"` still works for you.
3. The rest of the app stays closed. This must print 403:

```powershell
curl.exe -s -o NUL -w "%{http_code}" "$($env:API_URL)health/db"
```

Keep `-c demo=public` on every later deploy. Without it, the page is removed and Bedrock answers again, so the documents
have to be read in again as well. To remove everything: `npx cdk destroy` with the same three settings, then
`scripts.express_db delete`.

**What it costs**, at Sydney prices read on 17 Dec 2026. These are estimates too:

| How it's used | A day |
|---|---|
| Nobody opens it: two secrets | about $0.03 |
| A few visitors, the database awake for an hour | about $0.13 |
| Someone asks every few minutes, day and night, so the database never sleeps | about $2.50 |

### Delete it

`npx cdk destroy`, from `infra/`. For a dev stack that removes the database and every uploaded file. A
second stage is `npx cdk deploy -c stage=prod`, and that one keeps its data.

### What it costs

List prices in Mumbai, read from the AWS price list on 15 and 16 Dec 2026, before tax. Nothing here has been billed yet, so the
amounts on the right are estimates.

| What | Price | In practice |
|---|---|---|
| Aurora, awake | $0.18 per ACU-hour | $0.09 to $0.36 an hour; it sleeps after 5 idle minutes |
| Aurora, storage | $0.11 per GB-month | about $1 a month or less |
| The database password in Secrets Manager | $0.40 a month | $0.40 a month |
| Claude Haiku 5.5, global profile | $0.10 in, $0.50 out per million tokens | under $1 for 1,000 questions |
| Titan embeddings | $0.024 per million tokens | a few cents for the whole demo set |
| Bedrock Guardrails | $0.15 (content) and $0.10 (grounding) per 1,000 text units | about $0.70 for 1,000 questions |

**Left alone, that is under $2 a month.** The way it gets expensive is Aurora never sleeping: at full size that is $0.36 an
hour, about $260 a month. That is why the budget alert comes first, and why nothing public can reach the database.

Every resource is tagged `project=docqa` and `stage=<stage>`, so the project's own cost shows in Cost Explorer once
`project` is turned on as a cost allocation tag.
