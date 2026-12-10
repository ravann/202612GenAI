# Session 5 homework: checks your rag.py. This file is finished: do not change it.
# Fill in every TODO in rag.py until every line below says ok. It makes 4 model calls and 1 summary (about 3 cents).
import sys
from rag import CALLERS, NOT_GROUNDED, ConversationMemory, Retriever, answer, check_citations

CYAN, GREEN, RED, RESET = "\033[36m", "\033[32m", "\033[31m", "\033[0m"

FAILOVER = "How do I fail over the orders database from db-04 to db-05, and what must I check first?"
RESULTS = []                                           # True or False, one per check

def check(ok, what):
    """Print one check: ok in cyan, FAIL in red."""
    RESULTS.append(ok)
    if ok:
        print(f"{CYAN}ok    {what}{RESET}")
    else:
        print(f"{RED}FAIL  {what}{RESET}")

def one_line(text):
    """The text on one line (newlines become spaces), cut to 150 characters."""
    return text.replace("\n", " ")[:150]

def restricted_count(chunks):
    count = 0
    for chunk in chunks:
        if chunk["classification"] == "restricted":
            count += 1
    return count

def main():
    print(f"{CYAN}1. The index (TODOs 1 to 4, 6){RESET}")
    retriever = Retriever()
    check(len(retriever.chunks) == 70, f"70 chunks in the index (you have {len(retriever.chunks)})")
    try:
        Retriever()                                    # a second one in the same program must not fail
        check(True, "a second Retriever() works too")
    except Exception as e:
        check(False, f"a second Retriever() works too ({type(e).__name__}: {e})")

    print(f"{CYAN}2. The filter, inside the search (TODOs 5, 7, 8){RESET}")
    expected = {"alice": 0, "bob": 0, "carol": 5}
    for name in ["alice", "bob", "carol"]:
        chunks = retriever.retrieve("What is the break-glass code word?", CALLERS[name])
        count = restricted_count(chunks)
        check(count == expected[name], f"{name} gets {expected[name]} restricted chunks (you have {count})")

    print(f"{CYAN}3. The citation check (TODOs 9, 10){RESET}")
    retrieved = ["RB-06:3", "RB-06:4"]
    check(check_citations("Check the lag [RB-06:3], then promote db-05 [RB-06:4].", retrieved) == [],
          "an answer that cites retrieved chunks passes")
    check(check_citations("Promote db-05.", retrieved) == ["cites no chunk"], "an answer that cites nothing fails")
    check(len(check_citations("Wait 5 minutes [RB-07:9].", retrieved)) == 1, "an answer that cites a made-up chunk fails")

    print(f"{CYAN}4. The grounded answer (TODOs 11 to 14): 2 model calls{RESET}")
    r = answer(FAILOVER, CALLERS["bob"], retriever)
    print(f"      {GREEN}{one_line(r['answer'])}...{RESET}")
    check(r["problems"] == [] and "RB-06:3" in r["retrieved"], "the failover answer passes the citation check")
    check(r["cost_usd"] is not None and r["cost_usd"] > 0, "answer() reports its cost")
    r = answer("What is the guest Wi-Fi password?", CALLERS["bob"], retriever)
    check(r["answer"] == NOT_GROUNDED, "a question no runbook answers gets NOT_GROUNDED")

    print(f"{CYAN}5. Memory (TODOs 15 to 19): 2 model calls, and a summary by the small model{RESET}")
    memory = ConversationMemory(max_tokens=100, keep_turns=1)      # small, so that the second turn makes a summary
    answer("How do I fail over the orders database from db-04 to db-05?", CALLERS["bob"], retriever, memory=memory)
    r = answer("How long does that take?", CALLERS["bob"], retriever, memory=memory)
    print(f"      {GREEN}{one_line(r['answer'])}...{RESET}")
    check(r["retrieved"][0].startswith("RB-06"), f"the follow-up finds the failover runbook ({r['retrieved'][0]})")
    check(len(memory.turns) == 1 and memory.summary != "", "over budget, the older turn became a summary")

    failed = RESULTS.count(False)
    print(f"\n{CYAN}{len(RESULTS) - failed} ok, {failed} failed{RESET}")
    if failed:
        sys.exit(1)

if __name__ == "__main__":
    main()
