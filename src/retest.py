# Solves every position in hardest_positions_records.txt again and compares the times.
# Each record is rewritten as soon as it is solved, with the new time (even if it
# is shorter) and the new score (positions searched, the same on every device).
#
#     python retest.py                     retest every record (press Q or Ctrl+C to stop)
#     python retest.py 25 27 30    only these numbers of open squares
#     python retest.py 9-20        every record from 9 to 20
#     python retest.py 40-30       a range backwards
#     python retest.py 9-20 30,35  ranges and numbers together
#     python retest.py --back      look for harder records, see below (ranges work too)
#
# --back goes through the records from the fewest open squares up. Where one has a
# higher score AND a longer time than the next record (which has more open
# squares), it takes back one move in every possible way and solves each result.
# Any that beats the record for its own number of open squares is saved.
import sys
sys.dont_write_bytecode = True  # no __pycache__ folders

import argparse
import time
from collections.abc import Callable

import solve_game as sg
from analyze import from_moves
from game import FULL, WINS, Game
from hardest_positions import (keyboard, load_records, measure, moves_of, parse_order, save_record,
                               share_done, timing, write_records)
from shorten import shorten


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

    print("open    saved s      now s   difference   change         score", flush=True)
    print("Press Q to stop.")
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


def search_back(only: list[int] | None = None, order_seconds: float = 10) -> None:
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
                if len(row) < 4 or len(after) < 4:
                    print(f"{number} or {following} open has no score yet, skipped. Retest them first.")
                    continue
                if not (int(row[3]) > int(after[3]) and float(row[1]) > float(after[1])):
                    continue
                print(f"{number} open ({timing(float(row[1]))} s, score {int(row[3]):,}) is harder than {following} open. "
                      "Taking back one move:", flush=True)
                positions: list[Game] = moves_back(from_moves(row[2]))
                tried: int = 0
                for at, position in enumerate(positions, 1):
                    if pressed():
                        raise Quit
                    code: str = shorten("", order_seconds, position)[0]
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


def main() -> None:
    parser = argparse.ArgumentParser(description="Solve the saved records again. With no numbers, all of them.")
    parser.add_argument("numbers", nargs="*", help="optional: only these open squares, e.g. 30 or 9-20")
    parser.add_argument("--back", action="store_true", help="look for harder records instead")
    args = parser.parse_args()
    try:
        chosen: list[int] | None = parse_order(",".join(args.numbers)) if args.numbers else None
    except ValueError:
        parser.error("give numbers or ranges from 1 to 81, e.g. 9-20 30")
    if args.back:
        search_back(chosen)
    else:
        retest_records(chosen)


if __name__ == "__main__":
    main()
