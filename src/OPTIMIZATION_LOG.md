# Solver optimization log

Notes for later changes to `solve_game.py`. Newest first.

## 2026-12-22: C solver (uttt.c)

Kept:
- Table look-ahead (`LOOK_AHEAD 65`): before searching, return if the table
  already shows a move is good enough. 11% fewer positions on 34-40 open (~3%
  faster), 13% fewer and ~10% faster on 40-42. C now searches fewer positions
  than the Python fallback, so SCORES DIFFER from older records and from
  devices without the C library. Set it to 0 to get the old counts back.
- Table without locks (XOR check), popcount for depth: no measurable change.
- Profile-guided build in `fast_solve.build()`: about 8% on a noisy machine.
- Killers start at -1 in new threads (were 0).

Rejected:
- Bigger table (12M vs 3M entries): 5% fewer positions, slower.
- Re-tuned ordering weights and new terms (block, dead board, history, second
  killer, centre, corner), 178 combinations: 7% on training, 0% on new positions.

## 2026-12-21: precomputed moves, and a gentler full table

1. `MOVES[mine << 9 | used]` holds each free square with its fixed score and
   whether it wins or fills the board (replaces `TWOS` lookups in the loop).
   Same positions searched, about 13-15% faster.
2. A full table now drops every other entry instead of being emptied. About 12%
   fewer positions on searches that overflow it (no change on ones that don't).
   Keeping entries with big subtrees instead was only slightly better at some
   table sizes, and costs work at every position.

`test_solve.py` passes, also with `MAX_TABLE = 50`. Measured in CPython, not PyPy.

## 2026-12-21: hot path cleanup (kept) and board merging (rejected)

Kept: useless boards are filled with one mask lookup (`SQUARES`) instead of a
loop, `taken` is computed once, and `open_boards` only when needed. Same
positions searched; time ratios 0.90-0.99 (about 5% faster) on 24-32 open.

Rejected: giving equivalent open boards (same empties, same squares needed per
line) the same key bits, updated incrementally. Correct on tests, but only 2%
fewer positions and 11-16% SLOWER. Don't retry in pure Python.

## 2026-12-21: records keep a score (not a speed change)

`hardest_positions_records.txt` rows are now `open seconds code score` (old 3-column rows
still load). Score = positions searched. `retest_records.py` saves the new time
and overwrites the score with the current solver's count.

## 2026-12-21: weight tuning and timing (no code change)

Previous entry is now tested: `test_solve.py` passes (500 positions), and on 46
positions at 29 and 31 open squares it was 6-8% faster with 6.5% fewer positions.

Ordering weights, current values: board win 200, free choice -200, mobility 10
per reply, same board/square 10, two in a row 40, killer 10. Tried changing each,
plus new terms for blocking a line and sending to a dead board (both no help).
Metric: positions searched.

- MOB=20 with WIN=150: 10% better on training, no better on new positions.
- MOB=16: 5% better on one held-out set, but 3-5% worse in total on others,
  though more positions improved than got worse.
- A second killer move: mixed (total 6% better, typical position 4% worse).

Kept the old weights. Totals are dominated by a few large positions, so always
check a change on positions that were not used to choose it.

## 2026-12-21: less work per position (tested later, see above)

Only a syntax check was run, at the owner's request. None of these should change
which moves are searched or the answers. Speed gain is unmeasured.

1. `search()` reads the table, killers and target key bits through default arguments
   (new `tt`, `killer`, `target_key`; new constant `TARGET_KEY`).
2. Threat checks are skipped when `threats == 0`.
3. The remembered best move gets +10,000 in scoring, replacing the loop that
   found it after sorting and moved it to the front.
4. A child where neither side can make three boards is scored 0 without a call.
   So the position count will be LOWER than before for the same search.
5. `solve_now()` turns off Python's cycle collector while solving, then restores
   it. The body moved to `_solve_late()`. The opening path (first 3 moves) and
   the multi-core workers are unaffected.

### To check

    python test_solve.py
    python retest_records.py

Results must match brute force. If something is wrong, undo 1-5 one at a time.
`table` and `killers` must only be changed in place (`clear`, slice assignment),
never reassigned, because `search()` holds on to the original objects.

## Earlier changes (measured on Claude's 1-core machine)

- Move ordering by fewest opponent replies, plus two yes/no searches (win, then
  draw): total time roughly halved at 30 open squares.
- Dead-board tracking: about 15% faster at 33 open squares.
- Symmetry culling in the first 3 moves: 81 opening moves become 15. No effect on
  positions late enough to solve.

## Tried and not kept

- History heuristic: about the same speed.
- Extra ordering terms for blocking or building lines: slower.
- Cython: did not work on the owner's computer, removed.

## Ideas not tried

- A second killer move per target board.
- Smaller `scored` work when there is only one legal move.
