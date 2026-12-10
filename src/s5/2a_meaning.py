# Step 2a: step 1b with four test searches: what search by meaning gets right, and where it struggles. No model.
#   It finds a runbook when the user's words differ from the runbook's ("salary" -> payroll, "infected" -> malware).
#   It is weak on bare codes such as the database name db-09: a code has no meaning for the embedding model, so it
#   lands near other database names. Keyword search finds exact codes; doing both is "hybrid search" (see the slides).
import json
from pathlib import Path
import chromadb

# Colours (ANSI codes, as in Session 4): CYAN this program speaking, YELLOW what the search found,
# GREEN the model's words, RED a check that failed. Runbook text keeps the terminal's own colour.
CYAN, YELLOW, GREEN, RED, RESET = "\033[36m", "\033[33m", "\033[32m", "\033[31m", "\033[0m"

SEED = Path(__file__).parent.parent / "servicedesk" / "seed"     # runbooks.json (the labels) and runbooks/*.md
TESTS = [["salary", "RB-07"],                                         # the payroll runbook never says "salary"
         ["A laptop is infected. What do we do first?", "RB-11"],    # RB-11 says "malware", not "infected"
         ["db-09", "RB-07"],                                          # db-09 is the payroll database: only RB-07 names it
         ["payroll database db-09 errors", "RB-07"]]                  # change or add a line to try your own

# ---------- NEW in this step ----------

def verdict(expected, chunk_ids):
    """Where the expected runbook first shows up in these chunks, and the colour to print it in."""
    rank = 1
    for chunk_id in chunk_ids:
        runbook = chunk_id.split(":")[0]               # RB-07:3 -> RB-07
        if runbook == expected:
            return f"{expected} at rank {rank}", CYAN
        rank += 1
    return f"{expected} is NOT in the top 5", RED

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

    # Each test search: is the runbook we expect in the top 5, and where?
    for question, expected in TESTS:
        found = collection.query(query_texts=[question], n_results=5)
        ids = found["ids"][0]
        text, colour = verdict(expected, ids)
        print(f"{colour}{question:44} -> {text:28} top 5: {', '.join(ids)}{RESET}")
