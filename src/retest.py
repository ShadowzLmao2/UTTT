# Solves every position in hardest_pos_records.txt again and compares the times.
# Each record is rewritten as soon as it is solved, with the new time (even if it
# is shorter) and the new score (estimated solve time, the same on every device).
#
#     python retest.py                     retest every record (press Q or Ctrl+C to stop)
#     python retest.py 25 27 30    only these numbers of open squares
#     python retest.py 9-20        every record from 9 to 20
#     python retest.py 40-30       a range backwards
#     python retest.py 9-20 30,35  ranges and numbers together
#     python retest.py --back      look for harder records, see below (ranges work too)
#
# --back goes through the records from the fewest open squares up. Where one has a
# longer time than the next record (which has more open squares), it takes back
# one move in every possible way and solves each result.
# Any that beats the record for its own number of open squares is saved.
#     python retest.py --fill      improve outliers, see below (ranges work too)
#     python retest.py --fill --time 300    move on after 300 s on each (default: no limit)
#     python retest.py --fill --cores 6     use 6 CPU cores
#     python retest.py --fill --tries 50    try up to 50 positions made by removing marks
#
# --fill finds outliers: a record with a lower score than one with fewer open
# squares, or a number with no record. For each, it takes a harder record from
# above (fewer open squares, the nearest first) and removes X's and O's until the
# number of open squares matches. One is removed if the record is one number up.
# If none of those is hard enough, it tries every position 1 move away from the
# record, then every one 2 moves away (that second part can take days).
import sys
sys.dont_write_bytecode = True  # no __pycache__ folders

import argparse
import json
import os
import itertools
import math
import multiprocessing
import signal
from collections import deque
from multiprocessing.pool import Pool
import random
import time
from collections.abc import Callable, Iterator

import solve_game as sg
from analyze import from_moves
from game import FULL, WINS, Game
from hardest_pos import (factor, reset_work, work, keyboard, load_records, measure, moves_of, parse_order, repeat_key,
                         save_record, share_done, timing, write_records)


class Quit(Exception):
    pass

ALL_CORES: int = min(os.cpu_count() or 1, 61)     # Windows allows no more than 61 workers
FILL_PROGRESS: str = os.path.join(os.path.dirname(os.path.abspath(__file__)), "retest_fill_progress.json")


def show_bar(text: str) -> None:
    # Draw over the bottom line. An empty text clears it. Skipped if the output
    # is going to a file, where redrawing would leave a mess.
    if sys.stdout.isatty():
        print(f"\r{text:<70}" + ("" if text else "\r"), end="", flush=True)


def bar(at: int, count: int, number: int, done: float, question: str, seconds: float) -> str:
    # Records finished, then how far the current solve is through its moves.
    filled: int = int(done * 20)
    return (f"record {at}/{count} ({number} open) [{'#' * filled}{'-' * (20 - filled)}]"
            f" {done:4.0%} {question:<5} {seconds:.0f} s")


def stop_on_q(pressed: Callable[[], bool], current: list) -> Callable[[], None]:
    # A stand-in for the solver's check_in(), which search() calls now and then,
    # so Q works and the progress bar moves in the middle of a solve.
    # `current` is [which record, how many records, open squares, start time].
    plain: Callable[[], None] = sg.check_in
    checked: float = 0.0

    def check_in() -> None:
        nonlocal checked
        plain()
        if time.monotonic() - checked >= 0.1:     # looking too often would slow the solve
            checked = time.monotonic()
            if pressed():
                raise Quit
            seconds: float = time.monotonic() - current[3]
            if seconds >= 0.5:      # quick solves don't need a bar
                done, question = share_done()
                show_bar(bar(current[0], current[1], current[2], done, "win?" if question == 1 else "draw?", seconds))

    return check_in


