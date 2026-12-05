import json, os, sys
import urllib.error, urllib.parse, urllib.request
from typing import Annotated, Literal
from pydantic import Field
from mcp.server.mcpserver import MCPServer            # mcp 2.x. In mcp 1.x this class was FastMCP, in mcp.server.fastmcp
from mcp.types import CallToolResult, TextContent, ToolAnnotations

# The smallest useful MCP server, all in one file: one tool, search_incidents.
# Everything the client sees comes from the Python function below:
#   name         <- the function's name
#   description  <- its docstring
#   input_schema <- its type hints (Literal gives an enum, Field gives a description and bounds)
# An MCP client starts this file as a subprocess and talks to it over stdin and stdout:
#   python src/s4/5a_mcp_list_tools_client.py           (lists the tool, then calls it once)
#   python src/s4/5b_mcp_client.py 5a_mcp_server.py
# Rule for stdio servers: stdout carries only protocol messages. Everything else goes to stderr.
# 5b_mcp_server.py serves all six tools, and moves the tool code into servicedesk_tools.py, the tool layer of Segment 3.

SERVICEDESK_URL = os.environ.get("SERVICEDESK_URL", "http://127.0.0.1:8000")
READ_TOKEN = "dev-requester-token"                     # alice, role requester: read-only
FIELDS = ["id", "title", "service", "priority", "status", "assignee", "asset_ids", "updated_at"]

def log(text):
    print("[compass-servicedesk]", text, file=sys.stderr)

def result(out):
    """Wrap our JSON in the protocol's result. An error is still a result: is_error tells the model it failed."""
    log(f"search_incidents ok={out['ok']}")
    return CallToolResult(content=[TextContent(type="text", text=json.dumps(out))], is_error=not out["ok"])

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
):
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
    log("serving 1 tool on stdio (this line goes to stderr)")
    server.run("stdio")
