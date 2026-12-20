# Step 1b: step 1a's gate inside a WORKFLOW: your code decides every step. Step 1 fetches the facts (code, no
#   model), step 2 has the model outline the post-incident review (PIR), step 3 has it write the draft. Between the
#   draft and the output sits 1a's gate. A failed draft gets ONE redraft with the gate's problems; if that fails too,
#   the run stops and says why.
import json, os, re, time
import urllib.request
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

# ---------- NEW in this step ----------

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

def step_line(step, resp, model):
    """One step's tokens and cost, as in Session 1's footer."""
    cost = model.cost_usd(resp.usage)
    return f"{step}: {resp.usage.input_tokens} in / {resp.usage.output_tokens} out tokens | ${cost:.4f}"

def redraft(facts, outline, draft, problems, model):
    """Step 3 once more: the failed draft goes back with the gate's problems. Returns (the draft, the response)."""
    prompt = ("FACTS (from ServiceDesk):\n" + json.dumps(facts, indent=1) + "\n\n"
              "OUTLINE:\n" + outline.model_dump_json(indent=1) + "\n\n"
              "DRAFT:\n" + draft + "\n\n"
              "A check of this draft found these problems:\n- " + "\n- ".join(problems) + "\n\n"
              "Write the whole post-incident review (PIR) again, without these problems. " + FORMAT)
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

# ---------- From earlier steps (unchanged) ----------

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

    # Step 1, facts: code, no model
    facts = gather_facts(INCIDENT)
    asset_ids = ", ".join(facts["incident"]["asset_ids"])
    print(f"{YELLOW}STEP 1 FACTS: fetched {INCIDENT} with {len(facts['incident']['comments'])} comments, "
          f"and assets {asset_ids}{RESET}\n")

    # Step 2, outline: the model plans each section, returned as an Outline object
    outline, resp = make_outline(facts, model)
    responses.append(resp)
    print(f"{CYAN}STEP 2 OUTLINE{RESET}")
    for plan in outline.sections:
        print(f"{GREEN}{plan.section}{RESET}")
        for fact in plan.facts:
            print(f"{GREEN}  - {fact}{RESET}")
    print(f"{CYAN}{step_line('outline', resp, model)}{RESET}\n")

    # Step 3, draft: the model writes the review from the outline and the facts only
    draft, resp = write_draft(facts, outline, model)
    responses.append(resp)
    print(f"{CYAN}STEP 3 DRAFT{RESET}")
    print(GREEN + draft + RESET)
    print(f"{CYAN}{step_line('draft', resp, model)}{RESET}\n")

    # Step 4, the gate: a failed draft gets one redraft with the gate's problems, then the run stops
    problems = gate(draft, facts)
    if problems:
        print(f"{RED}GATE FAILED: {'; '.join(problems)}{RESET}\n")
        draft, resp = redraft(facts, outline, draft, problems, model)
        responses.append(resp)
        print(f"{CYAN}STEP 3 AGAIN: REDRAFT{RESET}")
        print(GREEN + draft + RESET)
        print(f"{CYAN}{step_line('redraft', resp, model)}{RESET}\n")
        problems = gate(draft, facts)
    if problems:
        print(f"{RED}STOPPED: the redraft failed the gate too ({'; '.join(problems)}). Nothing goes out: "
              f"a person must look at it.{RESET}\n")
    else:
        print(f"{CYAN}GATE PASSED: the review can go out{RESET}\n")

    print(f"{CYAN}{totals_line(responses, model, time.perf_counter() - started)}{RESET}")
