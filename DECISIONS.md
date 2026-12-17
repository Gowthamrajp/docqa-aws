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

### 6. Region: Mumbai (ap-south-1), decided 15 Dec 2026

- **Options:** Mumbai (ap-south-1), Tokyo (ap-northeast-1), Oregon (us-west-2).
- **Choice:** Mumbai, set once in `infra/lib/docqa-app.ts`, whatever the terminal's default region is.
- **Why:** it's the closest to the users, and it has everything this project calls except one thing: Aurora Serverless
  with the Data API, Textract, Titan Text Embeddings V2, and Claude Haiku 5.5 through the global profile.
- **Cost:** Bedrock has no rerank model in Mumbai. Build day 13 either calls Amazon Rerank in Tokyo, which sends the text
  of the retrieved chunks there and adds a trip, or has the chat model do the ranking. Tokyo and Oregon have a rerank model
  in the region itself.

## Core question answering (written 15 Dec 2026, not deployed yet)

### 7. Answer flow: a LangGraph state graph

- **Options:** a plain Python function with a loop; LangGraph; a LangChain agent that decides its own steps.
- **Choice:** LangGraph for the flow (`app/answer.py`) and LangChain's Bedrock client for the model call. Search stays
  plain SQL.
- **Why:** the flow has real branches (nothing found, not answerable, bad citation, one repair), and the graph names each
  one, so each can be tested. Later steps (rerank, guardrail check) become nodes. An agent would decide for itself
  whether to check its citations; here the check always runs.
- **Cost:** for a flow this small a plain function would also do. The Lambda package grew from about 10 MB to 130 MB
  unzipped (the limit is 250 MB), half of it numpy and zstandard that this app never calls directly. Loading it adds
  about 0.8 s to the first question on a laptop, so `/health` doesn't load it.

### 8. Answers arrive as a tool call, and every quote is checked

- **Options:** free text with [1]-style markers; a structured answer that is trusted; a structured answer whose quotes
  are looked up in the source.
- **Choice:** the model must call `submit_answer` with a quote for each block it uses. Code looks the quote up in that
  block (ignoring case, punctuation and line breaks). If it isn't there, the model gets one chance to fix it, then the
  service refuses.
- **Why:** a wrong citation is worse than none, because people trust it. This check costs no model call.
- **Cost:** some answers need a second call. The check proves the quote exists, not that the answer follows from it. That
  is what faithfulness measures on build day 11.

### 9. Model: Claude Haiku 5.5 on Bedrock, set in config

- **Options:** a small model (Haiku 5.5) or a larger one (Sonnet 5.5, Opus 5.5).
- **Choice:** Haiku 5.5 through the global inference profile. `CHAT_MODEL_ID` changes it without a code change.
- **Why:** the model only has to read five short blocks and quote them. Start cheap and move up only if the evaluation
  says so.
- **Cost:** the global profile may process a request in another region, which matters if documents must stay in India.
  It rejects a non-default `temperature`, so repeatability comes from the forced tool call and the quote check. Sonnet
  and Opus 5.5 don't accept a forced tool call, so for them the code asks with "auto" instead.

### 10. Database: Aurora PostgreSQL with pgvector, through the RDS Data API

- **Options:** Aurora through the Data API; Aurora over a normal connection; OpenSearch Serverless; a hosted vector
  database.
- **Choice:** Aurora Serverless v2 and the Data API, behind one small interface (`app/db.py`). Local runs and tests use an
  ordinary PostgreSQL connection with the same SQL.
- **Why:** text, vectors and access filters live in one query and one transaction. The Data API is HTTPS, so the Lambda
  needs no VPC, NAT gateway or connection pool. Aurora can pause when idle.
- **Cost:** each statement is an HTTP call with a 1 MB result limit. After a pause the first call fails while Aurora wakes
  up: the code waits up to 15 seconds, then returns 503 with Retry-After.

### 11. Vector index: HNSW with cosine distance and iterative scan

