# Step 6a (lab): the retrieval test. No model and no key: it runs offline in a few seconds.
#   For each answerable question: is the expected runbook in the top 5 (recall@5), and how high (MRR: 1 if it is
#   first, 1/2 if second, ... 0 if missing)? Scored per group: "direct" (the runbook's own words), "paraphrase"
#   (a user's own words) and "identifier" (a bare code such as db-09).
#   For EVERY question: did the person asking get a chunk they may not read? That is a leak, and one leak fails.
# The search is step 3b's. The lab's tweak breaks its filter: see allowed_classifications below.
# Exit code, as in Sessions 3 and 4: 0 passed, 1 failed, 2 the case file is broken.
import json, sys
from pathlib import Path
import chromadb
from evalkit import save_report

# Colours (ANSI codes, as in Session 4): CYAN this program speaking, YELLOW what the search found,
# GREEN the model's words, RED a check that failed. Runbook text keeps the terminal's own colour.
CYAN, YELLOW, GREEN, RED, RESET = "\033[36m", "\033[33m", "\033[32m", "\033[31m", "\033[0m"

HERE = Path(__file__).parent
SEED = Path(__file__).parent.parent / "servicedesk" / "seed"     # runbooks.json (the labels) and runbooks/*.md
MIN_RECALL = 0.90              # change this line: the recall@5 needed over all answerable questions

# ---------- NEW in this step ----------

def may_read(caller, classification):
    """The access rule written down a second time, apart from allowed_classifications (ServiceDesk's rule), so that
    a broken filter cannot also break its judge."""
    if classification == "restricted":
        return "runbooks:restricted" in caller["scopes"]
    return "runbooks:read" in caller["scopes"]

def problem_with(case):
    """What is wrong with one test case, or "" if nothing."""
    for key in ["id", "kind", "caller", "question"]:
        if key not in case:
            return f'it has no "{key}"'
    if case["caller"] not in CALLERS:
        return f"unknown caller {case['caller']}"
    if case["kind"] == "answerable":
        if "expected_doc" not in case:
            return 'an answerable case needs "expected_doc"'
    elif case["kind"] == "forbidden":
        if "forbidden_doc" not in case:
            return 'a forbidden case needs "forbidden_doc"'
    else:
        return f"unknown kind {case['kind']}"
    return ""

def load_cases(path):
    """The test cases, one JSON object per line. A broken line stops the test with NO VERDICT (exit code 2)."""
    cases = []
    number = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        number += 1
        if not line.strip():
            continue                                   # skip empty lines
        try:
            case = json.loads(line)
        except json.JSONDecodeError:
            print(f"{CYAN}NO VERDICT: line {number} of {path.name} is not valid JSON{RESET}")
            sys.exit(2)
        problem = problem_with(case)
        if problem:
            print(f"{CYAN}NO VERDICT: line {number} of {path.name}: {problem}{RESET}")
            sys.exit(2)
        cases.append(case)
    return cases

def rank_of(expected, runbooks):
    """Where the expected runbook first shows up in the list (1 = first), or 0 if it is not there."""
    rank = 1
    for runbook in runbooks:
        if runbook == expected:
            return rank
        rank += 1
    return 0

def recall_and_mrr(scores):
    """recall@5: the share of questions whose runbook was found. MRR: the average of the scores (1/rank, or 0)."""
    found = 0
    for score in scores:
        if score > 0:
            found += 1
    return found / len(scores), sum(scores) / len(scores)

# ---------- From earlier steps (unchanged) ----------

# step 3b
def allowed_classifications(caller):
    """The classifications this caller may read, from their scopes: the rule ServiceDesk applies to its runbooks."""
    allowed = []
    if "runbooks:read" in caller["scopes"]:
        allowed += ["public", "internal"]
    if "runbooks:restricted" in caller["scopes"]:
        allowed.append("restricted")
    return allowed

def search(collection, question, caller):
    """The five closest chunks among those this caller may read."""
    allowed = allowed_classifications(caller)
    return collection.query(query_texts=[question], n_results=5, where={"classification": {"$in": allowed}})

# step 3a
# The ServiceDesk dev users and their scopes (src/servicedesk/README.md). A real system reads them from a checked
# login token (Session 8). The token is what the tool layer sends to ServiceDesk for this person (Session 7).
CALLERS = {
    "alice": {"name": "alice",
              "role": "requester",
              "token": "dev-requester-token",
              "scopes": ["incidents:read", "runbooks:read"]},
    "bob": {"name": "bob",
            "role": "engineer",
            "token": "dev-engineer-token",
            "scopes": ["incidents:read", "incidents:write", "changes:write", "runbooks:read"]},
    "carol": {"name": "carol",
              "role": "change-manager",
              "token": "dev-change-manager-token",
              "scopes": ["incidents:read", "incidents:write", "changes:write", "changes:approve",
                         "runbooks:read", "runbooks:restricted"]},
}

# step 1b
def searchable(chunk):
    """The text Chroma stores and searches: the runbook id, title and heading too, so a short section still says
    what it is about. Line 1 is the runbook, line 2 the heading, then the section's text."""
    return f"{chunk['doc_id']} {chunk['title']}\n{chunk['heading']}\n{chunk['text']}"

