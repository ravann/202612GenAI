# Step 1c: step 1b + the model. The same question, asked twice: first on its own, then with the five chunks.
#   That is RAG: retrieve the right pages, then let the model answer from them. Each chunk goes in with its id,
#   [RB-02:2], and the model is asked to cite those ids, so a person (and step 4) can check where a fact came from.
import json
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
QUESTION = "How long until a locked account unlocks by itself?"          # change this line

# ---------- NEW in this step ----------

def ask(prompt):
    """One question to the model, one answer back (Session 1's ModelAdapter)."""
    model = ModelAdapter(CONFIG)
    return model.text_of(model.ask([{"role": "user", "content": prompt}]))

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

    # Ask the question without the runbooks
    print(f"{CYAN}QUESTION: {QUESTION}{RESET}\n")
    print(f"{CYAN}1. WITHOUT the runbooks:{RESET}")
    print(GREEN + ask(QUESTION) + RESET)

    # Load the runbooks, cut them into chunks and put them into Chroma (steps 1a and 1b)
    runbooks = load_runbooks()
    chunks = []
    for runbook in runbooks:
        chunks.extend(chunk_runbook(runbook))
    collection = build_collection(chunks)
    print(f"\n{CYAN}{collection.count()} chunks stored.{RESET}")

    # Search, then put the five chunks in front of the question, each with its id
    found = collection.query(query_texts=[QUESTION], n_results=5)
    ids = found["ids"][0]
    documents = found["documents"][0]
    context = ""
    for chunk_id, document in zip(ids, documents):
        context += f"[{chunk_id}] {document}\n\n"     # the label the model will cite
    prompt = (context + "Answer the question from the runbook extracts above. After each fact, cite the extract "
              "it comes from by its id in square brackets, for example [RB-04:2].\n\nQuestion: " + QUESTION)
    print(f"\n{CYAN}2. WITH the five chunks ({', '.join(ids)}):{RESET}")
    print(f"PROMPT: {prompt}\n")
    print(GREEN + ask(prompt) + RESET)