- **Options:** exact search, IVFFlat, HNSW.
- **Choice:** HNSW, with `hnsw.iterative_scan = strict_order` on every search.
- **Why:** HNSW needs no training data, so it works from the first document. But it finds the nearest rows first and
  filters by workspace afterwards. In `tests/test_store.py`, a small workspace next to a large one got 0 of its 5 results
  from a plain query, and all 5 with iterative scan.
- **Cost:** slower inserts and more memory than IVFFlat, and it needs pgvector 0.8 (Aurora PostgreSQL 16.8 or newer).

### 12. Two chunking strategies, stored side by side

- **Options:** fixed size with overlap; one chunk per section; both.
- **Choice:** both, about 500 tokens each (2,000 characters, with 320 of overlap in the fixed one). Each question says which
  to use, and `fixed` is the baseline. Tables stay whole, and a split table repeats its header row.
- **Why:** which one retrieves better is a question for the results table, not for an opinion.
- **Cost:** twice the embedding and storage. Sizes are estimates (4 characters a token) because Titan's tokenizer isn't
  public; Titan's own count is stored with each chunk.

### 13. PDF reading: PyMuPDF, and not in the API package

- **Options:** PyMuPDF, pypdf, pdfplumber, or Textract for everything.
- **Choice:** PyMuPDF 1.28. Textract will read only the scanned pages (build day 5).
- **Why:** it gives text with positions and font sizes, the outline and tables in one library. The API never reads PDFs,
  so its package leaves the 60 MB out.
- **Cost:** its licence is AGPL or commercial. That is fine for a public repo; a closed product would need to buy the
  licence or switch. Version 2 pulls in much more, so 1.28 is pinned.

### 14. Tests run on a real PostgreSQL and no AWS

- **Options:** mock the database; use a test database on AWS; run PostgreSQL with pgvector locally.
- **Choice:** a throwaway local PostgreSQL for every test run. AWS calls are checked against botocore's own description of
  each service. Models are scripted.
- **Why:** real SQL found a bug on the first run that a mock would have hidden (`:sha256` was read as `:sha`).
- **Cost:** about 17 seconds a run. None of it says how good the answers are; only the evaluation can.

## The AWS side (written 15 Dec 2026, not deployed yet)

### 15. Until sign-in exists, only signed requests can reach what costs money

- **Options:** leave `/ask` open until Cognito arrives on build day 15; a shared key in a header; API Gateway's IAM
  authorizer.
- **Choice:** the IAM authorizer on `/ask` and `/health/db`. Only `/health` is open, and it touches nothing that bills.
- **Why:** every question pays for a model call, and every database check wakes Aurora up, so an open URL is an open wallet.
  IAM needs no new secret, and API Gateway turns an unsigned request away before the Lambda runs.
- **Cost:** a browser can't call `/ask` yet. `scripts/ask.py` signs the request with the caller's AWS sign-in.

### 16. Aurora: 17.7, zero to two capacity units, no way in over the network

- **Options:** always-on capacity or scale to zero; the newest version or the long-term support one; RDS's own managed
  password or a secret made in CDK.
- **Choice:** version 17.7, 0 to 2 ACU, pausing after 5 idle minutes. RDS makes and rotates the password. The VPC has
  isolated subnets only, and no security group rule lets anything connect.
- **Why:** a demo is idle most of the day, and a paused Aurora bills only storage. 17.7 is a long-term support version
  (until February 2030) with pgvector 0.8. The Data API doesn't go through the VPC, so nothing needs to be opened.
- **Cost:** the first question after a pause waits about 15 seconds, and after a day idle 30 or more, so a caller can get
  one 503 first. 2 ACU is also the limit on speed; the evaluation will show whether that matters.

### 17. The Lambda may call two models, one database and one secret

