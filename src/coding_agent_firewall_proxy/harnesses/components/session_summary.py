"""What the firewall did while an agent was open: counts only, never commands or messages."""

from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3

# Outcome of an action -> how the sentence at the end of a session says it, in this order.
WORDS = (
    ("rules", "{} ran by your rules"),
    ("supervisor", "{} because the model said yes"),
    ("human", "{} after you approved"),
    ("denied", "{} blocked by your rules or the firewall"),
    ("refused", "{} you did not approve"),
    ("unfinished", "{} not decided"),
)


def outcomes(path, since):
    """Outcome counts of the actions one journal has recorded since a moment (time.time())."""
    found = {}
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        for kind, text in db.execute("SELECT kind, data FROM events WHERE created >= ? ORDER BY seq", (since,)):
            data = json.loads(text)
            if kind == "proposed":
                found[data["id"]] = "unfinished"
            elif data.get("batch") not in found:
                continue
            elif kind == "authorized":
                found[data["batch"]] = data["source"]
            elif kind == "denied":
                found[data["batch"]] = "denied"
            elif kind == "canceled":
                found[data["batch"]] = "refused"
    return Counter(found.values())


def summary(paths, since):
    """One sentence for the end of a launch, or None when the agent proposed nothing. It never stops a launcher."""
    total = Counter()
    for path in paths:
        try:
            total += outcomes(path, since)
        except (sqlite3.Error, ValueError, KeyError, TypeError, AttributeError, OSError):
            continue
    count = sum(total.values())
    if not count:
        return None
    parts = [words.format(total[outcome]) for outcome, words in WORDS if total[outcome]]
    return f"It checked {count} action{'s' if count != 1 else ''}: " + ", ".join(parts) + "."
