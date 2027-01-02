# Solver optimization log

Notes for later changes to the solver. Newest first.

## 2027-01-02: history, reply_history and own_small_table turned on

You asked for every speed-up that helps to be on. Rebuild (`python run/build_solver.py`),
then rescore records (`python run/retest.py`): the same position now searches fewer
positions, so old scores are not comparable. One command to check the gain on your computer:

    python run/benchmark.py --speedups --only history own_small team

(each "off" line there should be slower than "your settings", and `team_search on` should
not be clearly faster).

- `history` (from 2026-12-31) and `own_small_table` (below) are now True.
- `reply_history` (new): a move is also scored by how often it cut off after the opponent's
  last move, and after your own before that. All history is kept for a whole solve instead
  of being wiped between "can I win?" and "can I draw?".

`reply_history` with one thread, against `history` alone, positions searched:

| positions | 38-40 | 40-44 | 36-42 (a) | 36-42 (b) | 34-40 (a) | 34-40 (b) | slow records |
| --- | --- | --- | --- | --- | --- | --- | --- |
| change | -51% | -25% | -11% | -5% | -19% | +9% | -44% |

About 1.4x in time over all of them; one of the small random sets got slightly worse.

### Sharing one solve between cores

- `own_small_table`: threads that share a solve each get their own 1 MB table for late
  positions. Cores writing to one table keep taking its cache lines from each other: on 2
  cores here each ran at about 55% of its lone speed.
- `team_search` (off): every core searches the position itself and leaves a move another
  core is on for later (ABDADA). It helped without `reply_history`; with everything else on
  it was even with handing out replies on 2 threads and 10% slower with 12 threads on 2
  cores, so it stays off. Your 12 real threads might differ.

2 threads on Claude's machine, seconds, harder positions (`mid` 38-40 open, `big` 40-44
open, `records` four of the slowest records):

| Switches on | mid | big | records | total, against none |
| --- | --- | --- | --- | --- |
| none | 7.3 | 39.5 | 168 | |
| `own_small_table` | 5.8 | 28.0 | 115 | 1.4x |
| `history` | 4.9 | 21.4 | 71 | 2.2x |
| `history`, `own_small_table` | 3.9 | 16.4 | 54 | 2.9x |
| plus `reply_history` (now the default) | 3.1 | 12.2 | 29 | 4.8x |
| plus `team_search` as well | 2.8 | 14.5 | 27 | 4.8x |

Times with several threads vary by about 15% from run to run. With `history` and
`side_killers` alone the positions searched rose 2-10% on three sets, so `side_killers`
stays off.

Tried and not kept: a higher fill level for the shared table while sharing (no clear
change), and making helper threads try moves in a slightly different order (no better
when small, much worse when large).

## 2026-12-31: small table sized per case, `small_from` 59

Your test: `small_from` 59 was faster than 63 by 6% (1 solve), 7% (12 at once)
and 3% (12 threads). A 1 MB small table with it was 33% faster with 12 solves at
once but 11% slower with 12 threads on one solve. So a solve on one thread now
uses 1 MB (`small_table_alone_mb`) and threads sharing one use 4 MB
(`small_table_mb`), set by `solve_parallel`. Node counts match the builds you
timed; the switching itself costs one memory read per late position.

## 2026-12-30: three more ideas tried, none kept (code not added)

One solve, Claude's machine, best of 3, against the defaults:

| Idea | Speed | Positions |
| --- | --- | --- |
| Try the last cutoff move before scoring the others | -20% | +31% |
| Small table keeps the newest position, not the biggest | -0% | -1% |
| No table above 75 / 77 / 79 filled | -7% / -2% / +1% | +17% / +3% / -0% |

The first fails because that move often is not the best scored one, so it is not
worth trying again. In the same runs `small_from` 59 was 4% faster than 63, and
6% with a 1 MB table (13-23% in earlier runs: this machine is noisy).

## 2026-12-30: `small_from` 63 turned on; lower values worth timing