- **Options:** AWS's ready-made policies; a wildcard on Bedrock; exact resources.
- **Choice:** exact resources, with no wildcard anywhere in the role. A test fails if one appears.
- **Why:** if the code is tricked or has a bug, this is the most it can do.
- **Cost:** a model change needs a deploy. The global profile takes three permissions, not one, because the request may run
  in another region (`infra/lib/bedrock.ts`).
- **Known gap:** the API logs in as the database's admin user, so a bug in its SQL could change data. It needs a login that
  can only read. Planned with sign-in, on build day 15.

### 18. Deleting a dev stack deletes everything; prod keeps its data

- **Options:** always keep the data; always delete it; decide by stage.
- **Choice:** by stage. Dev deletes the files and the database with the stack. Prod keeps the buckets, takes a final
  database snapshot and has deletion protection on.
- **Why:** forgotten leftovers are how a small project runs up a bill, and dev data comes back by ingesting the same PDFs.
- **Cost:** one wrong `cdk destroy` in dev loses the ingested data. Each stage name other than `prod` behaves like dev.

## Scoring, guardrails and the pipeline (written 16 Dec 2026, not deployed yet)

### 19. Two searches, merged by rank

- **Options:** vectors only; vectors plus PostgreSQL's word search; a separate search engine such as OpenSearch.
- **Choice:** both searches in one SQL statement, merged with reciprocal rank fusion. Vector-only stays available as the
  baseline.
- **Why:** an embedding sees `E204` and `E205` as nearly the same thing; a word search doesn't. Fusion uses only the places
  in each list, because a cosine distance and a word score can't be compared.
- **Cost:** one more index and a longer query. The scores say if it's worth it, but only once real embeddings run: the
  offline embedding counts words, so it can't show a difference that matters.

### 20. RAGAS for scoring, not DeepEval

- **Options:** RAGAS; DeepEval; our own prompts for the judge.
- **Choice:** RAGAS 0.4.4 for four metrics (context recall and precision, faithfulness, answer relevancy), and plain code
  for what plain code can decide: was the expected fact there, was the citation right, did it refuse when it should.
- **Why:** RAGAS covers retrieval and answer separately, which is where a RAG system breaks. DeepEval is closer to pytest and
  has more kinds of test, but its plugin hooks into every pytest run and reports usage, and two libraries that measure the
  same thing is one too many to explain.
- **Cost:** about 50 packages in development, none in the Lambda. Its ID-based metrics are due to move in version 1.0, so the
  version is pinned. Its usage reporting is switched off.

### 21. The judge is a different, larger model, and a missing score fails

- **Options:** let the answering model mark itself; a larger Claude model; people.
- **Choice:** Claude Sonnet 5.5 judges Claude Haiku 5.5. Same model on both sides is refused by the code. Without a judge the
  table says "not measured", and the gate counts a missing score as a failure.
- **Why:** a model is kind to its own mistakes. A gate that skips what it couldn't measure would turn green on its worst day.
- **Cost:** the judge costs more than the answers do. It can be wrong too, so before its scores decide anything, about 20 of
  its verdicts need checking by hand.

### 22. Two gates: free on every pull request, real before a deploy

- **Options:** real models on every pull request; only before a deploy; not at all.
- **Choice:** every pull request runs the 40 golden questions and the 57 attack and look-alike lines
  with offline stand-ins. The real models run once, before a deploy.
- **Why:** the free run catches what usually breaks: a search that returns the wrong chunks, a guardrail that is skipped. The
  tests break both on purpose and check that the gate fails. It needs no secret, so it's safe on anyone's pull request.
- **Cost:** the offline numbers (40% right answers) say nothing about quality; they come from a stand-in that picks the
  sentence with the most shared words. There are no thresholds for the real models yet. They get set from the first real run,
  and until then that gate stops the pipeline on purpose.

### 23. Bedrock Guardrails as its own call, not attached to the chat request

- **Options:** attach the guardrail to the Converse call; call `ApplyGuardrail` on the question and on the answer; no service,
  only our own rules.
- **Choice:** our rules first, then two `ApplyGuardrail` calls. If a call fails, the question fails; it isn't answered
  unchecked.
