# Code Agent Boilerplate

A small, self-hostable foundation for turning a product request into a reviewed draft pull request.

It deliberately contains no company-specific repositories, knowledge, credentials, issue-tracker conventions, or service integrations. Configure those at deployment time.

## What it provides

- FastAPI health and run-planning API
- A human-gated workflow: analyse → evaluate → implement → test → review → draft PR
- Typed repository contracts with edit-path allowlists
- Provider interfaces for an LLM agent, source control, test runner, and knowledge store
- A gated pipeline (analyse, evaluate, implement, test, review, draft PR) that
  stops at every human gate and resumes after a restart
- Optional Deep Agents runtime with AWS Bedrock and isolated per-run workspaces
- A GitHub source-control adapter that opens draft pull requests only
- API key auth that fails closed, a per-client rate limit, and per-run step,
  token and wall-clock caps
- Container and environment templates

## Quick start

```bash
cp .env.example .env
python -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/uvicorn code_agent_boilerplate.api:app --reload
```

Then create a planned run:

```bash
curl -X POST http://127.0.0.1:8000/v1/runs \
  -H 'content-type: application/json' \
  -d '{
    "repository": {"id": "payments-api", "url": "git@github.com:your-org/payments-api.git", "allowed_edit_paths": ["src/", "tests/"]},
    "request": "Add idempotency keys to charge creation."
  }'
```

The starter only plans the run. Connect concrete providers before allowing implementation or PR creation.

## Deep Agents with Bedrock

The starter includes an optional Deep Agents runtime. It stages only the
repository's `allowed_edit_paths` from `SANDBOX_SOURCE_ROOT/<repository-id>`
into a fresh workspace under `SANDBOX_WORK_ROOT`. Secret-like files, VCS
metadata, virtual environments, dependency folders, and build output are
excluded.

`POST /v1/deep-agent/runs` defaults to `"execute": false`, which validates the
repository contract and creates the isolated workspace without contacting AWS.
Set `"execute": true` only after configuring AWS credentials outside this
repository. The runtime uses the standard AWS credential provider chain and
the `DEEP_AGENT_MODEL_ID` / `AWS_REGION` environment variables.

Deep Agents requires approval interrupts for file writes, edits, and deletes.
Branch creation, pushing, and draft-PR creation are intentionally not exposed
as tools in this starter; add them through an approved source-control adapter.

## Running it safely

Every `/v1` route needs an API key and is rate limited per client. With no
`API_KEY` configured the API answers `503` instead of running open, so a
misconfigured deployment fails closed.

```bash
curl -X POST http://127.0.0.1:8000/v1/deep-agent/runs \
  -H "x-api-key: $API_KEY" -H 'content-type: application/json' -d @request.json
```

A run is bounded three ways, and hitting any of them fails the run instead of
truncating it quietly:

- `MAX_AGENT_STEPS` model calls, passed to LangGraph as `recursion_limit` and
  counted again by the callback in `budget.py`
- `MAX_AGENT_TOKENS` tokens, counted from each model response
- `MAX_RUN_SECONDS` wall clock

A Bedrock run takes minutes, so `POST /v1/deep-agent/runs` only stages the run
and hands the work to an executor; poll `GET /v1/deep-agent/runs/{id}` for
`queued`, `running`, `awaiting_approval`, `complete` or `failed` (with `error`).
Call `configure_executor(build_executor(settings.max_workers))` at startup to
size the pool. A failed provider call is recorded on the run; it never looks
like a finished run.

## Gated pipeline

`pipeline.py` runs the real order of work, with a human decision before each
irreversible step:

```
analyse -> [gate] -> evaluate -> [gate] -> implement -> test -> review -> [gate] -> draft PR
```

Each gate pauses the run with a LangGraph interrupt and the run is checkpointed,
so a run waiting for a decision survives a restart. A rejection ends the run
without touching source control.

The stages call provider callables, so the starter ships no default model, test
runner or source control: wire your own in once at startup.

```python
from code_agent_boilerplate import api
from code_agent_boilerplate.pipeline import PipelineProviders
from code_agent_boilerplate.source_control import GitHubSourceControl

api.configure_pipeline(
    PipelineProviders(
        analyse=lambda request: ...,                 # your model
        evaluate=lambda request, plan: ...,
        implement=lambda plan, evaluation: [{"path": "src/app.py", "content": "..."}],
        run_tests=lambda changes: ...,               # your test runner
        review=lambda changes, output: ...,
        open_draft_pr=lambda changes, request: ...,  # see source_control.py
    )
)
```

```bash
# Start a run: it stops at the first gate and returns what it is waiting on.
curl -X POST http://127.0.0.1:8000/v1/pipelines/runs -H 'content-type: application/json' \
  -d '{"repository": {"id": "payments-api", "url": "git@github.com:your-org/payments-api.git", "allowed_edit_paths": ["src/"]}, "request": "Add idempotency keys to charge creation."}'

# Approve the stage it is waiting on, or reject it with a note.
curl -X POST http://127.0.0.1:8000/v1/pipelines/runs/<run_id>/decisions \
  -H 'content-type: application/json' -d '{"decision": "approve"}'
```

`source_control.py` holds one concrete adapter: it writes the changes inside the
workspace (refusing any path that escapes it), commits a branch, pushes with a
one-off credential URL so the token never lands in git config or a log line, and
opens a **draft** pull request.

## Logs, traces and evals

Logs are one JSON object per line and carry the `run_id`, so a single run can be
followed from start to finish:

```json
{"level": "INFO", "event": "run.finished", "run_id": "…", "status": "awaiting_approval", "steps": 3, "tokens": 812, "seconds": 12.4}
```

Set `OTEL_ENDPOINT` to send spans over OTLP to any collector (Langfuse, Jaeger, a
local collector). Without it, or without the OpenTelemetry packages installed,
tracing is a no-op and the dependency set stays small.

`evals.py` holds deterministic checks over a recorded run trace: every write was
approved, every write stayed inside the repository contract, no secret file was
touched, and the run stopped at a draft pull request. Traces are JSON Lines (see
`evals/sample_trace.jsonl`), and the checks run in CI as ordinary tests, so a
guardrail regression fails the build rather than a review.

## Integration points

Implement the protocols in `src/code_agent_boilerplate/providers.py` for your own:

- LLM/agent runtime
- GitHub, GitLab, or other source-control provider
- sandbox and test runner
- documentation or knowledge retrieval system
- Slack, Teams, web UI, or issue-tracker intake

Keep credentials in your secret manager and supply them through environment variables. Do not commit them to this repository.
