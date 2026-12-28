# Re-solves records.txt, updating each time and score.
#
#     python retest.py                     all (Q/Ctrl+C stops)
#     python retest.py 25 27 30
#     python retest.py 9-20
#     python retest.py 40-30
#     python retest.py 9-20 30,35
#     python retest.py --cores 8  that many at once (times read a little high)
#     python retest.py --back      find harder records
#     python retest.py --fill      improve outliers
#     python retest.py --fill --time 300    per number (default 60)
#     python retest.py --fill --tries 50    removal attempts
#
# --back: where a record is slower than the next, undo one move every way and save new records.
# --fill: for records scoring under a fuller one (or missing), remove marks from harder records,
# then vary their last moves.
import os, sys
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core"))   # game and solver
import sys

import argparse
import itertools
import random
import signal
import time
from collections.abc import Callable, Iterator

import solver as sg
from solve_position import from_moves
from game import FULL, WINS, Game
from hardPos import (candidate, factor, keyboard, load_records, measure, moves_of, parse_order, repeat_key,
                         save_record, share_done, timing, write_records)
import multiprocessing
import os
from collections.abc import Callable
from game import Game, Move, WINS, FULL
from hardPos import RECORDS, keyboard, load_records, write_records


class Quit(Exception):
    pass


def show_bar(text: str) -> None:
    # Redraw bottom line; not when piped.
    if sys.stdout.isatty():
        print(f"\r{text:<70}" + ("" if text else "\r"), end="", flush=True)


def bar(at: int, count: int, number: int, done: float, question: str, seconds: float) -> str:
    # Records done and current progress.
    filled: int = int(done * 20)
    return (f"record {at}/{count} ({number} open) [{'#' * filled}{'-' * (20 - filled)}]"
            f" {done:4.0%} {question:<5} {seconds:.0f} s")


def stop_on_q(pressed: Callable[[], bool], current: list) -> Callable[[], None]:
    # check_in() stand-in so Q and the bar work.
    # current: [record, count, open, start].
    plain: Callable[[], None] = sg.check_in
    checked: float = 0.0

    def check_in() -> None:
        nonlocal checked
        plain()
        if time.monotonic() - checked >= 0.1:     # throttle checks
            checked = time.monotonic()
            if pressed():
                raise Quit
            seconds: float = time.monotonic() - current[3]
            if seconds >= 0.5:      # quick solves don't need a bar
                done, question = share_done()
                show_bar(bar(current[0], current[1], current[2], done, "win?" if question == 1 else "draw?", seconds))

    return check_in


def solve_record(job: tuple[int, str]) -> tuple[int, float, int, str]:
    # Runs in a worker: (open squares, seconds, score, what was wrong with the code).
    number, code = job
    try:
        _, seconds, score = measure(moves_of(code))
    except ValueError as error:
        return number, 0.0, 0, str(error)
    return number, seconds, score, ""


def one_by_one(jobs: list[tuple[int, str]], pressed: Callable[[], bool]) -> Iterator[tuple[int, float, int, str]]:
    # Solve here, with a bar for the current record.
    plain: Callable[[], None] = sg.check_in
    current: list = [0, len(jobs), 0, 0.0]
    sg.check_in = stop_on_q(pressed, current)
    try:
        for at, job in enumerate(jobs, 1):
            if pressed():
                raise Quit
            current[:] = [at, len(jobs), job[0], time.monotonic()]
            answer: tuple[int, float, int, str] = solve_record(job)
            show_bar("")
            yield answer
    finally:
        sg.check_in = plain


def at_once(jobs: list[tuple[int, str]], cores: int,
            pressed: Callable[[], bool]) -> Iterator[tuple[int, float, int, str]]:
    # Several at a time; they come in as they finish.
    factor()        # measure the speed once, here, not in every worker
    with multiprocessing.Pool(cores, signal.signal, (signal.SIGINT, signal.SIG_IGN)) as pool:
        answers = pool.imap_unordered(solve_record, jobs)
        for done in range(len(jobs)):
            began: float = time.monotonic()
            while True:
                if pressed():
                    raise Quit
                show_bar(f"{done}/{len(jobs)} records done, {cores} at once, {time.monotonic() - began:.0f} s")
                try:
                    answer: tuple[int, float, int, str] = answers.next(timeout=0.1)
                    break
                except multiprocessing.TimeoutError:
                    pass
            show_bar("")
            yield answer