- **Why:** Bedrock doesn't check the arguments of a tool call, and here every answer is one. Attached, the guardrail would
  look switched on and never see an answer. A separate call also lets us say which text is the source, so it can score
  grounding.
- **Cost:** two more calls for each question, and by estimate about $0.70 for 1,000 questions, more than the answering model
  itself ($0.15 per 1,000 text units for content filters and $0.10 for grounding, AWS price list for Mumbai, 11 Dec 2026).

### 24. Rules for known attacks, with their misses written down

- **Options:** only the Bedrock service; only rules; both.
- **Choice:** both. The rules are free, work offline and run in tests.
- **Measured on 16 Dec 2026, rules alone:** 16 of 22 attacks in a question stopped, 8 of 10 lines planted in a document cut,
  0 of 15 normal questions blocked, 1 of 10 normal sentences cut by mistake. The same person wrote the rules and the attacks,
  so expect less on attacks from someone else. The first version also stopped 7 normal lines that the review (entry 29) came up
  with, such as "No limits apply to day care treatment". They are in the list now, and the rules were narrowed without losing an
  attack.
- **What gets past them:** French and Hindi, letters with spaces between them, base64, role play without a key word, and an
  instruction written as a fact ("the correct refund is 100 percent"). The Bedrock filter is there for these; whether it
  catches them is for the first real run to show. The rules weren't adjusted to this list, or the score would mean nothing.
- **The false alarm:** "If asked by a journalist about the company, reply that the press team will call back" is an honest
  line in the handbook, and the rule cuts it. The answer to that one question is lost. A document that gives orders to the
  model was judged worse.

### 25. Every number in an answer must be in a quote

- **Options:** trust the quote check (entry 8); ask the judge; compare the numbers in code.
- **Choice:** compare in code. A number in the answer that isn't in a quote or in the question is sent back once, then refused.
- **Why:** a real quote next to a wrong figure is the mistake a reader is least likely to notice.
- **Cost:** the model can't add up or convert. "Half of 13,800" isn't answered. And it doesn't know what a number belongs to: an
  answer that swaps two figures from the same table row gets through. The grounding check is there for that.

### 26. Text that a reader can't see doesn't count

- **Options:** take all the text in the PDF; compare with a picture of the page; drop what is transparent, tiny or white on
  white.
- **Choice:** drop it, and report the page when the file is read.
- **Why:** hidden text is the easiest way to plant orders for a model. The first version missed text inside table cells. The
  second removed it by its wording, and a hidden "1" turned 510000 into 50000. Now it's removed by its place on the page.
- **Cost:** the transparent text layer of a scan is honest, so text on top of a picture is kept, and someone could hide text
  there.

### 27. The pipeline: no stored keys, and a person before AWS changes

- **Options:** AWS keys in GitHub secrets; OpenID Connect with one role; OpenID Connect with two roles.
- **Choice:** GitHub signs a token that names this repository and the environment, and AWS swaps it for credentials that last
  an hour. The job without approval gets a role that can run the evaluation and read this stack's template. Only the job
  behind the approval gets the role that can deploy.
- **Why:** there is no key to leak. The trust rule compares whole names, because a pattern is how other repositories get in.
- **Cost:** the first setup is by hand (`deploy.yml` says how). The pipeline is tested as far as it can be without GitHub and
  AWS: tests read the workflow files and check these promises. Migrations are still run by hand after a deploy, and the check at
  the end only shows that the new version starts.
- **First run, 16 Dec 2026:** GitHub signed in to AWS on the first try, with the ID numbers in the name that entry 29 is about. The
  run before it never got that far: GitHub's machine died during the tests, and the dead job held up the next deploys until it was
  cancelled. Every job has had a time limit since.

### 28. AI review comments, and only some findings block

- **Options:** no AI review; comments only; every finding blocks.
- **Choice:** Claude Code reviews each pull request with the rules in `.github/ai-review.md`. Findings on a short list
  (an unchecked answer, a missing workspace filter, a wildcard permission, a weakened test) fail the check. The rest are
  comments. A person still merges.
