# Step 1a: a GATE: a check in code that sits between a draft and the output. gate() checks a post-incident review
#   (PIR) draft against the facts: all five sections, no time or id that is not in the facts, and a timeline event
#   for each event in the record, so the minimum changes with the incident. It is Session 5's citation check, moved
#   between two steps. Here it checks a draft we wrote by hand, whose first timeline time, 07:45, is made up. No
#   model is asked, so it gives the same result on every run. Edit HAND_WRITTEN and run it again to see what the
#   gate catches. Step 1b puts the gate between the model's steps.
import json, os, re
import urllib.request

# Colours (ANSI codes, as in Session 4): CYAN this program speaking, YELLOW a call the program made and what came
# back, RED a check that failed.
CYAN, YELLOW, RED, RESET = "\033[36m", "\033[33m", "\033[31m", "\033[0m"

INCIDENT = "INC-0012"                                             # change this line
SECTIONS = ["Summary", "Timeline", "Impact", "Root cause", "Follow-ups"]
HAND_WRITTEN = """## Summary
INC-0012: checkout was slow because the orders database db-04 was overloaded.
## Timeline
- 07:45 UTC: db-04 CPU starts to climb.
- 08:05 UTC: INC-0012 is created.
- 08:20 UTC: db-04 CPU is at 95%; bob starts working through RB-04.
- 09:05 UTC: bob stops the crm-nightly-report query on db-04.
- 11:10 UTC: CRM customer search is also slow (INC-0013).
## Impact
Checkout takes 8 to 12 seconds to confirm an order.
## Root cause
Not confirmed yet: db-04 CPU at 95% and a high disk queue on san-01.
## Follow-ups
- Prepare the failover of db-04 to db-05 (RB-06)."""                # change this draft: 07:45 is made up

# ---------- NEW in this step ----------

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
    # Step 1, facts: code, no model
    facts = gather_facts(INCIDENT)
    asset_ids = ", ".join(facts["incident"]["asset_ids"])
    print(f"{YELLOW}STEP 1 FACTS: fetched {INCIDENT} with {len(facts['incident']['comments'])} comments, "
          f"and assets {asset_ids}{RESET}\n")
    print(f"{YELLOW}FACTS: {json.dumps(facts, indent=2)}{RESET}\n")

    # The gate on a hand-written draft with a made-up time: no model is asked
    print(f"{CYAN}A HAND-WRITTEN DRAFT{RESET}\n{HAND_WRITTEN}")
    problems = gate(HAND_WRITTEN, facts)
    if problems:
        print(f"{RED}STOPPED: {'; '.join(problems)}{RESET}")
    else:
        print(f"{CYAN}GATE PASSED{RESET}")