def retest(only: list[int] | None = None, cores: int = 1) -> None:
    # All records, or the listed counts, in order.
    records: dict[int, list[str]] = load_records()
    wanted: list[int] = list(dict.fromkeys(only)) if only else sorted(records)   # no repeats
    numbers: list[int] = [n for n in wanted if n in records]
    missing: list[int] = [n for n in wanted if n not in records]
    if missing:
        print(f"No record for open squares: {', '.join(map(str, missing))}")
    if not numbers:
        print("Nothing to retest.")
        return

    print("Press Q to stop.")
    print("open    saved s      now s   difference   change    score (us)", flush=True)
    jobs: list[tuple[int, str]] = [(number, records[number][2]) for number in numbers]
    saved_total: float = 0.0
    now_total: float = 0.0
    try:
        with keyboard() as pressed:
            for number, seconds, score, problem in (
                    at_once(jobs, cores, pressed) if cores > 1 else one_by_one(jobs, pressed)):
                if problem:
                    print(f"{number:>4}  bad code: {problem}")
                    continue
                saved: float = float(records[number][1])
                saved_total += saved
                now_total += seconds
                change: str = f"{(seconds - saved) / saved:+.0%}" if saved else "n/a"
                print(f"{number:>4}  {timing(saved):>9}  {timing(seconds):>9}  {seconds - saved:>+11.3f}  {change:>7}  {score:>12,}", flush=True)
                # reload in case a search saved
                latest: dict[int, list[str]] = load_records()
                row: list[str] = latest[number]
                if row[2] == records[number][2]:
                    latest[number] = [row[0], timing(seconds), row[2], str(score)]
                    write_records(latest)
    except (Quit, KeyboardInterrupt):
        show_bar("")
        print("\nStopped early.")

    if saved_total:
        print(f" all  {saved_total:>9.3f}  {now_total:>9.3f}  {now_total - saved_total:>+11.3f}"
              f"  {(now_total - saved_total) / saved_total:>+7.0%}")


def legal_order(goal: Game, limit: int = 3_000, restarts: int = 12) -> str:
    # Any legal code reaching `goal`, or "". Faster than shorten().
    moves: list[tuple[int, int]] = []
    failed: set[tuple] = set()
    placed: list[list[int]] = [[0] * 9, [0] * 9]
    total: int = sum(bin(m).count("1") for marks in goal.marks for m in marks)
    tried: int = 0
    rng: random.Random = random.Random(0)

    def left(p: int, b: int) -> int:
        return goal.marks[p][b] & ~placed[p][b]

    def closed(b: int) -> bool:
        return (WINS[placed[0][b]] or WINS[placed[1][b]] or placed[0][b] | placed[1][b] == FULL)

    # Marks left: need[p][b] per board, sends[p][c] per cell.
    start_need: list[list[int]] = [[len(sg.BITS[m]) for m in marks] for marks in goal.marks]
    start_sends: list[list[int]] = [[sum(m >> c & 1 for m in marks) for c in range(9)] for marks in goal.marks]
    need: list[list[int]] = [row[:] for row in start_need]
    sends: list[list[int]] = [row[:] for row in start_sends]
    shut_boards: tuple[int, ...] = sg.BITS[goal.closed]

    def stuck(target: int | None) -> bool:
        # True if too few moves can send players where marks are needed.
        turn: int = len(moves) % 2
        for q in (0, 1):
            sent: list[int] = sends[1 - q]
            if q == turn and target is not None:
                sent = sent[:]
                sent[target] += 1
            short: int = 0
            for wanted, supply in zip(need[q], sent):
                if wanted > supply:
                    short += wanted - supply
            if short:
                free: int = int(target is None and q == turn)
                for b in shut_boards:       # closed: free choice
                    free += sent[b]
                if short > free:
                    return True
        return False

    def extend(target: int | None) -> bool:
        nonlocal tried
        if len(moves) == total:
            return target == goal.target
        p: int = len(moves) % 2
        state: tuple = (tuple(placed[0]), tuple(placed[1]), target)
        tried += 1
        if tried > limit or state in failed or stuck(target):
            return False
        options: list[tuple[int, int, int]] = []
        for b in range(9) if target is None else (target,):
            if closed(b):
                continue
            for c in range(9):
                if not left(p, b) >> c & 1:
                    continue
                placed[p][b] |= 1 << c
                shut: bool = closed(b)
                after: int | None = None if closed(c) else c
                # board can't close early, game can't end, receiver needs a mark
                fine: bool = not (shut and (left(0, b) or left(1, b)))
                if fine and after is not None and len(moves) + 1 < total:
                    fine = bool(left(1 - p, after))
                if fine and WINS[placed[p][b]]:
                    won: int = sum(1 << n for n in range(9) if WINS[placed[p][n]])
                    fine = not WINS[won]
                if fine:        # opponent's busiest first
                    room: int = 99 if after is None else bin(left(1 - p, after)).count("1")
                    options.append((room, b, c))
                placed[p][b] ^= 1 << c
        # shuffle after the first try
        rng.shuffle(options)
        options.sort(key=lambda option: option[0] + rng.random() * spread, reverse=True)
        for _, b, c in options:
            placed[p][b] |= 1 << c
            need[p][b] -= 1
            sends[p][c] -= 1
            moves.append((b, c))
            if extend(None if closed(c) else c):
                return True
            moves.pop()
            need[p][b] += 1
            sends[p][c] += 1
            placed[p][b] ^= 1 << c
        failed.add(state)
        return False

    for attempt in range(restarts):
        spread: float = 0.0 if attempt == 0 else float(attempt % 4 + 1)
        tried = 0
        moves.clear()
        failed.clear()
        placed[:] = [[0] * 9, [0] * 9]
        need[:] = [row[:] for row in start_need]
        sends[:] = [row[:] for row in start_sends]
        if extend(None):
            return sg.encode(Game(), moves)
        if tried <= limit:
            break       # unreachable
    return ""


