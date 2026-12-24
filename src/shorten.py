# Finds a shorter digit code for the same position.
#
#     python shorten.py CODE                no time limit; Q shows the best so far
#     python shorten.py                     shorten every code in hardest_pos_records.txt
#     python shorten.py CODE --time 120     stop after 120 s
# Shortening every record keeps a limit of 60 s per code (--time changes it).
#
# The marks on the board fix the number of moves. The only characters that can be
# saved are the extra board digits, written when a player may move anywhere.
# So this looks for another legal move order that has fewer of those.
import sys
sys.dont_write_bytecode = True  # no __pycache__ folders
import argparse
import multiprocessing
import os
import random
import time
from collections.abc import Callable

import solve_game as sg
from analyze import from_moves
from game import Game, Move, WINS, FULL
from hardest_pos import RECORDS, keyboard, load_records, write_records


MAX_FAILED: int = 2_000_000     # remembered dead ends before they are dropped


class Stop(Exception):
    pass


def shorten(code: str, seconds: float = 60, position: Game | None = None,
            stop: Callable[[], bool] = lambda: False) -> tuple[str, bool]:
    # The shortest code found, and whether it is proven to be the shortest.
    #
    # Think of a move as an arrow from the board it is on to the board it sends
    # the opponent to. An X arrow into a board should be followed by an O arrow
    # out of it (and the other way round). Every arrow with nothing to follow
    # costs a board digit, which shows early that a move order cannot work.
    # Or give a `position` instead of a code: the result is then a code that
    # reaches it, or "" if none was found. The search ends early once stop() is true.
    code = "".join(code.split())
    goal: Game = from_moves(code) if position is None else position
    # marks still to place for X and O, one bit per square (board * 9 + cell)
    left: list[int] = [sum(goal.marks[p][b] << 9 * b for b in range(9)) for p in (0, 1)]
    total: int = bin(left[0]).count("1") + bin(left[1]).count("1")
    placed: list[list[int]] = [[0] * 9, [0] * 9]
    won: list[int] = [0, 0]
    closed: int = 0
    moves: list[Move] = []
    # spare[v * 2 + p]: p's arrows out of board v, minus the other player's arrows into it
    spare: list[int] = [0] * 18
    for p in (0, 1):
        for square in range(81):
            if left[p] >> square & 1:
                spare[square // 9 * 2 + p] += 1
                spare[square % 9 * 2 + 1 - p] -= 1
    short: int = sum(n for n in spare if n > 0)     # arrows with nothing to follow

    if sg.fast_shorten:     # the same search in C, much quicker
        found, proven = sg.fast_shorten(goal.marks, -1 if goal.target is None else goal.target,
                                        len(code) - total if position is None else total, seconds, stop)
        return (code if found is None else sg.encode(Game(), found)), proven

    failed: dict[tuple[int, int, int], int] = {}    # position -> budget that was not enough
    rng: random.Random = random.Random(1)
    deadline: float = time.monotonic() + seconds
    cap: int = 0            # positions this attempt may still visit
    shuffle: bool = False

    def search(player: int, target: int, budget: int) -> bool:
        # Place the remaining marks using at most `budget` board digits.
        # `target` is the board that must be played in, or -1 for any.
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
                    # a board can't close while it still has marks to be placed
                    if (mine ^ 1 << (b * 9 + c)) >> 9 * b & FULL or left[other] >> 9 * b & FULL:
                        continue
                    if WINS[won[player] | 1 << b] and len(moves) + 1 < total:
                        continue        # the game would end too early
                shut: bool = bool(closed >> c & 1) or c == b and (wins or marks | placed[other][b] == FULL)
                # try moves first that leave the fewest arrows with nothing to follow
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

    # board digits in the code given, or any number of them for a position
    limit: int = len(code) - total if position is None else total + 1
    budget: int = max(short, 1) if total else 0     # no code can use fewer than this
    attempt: float = 2000
    # Bottom up: try the fewest board digits first and allow one more each time
    # that is ruled out, so the first code found is the shortest. Each budget gets
    # short attempts in varying orders, each longer than the last.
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
    return code, True           # every shorter length was ruled out


def try_shorten(job: tuple[str, float]) -> tuple[str, bool, str]:
    # shorten() for a worker: (code, proven, what was wrong with the code).
    try:
        return *shorten(*job), ""
    except ValueError as error:
        return job[0], False, str(error)


def shorten_records(seconds: float) -> None:
    # Shorten each saved code. The position stays the same, so the other columns do too.
    if not os.path.exists(RECORDS):
        print("There is no hardest_pos_records.txt yet.")
        return
    records: dict[int, list[str]] = load_records()
    rows: list[list[str]] = [records[n] for n in sorted(records, reverse=True)]     # most open first
    print("Press Q to stop. Codes already shortened are kept.", flush=True)
    # one code per core at a time; leaving the block stops the workers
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


def main() -> None:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description="Shorten a position's digit code.")
    parser.add_argument("code", nargs="?", help="digit code of the position (none: shorten all the records)")
    parser.add_argument("--records", action="store_true", help="shorten the codes in hardest_pos_records.txt")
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
    except KeyboardInterrupt:      # only the Python search, which has nothing to show until it ends
        print("Stopped before anything shorter was found.")
        return
    saved: int = len("".join(args.code.split())) - len(best)
    print(best)
    print(f"{len(best)} characters, {saved} saved." + (" This is the shortest possible." if proven else " The search was stopped, so a shorter one may exist."))


if __name__ == "__main__":
    main()