Your full test: `small_from` 63 was 20% faster for one solve, 13% on 12 threads
and the same with 12 at once, so it is now the default (was 67). A 1 MB small
table was 30% faster with 12 at once, 4% faster alone, 4% slower on 12 threads;
2 MB was +15%, +3%, +1%. The table size stays 4 MB until the pair is timed.
`look_ahead` 0 or 71 and other main table sizes: no real gain.

Claude's 2-core machine (noisy; its cache differs from yours), against 63:

| Version | 1 solve | 2 at once |
| --- | --- | --- |
| `small_from` 55 | +3% | +12% |
| `small_from` 59 | +13% to +21% | -32% to +1% (noise) |
| `small_from` 59, 1 MB table | +18% to +23% | -8% to +22% |
| reworked `closed_boards` | -19% | -8% |
| reworked `blockers` (any limit) | -18% to -35% | -2% to -20% |

`closed_boards` now searches 3-5% fewer positions but still did not pay for
itself here. `blockers` is not worth more work.

## 2026-12-30: second try at the failed switches (not timed yet)

- `closed_boards`: now ignores the winner whenever the board is on none of the
  winner's own remaining lines (before: neither side's), so more positions share
  an entry. Skipped when no board is closed.
- `blockers`: boards with under 5 filled squares are skipped (they can't have
  such a mark: same positions searched, less work). New `blockers_upto` limits it
  to emptier positions, where a shared entry saves a bigger search; the test tries
  62 and 70. It only cut positions by under 1%, so it may well stay slower.
- `four_way`: not changed. It searched no fewer positions, so there is nothing to
  gain.

## 2026-12-30: new switches timed on your computer, none kept

Change in speed against the defaults (negative is slower):

| Version | 1 solve | 12 at once | 1 solve on 12 threads |
| --- | --- | --- | --- |
| `blockers` | -16% | -13% | -9% |
| `closed_boards` | -4% | -1% | +3% (about the noise) |
| `four_way` | -4% | -1% | -0% |

`blockers` searched under 1% fewer positions on one core, far too few to pay for
its cost. All three stay off. Solves per second: 220 with 6 at once, 279 with 9,
313 with 12, so keep using all 12. Table sizes, `look_ahead` and `small_from`
are still to be timed.

## 2026-12-30: every speed-up is a switch; new ones waiting to be timed

Switches are at the end of `core/config.py`. Rebuild after changing one.
`python run/benchmark.py --speedups` times each on its own (it replaces
`compare.py`), checks all versions give the same answers, and saves the table to
`text/speedups.txt`. A new switch stays off until that shows it is faster.

| Switch | Default | What it does |
| --- | --- | --- |
| `lazy_sort`, `split_scoring`, `hide_tls` | on | The three changes below, timed together |
| `small_table_mb` | 4 | 2 looked faster with 12 at once; other cases unknown |
| `blockers` | off | A mark whose lines all hold both colours (besides it) can't count for anyone, so whose it is does not matter: such positions share a table entry |
| `closed_boards` | off | Who won a board that is on no line either side can still make does not matter: same entry |
| `four_way` | off | 4 entries per bucket (one cache line) instead of 2 |
| `look_ahead`, `small_from` | 65, 67 | The test also tries 0 and 71, 63 and 71, and a main table of 1.5M and 6M entries |

`blockers` and `closed_boards` should search fewer positions, but `blockers`
costs extra work on each one. None of the three has been run yet.

## 2026-12-30: timed on your computer (12 threads)

- Old against new C search, one solve: 3.62 s to 2.94 s (23% faster), same
  50,003,051 positions. 12 solves at once: 6.98 s to 6.22 s (12%).
- `sysv_abi` and three compiler options: no real difference.
- Small table, 12 at once (now 4 MB): 2 MB 5.16 s, 4 MB 6.22 s, 8 MB 7.02 s,
  16 MB 7.25 s. Not changed yet: waiting on 1 MB and the one-solve cases.

## 2026-12-30: C search, same positions searched (kept)

Node counts are identical on 50M positions, so only the speed changes. Measured
with callgrind (instructions and branch mispredicts inside the library).