def moves_back(game: Game) -> list[Game]:
    # Possible positions one move before `game` (not yet checked as reachable).
    mover: int = 1 - game.player
    found: list[Game] = []
    for b in range(9):
        for c in range(9):
            if not game.marks[mover][b] >> c & 1:
                continue
            left: int = game.marks[mover][b] ^ 1 << c
            if WINS[left]:
                continue        # board was already won
            if game.target != (None if game.closed >> c & 1 else c):
                continue        # wrong target
            for target in (b, None):        # forced or free
                before: Game = Game()
                before.marks = [list(game.marks[0]), list(game.marks[1])]
                before.marks[mover][b] = left
                for board in range(9):
                    for p in (0, 1):
                        if WINS[before.marks[p][board]]:
                            before.won[p] |= 1 << board
                    if (before.won[0] | before.won[1]) >> board & 1 or before.marks[0][board] | before.marks[1][board] == FULL:
                        before.closed |= 1 << board
                before.player, before.target = mover, target
                if before.is_legal(b, c):   # must be replayable
                    found.append(before)
    return found


def search_back(only: list[int] | None = None) -> None:
    # No argument: all records.
    plain_check_in: Callable[[], None] = sg.check_in
    print("Press Q to stop.", flush=True)
    saved: int = 0
    try:
        with keyboard() as pressed:
            current: list = [0, 0, 0, 0.0]
            check_in: Callable[[], None] = stop_on_q(pressed, current)
            number: int = 0
            while True:
                # reread for new records
                records: dict[int, list[str]] = load_records()
                later: list[int] = sorted(n for n in records if n > number)
                if len(later) < 2:
                    break
                number, following = later[0], later[1]
                if only and number not in only:
                    continue
                row, after = records[number], records[following]
                if float(row[1]) <= float(after[1]):
                    continue
                print(f"{number} open ({timing(float(row[1]))} s) takes longer than {following} open. "
                      "Taking back one move:", flush=True)
                positions: list[Game] = moves_back(from_moves(row[2]))
                tried: int = 0
                for at, position in enumerate(positions, 1):
                    if pressed():
                        raise Quit
                    code: str = legal_order(position)
                    if not code:
                        continue        # no real game reaches it
                    tried += 1
                    opened: int = sg.playable_empties(position)
                    current[:] = [at, len(positions), opened, time.monotonic()]
                    sg.check_in = check_in
                    try:
                        _, seconds, score = measure(moves_of(code))
                    finally:
                        sg.check_in = plain_check_in
                        show_bar("")
                    held: list[str] | None = load_records().get(opened)
                    beats: bool = not held or len(held) < 4 or score > int(held[3])
                    longer: str = f", longer than the {number} open one" if seconds > float(row[1]) else ""
                    print(f"  {opened:>2} open  {timing(seconds):>9} s  score {score:>13,} us{longer}"
                          f"{'  NEW RECORD' if beats else ''}", flush=True)
                    save_record(opened, seconds, code, score)   # keeps the two highest scores
                    saved += beats
                if not tried:
                    print("  no move can be taken back")
    except (Quit, KeyboardInterrupt):
        show_bar("")
        print("\nStopped early.")
    finally:
        sg.check_in = plain_check_in
    print(f"{saved} new record{'' if saved == 1 else 's'}.")


