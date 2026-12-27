# Solver optimization log

Notes for later changes to `solve_game.py`. Newest first.

## 2026-12-26: faster AI look-ahead (uttt.c, rate_moves.py), kept

- `look()` keeps one table slot per position, so a shallower search's best move
  is tried first, and searches later moves with a narrow window first.
- `choose_move()` uses `best_moves()`, which drops a move once it is known to be
  worse (`uttt_lookwindow`), after searching it at shallower depths.

One turn at depth 14, before and after: empty board 42 -> 6.2 s, after 554
12.6 -> 5.0 s, after 55419276 25 -> 6.9 s. Same values as before on 2000 random
positions and same best moves on 600, both at depth 1-8. One Linux core.

## 2026-12-25: faster opening look-ahead (uttt.c, lookahead.py), kept

`look()` now tries killer and history moves after the winning ones, and shares
table entries between rotated and mirrored positions while there are 8 marks or
fewer. `rate()` skips the two certain-result searches when the game can't end
within the depth.

`python lookahead.py --depth 10 / 11 / 12`: 1.9 / 7.6 / 30.7 s before, 0.5 / 1.5 /
4.8 s after, with the same ratings. 1500 random positions at depth 1-8 give the
same values as before. Measured on one Linux core, without the PGO build.

## 2026-12-24: faster --fill search (retest.py), written on an older copy

Not yet merged with `--step`. These changes are to the search, not the solver.

- Solve a changed position first, and look for a game that reaches it only if it
  beats the record. A failing `legal_order` took about 1.5 s, far longer than
  solving a small position.
- Call `factor()` once, not for every position (it reads files each time).
- Skip positions that differ only in the marks on closed boards.
- Solve in worker processes, in batches of about 0.25 s. Sending one position at
  a time was slower than not using workers at all.

The last two together: 1.94 million places checked in 40 s against 1.08 million,
on 16 open with one core. More cores have not been measured.

Also added, as a search change and not a speed one: a `+1 move` stage, from the
record with one fewer open square. It finished 148,800 places on 16 open without
a new record.

## 2026-12-22: ordering by safe replies, and proof-number search (both rejected)

Ordering: counting only the opponent's safe replies, with two-in-a-row 40 -> 20,
gave 13% fewer positions on 29-32 open, but 1% on four positions not used to
choose it (and no time gain). Not kept.

df-pn above the C search (exact search at 18-30 open): 2.5x to 10x fewer
positions on one forced win, no real gain on most, and it failed to finish some
drawn questions that alpha-beta solves in seconds. Not kept. It might be worth
racing against alpha-beta on a second core.

Re-checked, still worth keeping: table look-ahead (11% fewer positions) and
killer moves (12% fewer), on 29-32 open.

## 2026-12-22: shorten searches from both ends (uttt.c, fast_solve.py), kept

It only tried lengths from the shortest upwards, so running out of time gave
nothing. It now alternates between that and "one digit under the best so far",
keeps the best found, and can still prove it is the shortest.

1 s per code: 150 long random games went from 93 to 108 characters saved (58 to
68 codes shortened); 67 record codes unchanged at 30. Checked against exhaustive
search on small positions. `uttt_shorten` now returns 2 for "shorter, not proven
shortest", so rebuild with `python build.py`. The Python fallback is unchanged.

## 2026-12-22: shorten, piece-counting bound (not kept on its own)

`place()` lower bound also counted the separate pieces of the remaining-move
graph, and rejected open boards left with arrivals nothing can follow. Correct
(478 small positions against exhaustive search) but no gain at 1 s per code on
67 record codes + 150 long random games: 121 characters saved (30 + 91) against
123 (30 + 93) before. Re-test together with a new search order.

## 2026-12-22: 16-byte dead-end entries for shorten (uttt.c), kept

`shorten.py`'s table of dead ends now stores the same fingerprint as the solver's
table: 24 to 16 bytes, 50 MB to 34 MB.

150 random games, 0.5 s each: same answers and codes, 9 out of time both ways,
4.95 s to 4.82 s (no real speed change). The same vanishingly small chance of a
false match applies, which could wrongly call a code the shortest.

## 2026-12-22: 32-byte lookahead entries (uttt.c), kept

`lookahead.py`'s table stored low, high, move and tag as four ints. They are now
packed into one 64-bit word, and the key is still stored exactly. 40 to 32 bytes
per entry: the table drops from 168 MB to 134 MB.

60 random positions at depth 10-11: identical values. 16.0 s to 14.9 s in one run
(too few runs to claim a speed gain).

