#!/usr/bin/env python3
"""Fake vault_search.py - vault without embeddings.db (test fixture).

Called without --grep (semantic invocation): exits 0 with empty stdout and
the stderr signature the real script prints when a vault has neither
embeddings.db nor a parsight daemon. Called with --grep: emits one JSON row
echoing the --grep value as the row summary, proving literal-regex handling.
"""

import json
import sys


def flag_value(flag, default=""):
    argv = sys.argv[1:]
    return argv[argv.index(flag) + 1] if flag in argv else default


vault = flag_value("--vault", "/tmp/vault")

if "--grep" in sys.argv:
    rows = [
        {
            "score": None,
            "stem": "note-alpha",
            "title": "Note Alpha",
            "folder": "Patterns",
            "tags": ["a", "b"],
            "path": vault + "/Patterns/note-alpha.md",
            "summary": flag_value("--grep"),
            "note_type": "pattern",
            "project": "",
            "confidence": "high",
            "mtime": 0.0,
            "related": [],
            "is_stale": False,
            "incoming_links": 0,
        }
    ]
    print(json.dumps(rows))
else:
    print("embeddings.db not found - run build_embeddings.py first", file=sys.stderr)
    sys.exit(0)
