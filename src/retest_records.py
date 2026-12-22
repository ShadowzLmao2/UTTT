# Solves every position in hardest_positions_records.txt again and compares the times.
# Each record is rewritten as soon as it is solved, with the new time (even if it
# is shorter) and the new score (positions searched, the same on every device).
#
#     python retest_records.py             retest every record (press Q or Ctrl+C to stop)
#     python retest_records.py 25 27 30    only these numbers of open squares
import sys
sys.dont_write_bytecode = True  # no __pycache__ folders

import time
from collections.abc import Callable

import solve_game as sg
from hardest_positions import keyboard, load_records, measure, moves_of, share_done, timing, write_records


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
    # Call with no argument for every record, or a list of open-square counts.
    records: dict[int, list[str]] = load_records()
    numbers: list[int] = sorted(n for n in records if not only or n in only)
    for missing in sorted(set(only or []) - set(records)):
        print(f"No record for {missing} open squares.")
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


if __name__ == "__main__":
    try:
        retest_records([int(text) for text in sys.argv[1:]])
    except ValueError:
        print("Give numbers of open squares, e.g. python retest_records.py 25 30")