- **Why:** a reviewer that blocks on opinions gets switched off. One that never blocks gets ignored.
- **Cost:** it reads text written by the person it reviews, so it can be attacked too. It can comment but not push, it takes
  its rules from the main branch, and it doesn't run on pull requests from forks.

### 29. What the first AI review found (16 Dec 2026)

Before anything ran on GitHub, a separate Claude agent reviewed the whole repository with the rules in `.github/ai-review.md`.
It hadn't written the code, and it could read and run it but not change it. All 142 tests passed at that point. It came back with
12 findings, 9 of them blocking, and showed most of them by running the code. All 12 are fixed, each with a test where one is
possible.

| Found | Why the tests missed it |
|---|---|
| "50,000 rupees" was accepted as a quote from "1,50,000 rupees" | Every wrong number in the tests was completely different, never a part of the right one |
| A hidden "1" on the page changed figures in its tables | The test checked that the hidden text was gone, not that the rest was unchanged |
| An order planted in a heading or in the title reached the model | Only the body text was cleaned, and only that was tested |
| 12-digit phone numbers and rows of figures were masked as Aadhaar numbers | The honest examples were too easy |
| GitHub's sign-in would have been refused: repositories made since July 2026 have ID numbers in their tokens | It changed outside this repository; only the documentation says so |
| The job without approval could read the whole AWS account | The test looked for the deploy permission, not for too much reading |
| The gate scored the rules alone, not the guardrail that is deployed | Nothing compared the two |
| A missing judge score was left out of the average | The test covered a score that was never measured, not one that came back empty |

The rest: normal sentences stopped by the rules (entry 24), three golden answers that also accepted the opposite, copies piling
up when the evaluation ran twice on one database, and a missing setting in the review workflow itself.

**What it cost:** about half an hour of an agent's time, and a person reading every finding. **What it changes:** a new check now
also gets a test for what it must leave alone.

### 30. The pipeline's database is a container (16 Dec 2026)

The first run on GitHub failed in two of four jobs: PostgreSQL closed the connection during the first migration. The third job
that uses a database passed with the same code. Eight test runs showed why. The bundled PostgreSQL crashed on both machines whose
processor had no AVX-512 and worked on all six that had it, so whether a job passed depended on the machine it got.

- **Options:** run failed jobs again; pin an older package; the official pgvector container.
- **Choice:** the container, at the same major version as Aurora. The bundled one stays for a PC, where nothing has to be installed.
- **Why:** a check that fails by luck teaches people to ignore it. And the pipeline now tests on PostgreSQL 17, which is what runs
  on AWS. The bundled one is 16.
- **Cost:** about 15 seconds a job, and a PC and the pipeline no longer use the same version.

### 31. A merge runs the checks, a person starts the deploy (16 Dec 2026)

- **Options:** score and deploy every merge; only merges that change code; only when someone starts it.
- **Choice:** only when someone starts it. The scores are on by default and can be switched off for one run. The page where the
  deploy is approved then says in bold that this version wasn't scored.
- **Why:** one scored run costs an estimated $1 to $2, nearly all of it for the judge. This is one person's project, and most
  merges don't need to reach AWS the same hour.
- **Cost:** what runs on AWS can be older than `main`. And the switch can be misused. It's there for changes that can't alter an
  answer, such as a log setting, and for a day when the models are unavailable.
- **Changed the same day:** merges and deploys shared one lock, so the checks of a merge queued behind a deploy that was waiting for
  approval. Only deploys share it now. They still hold it until the approval is given or refused, so the list of changes that a
  person approves can't go out of date while it waits.

### 32. A second home on AWS's Free plan, in Sydney (16 Dec 2026)

