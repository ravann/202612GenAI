# Step 2b: the same review written two ways. The WORKFLOW is step 1b's chain: your code fetches the facts, then
#   outline, draft, gate and at most one redraft. The AGENT is step 2a's tool loop: the model gets two read tools and
#   the same instructions, and decides itself what to fetch and when it is done. Both drafts go through the same gate.
#   For each: model calls, tokens, cost, time and the gate's verdict, RUNS times.
import json, os, re, time
import urllib.error, urllib.request
from pathlib import Path
from anthropic import transform_schema
from dotenv import find_dotenv, load_dotenv
from pydantic import BaseModel, ConfigDict, Field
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
RUNS = 2                                                          # change this line
MAX_STEPS = 6                                                     # change this line: the agent's cap on model calls
SHOW_DRAFTS = False                                               # change this line: True prints every draft

# ---------- NEW in this step ----------

def pir_by_chain(incident_id, model, responses):
    """The workflow: step 1b's chain, one line per step. Your code decides every step."""
    print(f"{YELLOW}   workflow step 1 -> gather_facts({json.dumps(incident_id)})  (code){RESET}")
    facts = gather_facts(incident_id)
    print(f"{YELLOW}   workflow step 2 -> make_outline  (model){RESET}")
    outline, resp = make_outline(facts, model)
    responses.append(resp)
    print(f"{YELLOW}   workflow step 3 -> write_draft  (model){RESET}")
    draft, resp = write_draft(facts, outline, model)
    responses.append(resp)
    problems = gate(draft, facts)
    if problems:
        print(f"{YELLOW}   workflow step 4 -> gate  (code): {len(problems)} problems{RESET}")
        print(f"{YELLOW}   workflow step 5 -> redraft  (model){RESET}")
        draft, resp = redraft(facts, outline, draft, problems, model)
        responses.append(resp)
    else:
        print(f"{YELLOW}   workflow step 4 -> gate  (code): passed{RESET}")
    return draft

# ---------- From earlier steps (unchanged) ----------

# step 2a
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

# step 1b
def redraft(facts, outline, draft, problems, model):
    """Step 3 once more: the failed draft goes back with the gate's problems. Returns (the draft, the response)."""
    prompt = ("FACTS (from ServiceDesk):\n" + json.dumps(facts, indent=1) + "\n\n"
              "OUTLINE:\n" + outline.model_dump_json(indent=1) + "\n\n"
              "DRAFT:\n" + draft + "\n\n"
              "A check of this draft found these problems:\n- " + "\n- ".join(problems) + "\n\n"
              "Write the whole post-incident review (PIR) again, without these problems. " + FORMAT)
    resp = model.ask([{"role": "user", "content": prompt}], max_tokens=MAX_TOKENS)
    return model.text_of(resp), resp

# Steps 2 and 3: the outline and the draft (the model)
class SectionPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    section: str = Field(description="One of: Summary, Timeline, Impact, Root cause, Follow-ups.")
    facts: list[str] = Field(description="The facts this section will use, each with its time or id as in the record.")

class Outline(BaseModel):
    """What step 2 hands to step 3: the five sections, each with the facts it will use."""
    model_config = ConfigDict(extra="forbid")
    sections: list[SectionPlan]

def make_outline(facts, model):
    """Step 2 (model): plan the review. Returns (the Outline, the model's response)."""
    prompt = ("FACTS (from ServiceDesk):\n" + json.dumps(facts, indent=1) + "\n\n"
              "Plan the post-incident review (PIR) for this incident. For each of the five sections (Summary, "
              "Timeline, Impact, Root cause, Follow-ups), list the facts it will use. Use only the facts given.")
    resp = model.ask([{"role": "user", "content": prompt}], max_tokens=MAX_TOKENS,
                     output_config={"format": {"type": "json_schema", "schema": transform_schema(Outline)}})
    return Outline.model_validate_json(model.text_of(resp)), resp

def write_draft(facts, outline, model):
    """Step 3 (model): the review, from the outline and the facts only. Returns (the draft, the model's response)."""
    prompt = ("FACTS (from ServiceDesk):\n" + json.dumps(facts, indent=1) + "\n\n"
              "OUTLINE:\n" + outline.model_dump_json(indent=1) + "\n\n"
              "Write the post-incident review (PIR) for this incident from the outline. " + FORMAT)
    resp = model.ask([{"role": "user", "content": prompt}], max_tokens=MAX_TOKENS)
    return model.text_of(resp), resp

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
    every_call = []                                    # every model call, for the totals at the end

    # The facts both drafts are checked against, fetched by code as in step 1a
    facts = gather_facts(INCIDENT)

    # Each run: the review by the workflow, then by the agent, each through the same gate
    for run in range(1, RUNS + 1):
        for approach in ["workflow", "agent"]:
            run_started = time.perf_counter()
            responses = []
            if approach == "workflow":
                draft = pir_by_chain(INCIDENT, model, responses)
            else:
                draft = pir_by_agent(INCIDENT, model, responses)
            seconds = time.perf_counter() - run_started
            every_call.extend(responses)

            problems = gate(draft, facts)
            if problems:
                print(f"{RED}run {run}  {approach:8}  {totals_line(responses, model, seconds)} | gate: FAILED{RESET}")
            else:
                print(f"{CYAN}run {run}  {approach:8}  {totals_line(responses, model, seconds)} | gate: passed{RESET}")
            for problem in problems:
                print(f"{RED}      - {problem}{RESET}")
            if SHOW_DRAFTS:
                print(GREEN + draft + RESET + "\n")

    print(f"\n{CYAN}all runs: {totals_line(every_call, model, time.perf_counter() - started)}{RESET}")