def retest_records(only: list[int] | None = None) -> None:
    # Call with no argument for every record, or a list or range() of open-square
    # counts, which are retested in the order given.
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
    print("open    saved s      now s   difference   change         score", flush=True)
    plain_check_in: Callable[[], None] = sg.check_in
    saved_total: float = 0.0
    now_total: float = 0.0
    try:
        with keyboard() as pressed:
            current: list = [0, len(numbers), 0, 0.0]
            sg.check_in = stop_on_q(pressed, current)
            for at, number in enumerate(numbers, 1):
                if pressed():
                    raise Quit
                saved: float = float(records[number][1])
                current[:] = [at, len(numbers), number, time.monotonic()]
                try:
                    seconds: float
                    score: int
                    _, seconds, score = measure(moves_of(records[number][2]))
                    show_bar("")
                except ValueError as error:
                    print(f"{number:>4}  bad code: {error}")
                    continue
                saved_total += saved
                now_total += seconds
                change: str = f"{(seconds - saved) / saved:+.0%}" if saved else "n/a"
                print(f"{number:>4}  {timing(saved):>9}  {timing(seconds):>9}  {seconds - saved:>+11.3f}  {change:>7}  {score:>12,}", flush=True)
                # reload first, in case a search saved a new record meanwhile
                latest: dict[int, list[str]] = load_records()
                row: list[str] = latest[number]
                if row[2] == records[number][2]:
                    latest[number] = [row[0], timing(seconds), row[2], str(score)]
                    write_records(latest)
    except (Quit, KeyboardInterrupt):
        show_bar("")
        print("\nStopped early.")
    finally:
        sg.check_in = plain_check_in

    if saved_total:
        print(f" all  {saved_total:>9.3f}  {now_total:>9.3f}  {now_total - saved_total:>+11.3f}"
              f"  {(now_total - saved_total) / saved_total:>+7.0%}")


def legal_order(goal: Game, limit: int = 3_000, restarts: int = 12) -> str:
    # A code for any legal game that reaches `goal`, or "" if none is found.
    # Much quicker than shorten(), which goes on looking for the shortest one.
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

    def stuck(target: int | None) -> bool:
        # Each move still to make needs the opponent to send its player to that
        # board first, or to give a free choice. True if there aren't enough.
        for q in (0, 1):
            short: int = 0
            free: int = int(target is None and len(moves) % 2 == q)
            sent: list[int] = [0] * 9
            for b in range(9):
                rest: int = left(1 - q, b)
                for c in range(9):
                    if rest >> c & 1:
                        sent[c] += 1
            if target is not None and len(moves) % 2 == q:
                sent[target] += 1
            for b in range(9):
                need: int = bin(left(q, b)).count("1")
                short += max(0, need - sent[b])
                if goal.closed >> b & 1:
                    free += sent[b]     # once it closes, sending there is a free choice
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
                # a board can't close while it still needs marks, the game must
                # not end early, and whoever is sent to a board needs a mark there
                fine: bool = not (shut and (left(0, b) or left(1, b)))
                if fine and after is not None and len(moves) + 1 < total:
                    fine = bool(left(1 - p, after))
                if fine and WINS[placed[p][b]]:
                    won: int = sum(1 << n for n in range(9) if WINS[placed[p][n]])
                    fine = not WINS[won]
                if fine:        # go first where the opponent has the most to place
                    room: int = 99 if after is None else bin(left(1 - p, after)).count("1")
                    options.append((room, b, c))
                placed[p][b] ^= 1 << c
        # after the first attempt, mix the order up to get out of dead ends
        rng.shuffle(options)
        options.sort(key=lambda option: option[0] + rng.random() * spread, reverse=True)
        for _, b, c in options:
            placed[p][b] |= 1 << c
            moves.append((b, c))
            if extend(None if closed(c) else c):
                return True
            moves.pop()
            placed[p][b] ^= 1 << c
        failed.add(state)
        return False

    for attempt in range(restarts):
        spread: float = 0.0 if attempt == 0 else float(attempt % 4 + 1)
        tried = 0
        moves.clear()
        failed.clear()
        placed[:] = [[0] * 9, [0] * 9]
        if extend(None):
            return sg.encode(Game(), moves)
        if tried <= limit:
            break       # searched everything: no game reaches it
    return ""


def moves_back(game: Game) -> list[Game]:
    # Every position that could have been one move before `game`. The move taken
    # back belongs to the player who just moved, and must have sent the opponent
    # where they are now. Whether each can really happen is checked afterwards.
    mover: int = 1 - game.player
    found: list[Game] = []
    for b in range(9):
        for c in range(9):
            if not game.marks[mover][b] >> c & 1:
                continue
            left: int = game.marks[mover][b] ^ 1 << c
            if WINS[left]:
                continue        # the board was already won, so this was not the last move
            if game.target != (None if game.closed >> c & 1 else c):
                continue        # that move would have sent the opponent elsewhere
            for target in (b, None):        # forced to this board, or free to choose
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
                if before.is_legal(b, c):   # it must be possible to play the move again
                    found.append(before)
    return found


