# Step 2c: step 1b, asked a question whose answer is kept in links between records: "which business services break
#   if db-04 fails?". Search by meaning returns the five closest runbook chunks; they name only the assets their
#   writers thought to mention. ServiceDesk's CMDB follows the depends_on links and returns every asset that uses
#   db-04, with its distance. ServiceDesk must be running (python src/servicedesk/app.py). No model.
import json, os
import urllib.error, urllib.request
from pathlib import Path
import chromadb

# Colours (ANSI codes, as in Session 4): CYAN this program speaking, YELLOW a call the program made and what came
# back, RED a check that failed. This program calls no model, so nothing is green.
CYAN, YELLOW, GREEN, RED, RESET = "\033[36m", "\033[33m", "\033[32m", "\033[31m", "\033[0m"

SEED = Path(__file__).parent.parent / "servicedesk" / "seed"     # runbooks.json (the labels) and runbooks/*.md
SERVICEDESK_URL = os.environ.get("SERVICEDESK_URL", "http://127.0.0.1:8000")
TOKEN = "dev-engineer-token"                                      # bob's token: any valid token may read the CMDB
ASSET = "db-04"                                                   # change this line: try app-crm-01 or san-01
QUESTION = "Which business services break if " + ASSET + " fails?"

# ---------- NEW in this step ----------

def get_dependencies(asset_id):
    """Follow the CMDB's links for one asset: ServiceDesk's GET /assets/<id>/dependencies, the same call as
    Session 4's get_asset_dependencies tool. Returns its JSON answer: depends_on (what the asset needs), used_by
    (what needs it, each with its depth: how many links away) and impacted_services."""
    request = urllib.request.Request(SERVICEDESK_URL + "/assets/" + asset_id + "/dependencies",
                                     headers={"Authorization": "Bearer " + TOKEN})
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read())

def chunks_naming(name, found):
    """The ids of the found chunks whose text names this asset, for example ["RB-06:1"]. Upper or lower case."""
    ids = []
    for chunk_id, document in zip(found["ids"][0], found["documents"][0]):
        if name.lower() in document.lower():
            ids.append(chunk_id)
    return ids

# ---------- From earlier steps (unchanged) ----------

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
    collection = client.create_collection("runbooks")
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
    print(f"{CYAN}QUESTION: {QUESTION}{RESET}\n")

    # 1. Search by meaning, as in step 1b: the five chunks closest to the question
    print(f"{CYAN}1. SEARCH THE RUNBOOKS BY MEANING{RESET}")
    found = collection.query(query_texts=[QUESTION], n_results=5)
    print(json.dumps(found, indent=2))  # the ids, the text Chroma searched, and the distances
    print(f"{YELLOW}   found {', '.join(found['ids'][0])}{RESET}\n")

    # 2. Follow the CMDB's links in ServiceDesk: no search, no model
    print(f"{CYAN}2. FOLLOW THE CMDB LINKS: GET /assets/{ASSET}/dependencies{RESET}")
    try:
        links = get_dependencies(ASSET)
    except urllib.error.URLError as error:
        print(f"{RED}   No answer from ServiceDesk ({error}). Is it running? python src/servicedesk/app.py{RESET}")
        raise SystemExit(1)
    print(f"{YELLOW}   services affected: {', '.join(links['impacted_services'])}{RESET}")
    for asset in links["depends_on"]:
        print(f"{YELLOW}   {ASSET} needs:  {asset['id']:16} {asset['name']}, depth {asset['depth']}{RESET}")
    for asset in links["used_by"]:
        print(f"{YELLOW}   used by:      {asset['id']:16} {asset['name']}, depth {asset['depth']}{RESET}")

    # 3. Each asset that uses this one: do the five chunks the search found name it?
    print(f"\n{CYAN}3. DO THE FIVE CHUNKS NAME THEM?{RESET}")
    named = 0
    for asset in links["used_by"]:
        ids = chunks_naming(asset["id"], found)
        if ids:
            named += 1
            print(f"{CYAN}   {asset['id']:16} named in {', '.join(ids)}{RESET}")
        else:
            print(f"{RED}   {asset['id']:16} not named in any of the five chunks{RESET}")
    total = len(links["used_by"])
    print(f"\n{CYAN}The search's five chunks name {named} of the {total} assets that use {ASSET}. "
          f"The links return all {total}.{RESET}")
