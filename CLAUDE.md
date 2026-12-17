# Working in this repository

A document Q&A service that answers only what it can prove with a quote. `README.md` says how it works, `DECISIONS.md` why.

## Commands

Windows paths; on macOS or Linux use `.venv/bin/python`.

- `.venv\Scripts\python -m pytest -q`: all tests, about a minute, no AWS needed
- `.venv\Scripts\python -m pytest -q e2e`: the page in a real browser
- `.venv\Scripts\ruff format .` and `.venv\Scripts\ruff check .`
- `$env:MODELS = "offline"`, then `.venv\Scripts\python -m eval.run --gate`: the scores that every pull request must pass
- `$env:MODELS = "gemini"`, then `.venv\Scripts\python -m eval.run --quick --gate`: 12 real answers from Google's free API. It's
  limited to 500 questions and 1,000 vectors a day, together with the demo and the pipeline
- in `infra/`: `npm run build`, `npm test`, `npx cdk synth -q`

## Rules

- Nothing here may deploy, or call a paid model, without the owner saying so for that run.
- An answer never leaves without passing `check` and `verify` in `app/answer.py`.
- SQL values go through `:name` parameters, and every search filters by `workspace_id` in SQL.
- Questions, answers and ID numbers stay out of the logs.
- No wildcard in an IAM resource. A test enforces it.
- Anyone can ask about the documents in the public demo. Only the made-up ones from `eval/corpus/` go in there.
- Don't fit the rules in `app/guardrails.py` to `eval/attacks.jsonl`, and don't lower a threshold to make a change pass. If a
  score drops for a good reason, say so in `DECISIONS.md`.
- Don't print offline scores as if they were quality. They come from stand-ins.

## Style

Comments say why, in plain English. Test names are sentences. A new choice between real options gets an entry in `DECISIONS.md`:
options, choice, why, cost.