def search_back(only: list[int] | None = None) -> None:
    # Call with no argument to go through every record.
    plain_check_in: Callable[[], None] = sg.check_in
    print("Press Q to stop.", flush=True)
    saved: int = 0
    try:
        with keyboard() as pressed:
            current: list = [0, 0, 0, 0.0]
            check_in: Callable[[], None] = stop_on_q(pressed, current)
            number: int = 0
            while True:
                # read again each time, so a record saved just now is used next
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
                    print(f"  {opened:>2} open  {timing(seconds):>9} s  score {score:>13,}{longer}"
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
    # Also returns the highest score among records with fewer open squares.
    above: int = max((int(row[3]) for n, row in records.items() if n < number and len(row) > 3), default=0)
    held: list[str] | None = records.get(number)
    return above > 0 and (not held or len(held) < 4 or int(held[3]) < above), above


def removals(source: Game, number: int) -> Iterator[Game]:
    # Positions with `number` open squares, made by removing marks from `source`.
    gap: int = number - sg.playable_empties(source)
    marks: list[tuple[int, int, int]] = [(p, b, c) for p in (0, 1) for b in range(9) for c in range(9)
                                         if source.marks[p][b] >> c & 1]
    if gap < 1 or gap > len(marks):
        return
    rng: random.Random = random.Random(number)
    if gap == 1:
        choices: list = [(mark,) for mark in marks]
        rng.shuffle(choices)
    else:       # too many to list, so pick at random
        choices = [rng.sample(marks, gap) for _ in range(2000)]
    changed: list[Game] = []
    for removed in choices:
        game: Game = Game()
        game.marks = [list(source.marks[0]), list(source.marks[1])]
        for p, b, c in removed:
            game.marks[p][b] &= ~(1 << c)
        difference: int = sum(bin(m).count("1") for m in game.marks[0]) - sum(bin(m).count("1") for m in game.marks[1])
        if difference not in (0, 1):
            continue            # X and O take turns, so these counts can't happen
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
    # first keep the board the player was sent to, then try the other choices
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


def fill_line(number: int, own: int, above: int, best: tuple[float, str] | None, solved: int) -> str:
    # The one line --fill prints for an outlier: its new record, if it got one.
    short: str = "" if own >= above else f"  (still below {above:,})"
    if best is None:
        return f"{number:>4}  no new record after {solved:,} tries{short}"
    return f"{number:>4} open  {timing(best[0]):>7} s  score {own:>13,}  {best[1]}{short}"


def load_fill() -> dict[str, dict]:
    # Where an unfinished --fill got to, by number of open squares.
    try:
        with open(FILL_PROGRESS) as file:
            return json.load(file)
    except (OSError, ValueError):
        return {}


def save_fill(progress: dict[str, dict]) -> None:
    if not progress:
        if os.path.exists(FILL_PROGRESS):
            os.remove(FILL_PROGRESS)
        return
    with open(FILL_PROGRESS + ".tmp", "w") as file:
        json.dump(progress, file)
    os.replace(FILL_PROGRESS + ".tmp", FILL_PROGRESS)


def changed_position(parent: Game, off: tuple, on: tuple, number: int) -> Game | None:
    # `parent` with the marks `off` (player, board, cell) moved to the squares
    # `on`, or None if that isn't a running game with `number` open squares.
    game: Game = Game()
    game.marks = [list(parent.marks[0]), list(parent.marks[1])]
    for (p, b, c), (to_board, to_cell) in zip(off, on):
        game.marks[p][b] &= ~(1 << c)
        game.marks[p][to_board] |= 1 << to_cell
    for board in range(9):
        lines: list[bool] = [WINS[game.marks[p][board]] for p in (0, 1)]
        if all(lines):
            return None
        for p in (0, 1):
            if lines[p]:
                game.won[p] |= 1 << board
        if any(lines) or game.marks[0][board] | game.marks[1][board] == FULL:
            game.closed |= 1 << board
    if WINS[game.won[0]] or WINS[game.won[1]] or sg.playable_empties(game) != number:
        return None
    game.player = parent.player
    return game


def neighbours(parent: Game, number: int, start: int) -> Iterator[tuple[int, int, int, Game | None]]:
    # Every position that differs from `parent` by 1 move, then by 2, always in
    # the same order, from the `start`th on: (place in the order, how many there
    # are, moves changed, position or None if that one is impossible).
    marks: list = [(p, b, c) for p in (0, 1) for b in range(9) for c in range(9) if parent.marks[p][b] >> c & 1]
    empty: list = [(b, c) for b in range(9) for c in range(9)
                   if not (parent.marks[0][b] | parent.marks[1][b]) >> c & 1]
    targets: list = sorted((None, *range(9)), key=lambda t: t != parent.target)     # usual one first
    total: int = 10 * (len(marks) * len(empty) + math.comb(len(marks), 2) * math.perm(len(empty), 2))
    index: int = 0
    for changes in (1, 2):
        for off in itertools.combinations(marks, changes):
            # two X's (or O's) swapping destinations would give the same position
            same: bool = changes == 2 and off[0][0] == off[1][0]
            for on in itertools.permutations(empty, changes):
                if index + 10 <= start:
                    index += 10
                    continue
                game: Game | None = None if same and on[0] > on[1] else changed_position(parent, off, on, number)
                for target in targets:
                    if index >= start:
                        made: Game | None = None
                        if game and (target is None or not game.closed >> target & 1):
                            made = Game()
                            made.marks, made.won = game.marks, game.won
                            made.closed, made.player, made.target = game.closed, game.player, target
                        yield index, total, changes, made
                    index += 1


def fill_bar(number: int, at: int, count: int, done: float, stage: str, solved: int, seconds: float = 0) -> str:
    # Which outlier, and how far through the current stage. Kept under 80
    # characters, as a line that wraps can't be redrawn.
    filled: int = int(done * 20)
    long: str = f"  {seconds:.0f} s" if seconds >= 1 else ""
    return (f"{number} open ({at}/{count}) [{'#' * filled}{'-' * (20 - filled)}] {done:4.0%} "
            f"{stage}  {solved:,} tried{long}")


def solver_key(game: Game) -> int:
    # The same for positions the solver can't tell apart: on a closed board only
    # the winner matters. Much quicker to work out than repeat_key().
    boards: tuple[int, ...] = tuple(
        1 << 18 | (game.won[0] >> b & 1) | (game.won[1] >> b & 1) << 1 if game.closed >> b & 1
        else game.marks[0][b] | game.marks[1][b] << 9 for b in range(9))
    return hash((boards, game.player, game.target))


worker_rate: float = 0.0    # set in each worker process


def start_worker(rate: float) -> None:
    global worker_rate
    worker_rate = rate
    signal.signal(signal.SIGINT, signal.SIG_IGN)    # only the main program handles Ctrl+C


def likely_score(position: Game) -> float:
    # The score measure() would give, without needing a game that reaches it.
    sg.table.clear()
    reset_work()
    sg.solve_now(position)
    return work() * worker_rate * 1e6


def score_batch(positions: list[Game]) -> tuple[list[float], float]:
    # For a worker: the scores, and how long they took.
    start: float = time.perf_counter()
    return [likely_score(position) for position in positions], time.perf_counter() - start


def fill_outliers(only: list[int] | None = None, tries: int = 20, limit: float = 0,
                  cores: int = ALL_CORES) -> None:
    # Stays on each outlier until it isn't one, or every position 1 or 2 moves
    # from its record has been tried. A limit above 0 moves on after that long.
    plain_check_in: Callable[[], None] = sg.check_in
    print("Press Q to stop.", flush=True)
    saved: int = 0
    pool: Pool | None = None
    progress: dict[str, dict] = load_fill()
    unfinished: tuple | None = None     # what to print if stopped partway through one
    try:
        with keyboard() as pressed:
            # what the bar says: number, which outlier, outliers, done, stage, tried
            status: list = [0, 0, 0, 0.0, "", 0]
            began_solve: float = 0.0
            checked: float = 0.0

            def draw() -> None:
                show_bar(fill_bar(*status, seconds=time.monotonic() - began_solve if began_solve else 0))

            def check_in() -> None:     # the solver calls this now and then
                nonlocal checked
                plain_check_in()
                if time.monotonic() - checked >= 0.2:
                    checked = time.monotonic()
                    if pressed():
                        raise Quit
                    if checked - began_solve >= 1:
                        draw()

            def watched(run: Callable):
                # Run a solve that Q can stop and that keeps the bar moving.
                nonlocal began_solve
                began_solve = time.monotonic()
                sg.check_in = check_in
                try:
                    return run()
                finally:
                    sg.check_in = plain_check_in
                    began_solve = 0.0

            global worker_rate
            worker_rate = factor()      # looked up once, as each look reads files
            pool = multiprocessing.Pool(cores, start_worker, (worker_rate,))
            print(f"Using {cores} CPU core{'s' if cores != 1 else ''}.", flush=True)

            start: dict[int, list[str]] = load_records()
            if not start:
                print("There are no records yet.")
                return
            numbers: list[int] = [n for n in range(min(start) + 1, max(start) + 1) if not only or n in only]
            outliers: int = sum(is_outlier(start, n)[0] for n in numbers)
            at: int = 0
            for number in numbers:
                records: dict[int, list[str]] = load_records()     # earlier fixes count
                outlier, above = is_outlier(records, number)
                if not outlier:
                    continue
                at += 1
                held: list[str] | None = records.get(number)
                own: int = int(held[3]) if held and len(held) > 3 else 0
                state: dict = progress.setdefault(str(number), {})
                for name, value in (("spent", 0.0), ("solved", 0), ("codes", []), ("best", None),
                                    ("parent", held[2] if held else ""), ("index", 0), ("done", False)):
                    state.setdefault(name, value)
                if state["done"] or 0 < limit <= state["spent"]:
                    show_bar("")
                    print(f"{number:>4}  already searched this round", flush=True)
                    continue
                best: tuple[float, str] | None = None
                if state["best"] and held and state["best"][1] == held[2]:
                    best = (state["best"][0], state["best"][1])
                solved: int = state["solved"]
                began: float = time.monotonic() - state["spent"]
                stored: float = 0.0
                shown: float = 0.0
                unfinished = (number, own, above, best, solved)
                status[:] = [number, at, max(at, outliers), 0.0, "removing", solved]
                draw()

                def keep(force: bool = False) -> None:
                    nonlocal stored, unfinished
                    state.update(spent=time.monotonic() - began, solved=solved, best=best)
                    unfinished = (number, own, above, best, solved)
                    if force or time.monotonic() - stored >= 2:
                        stored = time.monotonic()
                        save_fill(progress)

                def out_of_time() -> bool:
                    return 0 < limit <= time.monotonic() - began

                def attempt(position: Game, likely: float | None = None) -> None:     # keep it if it is harder
                    nonlocal own, best, solved
                    solved += 1
                    status[5] = solved
                    # Solve first: finding a game that reaches a position is far slower
                    # than solving it, so only do that for the ones that look harder.
                    if likely is None:
                        likely = float(watched(lambda: likely_score(position)) or 0.0)
                    if likely <= own:
                        return
                    draw()                  # finding a game for it can take a moment
                    code: str = legal_order(position)
                    if not code:
                        return              # no real game reaches it
                    _, seconds, score = watched(lambda: measure(moves_of(code)))
                    if score > own:
                        own, best = score, (seconds, code)
                        save_record(number, seconds, code, score)
                        keep(True)

                # first, positions made by removing marks from records with fewer open squares
                sources: list[int] = sorted((n for n, row in records.items()
                                             if n < number and len(row) > 3 and int(row[3]) > own), reverse=True)[:3]
                for source in sources:
                    for position in removals(from_moves(records[source][2]), number):
                        if pressed():
                            raise Quit
                        if own >= above or len(state["codes"]) >= tries or out_of_time():
                            break
                        key_text: str = str((repeat_key(position), position.target))
                        if key_text in state["codes"]:
                            continue
                        status[3] = min(1.0, len(state["codes"]) / max(1, tries))
                        draw()
                        attempt(position)
                        state["codes"].append(key_text)
                        keep(True)
                if not state["parent"] and best:
                    state["parent"] = best[1]

                # then everything 1 or 2 moves away, starting again from any better record.
                # The workers solve them; results are taken in order, so that the
                # saved place never skips one that is still being solved.
                seen: set[int] = set()
                while own < above and state["parent"] and not out_of_time():
                    if best and best[1] != state["parent"]:
                        state.update(parent=best[1], index=0)
                    parent_code: str = state["parent"]
                    parent: Game = from_moves(parent_code)
                    marked: int = sum(bin(m).count("1") for marks in parent.marks for m in marks)
                    used: int = sum(bin(parent.marks[0][b] | parent.marks[1][b]).count("1") for b in range(9))
                    one_move: int = max(1, 10 * marked * (81 - used))
                    source_of: Iterator = neighbours(parent, number, state["index"])
                    queue: deque = deque()      # (batch of (place in the order, position), its result)
                    batch: list[tuple[int, Game]] = []
                    size: int = 1               # positions per batch, grown while they are quick
                    total: int = 1
                    exhausted: bool = False
                    skipped: int = state["index"]       # everything before this needs no solving
                    while not out_of_time():
                        # keep every worker busy
                        looked: int = 0
                        while not exhausted and len(queue) < cores * 2 and looked < 4000:
                            item = next(source_of, None)
                            if item is None:
                                exhausted = True
                            else:
                                index, total, _, position = item
                                looked += 1
                                skipped = index + 1
                                if position:
                                    key: int = solver_key(position)
                                    if key not in seen:
                                        if len(seen) >= 2_000_000:
                                            seen.clear()
                                        seen.add(key)
                                        batch.append((index, position))
                            if batch and (len(batch) >= size or exhausted):
                                queue.append((batch, pool.apply_async(score_batch, ([p for _, p in batch],))))
                                batch = []
                        if pressed():
                            raise Quit
                        if not queue:
                            state["index"] = batch[0][0] if batch else skipped
                            if exhausted:
                                state["done"] = True        # nothing left to try
                                break
                        else:
                            queue[0][1].wait(0.2)
                        if time.monotonic() - shown >= 0.3:
                            shown = time.monotonic()
                            # how far through this stage: all 1-move changes, then all 2-move ones
                            place: int = state["index"]
                            second: bool = place >= one_move
                            status[3] = min(1.0, (place - one_move) / max(1, total - one_move) if second
                                            else place / one_move)
                            status[4] = "2 moves" if second else "1 move"
                            draw()
                            keep()
                        if queue and queue[0][1].ready():
                            done, result = queue.popleft()
                            scores, seconds = result.get()
                            # aim for batches of about a quarter of a second
                            size = max(1, min(128, round(len(done) * 0.25 / max(seconds, 0.001))))
                            for (index, position), likely in zip(done, scores):
                                attempt(position, likely)
                                state["index"] = index + 1      # only once it is fully dealt with
                                if best and best[1] != parent_code:
                                    break       # start again from the better one
                            if best and best[1] != parent_code:
                                break
                    if not (best and best[1] != parent_code):
                        break
                show_bar("")
                state["done"] = True
                keep(True)
                print(fill_line(number, own, above, best, solved), flush=True)
                saved += best is not None
                unfinished = None
            for name in [k for k in progress if not only or int(k) in only]:    # round finished
                progress.pop(name)
            save_fill(progress)
    except (Quit, KeyboardInterrupt):
        show_bar("")
        save_fill(progress)
        if unfinished:
            print(fill_line(*unfinished))
            saved += unfinished[3] is not None
        print("Stopped early. Run --fill again to carry on.")
    finally:
        sg.check_in = plain_check_in
        if pool:
            pool.terminate()
            pool.join()
    print(f"{saved} new record{'' if saved == 1 else 's'}.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Solve the saved records again. With no numbers, all of them.")
    parser.add_argument("numbers", nargs="*", help="optional: only these open squares, e.g. 30 or 9-20")
    parser.add_argument("--back", action="store_true", help="look for harder records instead")
    parser.add_argument("--fill", action="store_true", help="improve outliers by removing X's and O's")
    parser.add_argument("--tries", type=int, default=20, help="positions to solve for each outlier (with --fill)")
    parser.add_argument("--cores", type=int, default=ALL_CORES, help="CPU cores to use (with --fill, default all)")
    parser.add_argument("--time", type=float, default=0, help="move on from an outlier after this many seconds (with --fill, default never)")
    args = parser.parse_args()
    try:
        chosen: list[int] | None = parse_order(",".join(args.numbers)) if args.numbers else None
    except ValueError:
        parser.error("give numbers or ranges from 1 to 81, e.g. 9-20 30")
    if args.fill:
        fill_outliers(chosen, args.tries, args.time, max(1, args.cores))
    elif args.back:
        search_back(chosen)
    else:
        retest_records(chosen)


if __name__ == "__main__":
    main()
