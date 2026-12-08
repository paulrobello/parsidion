#!/usr/bin/env python3
"""Fake vault_search.py - grep fallback itself fails (test fixture).

Semantic invocation exits 0 empty with the no-embeddings stderr signature;
the --grep invocation exits 1, so runVaultSearch must still reject with
SearchFailedError (degradation is not infinite).
"""

import sys


if "--grep" in sys.argv[1:]:
    print("boom", file=sys.stderr)
    sys.exit(1)
print("embeddings.db not found - run build_embeddings.py first", file=sys.stderr)
sys.exit(0)