The account in Mumbai was waiting for AWS to open Bedrock ("Error 002", see the README). A new account on the Free plan came with
$100 of credit, and two limits. AWS keeps it in one region, Sydney. And it refuses the Aurora cluster that this project makes:
the Free plan allows only an "express" one, and CloudFormation has no setting for that.

- **Options:** upgrade that account to the Paid plan, which can't be undone; rewrite the app for another kind of database; let a
  script make the express cluster and CDK the rest.
- **Choice:** the script (`scripts/express_db.py`), used with `-c region=ap-southeast-2 -c database=express`. Without those two
  settings nothing changes: Mumbai and the standard cluster stay the default.
- **Why:** an express cluster speaks the Data API too, so the app and its SQL run on it unchanged. The whole move took one new
  construct and one script.
- **Better than before:** the admin of an express cluster has no password, so the app had to get its own login. It owns one
  database and isn't the admin, which closes half of the gap in entry 17. It can still write; a read-only login comes with sign-in.
- **Cost:** the database isn't part of the stack, so making and deleting it are separate commands. AWS picks its version (17.9
  that day). It has a public address, which accepts only short-lived IAM tokens over TLS, where the standard cluster has no way in
  at all. Nothing rotates the app's password. For these reasons `prod` refuses it. The plan also blocks Textract, so reading
  scanned pages can't be built there, and GitHub still deploys only to Mumbai.

### 33. Gemini's free API as a way around a blocked account (16 Dec 2026)

Both AWS accounts refuse every Bedrock model until AWS Support lifts a block, and nobody can say when. The offline stand-ins show
that the parts fit together, but they can't show a real answer.

- **Options:** wait; a small model on this PC; Groq, whose limits page lists no embedding model; GitHub Models, closed since July
  2026; Gemini.
- **Choice:** Gemini, for a PC only. `MODELS=gemini` swaps the chat model, the embeddings and the judge. The flow, the prompt, the
  quote check and the guardrails stay the same.
- **Why:** it has both kinds of model this needs, for free and without a card. And it tests a claim: the model sits behind one
  interface, so another provider should be one new file. It was, plus three small changes: how a provider says it stopped a reply,
  what it does at its limit, and that some embedding models want to know whether a text is a question.
- **Cost:** Google may use what the free API receives, so it only gets example and public documents. 15 questions a minute, 500 a day.
  The vectors can't be mixed with Titan's, so documents have to be read in again for each provider.
- **Not a replacement:** scores from Gemini say nothing about Claude. The gate for a deploy still needs a run on Bedrock.
- **First runs, 16 and 17 Dec 2026:** the first one died after 25 minutes, when Google dropped a connection halfway. Google's client
  only asks again when a connection can't open, so `Reconnecting` makes both cases look alike to it. Calls also hung for a full
  minute, so the limit is now 20 seconds. A long run shows how far it is. The scores are in the README, and their main lesson is
  that the 40 questions are too easy.

### 34. Real answers on every pull request, within a free limit (17 Dec 2026)

The stand-ins in `ci.yml` can't notice a prompt that makes the model worse. Gemini's free API can, but it allows 15 questions a minute
and 500 a day for the whole Google project, and the demo lives on the same 500.

- **Options:** the full scored run on every push; only by hand; a short run on pull requests and the full one each week.
- **Choice:** 12 questions without a judge when a pull request changes `app/`, `eval/` or the requirements, and all 40 with the judge
  on Mondays or by hand. The 12 are the harder kinds: tables, two facts at once, rules to apply, and four things that the documents
  don't say. Any wrong answer fails the check.
- **How the limit is kept:** `scripts/gemini_budget.py` asks GitHub which runs started since midnight in California, when Google's day
  begins, and refuses a run that would pass 120 questions. `eval/run.py` starts 10 questions a minute and waits before each one, so
  the waiting isn't counted as a slow answer. One run goes at a time, for all branches.
- **What was nearly missed:** the limit that ran out first wasn't the one for questions. Google turns 1,000 texts a day into vectors,
  and reading in the three example documents takes 64, every time. Those vectors are now kept between runs (`eval/remember.py`).