| Change | Instructions | Mispredicts |
| --- | --- | --- |
| Sort moves only if the first one does not cut off (54% of positions do) | -2% | -20% |
| Scoring loop: once-per-board checks, free-choice and sending moves apart | -7% | -15% |
| Hide the thread-local's address, so it is not looked up on every position | -3% | -6% |
| All three | -11% | -38% |

- The lookup fix: on Linux the compiler built the address of the per-thread
  state into `search()`, which undid the 2026-12-22 pointer change. Windows gcc
  turns thread-locals into calls before that step, so it probably never happened
  there: expect only the other two on Windows (about -8% instructions).
- Time on Claude's machine: about 5-20% faster, but it is noisy. `run/compare.py`
  (now `benchmark.py --speedups`) times it properly.
- Tried, no gain: three branch-free ways of reading a small board.

## 2026-12-28: what was done from the list below

Done (measured on Claude's 2-core Linux machine):
- 1, 2: tables are tagged, not wiped. Quick positions are fast again. 3 is no
  longer needed for speed (it would only save memory).
- 4, 5: `import solver` 91 ms to about 30 ms.
- 6, 7, 8: plain worker processes, positions in batches. 20,000 positions at 20
  open: about 11 s to 6.5 s; main process CPU 7.9 s to 2.1 s. Slow positions are
  unchanged.
- 17: progress saves compress on another thread (182,000 entries: blocked
  0.51 s before, 0.07 s now).
- 18: partly. Listing a game's moves no longer copies the game (it cost about
  3 ms per redraw on a 60-move game).
- 22: `retest.py --cores N`. 5-31 open: 15.8 s to 8.4 s with 2 cores.

Tried or checked, not worth it:
- 12: training the build on more positions gained 0-3%, about the noise. Clang
  was not tried.
- 15: the callback costs about 2 us of a 22 us solve at 10 open.
- 19: text is only redrawn on input or new results.
- 20: only matters if `github_evaluations` is set in `config.py`.

Still open: 9, 10, 11, 13, 14 (needs your training), 16, 21, 23 (your choice).

## 2026-12-29: helper threads (item 10), off by default

With `helper_threads = True` in `config.py`, a core with no reply left to solve
tries another move of an unfinished one. A move that works settles it; a failed
one stays in the shared table. Answers checked on 600 positions at 25-31 open.
On 2 cores, record positions at 32-36 open took the same time either way (109 s
in one run, 118 against 115 s in the other). Not yet timed on more cores.

## 2026-12-29: search ordering and table settings (nothing changed)

- Threat bonus 12 to 24, two-in-a-row 40 to 15, filled-board 10 to 14: the record
  positions at 30-36 open went from 250 s to 119 s, but 960 unseen positions
  searched only 2% fewer. The records were picked for being slow with the old
  ordering, so this is not a real speedup. Rejected.
- Separate killers per side, two killers: more positions searched.
- LOOK_AHEAD 71: about 9% fewer positions, but not faster.
- SPLIT 63 or 71, and a main table 4 times bigger (up to 35 open): no change.

## 2026-12-29: better splitting across cores (solver.py), kept

Half the cores share the replies of the likeliest move; the others each take one
later move whole, which wastes nothing when the position is lost. Replaces the
helper threads (`helper_threads` is gone). Single-core times are unchanged.
Measured on a 2-core machine, so 4 and 8 threads shared 2 cores:

| position | 4 threads, before / after | 8 threads, before / after |
|---|---|---|
| slowest 35 open (lost) | 83 s / 54 s | 110 s / 66 s |
| second 35 open (lost) | 27 s / 24 s | 39 s / 26 s |

Not always faster: a 34 open draw went 3 s to 10 s and a lost 36 open 68 s to
79 s on 4 threads. Answers matched the single-core solver on 1,200 positions.
On real 4 and 8 cores the slowest 35 should take about 27 s and 17 s
(half and a quarter of the measured times); not measured.

## 2026-12-29: 33 open under 5 s (nothing changed)

- Slowest 33s on record (7.0 and 10.6 s on one core of your computer). Eleven
  move orderings were all within about 1.2x of the current one, or slower.
- Giving more cores to the likeliest move until a move is refuted: not clearly
  better on six positions at 33-35 open.

## 2026-12-29: small ones, kept (same results as before)

