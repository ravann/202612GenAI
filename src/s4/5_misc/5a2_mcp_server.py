import json, os, sys
import urllib.error, urllib.parse, urllib.request
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field
from mcp.server.mcpserver import MCPServer            # mcp 2.x. In mcp 1.x this class was FastMCP, in mcp.server.fastmcp
from mcp.types import CallToolResult, TextContent, ToolAnnotations

# 5a_mcp_server.py plus an OUTPUT contract, written as Pydantic classes. Same tool, same input, same ServiceDesk call.
# 5a already uses Pydantic for the input: the type hints become the input_schema, and the SDK checks every call.
# What is new here is the other direction, what the tool sends back:
#   output_schema      <- the SearchResult class (the return annotation tells the SDK to use it)
#   structured_content <- the result as JSON a host can use without parsing text
#   a check            <- the SDK validates every successful result against SearchResult before it leaves
# extra="forbid" makes the contract strict: a field the classes do not declare is an error, not a surprise for clients.
# Diff this file against 5a_mcp_server.py to see only the new lines. Run it the same way:
#   python src/s4/5b_mcp_client.py 5_misc/5a2_mcp_server.py
#   or: npx @modelcontextprotocol/inspector@2.15.0 python src/s4/5a2_mcp_server.py
# Rule for stdio servers: stdout carries only protocol messages. Everything else goes to stderr.

SERVICEDESK_URL = os.environ.get("SERVICEDESK_URL", "http://127.0.0.1:8000")
READ_TOKEN = "dev-requester-token"                     # alice, role requester: read-only
FIELDS = ["id", "title", "service", "priority", "status", "assignee", "asset_ids", "updated_at"]

# Named here because the input hints and the output classes both use them.
Service = Literal["checkout", "crm", "payroll-portal", "vpn-gateway", "mail-relay", "printer-queue"]
Status = Literal["open", "in_progress", "resolved", "closed"]
Priority = Literal["P1", "P2", "P3", "P4"]

# ---------- NEW: the output contract ----------

class Incident(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^INC-[0-9]{4}$")
    title: str
    service: Service
    priority: Priority
    status: Status
    assignee: Literal["bob", "dave", "erin"] | None = Field(description="None when nobody is assigned.")
    asset_ids: list[str]
    updated_at: str = Field(description="ISO 8601 time in UTC, for example 2026-10-30T10:45:00Z.")

class SearchResult(BaseModel):
    """What search_incidents returns when it succeeds."""
    model_config = ConfigDict(extra="forbid")
    ok: Literal[True]
    total: int = Field(ge=0, description="How many incidents matched, before the limit.")
    returned: int = Field(ge=0, description="How many are in incidents.")
    incidents: list[Incident]

def log(text):
    print("[compass-servicedesk]", text, file=sys.stderr)

def result(out):
    """Wrap our JSON in the protocol's result. An error is still a result: is_error tells the model it failed."""
    log(f"search_incidents ok={out['ok']}")
    text = [TextContent(type="text", text=json.dumps(out))]       # for clients that only read text
    if not out["ok"]:
        return CallToolResult(content=text, is_error=True)          # errors are not checked against SearchResult
    return CallToolResult(content=text, structured_content=out)     # NEW: the SDK checks this against SearchResult

def error(code, message, hint):
    """The one error shape: a stable code, what went wrong, and what to do next."""
    return result({"ok": False, "error": {"code": code, "message": message, "hint": hint}})

server = MCPServer(name="compass-servicedesk")

@server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def search_incidents(
    service: Annotated[Service | None, Field(description="Business service. Leave out for all.")] = None,
    status: Annotated[Status | None, Field(description="Leave out for every status except closed.")] = None,
    priority: Annotated[Priority | None, Field(description="P1 is the most urgent.")] = None,
    limit: Annotated[int, Field(ge=1, le=20, description="How many to return.")] = 10,
) -> Annotated[CallToolResult, SearchResult]:     # NEW: "I build the result; its structured_content is a SearchResult"
    """Search ServiceDesk incidents by service, status and priority. Returns at most `limit` incidents (default 10, at most 20), newest first, with 8 fields each, plus the total number that matched. Closed incidents are left out unless status is 'closed'. Use get_incident for the description and comments of one incident."""
    # 1. The arguments are already checked: the SDK validated them against the type hints before this line runs.
    query = {"limit": limit}
    for key, value in [("service", service), ("status", status), ("priority", priority)]:
        if value is not None:                          # a parameter the client left out arrives as None: leave it out
            query[key] = value

    # 2. One GET to ServiceDesk.
    url = SERVICEDESK_URL + "/incidents?" + urllib.parse.urlencode(query)
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + READ_TOKEN})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            data = json.loads(response.read())
    except urllib.error.HTTPError as e:                # ServiceDesk said no: pass on its error, detail and hint
        body = json.loads(e.read())
        return error(body["error"], body["detail"], body["hint"])
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:   # not running, too slow (10 s), or dropped
        return error("service_unavailable", f"ServiceDesk did not answer: {e}",
                     "Tell the user that ServiceDesk is not reachable; do not call it again now")

    # 3. Only the fields a decision needs: less to read, less to pay for, less to leak.
    incidents = [{field: incident[field] for field in FIELDS} for incident in data["incidents"]]
    return result({"ok": True, "total": data["total"], "returned": len(incidents), "incidents": incidents})

if __name__ == "__main__":
    log("serving 1 tool on stdio, with an output schema (this line goes to stderr)")
    server.run("stdio")
