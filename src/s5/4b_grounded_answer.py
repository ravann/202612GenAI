# Step 4b: step 4a + the model. The whole grounded answer in one function: filtered search -> chunks labelled with
#   their ids -> model -> citation check (step 4a). If the check fails, the user gets NOT_GROUNDED instead of the
#   model's text: an honest "I could not ground this" beats an answer that only looks sourced.
import json, re
from pathlib import Path
import chromadb
from dotenv import find_dotenv, load_dotenv
from model_adapter import ModelAdapter, ModelConfig

# Colours (ANSI codes, as in Session 4): CYAN this program speaking, YELLOW what the search found,
# GREEN the model's words, RED a check that failed. Runbook text keeps the terminal's own colour.
CYAN, YELLOW, GREEN, RED, RESET = "\033[36m", "\033[33m", "\033[32m", "\033[31m", "\033[0m"

load_dotenv(find_dotenv())                                        # the API key, from src/.env
CONFIG = ModelConfig.load(Path(__file__).parent / "model.toml")   # which model, and its prices
SEED = Path(__file__).parent.parent / "servicedesk" / "seed"     # runbooks.json (the labels) and runbooks/*.md
CALLER = "bob"                                                    # change this line: alice, bob or carol
QUESTIONS = ["How do I fail over the orders database from db-04 to db-05, and what must I check first?",
             "What is the guest Wi-Fi password?"]                         # not in any runbook
INSTRUCTIONS = ("Answer the question from the runbook extracts above. After each fact, cite the extract it comes "
                "from by its id in square brackets, for example [RB-04:2]. If the extracts do not answer the "
                "question, say that it is not found in the runbooks.")
NOT_GROUNDED = "I could not ground this answer in the runbooks you are allowed to read."

# ---------- NEW in this step ----------

def context_of(found):
    """The chunks found, as the model reads them: each under its id, so that the answer can cite it (as in step 1c)."""
    context = ""
    for chunk_id, document in zip(found["ids"][0], found["documents"][0]):
        context += f"[{chunk_id}] {document}\n\n"
    return context

def grounded_answer(collection, question, caller, model):
    """The answer to show this caller: the model's text if its citations pass the check, NOT_GROUNDED if not."""
    found = search(collection, question, caller)       # step 3b's filter, inside the search
    prompt = context_of(found) + INSTRUCTIONS + "\n\nQuestion: " + question
    resp = model.ask([{"role": "user", "content": prompt}])
    text = model.text_of(resp)

    retrieved = found["ids"][0]
    cited = cited_ids(text)
    problems = check_citations(text, retrieved)        # step 4a
    if not cited:
        cited = ["nothing"]
    if problems:
        check = "; ".join(problems)
        colour = RED
    else:
        check = "passed"
        colour = CYAN
    print(f"{colour}   retrieved {', '.join(retrieved)} | cited {', '.join(cited)} | check: {check} | "
          f"${model.cost_usd(resp.usage):.4f}{RESET}")

    if problems:
        return NOT_GROUNDED                            # the user never sees an answer that failed the check
    return text

# ---------- From earlier steps (unchanged) ----------

# step 4a
CITATION = re.compile(r"RB-[0-9]{2}:[0-9]+")           # a chunk id such as RB-06:3, anywhere in the answer

def cited_ids(text):
    """The chunk ids an answer cites, each once, in the order they first appear."""
    ids = []
    for chunk_id in CITATION.findall(text):
        if chunk_id not in ids:
            ids.append(chunk_id)
    return ids

def check_citations(text, retrieved_ids):
    """What is wrong with an answer's citations. [] means it passes."""
    cited = cited_ids(text)
    if not cited:
        return ["cites no chunk"]
    problems = []
    for chunk_id in cited:
        if chunk_id not in retrieved_ids:
            problems.append(f"cites {chunk_id}, which was not retrieved")
    return problems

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

    # Each question: a grounded answer, or NOT_GROUNDED
    model = ModelAdapter(CONFIG)
    for question in QUESTIONS:
        print(f"\n{CYAN}{CALLER.upper()} ASKS: {question}{RESET}")
        text = grounded_answer(collection, question, CALLERS[CALLER], model)
        if text == NOT_GROUNDED:
            print(CYAN + text + RESET)                 # NOT_GROUNDED is this program's text, not the model's
        else:
            print(GREEN + text + RESET)
