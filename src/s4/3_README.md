**The idea for learning:** the original file shows idempotency, scopes, confirmation and a write cap all at once. Here they come in order, as a ladder. **The riskier the write, the further the decision moves from the model:**

| Risk | Who decides | Example |
|---|---|---|
| Read | Nobody; it just runs | search incidents |
| Write | The person who asked says yes, now | assign an incident |
| High-risk change | A different person with authority, later | fail over a database |

| File | Concept | What happened when I ran it |
|---|---|---|
| [3a_direct_write.py](3a_direct_write.py) | A write changes things for everyone, at once (no model). | INC-0030 moved from erin to dave. |
| [3b_model_writes.py](3b_model_writes.py) | A model with a write tool and no checks. | "Give all the printer incidents to dave" changed **5 records** with nobody asked. That included erin's in-progress ticket and one that was already resolved. |
| [3b2_validated_args.py](3b2_validated_args.py) (optional) | 3b plus Pydantic checks on the model's arguments. | The printer question still changed every record: each call was well-formed. Validation checks the shape of a call, not its permission. |
| [3c_confirm_gate.py](3c_confirm_gate.py) | 3b plus a gate in `dispatch()`. Every write shows a person the exact call and asks y/N. | I answered no to 2 of the 5 calls. Those two weren't changed, and the model's answer said so. |
| [3d_retry_safe.py](3d_retry_safe.py) | 3a's code with `intent_key()` added: a retried create (no model). | Retrying with no key created two incidents (INC-0043, INC-0044) for one broken printer. With a key made from the request, the retry returned INC-0043 again. |

Files 3b and 3c are the same except for the gate (about 15 lines), so diffing them shows the whole idea. 3c asks for y/N in the terminal, so run it yourself rather than piping input. If nobody is at the keyboard, the answer counts as no.