def is_outlier(records: dict[int, list[str]], number: int) -> tuple[bool, int]:
    # Also the best score with fewer open.
    above: int = max((int(row[3]) for n, row in records.items() if n < number and len(row) > 3), default=0)
    held: list[str] | None = records.get(number)
    return above > 0 and (not held or len(held) < 4 or int(held[3]) < above), above


def removals(source: Game, number: int) -> Iterator[Game]:
    # Remove marks from `source` to get `number` open.
    gap: int = number - sg.playable_empties(source)
    marks: list[tuple[int, int, int]] = [(p, b, c) for p in (0, 1) for b in range(9) for c in range(9)
                                         if source.marks[p][b] >> c & 1]
    if gap < 1 or gap > len(marks):
        return
    rng: random.Random = random.Random(number)
    if gap == 1:
        choices: list = [(mark,) for mark in marks]
        rng.shuffle(choices)
    else:       # too many: sample
        choices = [rng.sample(marks, gap) for _ in range(2000)]
    changed: list[Game] = []
    for removed in choices:
        game: Game = Game()
        game.marks = [list(source.marks[0]), list(source.marks[1])]
        for p, b, c in removed:
            game.marks[p][b] &= ~(1 << c)
        difference: int = sum(bin(m).count("1") for m in game.marks[0]) - sum(bin(m).count("1") for m in game.marks[1])
        if difference not in (0, 1):
            continue            # impossible X/O counts
        for board in range(9):
            for p in (0, 1):
                if WINS[game.marks[p][board]]:
                    game.won[p] |= 1 << board
            if (game.won[0] | game.won[1]) >> board & 1 or game.marks[0][board] | game.marks[1][board] == FULL:
                game.closed |= 1 << board
        if WINS[game.won[0]] or WINS[game.won[1]] or sg.playable_empties(game) != number:
            continue
        game.player = difference
        changed.append(game)
    # keep target first
    for first in (True, False):
        for game in changed:
            usual: int | None = source.target
            if usual is not None and game.closed >> usual & 1:
                usual = None
            targets: list[int | None] = [usual] if first else [
                t for t in (None, *range(9)) if t != usual and (t is None or not game.closed >> t & 1)]
            for target in targets:
                made: Game = Game()
                made.marks, made.won = game.marks, game.won
                made.closed, made.player, made.target = game.closed, game.player, target
                yield made


