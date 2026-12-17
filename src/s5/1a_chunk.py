# Step 1a: cut each runbook into chunks at its headings, and label each chunk. No model, no Chroma yet.
#   A chunk is the piece of text that search will find and the model will read. One section = one chunk,
#   so a procedure stays together. The labels (id, classification, ...) travel with it: step 3 filters on them.
import json
from pathlib import Path

# Colours (ANSI codes, as in Session 4): CYAN this program speaking, YELLOW what the search found,
# GREEN the model's words, RED a check that failed. Runbook text keeps the terminal's own colour.
CYAN, YELLOW, GREEN, RED, RESET = "\033[36m", "\033[33m", "\033[32m", "\033[31m", "\033[0m"

SEED = Path(__file__).parent.parent / "servicedesk" / "seed"     # runbooks.json (the labels) and runbooks/*.md
SHOW = "RB-06"                                                    # change this line to see another runbook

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

    # Step 1: Load the runbooks and cut them into chunks
    runbooks = load_runbooks()
    chunks = []
    for runbook in runbooks:
        chunks.extend(chunk_runbook(runbook))
    print(f"{CYAN}{len(runbooks)} runbooks -> {len(chunks)} chunks{RESET}\n")

    # Step 2: Display the chunks of one runbook, with their sizes
    shown = []
    for chunk in chunks:
        if chunk["doc_id"] == SHOW:
            shown.append(chunk)
    print(f"{CYAN}Loaded chunks{RESET}")
    for chunk in shown:
        print(f"{chunk['id']:8} {len(chunk['text']):4} characters   ## {chunk['heading']}")

    # Step 3: Inspect one chunk's labels
    chunk = shown[2]
    print(f"\n{CYAN}The labels on {chunk['id']}:{RESET}")
    for key in chunk.keys():
        print(f"   {key:15} {chunk[key]}")