- `Game` copies itself (`__deepcopy__`): about 120 us to 1.7 us. `__slots__`.
- `is_legal` checks the cheap reasons first: all 81 squares, 26 us to 8 us.
- `playable_empties` uses `bit_count`: 1.6 us to 0.7 us.
- `hardPos.choose` ids only the positions it may use, not every candidate:
  main process CPU for 20,000 positions about 2.9 s to 2.7 s.
- Tried: writing `Model.learn` as list comprehensions was no faster.

## 2026-12-29: two settings for rate_moves.py openings

`small_optimizations` (on) reads a parent code once: 4-move listing 0.149 s to
0.127 s. `more_cache` (off) puts `lru_cache` on `moves_of`: 0.132 s and 346 KB
without the first setting, no further gain with it.

## To do (listed 2026-12-27)

"Measured" figures come from Claude's Linux machine. The rest are ideas with no
measured gain.

### First
1. **Fix the slowdown on quick positions** from the last table change (measured,
   see below). Either revert it, or do 2 and 3 and keep the gain.
2. Stop wiping the tables before every solve: tag entries with a solve number
   (bits 59-63 of `data` are free; mask `DEPTH`) and treat old tags as empty.
   This also avoids allocating a new 64 MB table each time.
3. Pick table sizes from the open count. Every `hardPos.py` worker now gets the
   full 64 MB, even for tiny positions.

### Startup (measured: `import solver` takes 91 ms, in every worker too)
4. Build `TWOS` and `MOVES` in `solver.py` only when the C library is missing: 40 ms.
5. Load weights with `from_buffer(weights)` in `build_solver.py`: 18 ms to 0.01 ms.

### hardPos.py
6. The main process spends about 70 us on each result (replay, mirror key,
   learning, file append), so it tops out near 14,000 positions/s however many
   cores there are. Keep the key from `choose()`, have workers return the
   features, and write the searched file in batches.
7. Send positions to workers in batches, not one message each.
8. Replace the one `Pool` per core (3 helper threads each) with a process and pipe.
9. The searched set takes about 75 bytes of memory per position, which adds up
   on long runs. Use a sorted array plus a small set of new ones.

### Solver (uttt.c)
10. Let threads share one hard position below the first reply (`solve_parallel`
    only splits at the top). Probably the biggest gain for one long solve.
11. Refit the score weights: lower `LOOK_AHEAD` cut the score 17-19% but ran 4-8%
    slower, so the score does not follow time well. Changes record scores.
12. Profile-guided build trains on only 15 positions at 34 and 37 open. Try record
    positions at several counts, and try clang on Windows.
13. Re-test a bigger main table on 38-40 open (rejected on much older code).
14. Move ordering weights only see one small board. Add the pattern of won boards
    (needs training on your computer).
15. Reuse one callback in `build_solver.search()` instead of making one and
    swapping the Ctrl+C handler on every solve (only matters for tiny positions).

### build_table.py (solving the game)
16. Move the df-pn search from Python to C.
17. Save progress in the background in a compact format; it now pickles and
    compresses the whole table, pausing the search.

### gui.py
18. Cache the move history: each redraw copies the game and rebuilds it all.
19. Cache rendered text.
20. Download online results in the background, not before the window responds.
21. Let the solver use threads sharing one table instead of separate processes.

### retest.py and repo
22. Option to retest on all cores (scores stay exact, seconds would not).
23. Keep `data/progress.xz` (1.7 MB) out of git, unless you sync it that way.

Not reviewed closely: `rate_moves.py`, `train.py`, `train_early_ai.py`,
`play_terminal.py`, `benchmark.py`.

## 2026-12-26: bigger late-position table (kept for now), prefetch (rejected)

`SPLIT` 63 to 67 and `SMALL_BITS` 14 to 17: 7-16% faster on record positions of
30-34 open. **But 2-4x slower on quick positions**, found afterwards: with the
table cleared before each solve, as `hardPos.py` does, 14 open went from 0.06 to
0.25 ms, 20 from 0.14 to 0.41, 24 from 0.42 to 0.91 and 28 from 1.9 to 3.8.
Clearing alone went from 0.02 to 0.18 ms.

