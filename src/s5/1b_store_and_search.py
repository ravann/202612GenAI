# Step 1b: step 1a + Chroma, a vector database. Put the chunks into it and ask it one question. No model yet.
#   Chroma turns each chunk into a list of numbers (an embedding) that captures its meaning, with a small model
#   that runs on your laptop (all-MiniLM-L6-v2: no key; 83 MB, downloaded once on first use). A question is turned
#   into numbers the same way, and Chroma returns the chunks whose numbers are closest.
import json
from pathlib import Path
import chromadb

# Colours (ANSI codes, as in Session 4): CYAN this program speaking, YELLOW what the search found,
# GREEN the model's words, RED a check that failed. Runbook text keeps the terminal's own colour.
CYAN, YELLOW, GREEN, RED, RESET = "\033[36m", "\033[33m", "\033[32m", "\033[31m", "\033[0m"

SEED = Path(__file__).parent.parent / "servicedesk" / "seed"     # runbooks.json (the labels) and runbooks/*.md
QUESTION = "How long until a locked account unlocks by itself?"          # change this line

# ---------- NEW in this step ----------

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

# ---------- From earlier steps (unchanged) ----------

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

    # Load the runbooks and cut them into chunks (step 1a)
    runbooks = load_runbooks()
    chunks = []
    for runbook in runbooks:
        chunks.extend(chunk_runbook(runbook))

    # Put the chunks into Chroma
    collection = build_collection(chunks)
    print(f"{CYAN}{collection.count()} chunks stored.{RESET}\n")

    # Search: the five chunks closest in meaning to the question
    found = collection.query(query_texts=[QUESTION], n_results=5)
    ids = found["ids"][0]                              # Chroma answers a list of questions: [0] is our only one
    distances = found["distances"][0]
    documents = found["documents"][0]
    print(f"{CYAN}QUESTION: {QUESTION}{RESET}")
    print(f"{CYAN}distance  chunk     (0 = same meaning; the smaller, the closer){RESET}")
    for chunk_id, distance, document in zip(ids, distances, documents):
        heading = document.split("\n")[1]              # line 2 of the stored text is the heading
        print(f"{YELLOW}  {distance:.3f}   {chunk_id:8}  {heading}{RESET}")
