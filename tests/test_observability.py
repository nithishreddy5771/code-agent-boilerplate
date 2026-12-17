"""Logs carry the run id, and tracing stays off until it is configured."""

import json
import logging

from code_agent_boilerplate import observability
from code_agent_boilerplate.observability import configure_logging, log, run_context, span


def test_log_lines_carry_the_run_id(capsys):
    configure_logging("INFO")
    with run_context("run-42"):
        log("run.started", workspace="/tmp/ws")
    line = capsys.readouterr().err.strip().splitlines()[-1]
    payload = json.loads(line)
    assert payload["event"] == "run.started"
    assert payload["run_id"] == "run-42"
    assert payload["workspace"] == "/tmp/ws"


def test_the_run_id_does_not_leak_out_of_the_block(capsys):
    configure_logging("INFO")
    with run_context("run-1"):
        pass
    log("outside")
    payload = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert payload["run_id"] == "-"


def test_tracing_is_off_without_an_endpoint():
    assert observability.init_tracing("") is False
    with span("anything", run_id="r"):
        pass  # a no-op span is safe to nest anywhere


def test_logging_does_not_escape_to_the_root_logger(capsys):
    configure_logging("INFO")
    log("quiet")
    record = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert record["level"] == "INFO"
    assert logging.getLogger("code_agent").propagate is False