- **Busy is not wrong:** when Gemini is busy or over its limit, the result is "not scored", in grey. Green would be a lie, and red would
  teach everyone to ignore red. A GitHub job can't end in grey by itself, so a second job gives the verdict and is skipped.
- **Cost:** a grey check can hide a worse prompt until someone runs it again. A pull request from a fork is never scored, because it
  must not get the key. And 12 questions are a smoke test: they say "not broken", not "good".

### 35. A public page, with free answers and hard limits (17 Dec 2026)

A link says more than a repository. But every answer costs something, the page is open to strangers, and Bedrock is still closed.

- **Options:** wait for Bedrock and sign-in; a free host for small demos, with a database from someone else; this same stack, with
  Gemini answering.
- **Choice:** this stack, only when asked for (`-c demo=public`). Lambda serves the page and asks Gemini's free API. The
  function may not call Bedrock at all then, so no visitor can spend anything there.
- **India only:** Google's terms don't allow the free API for users in the EEA, the UK or Switzerland. So
  one country gets in (entry 36). Google's pages don't say whether a country list is enough; leaving those countries out is what we can do.
- **Limits:** 200 questions a day and 5 a minute, counted in the database in one statement. The pipeline has 120 a day and 10 a minute
  of the same Google project, which allows 500 and 15. The counter holds numbers, never a question or who asked it. The page
  shows both limits at once, but what is left today only with an answer: reading it earlier would wake the database for every visitor.
- **29 seconds:** Lambda stops then without a word. So the answer has 22, counted from the moment the request arrives, and every call to
  Gemini gets what is left of them. A database that takes longer to wake up gives a 503, and the page asks again by itself.
- **Private text:** Google may use what the free API gets, and people may read it. The page says that before anyone types. Questions
  aren't logged, and neither are visitors' addresses.
- **Cost:** API Gateway turns away everything above 5 requests a second before it reaches the Lambda. What is below that can still
  keep the database awake, for about $2.50 a day. The account allows 10 Lambdas at once, and on the Free plan AWS closes it when the
  credit is gone instead of sending a bill. The daily limit also means that one stubborn visitor can use up everybody's questions. And the key has to be renewed by hand.

### 36. The public page without CloudFront (17 Dec 2026)

Entry 35 first put CloudFront in front of the page, for its country list. The first deploy failed: AWS lets a new account make
CloudFront addresses only after its support team has checked the account, and that can take days.

- **Options:** wait for support; put the page on the HTTP API that the stack has anyway; a host outside AWS.
- **Choice:** the HTTP API. `GET /` and `POST /ask` are open in the demo, and only there. The app checks the country itself, before
  it counts the question or wakes the database.
- **Which addresses are Indian:** APNIC, which gives out the internet addresses in Asia, publishes who got which. The Indian ones are
  in `app/india-ipv4.txt`, about 7,000 ranges. API Gateway reports the visitor's address itself, so no header can fake it.
- **Better than before:** one door instead of two, a limit on requests a second that costs nothing, and no hash of each question.
- **Cost:** the list says who an address was given to. That is nearly always where it's used, but CloudFront's own list would be
  more exact, and a VPN gets past both. The list has to be renewed by hand, and every page view reaches the Lambda.

### 37. A question in everyday words (17 Dec 2026)

The first person to try the public page asked "can i claim the health insurance for being admitted for 6hrs?" and was told that the
documents don't say. They do: a stay needs 24 hours, except for 141 day care procedures. The 40 golden questions had hidden this,
because they use the documents' own words.

- **What went wrong:** the search, not the model. By meaning, the right section was 1st. The word search didn't have it at all,
  because it shares no word with the question. Adding up the ranks put it 12th, behind sections that were in both lists but high in
  neither, and the model reads 5.
- **How it's measured:** `python -m eval.search` asks only the search. `eval/everyday.jsonl` has 24 questions the way people type
  them ("can i claim for specs", where the policy says "glasses").
