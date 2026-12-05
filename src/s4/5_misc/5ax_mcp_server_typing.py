import json, os, sys
import urllib.error, urllib.parse, urllib.request
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field
from mcp.server.mcpserver import MCPServer            # mcp 2.x. In mcp 1.x this class was FastMCP, in mcp.server.fastmcp
from mcp.types import CallToolResult, TextContent, ToolAnnotations

# The smallest useful MCP server, all in one file: one tool, search_incidents.
# Everything the client sees comes from the Python function below:
#   name         <- the function's name
#   description  <- its docstring
#   input_schema <- its type hints (Literal gives an enum, Field gives a description and bounds)
# Run it directly: its __main__ prints how the SDK reads the type hints, then calls the function once (no client):
#   python src/s4/5_misc/5ax_mcp_server_typing.py
# It never starts the server, so an MCP client cannot connect to it: use 5a_mcp_server.py or 5_misc/5a2 for that.
# Rule for stdio servers: stdout carries only protocol messages. Everything else goes to stderr.
# 5b_mcp_server.py serves all six tools, and moves the tool code into servicedesk_tools.py so the model loop shares it.

SERVICEDESK_URL = os.environ.get("SERVICEDESK_URL", "http://127.0.0.1:8000")
READ_TOKEN = "dev-requester-token"                     # alice, role requester: read-only
FIELDS = ["id", "title", "service", "priority", "status", "assignee", "asset_ids", "updated_at"]
CYAN, GREEN, RESET = "\033[36m", "\033[32m", "\033[0m"

# The output contract, as in 5a2_mcp_server.py: the return annotation below points the SDK at SearchResult.
class Incident(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^INC-[0-9]{4}$")
    title: str
    service: Literal["checkout", "crm", "payroll-portal", "vpn-gateway", "mail-relay", "printer-queue"]
    priority: Literal["P1", "P2", "P3", "P4"]
    status: Literal["open", "in_progress", "resolved", "closed"]
    assignee: Literal["bob", "dave", "erin"] | None
    asset_ids: list[str]
    updated_at: str

class SearchResult(BaseModel):
    """What search_incidents returns when it succeeds."""
    model_config = ConfigDict(extra="forbid")
    ok: Literal[True]
    total: int = Field(ge=0)
    returned: int = Field(ge=0)
    incidents: list[Incident]

def log(text):
    print("[compass-servicedesk]", text, file=sys.stderr)

def result(out):
    """Wrap our JSON in the protocol's result. An error is still a result: is_error tells the model it failed."""
    log(f"search_incidents ok={out['ok']}")
    text = [TextContent(type="text", text=json.dumps(out))]
    if not out["ok"]:
        return CallToolResult(content=text, is_error=True)          # errors are not checked against SearchResult
    return CallToolResult(content=text, structured_content=out)     # the SDK checks this against SearchResult

def error(code, message, hint):
    """The one error shape: a stable code, what went wrong, and what to do next."""
    return result({"ok": False, "error": {"code": code, "message": message, "hint": hint}})

server = MCPServer(name="compass-servicedesk")

@server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
def search_incidents(
    service: Annotated[Literal["checkout", "crm", "payroll-portal", "vpn-gateway", "mail-relay", "printer-queue"] | None,
                       Field(description="Business service. Leave out for all.")] = None,
    status: Annotated[Literal["open", "in_progress", "resolved", "closed"] | None,
                      Field(description="Leave out for every status except closed.")] = None,
    priority: Annotated[Literal["P1", "P2", "P3", "P4"] | None,
                        Field(description="P1 is the most urgent.")] = None,
    limit: Annotated[int, Field(ge=1, le=20, description="How many to return.")] = 10,
) -> Annotated[CallToolResult, SearchResult]:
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
    print("Sample annotations from search_incidents, to show how the SDK uses them to validate the input and output:")
    print(f"{CYAN}1. The service parameter is an enum of the six business services, or None if the client left it out:{RESET}")
    print(Annotated[Literal["checkout", "crm", "payroll-portal", "vpn-gateway", "mail-relay", "printer-queue"],
                       Field(description="Business service. Leave out for all.")])
    print(f"{CYAN}2. The limit parameter is an int between 1 and 20, inclusive:{RESET}")
    print(Annotated[int, Field(ge=1, le=20, description="How many to return.")])
    print(f"{CYAN}3. The annotations dict of the function shows all the parameters and their types:{RESET}")
    print(search_incidents.__annotations__)
    print(f"{CYAN}4. The service parameter annotation:{RESET}")
    print(search_incidents.__annotations__["service"])
    print(f"{CYAN}5. The search incidents function's docstring is the description of the tool:{RESET}")
    print(search_incidents.__doc__)
    print(f"{CYAN}6. Make a call to the function with some sample arguments:{RESET}")
    print(f"{GREEN}>>> search_incidents(service='checkout', status='open', limit=5){RESET}")
    print(search_incidents(service="checkout", status="open", limit=5))
