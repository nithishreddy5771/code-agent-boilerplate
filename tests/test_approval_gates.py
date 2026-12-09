"""Every filesystem mutation tool must pause for a human decision.

Deep Agents names its filesystem tools ls, read_file, write_file, edit_file,
delete, glob and grep
(https://reference.langchain.com/python/deepagents/middleware/filesystem/FilesystemMiddleware).
A key in interrupt_on that does not match a real tool name never fires, so a
typo here silently lets a write through without approval.
"""

from code_agent_boilerplate.deep_agent import APPROVAL_REQUIRED_FOR, _WRITE_APPROVALS

MUTATION_TOOLS = {"write_file", "edit_file", "delete"}
NOT_TOOLS = {"branch", "push", "draft_pr"}


def test_every_mutation_tool_is_interrupted():
    assert set(_WRITE_APPROVALS) == MUTATION_TOOLS


def test_no_stale_tool_names():
    # "delete_file" is not a Deep Agents tool; the tool is called "delete".
    assert "delete_file" not in _WRITE_APPROVALS


def test_every_gate_is_enabled():
    assert all(value is True for value in _WRITE_APPROVALS.values())


def test_response_advertises_every_gated_tool():
    advertised = set(APPROVAL_REQUIRED_FOR)
    assert MUTATION_TOOLS <= advertised
    assert advertised == MUTATION_TOOLS | NOT_TOOLS