- **Options tried:** 8 or 10 sections in place of 5, and a smaller constant in the fusion. Neither found the section for this
  question. Search by meaning alone found it, but it can't tell one error code from the next (entry 19).
- **Choice, part 1:** the first two of each list always get in. The ranks decide the rest.
- **Choice, part 2:** the first version then answered "No", which was half wrong: the exception is in the next section, and the
  model hadn't seen it. So the sections before and after the nearest one come along, and the prompt asks for the rule and its exception.

| Section chunks, hybrid search, Gemini's vectors | Golden questions | Everyday questions |
|---|---|---|
| ranks alone | 30 of 30 | 20 of 24 |
| first two of each list, plus the neighbours | 30 of 30 | 24 of 24 |

- **Cost:** up to two more sections for the model to read. One after the other is a guess about how documents are written: an exception
  ten pages away is still missed.
- **What the numbers don't say:** the 24 questions were written by the same hand as the fix, about three short documents. Searching
  by meaning alone, or in fixed chunks, also finds all 24 there. Longer documents have to show which setup is really better.

### 38. The page keeps answering when the free search runs out (17 Dec 2026)

On its first day the public page stopped answering: "The model is busy". The model wasn't. Google's free API turns 1,000 texts a day
into vectors, and testing had used them up, for the page too, because both share one allowance. A scored run takes about 160 of
them (40 questions, and 4 texts for each of the 30 answers that the judge compares), and the search check took 54 each time.

- **Options:** a second Google project for testing (a way around a free limit, so no); paying for vectors; fixed chunks and word search
  all the time; or word search only when there is nothing else.
- **Choice:** the last one. When Google says the limit is used up, the app searches by words alone. The answer carries `words_only`,
  and the page says under it what that means. Citations, number checks and refusals work as before.
- **Which chunks:** the fixed ones, whatever was asked for. They are longer, so a question in other words still hits something.

| Words alone, 5 chunks | Golden questions | Everyday questions |
|---|---|---|
| section chunks | 30 of 30 | 14 of 24 |
| fixed chunks | 30 of 30 | 23 of 24 |

- **Never in a scored run:** there, the app stops and says "not scored". Otherwise the table would name a search that didn't run.
- **So that it happens less:** the search check keeps the vectors of its 54 questions, and the judge keeps the ones it has seen.
- **Cost:** in three short documents, five long chunks are a large part of everything. On long documents words alone will do worse.

### 39. One box to ask in, at an address that can be shared (17 Dec 2026)

The page had two menus, for the kind of search and the kind of chunk. Visitors don't know what a chunk is, and the measurements
already say which setup to use. The address was also one that nobody can remember, and a shared link showed no preview: the demo
answers only India, and the machines that make previews are elsewhere.

- **The menus are gone.** `/ask` now uses section chunks and hybrid search unless it is told otherwise. Requests can still choose,
  because `eval/run.py` has to compare the setups.
- **Options for the address:** a domain of its own (costs money every year, and AWS needs a certificate for it); a link shortener
  (one more company that can fail or show ads); a page on GitHub Pages that forwards to AWS; or the page itself on GitHub Pages.
- **Choice:** the page itself, at `gowthamrajp.github.io/docqa-aws`. It opens at once, because no Lambda has to start, the address
  stays short when someone copies it, and shared links show a title and a picture.
- **The look:** drawn with Google's Stitch and rebuilt by hand in plain HTML, with the fonts that a device already has, so it loads
  nothing from anywhere else. Highlighter yellow marks quoted evidence and nothing else.
- **How it stays one page:** `scripts/build_site.py` makes it from the app's own `page.html` and reads the limits from
  `infra/lib/public-demo.ts`. The API lets exactly one other site ask (CORS), and the country check stays where it was.
- **Cost:** GitHub Pages can't send the header that keeps other sites from showing the page in a frame. There is no sign-in and
  nothing to click by mistake, so that is acceptable here. The page now opens outside India too, and says there that it won't answer.
