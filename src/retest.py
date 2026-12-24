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
#     python retest.py --fill --time 300    spend up to 300 s on each (default 60)
#     python retest.py --fill --tries 50    try up to 50 positions made by removing marks
#
#     python retest.py --fill --step 1.3    how far above the earlier ones a record must be
#
# --fill finds outliers: a record whose score is not at least --step times (default
# 1.5) the highest score among records with fewer open squares, or a number with
# no record. Scores usually grow about 1.6 times per open square. For each, it takes a harder record from
# above (fewer open squares, the nearest first) and removes X's and O's until the
# number of open squares matches. One is removed if the record is one number up.
# If none of those is hard enough, it changes the last moves of hard records.
import sys
sys.dont_write_bytecode = True  # no __pycache__ folders

import argparse
import itertools
import math
import random
import time
from collections.abc import Callable, Iterator

import solve_game as sg
from analyze import from_moves
from game import FULL, WINS, Game
from hardest_pos import (candidate, keyboard, load_records, measure, moves_of, parse_order, repeat_key,
                         save_record, share_done, timing, write_records)


class Quit(Exception):
    pass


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


STEP: float = 1.5       # a record should score this many times the ones with fewer open squares


def is_outlier(records: dict[int, list[str]], number: int, step: float = STEP) -> tuple[bool, int]:
    # Also returns the score this record needs: `step` times the highest score
    # among records with fewer open squares.
    above: int = max((int(row[3]) for n, row in records.items() if n < number and len(row) > 3), default=0)
    needed: int = math.ceil(above * step)
    held: list[str] | None = records.get(number)
    return above > 0 and (not held or len(held) < 4 or int(held[3]) < needed), needed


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


def fill_outliers(only: list[int] | None = None, tries: int = 20, limit: float = 60,
                  step: float = STEP) -> None:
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
                outlier, needed = is_outlier(records, number, step)
                if not outlier:
                    continue
                held: list[str] | None = records.get(number)
                own: int = int(held[3]) if held and len(held) > 3 else 0
                print(f"{number} open is an outlier: score {own:,}, but should reach {needed:,}", flush=True)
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
                            print(f"  from {source} open: {timing(seconds)} s  score {score:,}  NEW RECORD", flush=True)
                        if own >= needed or solved >= tries:
                            break
                    if own >= needed or solved >= tries:
                        break
                # Removing marks gives only a few positions. If none was enough, change
                # the last moves of hard records, as hardest_pos.py does.
                if own < needed:
                    records = load_records()
                    parents: list = [moves_of(records[n][2]) for n in [*sources, number] if n in records]
                    rng: random.Random = random.Random()
                    seen: set[tuple[int, ...]] = set()
                    began: float = time.monotonic()
                    shown: float = 0.0
                    misses: int = 0
                    while own < needed and time.monotonic() - began < limit and misses < 200_000:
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
                            print(f"  by changing moves: {timing(seconds)} s  score {score:,}  NEW RECORD", flush=True)
                        if time.monotonic() - shown >= 0.5:
                            shown = time.monotonic()
                            show_bar(f"{number} open: {solved:,} solved, {shown - began:.0f} of {limit:g} s")
                    show_bar("")
                print(f"  {'fixed' if own >= needed else 'still an outlier'} after solving {solved:,}", flush=True)
    except (Quit, KeyboardInterrupt):
        show_bar("")
        print("\nStopped early.")
    finally:
        sg.check_in = plain_check_in
    print(f"{saved} new record{'' if saved == 1 else 's'}.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Solve the saved records again. With no numbers, all of them.")
    parser.add_argument("numbers", nargs="*", help="optional: only these open squares, e.g. 30 or 9-20")
    parser.add_argument("--back", action="store_true", help="look for harder records instead")
    parser.add_argument("--fill", action="store_true", help="improve outliers by removing X's and O's")
    parser.add_argument("--tries", type=int, default=20, help="positions to solve for each outlier (with --fill)")
    parser.add_argument("--time", type=float, default=60, help="seconds to spend on each outlier (with --fill)")
    parser.add_argument("--step", type=float, default=STEP,
                        help=f"times the earlier records' score an outlier must reach (with --fill, default {STEP})")
    args = parser.parse_args()
    try:
        chosen: list[int] | None = parse_order(",".join(args.numbers)) if args.numbers else None
    except ValueError:
        parser.error("give numbers or ranges from 1 to 81, e.g. 9-20 30")
    if args.fill:
        fill_outliers(chosen, args.tries, args.time, args.step)
    elif args.back:
        search_back(chosen)
    else:
        retest_records(chosen)


if __name__ == "__main__":
    main()
