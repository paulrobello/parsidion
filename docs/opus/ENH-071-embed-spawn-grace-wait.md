# ENH-071: Replace the fixed 1 s embeddings-spawn sleep with a bounded wait

## Goal

Remove the unconditional `time.sleep(1.0)` from `update_index.py`. It adds a full second to
every index rebuild that spawns the embeddings child. That includes post-merge git hooks,
summarizer runs, MCP `rebuild_index`, and the installer. Failure detection stays the same.

## Current-state context

- `skills/parsidion/scripts/update_index.py`, around lines 450-505 at f9e8987:
  - It spawns `build_embeddings.py` with `subprocess.Popen(..., start_new_session=True)`.
  - It then runs `import time as _time; _time.sleep(1.0)`, with the comment: "if it has already
    exited within 1 s, it almost certainly failed to import".
  - Next it checks `proc.poll()`, waits `_EMBED_WAIT_S` (300, defined at :298) only when
    `--rebuild-graph` is set, and reports "launched in background", "completed", or "FAILED to
    start".
- A successful run takes several seconds because it loads a roughly 67 MB ONNX model, so on
  success the full second is always spent. A failed import exits in about 100-300 ms, so most
  of the second is wasted there too.
- `proc.wait(timeout=1.0)` returns the moment the child exits and raises `TimeoutExpired` after
  1 s otherwise. That keeps the failure signal and removes the dead time on fast failures. The
  success path still waits up to 1 s.
- To cut the success path as well, the child can signal "imports done" through a pipe. That is
  a cross-process protocol change, so it is optional step 3.

## Implementation

1. Replace
   ```python
   import time as _time
   _time.sleep(1.0)
   ```
   with
   ```python
   try:
       proc.wait(timeout=_EMBED_SPAWN_GRACE_S)
   except subprocess.TimeoutExpired:
       pass
   ```
   Add the module constant `_EMBED_SPAWN_GRACE_S = 1.0` next to `_EMBED_WAIT_S`, and keep the
   existing comment, adjusted for the change.
2. Leave the rest of the function as it is. The following `proc.poll()` logic already handles
   both outcomes.
3. **Optional, separate commit: readiness pipe for the success path.**
   - In `build_embeddings.py`, after its heavy imports succeed and before model load, write one
     byte to the fd named by env `PARSIDION_EMBED_READY_FD`, if set, then close it.
   - In `update_index.py`, create `r, w = os.pipe()`, pass `pass_fds=(w,)` and
     `env={..., "PARSIDION_EMBED_READY_FD": str(w)}`, close `w` in the parent, and
     `select.select([r], [], [], 1.0)`. Readable with data means imports are OK, so continue
     immediately. EOF with no data, or a timeout, falls back to `proc.poll()`.
   - Only do this if step 1's measurement shows the success path matters. Record that decision
     on the card.
4. Tests, in `tests/test_update_index*.py`; find the existing Popen-mocking test with
   `rg -n 'Popen' tests/test_update_index*.py`:
   - A fake child that exits immediately with returncode 1: assert the function returns within
     0.3 s and reports FAILED to start. Use `time.monotonic` around the call.
   - A fake child that is still running after the grace period: assert "launched in background".
   - The existing `--rebuild-graph` wait test still passes.

## Files to touch

- `skills/parsidion/scripts/update_index.py`
- Optional step 3: `skills/parsidion/scripts/build_embeddings.py`
- `tests/test_update_index*.py` (whichever module holds the embeddings-spawn tests)

## Verify

1. `uv run pytest tests -q -k "update_index and embed"` passes.
2. R12 measurement against a fixture vault, never the production vault: build a
   500-note fixture with an `embeddings.db` present, then run
   `hyperfine -w1 -r5 'uv run --no-project skills/parsidion/scripts/update_index.py --vault <fixture>'`
   before and after. Report both means. Check that the 1-minute load average is ≤15 before and
   after, and record it.
3. A forced-failure path still reports: set `PATH` so `uv` resolves to a stub that exits 1, then
   assert exit code 1 and the "FAILED to start" stderr line.
4. `make checkall` exits 0.

## Rollback

Revert the single hunk. The behavior is equivalent apart from timing.