def fill_outliers(only: list[int] | None = None, tries: int = 20, limit: float = 60) -> None:
    plain_check_in: Callable[[], None] = sg.check_in
    print("Press Q to stop.", flush=True)
    saved: int = 0
    try:
        with keyboard() as pressed:
            current: list = [0, 0, 0, 0.0]
            check_in: Callable[[], None] = stop_on_q(pressed, current)
            start: dict[int, list[str]] = load_records()
            if not start:
                print("There are no records yet.")
                return
            for number in range(min(start) + 1, max(start) + 1):
                if only and number not in only:
                    continue
                records: dict[int, list[str]] = load_records()     # earlier fixes count
                outlier, above = is_outlier(records, number)
                if not outlier:
                    continue
                held: list[str] | None = records.get(number)
                own: int = int(held[3]) if held and len(held) > 3 else 0
                print(f"{number} open is an outlier: score {own:,} us, but fewer open squares reach {above:,} us", flush=True)
                sources: list[int] = sorted((n for n, row in records.items()
                                             if n < number and len(row) > 3 and int(row[3]) > own), reverse=True)[:3]
                solved: int = 0
                for source in sources:
                    for position in removals(from_moves(records[source][2]), number):
                        if pressed():
                            raise Quit
                        code: str = legal_order(position)
                        if not code:
                            continue        # no real game reaches it
                        solved += 1
                        current[:] = [solved, tries, number, time.monotonic()]
                        sg.check_in = check_in
                        try:
                            _, seconds, score = measure(moves_of(code))
                        finally:
                            sg.check_in = plain_check_in
                            show_bar("")
                        if score > own:
                            own = score
                            saved += 1
                            save_record(number, seconds, code, score)
                            print(f"  from {source} open: {timing(seconds)} s  score {score:,} us  NEW RECORD", flush=True)
                        if own >= above or solved >= tries:
                            break
                    if own >= above or solved >= tries:
                        break
                # If removal fails, vary last moves.
                if own < above:
                    records = load_records()
                    parents: list = [moves_of(records[n][2]) for n in [*sources, number] if n in records]
                    rng: random.Random = random.Random()
                    seen: set[tuple[int, ...]] = set()
                    began: float = time.monotonic()
                    shown: float = 0.0
                    misses: int = 0
                    while own < above and time.monotonic() - began < limit and misses < 200_000:
                        if pressed():
                            raise Quit
                        made = candidate(rng, number, parents)
                        key: tuple[int, ...] | None = repeat_key(made[1]) if made else None
                        if not made or key is None or key in seen:
                            misses += 1
                            continue
                        misses = 0
                        seen.add(key)
                        solved += 1
                        current[:] = [solved, solved, number, time.monotonic()]
                        sg.check_in = check_in
                        try:
                            moves, seconds, score = measure(made[0])
                        finally:
                            sg.check_in = plain_check_in
                        if score > own:
                            own = score
                            saved += 1
                            code = sg.encode(Game(), moves)
                            save_record(number, seconds, code, score)
                            parents.append(moves)
                            show_bar("")
                            print(f"  by changing moves: {timing(seconds)} s  score {score:,} us  NEW RECORD", flush=True)
                        if time.monotonic() - shown >= 0.5:
                            shown = time.monotonic()
                            show_bar(f"{number} open: {solved:,} solved, {shown - began:.0f} of {limit:g} s")
                    show_bar("")
                print(f"  {'fixed' if own >= above else 'still an outlier'} after solving {solved:,}", flush=True)
    except (Quit, KeyboardInterrupt):
        show_bar("")
        print("\nStopped early.")
    finally:
        sg.check_in = plain_check_in
    print(f"{saved} new record{'' if saved == 1 else 's'}.")


# ---- Shorten codes (--shorten) ----
#
#     python retest.py --shorten CODE              Q shows best so far
#     python retest.py --shorten                   all records, 60 s each
#     python retest.py --shorten CODE --time 120
#
# Only board digits can be saved, so look for a move order needing fewer.

MAX_FAILED: int = 2_000_000     # cap on dead ends


class Stop(Exception):
    pass