## 2026-12-22: strip the built library (fast_solve.py), kept

`build()` now passes `-s`, which drops debug symbols. Exports are unchanged (9).
A MinGW build here went from 313 KB to 67 KB (your `uttt.dll` is 152 KB, built
by a newer gcc, so its saving will differ). No effect on speed.

## 2026-12-22: buckets aligned to cache lines (uttt.c), kept

With 16-byte entries a bucket is 32 bytes, but `calloc` could start the table
half way through such a slot, so that some buckets spanned two cache lines. The
table now starts on a 64-byte boundary.

- Four alternated runs (GCC, 7 record positions): before 38.5, 32.8, 32.1, 31.1 s;
  after 30.6, 30.3, 29.7, 29.6 s. About 5-8% faster; the machine is noisy.
- Same positions searched and results.

## 2026-12-22: 16-byte table entries (uttt.c), kept

Entries stored the whole key (24 bytes). Now they store a fingerprint of it
(104 bits from two hashes) plus the result: 16 bytes. At `MAX_TABLE = 3_000_000`
the C table drops from 101 MB to 67 MB per process.

- Same bucket index and replacement rule: same positions searched (171,550,310)
  and results on 7 record positions. No measurable speed change (35.2 s, 35.3 s).
- `test_solve.py` passes (500 positions against brute force).
- Trade-off: the table no longer proves a match exactly. A false match needs two
  different positions to agree on about 104 bits, which is vanishingly unlikely.

## 2026-12-22: thread-local data passed as a pointer (uttt.c), kept

MinGW emulates `__thread` with a call to `__emutls_get_address`, and the Windows
DLL used it at every position. The search's per-thread data is now one struct,
looked up once per search and passed to `search()`.

Measured on 7 record positions (23-32 open), Claude's 1-core Linux machine:

- Clang with `-femulated-tls` (stands in for Windows): 41.9 s to 37.2 s (11% less).
- GCC, normal thread-locals: 34.1 s to 33.6 s (within noise).
- Same positions searched (171,550,310) and same results, so scores are unchanged.

Not timed on real Windows. Rebuild with `python build.py`.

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

`hardest_pos_records.txt` rows are now `open seconds code score` (old 3-column rows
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

## 2026-12-26: faster legal_order() in retest.py

`stuck()` now uses running counts of the marks still to place instead of
recounting them at every step. On 150 test positions (96 reachable) the codes
found were identical and it ran about 3.3x faster (29.5 s to 8.9 s, CPython,
1 core). `legal_order()` is used by `--back` and `--fill`; the solver itself is
unchanged.

## 2026-12-26: weight training changes (train_weights.py)

- Rounds are 5000 positions (was 2000); test sets 300 (was 100).
- Each round tests 100%, 50% and 25% of the change from weights.bin and uses the best.
- The candidate averages the later half of the batch snapshots, not all of them.
- Back to weights.bin after 2 rounds without a save.

Only checked that it runs (two 300-position rounds, neither saved). Whether it
saves more often is NOT measured. Before this: 560 rounds, 7 kept, 486 rejected.

## 2026-12-26: cheaper testing in train_weights.py

All 3 step sizes are screened on a third of the test positions; only the best is
tested on the rest (500 test solves a round instead of 900 with 300 tests).

One run of each training range, 50 s of training from the current weights, 300
new positions at 34-40 open, total work after/before at full step:
30-35: 1.038 (2300 positions), 34-40: 1.047 (300), 26-31: 1.018 (12300).
None beat weights.bin, so the default range is unchanged.

## 2026-12-26: files renamed

solve_game -> solver, fast_solve -> build_solver, analyze -> solve_position,
main -> play_terminal, gui -> play_window, lookahead -> rate_moves,
prove -> build_table, hardest_pos -> find_hard_positions,
retest -> retest_records, early_ai -> train_early_ai (all .py). Entries above
use the old names. Data and text files keep their names.

## 2026-12-26: trainer output and explanation (no training change)

train_weights.py: status line redraws in place, one table row per round.
train_early_ai.py: same live status line; header and start message say how it
works and what it saves. Both use show() from find_hard_positions.py.

## 2026-12-26: play_window.py renamed back to gui.py

Also cleared two editor type warnings, and the "I" key label uses a font with
bars on the I.

## 2026-12-26: config.py moved to core

It was the only file in run that is not run on its own.

## 2026-12-26: board numbers are coloured text

Replaced the highlight behind each number with a font colour.
