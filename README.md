# Code Agent Boilerplate

A small, self-hostable skeleton for an agent that takes a product request and turns it into a reviewed **draft** pull request, with a human decision before anything irreversible and hard caps on what a single run may spend.

It is deliberately generic: no company repositories, conventions, credentials or service integrations. Those belong in your deployment, not in this repository.

## What is in it

- A FastAPI service: plan a run, drive the gated pipeline, answer its gates, poll its state.
- A gated pipeline (`pipeline.py`): analyse → gate → evaluate → gate → implement → test → review → gate → draft PR. The gates are LangGraph interrupts and each run is checkpointed in SQLite, so a run waiting on a decision survives a restart and resumes where it stopped.
- An optional Deep Agents runtime (`deep_agent.py`) on AWS Bedrock, with one isolated workspace per run.
- One concrete GitHub adapter (`source_control.py`) that commits a branch and opens a draft pull request, and nothing else.
- Deterministic evals (`evals.py`) over a recorded run trace.
- Structured logs keyed by `run_id`, and optional OpenTelemetry spans.

The model, the test runner and source control are injected as callables at startup. The repository ships no default provider, so nothing reaches a real system until you wire one in.

## Run it

```bash
make setup          # virtualenv and editable install
cp .env.example .env
make test           # pytest
make run            # uvicorn on 127.0.0.1:8000
```

Set `API_KEY` in `.env` first: with no key configured, every `/v1` route answers `503` instead of running open.

Plan a run, which has no side effects:

```bash
curl -X POST http://127.0.0.1:8000/v1/runs -H "x-api-key: $API_KEY" -H 'content-type: application/json' -d '{
  "repository": {"id": "payments-api", "url": "git@github.com:your-org/payments-api.git", "allowed_edit_paths": ["src/", "tests/"]},
  "request": "Add idempotency keys to charge creation."
}'
```

Drive the gated pipeline. It stops at the first gate and returns what it is waiting on:

```bash
curl -X POST http://127.0.0.1:8000/v1/pipelines/runs \
  -H "x-api-key: $API_KEY" -H 'content-type: application/json' -d @request.json

curl -X POST http://127.0.0.1:8000/v1/pipelines/runs/$RUN_ID/decisions \
  -H "x-api-key: $API_KEY" -H 'content-type: application/json' -d '{"decision": "approve"}'
```

Wire your providers once, at startup:

```python
from code_agent_boilerplate import api
from code_agent_boilerplate.pipeline import PipelineProviders

api.configure_pipeline(
    PipelineProviders(
        analyse=...,        # request -> plan
        evaluate=...,       # request, plan -> evaluation
        implement=...,      # plan, evaluation -> list of file changes
        run_tests=...,      # changes -> test output
        review=...,         # changes, test output -> review
        open_draft_pr=...,  # changes, request -> draft PR url
    )
)
```

Routes: `GET /healthz`, `POST /v1/runs`, and for the pipeline and the Deep Agent runtime each a `POST .../runs`, `GET .../runs/{id}` and `POST .../runs/{id}/decisions`.

## Guardrails

Each of these is enforced in code rather than by convention.

- **Auth fails closed.** No `API_KEY` means no access, not open access, and the key comparison is constant time.
- **Rate limit.** A sliding window per remote address, in process.
- **Per-run budgets.** `MAX_AGENT_STEPS`, `MAX_AGENT_TOKENS` and `MAX_RUN_SECONDS`. Hitting any of them fails the run and records the error; it never truncates quietly.
- **Repository contract.** A run names its repository and the paths it may edit. Only those paths are staged into the run's workspace, and the GitHub adapter refuses any path that resolves outside it.
- **Sandbox staging.** Secret-like files, VCS metadata, virtualenvs, dependency folders and build output are skipped, and symlinks are not followed, so the agent cannot be handed something the repository did not mean to include.
- **Human gates.** Analyse, evaluate and the draft PR each wait for an explicit decision. A rejection ends the run without touching source control.
- **Narrow source control.** Draft pull requests only. The token goes into a one-off credential URL and is redacted from every error message, so it does not reach git config or a log line.
- **Evals in CI.** Four checks over a recorded trace: every write was approved, every write stayed within the allowlist, no secret file was read, and the run stopped at a draft pull request. `make evals`.

## Status

A prototype, and it is meant to read as one. The suite is 56 tests and CI runs `ruff` and `pytest` on every push. The pipeline and Deep Agent paths are exercised with fake providers and a recorded trace; this has not been run end to end against a live model or a real repository, and it has not been used in production. State lives in SQLite and the rate limiter is in process, so it assumes a single instance. Expect to reshape the provider seams to fit your own environment.

## Layout

```
src/code_agent_boilerplate/
  api.py             FastAPI routes, auth, rate limiting
  pipeline.py        gated stage graph
  workflow.py        run planning
  deep_agent.py      optional Deep Agents and Bedrock runtime
  sandbox.py         per-run workspace staging
  budget.py          per-run step, token and time caps
  store.py           durable run state in SQLite
  observability.py   structured logs and OTLP spans
  evals.py           checks over a recorded trace
  source_control.py  GitHub draft-pull-request adapter
  providers.py       protocols to implement
  models.py          request, contract and run models
  config.py          settings from the environment
tests/               pytest suite
evals/sample_trace.jsonl
```

## What you supply

Credentials through your secret manager, the model and test-runner callables, and any knowledge store, intake channel or UI you want in front of it. `providers.py` defines the protocols, and nothing here holds a secret.
