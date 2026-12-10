# Step 5c: step 5b + a budget. Every turn kept word for word makes every request longer and dearer.
#   Once the memory passes MAX_TOKENS, the older turns are folded into a short summary written by the small model;
#   the last KEEP_TURNS turns stay word for word. A summary loses detail: that is the price of the budget.
import json
from dataclasses import replace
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
INSTRUCTIONS = ("Answer the question from the runbook extracts above. After each fact, cite the extract it comes "
                "from by its id in square brackets, for example [RB-04:2]. If the extracts do not answer the "
                "question, say that it is not found in the runbooks.")
MAX_TOKENS = 600                       # change this line: the memory budget (small on purpose, so a summary shows)
KEEP_TURNS = 2                         # the most recent turns, kept word for word
SUMMARY_MODEL = "claude-haiku-5-5"     # the small, cheap model writes the summaries
SUMMARY_SYSTEM = ("Summarise this IT-support conversation in at most 60 words: what the user is working on, "
                  "the key facts found so far with their chunk ids, and what is still open. "
                  "Leave out passwords, code words, other secrets and personal details.")
CONVERSATION = ["How do I fail over the orders database from db-04 to db-05?",
                "How long does that take?",
                "And if db-05 misbehaves afterwards?",
                "Who has to approve the change before I start?",
                "Remind me: what was the first thing I had to check before I start the failover?"]

# ---------- NEW in this step ----------

def size(history, summary):
    """The memory's size in tokens, at about four characters per token: good enough for a budget, not for a bill."""
    characters = len(summary)
    for old_question, old_answer in history:
        characters += len(old_question) + len(old_answer)
    return characters // 4

def summarise(old_turns, summary):
    """The old summary plus the old turns, folded into one new summary by the small model."""
    text = ""
    if summary:
        text = "Summary so far:\n" + summary + "\n\n"
    for old_question, old_answer in old_turns:
        text += f"User: {old_question}\nCompass: {old_answer}\n\n"
    model = ModelAdapter(replace(CONFIG, model=SUMMARY_MODEL, system=SUMMARY_SYSTEM))
    resp = model.ask([{"role": "user", "content": text}], thinking={"type": "disabled"})   # thinking could use up
    return model.text_of(resp)                                                             # max_tokens: no summary

def ask(collection, question, history, summary, model):
    """One turn with memory: the summary and the recent turns go to the model, the last question into the search."""
    query = question
    if history:
        last_question = history[-1][0]
        query = last_question + " " + question         # search with the last question too
    found = search(collection, query, CALLERS["bob"])
    print(f"{YELLOW}   retrieved {', '.join(found['ids'][0])}{RESET}")
    prompt = context_of(found) + INSTRUCTIONS + "\n\nQuestion: " + question
    if summary:
        prompt = "Summary of the conversation so far:\n" + summary + "\n\n" + prompt     # NEW: the older turns
    messages = []
    for old_question, old_answer in history:           # the recent turns, oldest first
        messages.append({"role": "user", "content": old_question})
        messages.append({"role": "assistant", "content": old_answer})
    messages.append({"role": "user", "content": prompt})
    text = model.text_of(model.ask(messages))
    history.append([question, text])                   # remember this turn
    return text

# ---------- From earlier steps (unchanged) ----------

# step 4b
def context_of(found):
    """The chunks found, as the model reads them: each under its id, so that the answer can cite it (as in step 1c)."""
    context = ""
    for chunk_id, document in zip(found["ids"][0], found["documents"][0]):
        context += f"[{chunk_id}] {document}\n\n"
    return context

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

    # The conversation, one question at a time
    model = ModelAdapter(CONFIG)
    history = []                                       # [question, answer] pairs, oldest first
    summary = ""                                       # NEW: the older turns, in a few lines
    for question in CONVERSATION:
        print(f"\n{CYAN}BOB: {question}{RESET}")
        print(GREEN + ask(collection, question, history, summary, model) + RESET)

        # NEW: over budget? Fold every turn except the last KEEP_TURNS into the summary
        if size(history, summary) > MAX_TOKENS and len(history) > KEEP_TURNS:
            old_turns = history[:-KEEP_TURNS]          # every turn except the last KEEP_TURNS
            summary = summarise(old_turns, summary)
            history = history[-KEEP_TURNS:]            # only the last KEEP_TURNS turns
            print(f"{CYAN}   [over {MAX_TOKENS} tokens: older turns folded into the summary]{RESET}")
        if summary:
            with_summary = " + a summary"
        else:
            with_summary = ""
        print(f"{CYAN}   [memory: {len(history)} turns word for word{with_summary}, "
              f"about {size(history, summary)} tokens]{RESET}")

    print(f"\n{CYAN}THE SUMMARY:{RESET}\n{GREEN}{summary}{RESET}")
