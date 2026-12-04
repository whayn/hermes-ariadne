"""Time a dry run and a real import of a synthetic JSONL file (#91).

Usage, with an isolated HOME/HERMES_HOME/TMPDIR and ``src`` plus the host site on
PYTHONPATH: ``python scripts/bench_import_file.py 500`` (500 conversations, ~41 MB).
Everything is written to a fresh directory under ``$TMPDIR``; prints one JSON line
per phase (dry run, import, re-import, dry run after).
"""

import json
import os
import random
import resource
import sys
import tempfile
import time

from hermes_ariadne import import_file as jf

root = tempfile.mkdtemp(prefix="bench91-", dir=os.environ.get("TMPDIR"))
home = os.path.join(root, "home")
os.mkdir(home, 0o700)
path = os.path.join(root, "export.jsonl")
rng = random.Random(91)
conversations, messages = int(sys.argv[1]), 0
with open(path, "w") as handle:
    for c in range(conversations):
        n = rng.randint(2, 160)
        day = f"2024-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
        msgs = []
        for i in range(n):
            size = rng.choice([80, 300, 900, 2500])
            msgs.append(
                {
                    "role": "user" if i % 2 == 0 else "assistant",
                    "content": ("w%d " % i) * (size // 4),
                    "timestamp": f"{day}T{10 + i // 60 % 10:02d}:{i % 60:02d}:00Z",
                }
            )
        messages += n
        handle.write(json.dumps({"key": f"export.json#{c}", "title": f"c{c}", "messages": msgs}))
        handle.write("\n")
size = os.path.getsize(path)
for label, dry in (("dry_run", True), ("import", False), ("reimport", False), ("dry_after", True)):
    start = time.perf_counter()
    report = jf.import_file(home, path, dry_run=dry)
    took = time.perf_counter() - start
    print(
        json.dumps(
            {
                "phase": label,
                "seconds": round(took, 2),
                "file_mb": round(size / 1e6, 1),
                "conversations": conversations,
                "messages": messages,
                "new": report["messages"]["new"],
                "calls": report["estimate"]["calls"],
                "maxrss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024,
            }
        )
    )
