# Step 2b: step 2a + re-ranking. The search finds 20 chunks, more than we need. A second model (Haiku: small and
#   cheap) reads each one and picks the 5 that best answer the question, best first. Only those 5 would go on to the
#   model that answers. It adds one model call to every question, so the program prints the time and the cost.
#   The re-ranker reads every chunk it is given, so a poisoned chunk (Segment 6) reaches one more model.
import json, re, time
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
TESTS = [["salary", "RB-07"],                                         # the payroll runbook never says "salary"
         ["A laptop is infected. What do we do first?", "RB-11"],    # RB-11 says "malware", not "infected"
         ["db-09", "RB-07"],                                          # db-09 is the payroll database: only RB-07 names it
         ["payroll database db-09 errors", "RB-07"]]                  # change or add a line to try your own

CANDIDATES = 20                                                       # change this line: chunks the re-ranker reads
RERANK_MODEL = "claude-haiku-5-5"                                     # change this line: the re-ranker
RERANK_SYSTEM = "You rank search results for an IT-operations assistant. Reply with chunk ids only, one per line."

# ---------- NEW in this step ----------

def rerank(model, question, ids, documents):
    """The ids of the 5 chunks the re-ranker picks, best first, and the cost of the call."""
    listing = ""
    for chunk_id, document in zip(ids, documents):
        listing += f"[{chunk_id}] {document}\n\n"     # each chunk with its id, as in step 1c
    prompt = (listing + f"Question: {question}\n"
              "Which 5 of the chunks above best answer the question? Reply with their ids, the best first.")
    resp = model.ask([{"role": "user", "content": prompt}])
    reply = model.text_of(resp)
    picked = []
    for chunk_id in re.findall(r"RB-[0-9]{2}:[0-9]+", reply):     # every chunk id in the reply, in order
        if chunk_id in ids and chunk_id not in picked:              # one we offered (not made up), once
            picked.append(chunk_id)
    return picked[:5], model.cost_usd(resp.usage)

# ---------- From earlier steps (unchanged) ----------

# step 2a
def verdict(expected, chunk_ids):
    """Where the expected runbook first shows up in these chunks, and the colour to print it in."""
    rank = 1
    for chunk_id in chunk_ids:
        runbook = chunk_id.split(":")[0]               # RB-07:3 -> RB-07
        if runbook == expected:
            return f"{expected} at rank {rank}", CYAN
        rank += 1
    return f"{expected} is NOT in the top 5", RED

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

    # The re-ranker: a copy of the settings in model.toml, with another model and system prompt (as in Session 2)
    model = ModelAdapter(replace(CONFIG, model=RERANK_MODEL, system=RERANK_SYSTEM))

    seconds = 0.0
    spent = 0.0
    for question, expected in TESTS:
        found = collection.query(query_texts=[question], n_results=CANDIDATES)
        ids = found["ids"][0]
        started = time.perf_counter()
        picked, cost = rerank(model, question, ids, found["documents"][0])
        seconds += time.perf_counter() - started
        spent += cost

        print(f"{CYAN}QUESTION: {question}{RESET}")
        top_5 = ids[:5]                                # what step 2a would have kept
        text, colour = verdict(expected, top_5)
        print(f"{colour}  search alone: {text:28}{RESET} {YELLOW}top 5: {', '.join(top_5)}{RESET}")
        text, colour = verdict(expected, picked)
        print(f"{colour}  re-ranked:    {text:28}{RESET} {GREEN}kept:  {', '.join(picked)}{RESET}\n")

    count = len(TESTS)
    print(f"{CYAN}Re-ranking with {RERANK_MODEL}: +{seconds / count:.1f} s and ${spent / count:.5f} "
          f"per question (${spent:.4f} for {count}){RESET}")
