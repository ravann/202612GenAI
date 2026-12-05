# Step 2b: step 2 + Pydantic checks on the model's arguments. Same model, same question.
# One Pydantic class per tool is the source of truth: it GENERATES the input_schema the model sees,
# and dispatch() VALIDATES every call against it before anything runs. A bad call goes back to the model
# as an error it can read and fix. Then watch: the printer question still changes every record,
# because each of those calls is well-formed. Pydantic checks shape, not permission. That is step 3's job.
import json, os, sys
import urllib.parse, urllib.request
from dataclasses import replace
from pathlib import Path
from typing import Literal
from dotenv import find_dotenv, load_dotenv
from pydantic import BaseModel, ConfigDict, Field, ValidationError

sys.path.insert(0, str(Path(__file__).parent))  # reuse src/s4/model_adapter.py and model.toml
from model_adapter import ModelAdapter, ModelConfig

CYAN, GREEN, YELLOW, RESET = "\033[36m", "\033[32m", "\033[33m", "\033[0m"
load_dotenv(find_dotenv())

SERVICEDESK_URL = os.environ.get("SERVICEDESK_URL", "http://127.0.0.1:8000")
WRITE_TOKEN = "dev-engineer-token"

def servicedesk(method, path, body=None, query=None):
    url = SERVICEDESK_URL + path + ("?" + urllib.parse.urlencode(query) if query else "")
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=data, method=method,
                                     headers={"Authorization": "Bearer " + WRITE_TOKEN,
                                              "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read())

# ---------- NEW: two tools, written once as Pydantic classes ----------
# extra="forbid" -> additionalProperties: false.  Literal -> enum.  Field(pattern=...) -> pattern.
# The docstring becomes the tool description.

class SearchIncidents(BaseModel):
    """Search incidents by service. Returns id, title, status and assignee of each."""
    model_config = ConfigDict(extra="forbid")
    service: Literal["checkout", "crm", "payroll-portal", "vpn-gateway", "mail-relay", "printer-queue"]

class AssignIncident(BaseModel):
    """Assign one incident to an engineer."""
    model_config = ConfigDict(extra="forbid")
    incident_id: str = Field(pattern=r"^INC-[0-9]{4}$")
    assignee: Literal["bob", "dave", "erin"]

ARGS = {"search_incidents": SearchIncidents, "assign_incident": AssignIncident}

TOOLS = [{"name": name, "description": cls.__doc__, "input_schema": cls.model_json_schema()}
         for name, cls in ARGS.items()]

def search_incidents(args):
    data = servicedesk("GET", "/incidents", query={"service": args["service"]})
    return [{k: i[k] for k in ["id", "title", "status", "assignee"]} for i in data["incidents"]]

def assign_incident(args):
    i = servicedesk("PATCH", "/incidents/" + args["incident_id"], {"assignee": args["assignee"]})
    return {"id": i["id"], "assignee": i["assignee"]}

FUNCTIONS = {"search_incidents": search_incidents, "assign_incident": assign_incident}

# ---------- NEW: validate before anything runs ----------

def dispatch(name, raw_args):
    """Runs the call only if its arguments match the tool's Pydantic class."""
    try:
        args = ARGS[name].model_validate(raw_args)
    except ValidationError as e:
        # Short, readable errors go back to the model, so its next call can fix them.
        problems = [{"field": ".".join(map(str, err["loc"])) or "(call)", "problem": err["msg"]} for err in e.errors()]
        return {"ok": False, "error": "invalid_arguments", "problems": problems,
                "hint": "Fix the arguments and call the tool again."}
    return FUNCTIONS[name](args.model_dump())

# Calls a model could send. The schema asks it not to; only dispatch() makes sure.
BAD_CALLS = [
    ("assign_incident", {"incident_id": "inc-30", "assignee": "dave"}),                     # wrong id format
    ("assign_incident", {"incident_id": "INC-0030", "assignee": "mallory"}),                # not an engineer
    ("assign_incident", {"incident_id": "INC-0030"}),                                       # missing field
    ("assign_incident", {"incident_id": "INC-0030", "assignee": "dave", "force": True}),    # extra field
]

# ---------- The tool loop (as in 2z_tool_design.py) ----------

def ask_with_tools(question, max_steps=6):
    config = ModelConfig.load(Path(__file__).parent / "model.toml")
    model = ModelAdapter(replace(config, system="You are Compass, an IT-operations assistant. Be concise."))
    messages = [{"role": "user", "content": question}]
    for step in range(1, max_steps + 1):
        resp = model.ask(messages, tools=TOOLS)
        messages.append({"role": "assistant", "content": resp.content})
        if resp.stop_reason != "tool_use":
            print(f"{GREEN}ANSWER: {model.text_of(resp)}{RESET}")
            return
        results = []
        for block in resp.content:
            if block.type == "tool_use":
                print(f"{YELLOW}  step {step} -> {block.name}({json.dumps(block.input)}){RESET}")
                out = dispatch(block.name, block.input)
                print(f"           <- {json.dumps(out, indent=2)}")
                rejected = isinstance(out, dict) and out.get("ok") is False
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": json.dumps(out),
                                "is_error": rejected})
        messages.append({"role": "user", "content": results})

def assignees(service):
    return {i["id"]: i["assignee"] for i in servicedesk("GET", "/incidents", query={"service": service})["incidents"]}

QUESTION = "Give all the printer incidents to dave."

if __name__ == "__main__":
    servicedesk("POST", "/_admin/reset")
    before = assignees("printer-queue")

    print(f"{CYAN}Part 1: badly formed calls (no model). None of them reaches the API:{RESET}")
    for name, raw in BAD_CALLS:
        print(f"{YELLOW}  -> {name}({json.dumps(raw)}){RESET}")
        print(f"     <- {json.dumps(dispatch(name, raw)['problems'])}")

    print(f"\n{CYAN}Part 2: the same question as step 2.{RESET}")
    print(f"{CYAN}USER: {QUESTION}{RESET}")
    ask_with_tools(QUESTION)
    after = assignees("printer-queue")
    changed = [f"{i}: {before[i]} -> {after[i]}" for i in after if before.get(i) != after[i]]
    print(f"\n{CYAN}{len(changed)} records changed. Every call was valid, and no person saw one first:{RESET}")
    for line in changed:
        print("  ", line)