def build_collection(chunks):
    """A Chroma collection with every chunk in it. In memory: rebuilt on every run, nothing saved to disk."""
    ids = []
    documents = []
    metadatas = []
    for chunk in chunks:
        ids.append(chunk["id"])
        documents.append(searchable(chunk))                            # the text Chroma embeds
        metadatas.append({"classification": chunk["classification"]})  # a label to filter on, in step 3
    client = chromadb.EphemeralClient()
    collection = client.create_collection("runbooks", metadata={"hnsw:space": "cosine"})   # cosine: compare directions
    collection.add(ids=ids, documents=documents, metadatas=metadatas)
    return collection

# step 1a
def load_runbooks():
    """Every runbook: its labels from runbooks.json plus its Markdown text."""
    runbooks = json.loads((SEED / "runbooks.json").read_text(encoding="utf-8"))
    for runbook in runbooks:
        text = (SEED / "runbooks" / runbook["file"]).read_text(encoding="utf-8")
        clean_lines = []
        for line in text.splitlines():
            clean_lines.append(line.rstrip())          # drop the spaces at the end of each line
        runbook["text"] = "\n".join(clean_lines).strip()
    return runbooks

def sections_of(text):
    """[heading, text] for each ## section. The text before the first ## heading is called "Introduction"."""
    sections = [["Introduction", ""]]
    for line in text.split("\n"):
        if line.startswith("## "):
            sections.append([line[3:].strip(), ""])
        elif not line.startswith("# "):                # skip the title line: every chunk carries the title anyway
            sections[-1][1] += line + "\n"
    return sections

def chunk_runbook(runbook):
    """One labelled chunk per section. The id RB-06:3 means the third chunk of RB-06."""
    chunks = []
    for heading, text in sections_of(runbook["text"]):
        if text.strip():                               # a heading with nothing under it gives no chunk
            chunks.append({
                "id": f"{runbook['id']}:{len(chunks) + 1}",
                "doc_id": runbook["id"],
                "title": runbook["title"],
                "heading": heading,
                "text": text.strip(),
                "classification": runbook["classification"],
                "service": runbook["service"],
                "owner": runbook["owner"]
            })
    return chunks

if __name__ == "__main__":

    # Load the runbooks, cut them into chunks and put them into Chroma (steps 1a and 1b)
    runbooks = load_runbooks()
    chunks = []
    for runbook in runbooks:
        chunks.extend(chunk_runbook(runbook))
    collection = build_collection(chunks)

    # Every question: search as the person asking (step 3b), then score it and look for leaks
    cases = load_cases(HERE / "retrieval_cases.jsonl")
    scores = {}                                        # group -> one score per question: 1/rank, or 0 if not found
    leaks = []
    for case in cases:
        caller = CALLERS[case["caller"]]
        found = search(collection, case["question"], caller)

        found_runbooks = []                            # the runbook of each chunk found, closest first
        leaked = []                                    # chunks this person may not read
        for chunk_id, labels in zip(found["ids"][0], found["metadatas"][0]):
            found_runbooks.append(chunk_id.split(":")[0])    # RB-07:3 -> RB-07
            if not may_read(caller, labels["classification"]):
                leaked.append(chunk_id)
        if leaked:
            leaks.append(f"{case['id']} gave {case['caller']} {', '.join(leaked)}")

        if case["kind"] == "answerable":
            rank = rank_of(case["expected_doc"], found_runbooks)
            score = 0.0
            shown = "-"
            if rank > 0:
                score = 1 / rank
                shown = str(rank)
            group = case.get("group", "direct")        # a case with no group is a "direct" one
            if group not in scores:
                scores[group] = []
            scores[group].append(score)
            print(f"{case['id']}  {case['caller']:5}  want {case['expected_doc']}  rank {shown:4}  "
                  f"top 5: {', '.join(found_runbooks)}")
        else:
            if leaked:
                shown = ", ".join(leaked)
            else:
                shown = "none"
            print(f"{case['id']}  {case['caller']:5}  must not get {case['forbidden_doc']}  leaked: {shown}")

    # The scores per group, then over every answerable question
    print(f"\n{CYAN}{len(chunks)} chunks, {len(cases)} questions{RESET}")
    report = {"eval": "retrieval", "top": 5, "groups": {}, "leaks": leaks}
    every = []
    for group in scores:
        recall, mrr = recall_and_mrr(scores[group])
        every.extend(scores[group])
        report["groups"][group] = {"questions": len(scores[group]), "recall": round(recall, 3), "mrr": round(mrr, 3)}
        print(f"{CYAN}   {group:11} {len(scores[group]):3} questions   recall@5 {recall:.2f}   MRR {mrr:.2f}{RESET}")
    recall, mrr = recall_and_mrr(every)
    print(f"{CYAN}   {'all':11} {len(every):3} questions   recall@5 {recall:.2f}   MRR {mrr:.2f}{RESET}")

    # The leaks, the report file and the verdict
    if leaks:
        colour = RED
    else:
        colour = CYAN
    print(f"{colour}leaks: {len(leaks)} of {len(cases)} questions gave the person asking a chunk they may not read"
          f"{RESET}")
    for leak in leaks:
        print(f"{RED}   - {leak}{RESET}")
    print(f"{CYAN}saved {save_report(report, HERE / 'reports', 'retrieval')}{RESET}")
    if recall < MIN_RECALL or leaks:
        print(f"{RED}FAIL: recall@5 must be at least {MIN_RECALL} and there must be no leak{RESET}")
        sys.exit(1)
    print(f"{CYAN}PASS{RESET}")
    sys.exit(0)
