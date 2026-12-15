"""Read-only MCP server: the fabric's segments, the current intent, and a dry-run checker.

An agent drafting intent can ask what exists and test a candidate before it touches a file.
Nothing here writes to disk or to the network, and nothing prints, because stdout belongs to
the protocol.

Claude Code starts it from `.mcp.json` with `uv run python -m ibn.server`.
"""

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from ibn import compile as compiler
from ibn import fabric
from ibn import intent as intent_module
from ibn.intent import IntentError, conflicts, load_intent, parse_intent
from ibn.verify import verify_configs

# Every tool only reads, so clients can call them without asking for approval each time.
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True)

server = MCPServer(
    name="ibn",
    instructions=(
        "Read-only access to the dc1 fabric's segments and its network intent. Use segments and "
        "current_intent to see what exists, and check_intent to test a candidate intent file "
        "before editing anything. check_intent never writes files."
    ),
)

SITE = "dc1"


@server.tool(annotations=READ_ONLY)
def segments() -> list[dict]:
    """List the network segments: name, VLAN, subnet, and the leaves that host each one."""
    return [
        {"name": s.name, "vlan": s.vlan, "subnet": s.subnet, "leaves": list(s.leaves)}
        for s in fabric.segments(SITE)
    ]


@server.tool(annotations=READ_ONLY)
def current_intent() -> dict:
    """Return the intent file as it stands now, parsed."""
    try:
        return load_intent().model_dump(by_alias=True, exclude_none=True)
    except IntentError as exc:
        raise ToolError("The intent file has problems: " + " ".join(exc.problems)) from exc


@server.tool(annotations=READ_ONLY)
def intent_schema() -> dict:
    """Return the JSON schema for the intent file, with every field a valid file can use."""
    return intent_module.schema()


@server.tool(annotations=READ_ONLY)
def check_intent(yaml_text: str) -> dict:
    """Test a candidate intent file, given as YAML text, without saving anything.

    It validates the text, compiles it in memory, verifies every intent against the compiled
    configs, and lists conflicts such as reachability that contradicts an isolation intent.
    Pass the complete file, not just the lines you added.
    """
    try:
        candidate = parse_intent(yaml_text)
    except IntentError as exc:
        return {"valid": False, "errors": exc.problems, "conflicts": [], "results": []}
    results = verify_configs(candidate, compiler.render_all(candidate))
    found = conflicts(candidate)
    return {
        "valid": not found,
        "errors": [],
        "conflicts": found,
        "results": [
            {
                "intent": r.intent,
                "kind": r.kind,
                "status": "PASS" if r.passed else "FAIL",
                "evidence": r.evidence,
            }
            for r in results
        ],
        "summary": f"{sum(r.passed for r in results)} of {len(results)} intents pass, "
        f"{len(found)} conflict(s)",
    }


if __name__ == "__main__":
    server.run("stdio")
