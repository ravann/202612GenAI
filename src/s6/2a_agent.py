# Step 2a: an AGENT writes the post-incident review (PIR). It is Session 4's tool loop: the model gets two read tools
#   and the same writing instructions as step 1b, and decides itself what to fetch and when it is done, for at most
#   MAX_STEPS model calls. Your code runs every tool. Step 1a's gate checks the agent's draft against facts your code
#   fetched, not facts the agent chose. Set MAX_STEPS = 2 to see the budget stop the agent before it writes.
import json, os, re, time
import urllib.error, urllib.request
from pathlib import Path
from dotenv import find_dotenv, load_dotenv
from model_adapter import ModelAdapter, ModelConfig

# Colours (ANSI codes, as in Session 4): CYAN this program speaking, YELLOW a call the program made and what came
# back, GREEN the model's words, RED a check that failed.
CYAN, YELLOW, GREEN, RED, RESET = "\033[36m", "\033[33m", "\033[32m", "\033[31m", "\033[0m"

load_dotenv(find_dotenv())                                        # the API key, from src/.env
CONFIG = ModelConfig.load(Path(__file__).parent / "model.toml")   # which model, and its prices
INCIDENT = "INC-0012"                                             # change this line
SECTIONS = ["Summary", "Timeline", "Impact", "Root cause", "Follow-ups"]
FORMAT = ("Write it in Markdown under exactly these five headings, in this order: ## Summary, ## Timeline, "
          "## Impact, ## Root cause, ## Follow-ups. In the Timeline, write one bullet per event, starting with its "
          "time, for example '- 08:20 UTC ...'. Use only the facts given: no time, id or number that is not in them.")
MAX_TOKENS = 4000                                                 # change this line: room for thinking and a review
MAX_STEPS = 6                                                     # change this line: the agent's cap on model calls

# ---------- NEW in this step ----------

# The agent's two tools, as plain tool definitions (Session 4). Both only read.
TOOLS = [
    {"name": "get_incident",
     "description": "Get one ServiceDesk incident by its ID: title, priority, status, times, asset IDs, description "
                    "and comments.",
     "input_schema": {"type": "object",
                      "properties": {"incident_id": {"type": "string", "description": "For example INC-0012."}},
                      "required": ["incident_id"]}},
    {"name": "get_asset",
     "description": "Get one asset (server, database, ...) from the CMDB by its ID: name, type, status, owner team "
                    "and what it depends on.",
     "input_schema": {"type": "object",
                      "properties": {"asset_id": {"type": "string", "description": "For example db-04."}},
                      "required": ["asset_id"]}},
]

def run_tool(name, args):
    """One tool call, made by your code against ServiceDesk. An error goes back to the model as a result."""
    if name == "get_incident":
        path = "/incidents/" + args["incident_id"]
    else:
        path = "/assets/" + args["asset_id"]
    try:
        return servicedesk("GET", path)
    except urllib.error.HTTPError as error:
        return {"error": f"HTTP {error.code}"}

def pir_by_agent(incident_id, model, responses):
    """The agent: the model decides what to fetch and when it is done, for at most MAX_STEPS model calls."""
    messages = [{"role": "user",
                 "content": f"Write the post-incident review (PIR) for incident {incident_id}. Fetch the facts you "
                            f"need with the tools. " + FORMAT}]
    for step in range(1, MAX_STEPS + 1):
        resp = model.ask(messages, max_tokens=MAX_TOKENS, tools=TOOLS)
        responses.append(resp)
        messages.append({"role": "assistant", "content": resp.content})
        if resp.stop_reason != "tool_use":
            return model.text_of(resp)                 # the model says it is done: this is its draft
        results = []
        for block in resp.content:
            if block.type == "tool_use":
                print(f"{YELLOW}   agent step {step} -> {block.name}({json.dumps(block.input)}){RESET}")
                result = run_tool(block.name, block.input)
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": json.dumps(result)})
        messages.append({"role": "user", "content": results})
    return f"(no review: the agent was still calling tools after {MAX_STEPS} model calls)"

# ---------- From earlier steps (unchanged) ----------

# step 1b
def totals_line(responses, model, seconds):
    """The line each program ends with: model calls, tokens, cost and time."""
    tokens_in = 0
    tokens_out = 0
    cost = 0.0
    for resp in responses:
        tokens_in += resp.usage.input_tokens
        tokens_out += resp.usage.output_tokens
        cost += model.cost_usd(resp.usage)
    return f"{len(responses)} model calls | {tokens_in} in / {tokens_out} out tokens | ${cost:.4f} | {seconds:.1f}s"