Prefetching the next look-ahead bucket was 5% slower. Not kept.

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

`records.txt` rows are now `open seconds code score` (old 3-column rows
still load). Score = positions searched. `retest.py` saves the new time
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
    python retest.py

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

## 2026-12-26: weight training changes (train.py)

- Rounds are 5000 positions (was 2000); test sets 300 (was 100).
- Each round tests 100%, 50% and 25% of the change from weights.bin and uses the best.
- The candidate averages the later half of the batch snapshots, not all of them.
- Back to weights.bin after 2 rounds without a save.

Only checked that it runs (two 300-position rounds, neither saved). Whether it
saves more often is NOT measured. Before this: 560 rounds, 7 kept, 486 rejected.

## 2026-12-26: cheaper testing in train.py

All 3 step sizes are screened on a third of the test positions; only the best is
tested on the rest (500 test solves a round instead of 900 with 300 tests).

One run of each training range, 50 s of training from the current weights, 300
new positions at 34-40 open, total work after/before at full step:
30-35: 1.038 (2300 positions), 34-40: 1.047 (300), 26-31: 1.018 (12300).
None beat weights.bin, so the default range is unchanged.

## 2026-12-26: files renamed

solve_game -> solver, fast_solve -> build_solver, analyze -> solve_position,
main -> play_terminal, gui -> play_window, lookahead -> rate_moves,
prove -> build_table, hardest_pos -> hardPos,
retest -> retest, early_ai -> train_early_ai (all .py). Entries above
use the old names. Data and text files keep their names.

## 2026-12-26: trainer output and explanation (no training change)

train.py: status line redraws in place, one table row per round.
train_early_ai.py: same live status line; header and start message say how it
works and what it saves. Both use show() from hardPos.py.

## 2026-12-26: play_window.py renamed back to gui.py

Also cleared two editor type warnings, and the "I" key label uses a font with
bars on the I.

## 2026-12-26: config.py moved to core

It was the only file in run that is not run on its own.

## 2026-12-26: board numbers are coloured text

Replaced the highlight behind each number with a font colour.

## 2026-12-31: learned win/draw/loss odds (run/learn.py)

Why: the eval bar often favoured a player in games that ended drawn. Also measured: the
train_early_ai weights (381,125 games) predict results worse than always saying "even"
(squared error 1.01 against 0.72).

New model: 25 inputs (big-board facts and a 2 and 4 move search), 16 hidden values,
chances of loss, draw and win. Starting weights were fitted on 8,792 solved games.
On held-out games: squared error 0.60; log loss 0.99 (1.09 for blind guessing). Early
positions stay near even; it gets sharper later in the game.

As a player, 200 games judged by the solver at 36 open: scores 61% against search depth 4
(40 games), 41% against depth 6, 34% against depth 8. So about depth 5.

600 more games of training here did not measurably change accuracy, so expect slow gains.

GUI: Eval Bar setting (B), AI Style setting (S); finished games against the AI are
filed in data/played.txt for the next training run. Both settings are switches, so the
old bar and AI are one key away.

## 2026-12-31: look_ahead 61, 63, 67, 69 (not kept)

Single solves here: 61 +2.8%, 63 +1.6%, 67 0%, 69 -5.4% in time. Within noise or worse.

## 2026-12-31: hand move-ordering numbers tuned (no change)

Tried each of the seven numbers in the move score about 40% lower and 60% higher
(win board 200, two in a row 40, free choice -200, same board 10, room 10, threat 12,
killer 10), counting positions on 338 solves. All 14 changes searched more, from +0.5%
to +55%. The current numbers stay.

## 2026-12-31: history move ordering (new switches, off until tested)

`history = True` and `side_killers = True` in core/config.py, then `python run/build_solver.py`.

- history: each side keeps a score per move. A move that causes a cutoff gains, moves
  tried before it lose, cutoffs nearer the start count for more, old results fade.
- side_killers: each side keeps its own remembered cutoff moves.

Positions searched on 1,310 solves here (check / train / fresh sets):