def shorten(code: str, seconds: float = 60, position: Game | None = None,
            stop: Callable[[], bool] = lambda: False) -> tuple[str, bool]:
    # (shortest code found, proven?).
    # Each move points from its board to the next; unmatched arrows cost a board digit.
    # With `position`, returns a code reaching it or "". stop() ends early.
    code = "".join(code.split())
    goal: Game = from_moves(code) if position is None else position
    # marks to place, bit per square
    left: list[int] = [sum(goal.marks[p][b] << 9 * b for b in range(9)) for p in (0, 1)]
    total: int = bin(left[0]).count("1") + bin(left[1]).count("1")
    placed: list[list[int]] = [[0] * 9, [0] * 9]
    won: list[int] = [0, 0]
    closed: int = 0
    moves: list[Move] = []
    # spare[v * 2 + p]: p's moves from v minus opponent's into it
    spare: list[int] = [0] * 18
    for p in (0, 1):
        for square in range(81):
            if left[p] >> square & 1:
                spare[square // 9 * 2 + p] += 1
                spare[square % 9 * 2 + 1 - p] -= 1
    short: int = sum(n for n in spare if n > 0)     # arrows with nothing to follow

    if sg.fast_shorten:     # C version, much faster
        found, proven = sg.fast_shorten(goal.marks, -1 if goal.target is None else goal.target,
                                        len(code) - total if position is None else total, seconds, stop)
        return (code if found is None else sg.encode(Game(), found)), proven

    failed: dict[tuple[int, int, int], int] = {}    # position -> failed budget
    rng: random.Random = random.Random(1)
    deadline: float = time.monotonic() + seconds
    cap: int = 0            # node limit
    shuffle: bool = False

    def search(player: int, target: int, budget: int) -> bool:
        # Place the rest with <= `budget` board digits; target -1 = any.
        nonlocal closed, short, cap, deadline
        if len(moves) == total:
            return target == (-1 if goal.target is None else goal.target)
        need: int = short
        if target < 0:
            need = short or 1
        elif spare[target * 2 + player] > 0:
            need -= 1
        if need > budget:
            return False
        key: tuple[int, int, int] = (left[0], left[1], target)
        if failed.get(key, -1) >= budget:
            return False
        cap -= 1
        if not cap & 255 and stop():
            deadline = 0.0              # counts as out of time from now on
            raise Stop
        if cap < 0 or not cap & 255 and time.monotonic() > deadline:
            raise Stop

        other: int = 1 - player
        rest: int = budget - (target < 0)
        mine: int = left[player]
        options: list[tuple[float, int, int]] = []
        for b in (range(9) if target < 0 else (target,)):
            cells: int = mine >> 9 * b & FULL
            if closed >> b & 1 or not cells:
                continue
            for c in sg.BITS[cells]:
                marks: int = placed[player][b] | 1 << c
                wins: bool = WINS[marks]
                if wins:
                    # board can't close early
                    if (mine ^ 1 << (b * 9 + c)) >> 9 * b & FULL or left[other] >> 9 * b & FULL:
                        continue
                    if WINS[won[player] | 1 << b] and len(moves) + 1 < total:
                        continue        # the game would end too early
                shut: bool = bool(closed >> c & 1) or c == b and (wins or marks | placed[other][b] == FULL)
                # fewest unmatched first
                rank: float = ((spare[c * 2 + other] >= 0) - (spare[b * 2 + player] > 0)
                               + (shut or spare[c * 2 + other] < 0) * 0.5)
                if shuffle:
                    rank += rng.random() * 1.5
                options.append((rank, b, c))
        options.sort()

        for _, b, c in options:
            bit: int = 1 << c
            square: int = 1 << (b * 9 + c)
            out: int = b * 2 + player
            into: int = c * 2 + other
            old_short: int = short
            old_closed: int = closed
            old_won: int = won[player]
            short -= spare[out] > 0
            spare[out] -= 1
            short += spare[into] >= 0
            spare[into] += 1
            left[player] ^= square
            placed[player][b] |= bit
            if WINS[placed[player][b]]:
                won[player] |= 1 << b
                closed |= 1 << b
            elif placed[0][b] | placed[1][b] == FULL:
                closed |= 1 << b
            moves.append((b, c))
            found: bool = False
            try:
                found = search(other, -1 if closed >> c & 1 else c, rest)
            finally:
                if not found:
                    moves.pop()
                placed[player][b] ^= bit
                left[player] ^= square
                spare[into] -= 1
                spare[out] += 1
                short, closed, won[player] = old_short, old_closed, old_won
            if found:
                return True
        if len(failed) >= MAX_FAILED:
            failed.clear()
        failed[key] = budget
        return False

    # current digits, or any
    limit: int = len(code) - total if position is None else total + 1
    budget: int = max(short, 1) if total else 0     # no code can use fewer than this
    attempt: float = 2000
    # Allow one more digit each round, so the first found is shortest.
    # Retry with longer, shuffled attempts.
    while budget < limit:
        cap = int(attempt)
        try:
            if search(0, -1, budget):
                return sg.encode(Game(), moves), True
        except Stop:
            if time.monotonic() > deadline:
                return code, False
            attempt *= 1.3
            shuffle = True
            continue
        budget += 1
        attempt, shuffle = 2000, False
    return code, True           # nothing shorter exists


def try_shorten(job: tuple[str, float]) -> tuple[str, bool, str]:
    # Worker: (code, proven, error).
    try:
        return *shorten(*job), ""
    except ValueError as error:
        return job[0], False, str(error)


def shorten_records(seconds: float) -> None:
    # Shorten all saved codes.
    if not os.path.exists(RECORDS):
        print("There is no records.txt yet.")
        return
    records: dict[int, list[str]] = load_records()
    rows: list[list[str]] = [records[n] for n in sorted(records, reverse=True)]     # most open first
    print("Press Q to stop. Codes already shortened are kept.", flush=True)
    # one per core
    with multiprocessing.Pool() as pool, keyboard() as pressed:
        results = pool.imap(try_shorten, [(row[2], seconds) for row in rows])
        for row in rows:
            answer: tuple[str, bool, str] | None = None
            while answer is None and not pressed():
                try:
                    answer = results.next(timeout=0.1)
                except multiprocessing.TimeoutError:
                    pass
            if answer is None:
                print("Stopped.")
                break
            best, proven, problem = answer
            if problem:
                print(f"{row[0]} open: left as it is, {problem}")
                continue
            note: str = "" if proven else ", ran out of time"
            print(f"{row[0]} open: {len(row[2])} -> {len(best)} characters{note}", flush=True)
            row[2] = best
    write_records(records)


def shorten_main() -> None:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description="Shorten a position's digit code.")
    parser.add_argument("code", nargs="?", help="digit code of the position (none: shorten all the records)")
    parser.add_argument("--records", action="store_true", help="shorten the codes in records.txt")
    parser.add_argument("--time", type=float,
                        help="seconds to search each code (default: no limit for a CODE, 60 for the records)")
    args: argparse.Namespace = parser.parse_args()
    if args.records and args.code is not None:
        parser.error("give either a CODE or --records, not both")
    if args.code is None:
        shorten_records(60.0 if args.time is None else args.time)
        return
    limit: str = "with no time limit" if args.time is None else f"for up to {args.time:g} s"
    print(f"Searching {limit}. Press Q to stop and see the best so far.", flush=True)
    try:
        with keyboard() as pressed:
            best, proven = shorten(args.code, float("inf") if args.time is None else args.time, stop=pressed)
    except ValueError as error:
        parser.error(str(error))
    except KeyboardInterrupt:      # Python search has no partial result
        print("Stopped before anything shorter was found.")
        return
    saved: int = len("".join(args.code.split())) - len(best)
    print(best)
    print(f"{len(best)} characters, {saved} saved." + (" This is the shortest possible." if proven else " The search was stopped, so a shorter one may exist."))


def main() -> None:
    if "--shorten" in sys.argv:
        sys.argv.remove("--shorten")
        shorten_main()
        return
    parser = argparse.ArgumentParser(description="Solve the saved records again. With no numbers, all of them.")
    parser.add_argument("numbers", nargs="*", help="optional: only these open squares, e.g. 30 or 9-20")
    parser.add_argument("--back", action="store_true", help="look for harder records instead")
    parser.add_argument("--fill", action="store_true", help="improve outliers by removing X's and O's")
    parser.add_argument("--tries", type=int, default=20, help="positions to solve for each outlier (with --fill)")
    parser.add_argument("--time", type=float, default=60, help="seconds to spend on each outlier (with --fill)")
    parser.add_argument("--cores", type=int, default=1, help="records to solve at once (plain retest only)")
    args = parser.parse_args()
    try:
        chosen: list[int] | None = parse_order(",".join(args.numbers)) if args.numbers else None
    except ValueError:
        parser.error("give numbers or ranges from 1 to 81, e.g. 9-20 30")
    if args.fill:
        fill_outliers(chosen, args.tries, args.time)
    elif args.back:
        search_back(chosen)
    else:
        retest(chosen, max(1, args.cores))


if __name__ == "__main__":
    main()