# step 1a
def timeline_events(draft):
    """The bullet lines under ## Timeline, up to the next ## heading."""
    events = []
    inside = False
    for line in draft.splitlines():
        if line.startswith("## "):
            inside = line[3:].strip().lower() == "timeline"
        elif inside and line.startswith("- "):
            events.append(line)
    return events

def min_timeline_events(facts):
    """How many timeline events a review of this incident needs: one for each event in the record, which is the
    incident's creation and each of its comments. INC-0012 has 4 comments, so its review needs 5."""
    return 1 + len(facts["incident"]["comments"])

def gate(draft, facts):
    """What is wrong with a draft, checked against the facts it was written from. [] means it passes."""
    problems = []
    headings = headings_in(draft)
    for section in SECTIONS:
        if section.lower() not in headings:
            problems.append(f"missing section: {section}")
    for unknown in not_in_facts(draft, facts):                 # the facts check, below
        problems.append(f"{unknown} is not in the facts")
    events = timeline_events(draft)
    needed = min_timeline_events(facts)
    if len(events) < needed:
        problems.append(f"the timeline has {len(events)} events, it needs at least {needed}")
    return problems

# Step 1: the facts (code, no model), and the check of a draft against them
SERVICEDESK_URL = os.environ.get("SERVICEDESK_URL", "http://127.0.0.1:8000")
TOKEN = "dev-engineer-token"                       # bob, an engineer: may read incidents, assets and runbooks

def servicedesk(method, path, body=None):
    """One request to ServiceDesk as bob. Returns the JSON answer. An error status raises urllib.error.HTTPError."""
    data = None
    headers = {"Authorization": "Bearer " + TOKEN}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(SERVICEDESK_URL + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read())

def gather_facts(incident_id):
    """Everything the review may use, fetched by code (no model): the incident with its comments, and its assets."""
    incident = servicedesk("GET", "/incidents/" + incident_id)
    assets = []
    for asset_id in incident["asset_ids"]:
        assets.append(servicedesk("GET", "/assets/" + asset_id))
    return {"incident": incident, "assets": assets}

# The check: times such as 08:20, and ids such as INC-0013, CHG-0003 or db-04 (lower-case letters and dashes,
# then a dash and two digits). The record writes times as 2026-10-08T08:20:00Z or "Since 08:00": both hold 08:20.
TIME = re.compile(r"[0-9]{1,2}:[0-9]{2}")
ID = re.compile(r"INC-[0-9]{4}|CHG-[0-9]{4}|[a-z][a-z-]*-[0-9]{2}")

def headings_in(draft):
    """The ## headings of a draft, in lower case."""
    headings = []
    for line in draft.splitlines():
        if line.startswith("## "):
            headings.append(line[3:].strip().lower())
    return headings

def not_in_facts(draft, facts):
    """Each time and id in the draft that appears nowhere in the facts, for example "time 07:45" or "id db-07"."""
    facts_text = json.dumps(facts)
    fact_times = []
    for found in TIME.findall(facts_text):
        fact_times.append(found.zfill(5))              # 8:20 -> 08:20
    unknown = []
    for found in TIME.findall(draft):
        label = "time " + found
        if found.zfill(5) not in fact_times and label not in unknown:
            unknown.append(label)
    for found in ID.findall(draft):
        label = "id " + found
        if found not in facts_text and label not in unknown:
            unknown.append(label)
    return unknown

if __name__ == "__main__":
    started = time.perf_counter()
    model = ModelAdapter(CONFIG)
    responses = []                                     # every model call, for the totals at the end

    # The facts the gate checks against, fetched by code as in step 1a. The agent does not see them.
    facts = gather_facts(INCIDENT)

    # The agent: the model decides what to fetch and when it is done
    print(f"{CYAN}THE AGENT: at most {MAX_STEPS} model calls{RESET}")
    draft = pir_by_agent(INCIDENT, model, responses)
    print(f"\n{CYAN}THE AGENT'S DRAFT{RESET}")
    print(GREEN + draft + RESET + "\n")

    # The gate from step 1a, on the agent's draft
    problems = gate(draft, facts)
    if problems:
        print(f"{RED}GATE FAILED: {'; '.join(problems)}{RESET}\n")
    else:
        print(f"{CYAN}GATE PASSED: the review can go out{RESET}\n")

    print(f"{CYAN}{totals_line(responses, model, time.perf_counter() - started)}{RESET}")