| switches on | check | train | fresh |
|---|---|---|---|
| none | 143.8M | 288.9M | 415.9M |
| side_killers | 137.6M | 286.5M | 419.0M |
| history | 94.9M | 161.2M | 238.8M |
| both | 96.7M | 147.1M | 218.9M |

All answers the same. Speed-optimized test builds with both on ran 44% faster (check),
71% (fresh), 105% (38-40 open) and about 2.1x (42-44 open) on one thread here.
side_killers alone is nearly nothing, so time `history` alone too. Not yet measured
with many threads. With them on, the same position scores lower in hardPos.py (fewer
positions searched), so rescore records with retest.py before comparing.

Tried and not kept: a "can no longer win" bound from turn counting (-1.3% positions);
exact table for a single open board (-2%, about 2% faster, maybe later); skipping the
look-ahead for forced moves or limiting it to the first few moves (no better or worse);
not storing forced positions (+3%); two remembered moves per board; retuning the hand
move-ordering numbers with history on.

## 2026-12-31: eval bar back to the search's number, Stockfish style

The win/draw/loss odds bar and its B setting are gone. A vertical bar sits left of the
board (X light, O dark, number at the leader's end); the panel shows the signed number.
The learned AI style and learn.py are unchanged.

## 2026-12-31: browser version

web/page.html + run/build_web.py -> docs/index.html (uttt.c as WebAssembly, runs in a
worker). AHEAD can now be set when building (smaller lookahead table for phones).
Its exact values matched the Python solver on 1,820 moves from 250 positions.

## 2027-01-01: phone uses the PC's solver (run/phone.py)

The phone opens the web page from the PC and sends each position; the PC solves it on all
cores (exact up to --limit open, else a deeper estimate) and drops it when a new one
arrives (0.2 s here, from solves still running at 8 s).

## 2027-01-01: mobile app preparations

Installable, offline web version (docs/manifest.webmanifest, sw.js, icons), Capacitor 8
project in mobile/, a computer-address box for the app, steps in MOBILE.md. No app has
been built yet.

## 2027-01-01: the mobile version eases off when hot

Native readers for Android and iOS (mobile/native), 4 heat levels lowering the exact limit,
depth and time, and pausing longer; the browser falls back to watching a timed probe. Work
stops while the page is hidden. Native code not yet compiled on a real toolchain.

## 2027-01-01: online play

PeerJS (loaded from jsdelivr only when used), 6-letter codes, reconnects after a reload or
a locked phone, rematch swaps sides. Two-person games never search or show an eval.
Tested with a stand-in for PeerJS; not yet with the real service.

## 2027-01-01: main menu and online play on the PC

The GUI opens on a menu (config main_menu, default True). Online play moved from PeerJS,
which plain Python cannot speak, to MQTT on the public relay broker.emqx.io: core/online.py
(TLS, port 8883) and web/page.html (WebSocket, 8084) use one protocol, so PC and web play each
other. While two people play the solver, evaluator and opponent are stopped and saved results
are hidden. Also fixed the type-checker underlines (gui, online, learn, phone).
Tested against a local stand-in relay (PC-PC, PC-web both ways, reloads, TLS, dropped
connection) and a stand-in pygame; not yet with the real relay or a real window.

## 2027-01-01: online play encrypted end to end

12-character codes (about 59 bits), stretched with PBKDF2 (100,000 rounds) into the topic
and keys. HMAC-SHA256 in counter mode to encrypt, HMAC-SHA256 to sign (Python has no AES
built in). Session ids and message numbers stop recordings being played back. The web link
carries the code after "#". Both players need this version. Not reviewed by a security expert.

## 2027-01-01: the web page reaches the PC from anywhere

phone.py also listens on the encrypted relay (core/online.py Link). The page pairs with its
12-character code; the same-network address still works. Tested with a local stand-in relay.

## 2027-01-01: 30 redraws a second, links open the app

The window (gui.py flip) and the page (draw/paint) redraw at most 30 times a second. add-native.js
adds an Android App Links filter and writes site-root/ with assetlinks.json, which goes in a
ShadowzLmao2.github.io repository (MOBILE.md). Checked on stand-ins only, not on a phone.
