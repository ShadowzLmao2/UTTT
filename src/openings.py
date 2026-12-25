# Rates openings: every position up to 5 moves from the start.
#
#     python openings.py                      5 moves, searching 12 moves past them
#     python openings.py --depth 14           search deeper (slower, better ratings)
#     python openings.py --moves 3            shorter openings (much quicker)
#     python openings.py --cores 4            how many CPU cores to use
#
# The positions after the last opening move are searched by the AI. Each earlier
# position is rated by assuming both players then pick their best move. Mirrored
# and rotated openings are only done once. Press Q to stop: finished searches are
# kept in openings_search.txt, and the next run carries on from there.
# The ratings are written to openings.txt.
#
# An opening where one side is certain to lose is written to openings_losses.txt
# as soon as it is found, and is never searched again, at any depth.
import argparse
import multiprocessing
import os
import signal
import sys
import time

sys.dont_write_bytecode = True  # no __pycache__ folders

import solve_game as sg
from analyze import from_moves
from game import Game
from hardest_pos import keyboard
from lookahead import NEAR, moves_in, value_of
from parallel import DEFAULT_CORES

HERE: str = os.path.dirname(os.path.abspath(__file__))
SEARCHES: str = os.path.join(HERE, "openings_search.txt")   # one line per finished search
RATINGS: str = os.path.join(HERE, "openings.txt")
LOSSES: str = os.path.join(HERE, "openings_losses.txt")     # one line per certain result

Move = tuple[int, int]


def key_of(game: Game) -> tuple:
    # The same for a position and all its mirrored and rotated copies.
    copies: list[tuple] = []
    for perm, image in zip(sg.SYMMETRIES, sg.IMAGES):
        marks: list[int] = [0] * 18
        for p in (0, 1):
            for b in range(9):
                marks[p * 9 + perm[b]] = image[game.marks[p][b]]
        copies.append((tuple(marks), -1 if game.target is None else perm[game.target]))
    return min(copies)


def build(length: int) -> tuple[list[dict[tuple, str]], dict[tuple, list[tuple]]]:
    # levels[n] holds each different position after n moves, with a code for it;
    # replies[key] lists the positions one move later.
    levels: list[dict[tuple, str]] = [{key_of(Game()): ""}]
    replies: dict[tuple, list[tuple]] = {}
    for _ in range(length):
        level: dict[tuple, str] = {}
        for key, code in levels[-1].items():
            game: Game = from_moves(code) if code else Game()
            found: dict[tuple, None] = {}
            for move in moves_in(game):
                game.play(*move)
                child: tuple = key_of(game)
                if child not in level:
                    level[child] = sg.encode(Game(), [*moves_of(code), move])
                found[child] = None
                game.undo()
            replies[key] = list(found)
        levels.append(level)
    return levels, replies


def moves_of(code: str) -> list[Move]:
    # The moves in a code.
    moves: list[Move] = []
    game: Game = Game()
    digits: list[int] = [int(d) - 1 for d in code]
    at: int = 0
    while at < len(digits):
        board: int | None = game.target
        if board is None:
            board, at = digits[at], at + 1
        move: Move = (board, digits[at])
        game.play(*move)
        moves.append(move)
        at += 1
    return moves


def continue_with(code: str, child: tuple) -> str:
    # `code` with the move added that reaches `child` (or a mirror image of it).
    game: Game = from_moves(code) if code else Game()
    for move in moves_in(game):
        game.play(*move)
        found: bool = key_of(game) == child
        game.undo()
        if found:
            return sg.encode(Game(), [*moves_of(code), move])
    return code


def start_worker() -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)    # only the main program handles Ctrl+C


def search(job: tuple[str, int]) -> tuple[str, int]:
    # The rating for the player to move, looking `depth` moves ahead.
    code, depth = job
    game: Game = from_moves(code)
    return code, value_of(game, depth, game.player, 0, {})


def load(depth: int) -> dict[str, int]:
    # Finished searches at this depth.
    done: dict[str, int] = {}
    if os.path.exists(SEARCHES):
        with open(SEARCHES) as file:
            for line in file:
                parts: list[str] = line.split()
                if len(parts) == 3 and parts[0] == str(depth):
                    try:
                        done[parts[1]] = int(parts[2])
                    except ValueError:
                        pass    # a line that was cut off
    return done


class Losses:
    # The openings whose result is certain, kept in LOSSES.

    def __init__(self, levels: list[dict[tuple, str]], replies: dict[tuple, list[tuple]]) -> None:
        self.replies: dict[tuple, list[tuple]] = replies
        self.codes: dict[tuple, str] = {key: code for level in levels for key, code in level.items()}
        self.parents: dict[tuple, list[tuple]] = {}
        for parent, children in replies.items():
            for child in children:
                self.parents.setdefault(child, []).append(parent)
        self.values: dict[tuple, int] = {}      # certain ratings, for the player to move
        self.added: int = 0
        if os.path.exists(LOSSES):
            with open(LOSSES) as file:
                for line in file:
                    parts: list[str] = line.split()
                    try:        # code, loser, rating
                        self.values[key_of(from_moves(parts[0]))] = int(parts[2])
                    except (IndexError, ValueError):
                        pass    # the heading, or a line that was cut off

    def add(self, key: tuple, value: int) -> None:
        # Note a certain result, then any shorter opening that it decides.
        if key in self.values or -NEAR <= value <= NEAR:
            return
        self.values[key] = value
        code: str = self.codes[key]
        if code:
            moves: int = len(moves_of(code))
            # positive: the player to move wins, so whoever moved last has lost
            loser: str = "XO"[(moves - 1 if value > 0 else moves) % 2]
            new: bool = not os.path.exists(LOSSES)
            with open(LOSSES, "a") as file:
                if new:
                    file.write("code      loser  rating\n")
                file.write(f"{code:<9} {loser:<6} {value}\n")
            self.added += 1
            print(f"\r{code}: {loser} loses" + " " * 30)
        for parent in self.parents.get(key, []):
            if value < -NEAR:       # one reply that wins is enough
                self.add(parent, -value - 1)
            elif all(self.values.get(child, 0) > NEAR for child in self.replies[parent]):
                self.add(parent, 1 - min(self.values[child] for child in self.replies[parent]))     # every reply loses


def rate(levels: list[dict[tuple, str]], replies: dict[tuple, list[tuple]], done: dict[str, int],
         certain: dict[tuple, int]) -> dict[tuple, int]:
    # Rating for the player to move, wherever everything after it has been searched.
    values: dict[tuple, int] = {key: done[code] for key, code in levels[-1].items() if code in done}
    values.update({key: certain[key] for key in levels[-1] if key in certain})
    for level in reversed(levels[:-1]):
        for key in level:
            children: list[tuple] = replies[key]
            if key in certain:
                values[key] = certain[key]
            elif all(child in values for child in children):
                value: int = max(-values[child] for child in children)
                # a certain win or loss is one move further away from here
                values[key] = value - 1 if value > NEAR else value + 1 if value < -NEAR else value
    return values


def shown(value: int) -> str:
    return "win" if value > NEAR else "loss" if value < -NEAR else f"{value / 100:+.2f}"


def write_ratings(levels: list[dict[tuple, str]], replies: dict[tuple, list[tuple]],
                  values: dict[tuple, int], depth: int) -> None:
    with open(RATINGS, "w") as file:
        file.write(f"Ratings are for the player who made the last move (higher is better), searching {depth} moves\n"
                   "past the longest openings. A code is one digit per move, as in the README.\n")
        for length in range(1, len(levels)):
            rows: list[tuple[int, str, str]] = []
            for key, code in levels[length].items():
                if key in values:
                    children: list[tuple] = [c for c in replies.get(key, []) if c in values]
                    best: str = ""
                    if children:    # the reply that is worst for the player who just moved
                        best = continue_with(code, min(children, key=values.__getitem__))
                    rows.append((-values[key], code, best))
            rows.sort(key=lambda row: (-row[0], row[1]))
            file.write(f"\n{length} move{'s' if length > 1 else ''}: {len(rows)} of {len(levels[length])} rated\n")
            file.writelines(f"{shown(value):>7}  {code:<8}{'best reply gives ' + best if best else ''}\n"
                            for value, code, best in rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="Rate openings with the AI's search.")
    parser.add_argument("--moves", type=int, default=5, help="length of the openings (default 5)")
    parser.add_argument("--depth", type=int, default=12, help="moves to search past each opening (default 12)")
    parser.add_argument("--cores", type=int, default=DEFAULT_CORES, help="CPU cores to use")
    args = parser.parse_args()
    if not 1 <= args.moves <= 6 or not 1 <= args.depth <= 30 or args.cores < 1:
        parser.error("--moves must be 1-6, --depth 1-30 and --cores at least 1")
    if not sg.fast_lookahead:
        sys.exit("This needs the C solver. Run: python fast_solve.py")

    print("Listing openings...", flush=True)
    levels, replies = build(args.moves)
    done: dict[str, int] = load(args.depth)
    losses: Losses = Losses(levels, replies)
    keys: dict[str, tuple] = {code: key for key, code in levels[-1].items()}
    for code, value in done.items():    # searched on an earlier run
        if code in keys:
            losses.add(keys[code], value)
    jobs: list[tuple[str, int]] = [(code, args.depth) for code, key in keys.items()
                                   if code not in done and key not in losses.values]
    total: int = len(levels[-1])
    print(f"{total:,} different openings of {args.moves} moves, {total - len(jobs):,} already searched.")
    if jobs:
        print("Searching. Press Q to stop.", flush=True)
        start: float = time.monotonic()
        finished: int = 0
        shown_at: float = 0.0
        pool = multiprocessing.Pool(args.cores, start_worker)
        try:
            with keyboard() as pressed, open(SEARCHES, "a") as file:
                results = pool.imap_unordered(search, jobs)
                while finished < len(jobs) and not pressed():
                    try:
                        code, value = results.next(timeout=0.2)
                    except multiprocessing.TimeoutError:
                        pass
                    else:
                        done[code] = value
                        losses.add(keys[code], value)
                        file.write(f"{args.depth} {code} {value}\n")
                        file.flush()
                        finished += 1
                    if time.monotonic() - shown_at >= 1 or finished == len(jobs):
                        shown_at = time.monotonic()
                        left: float = (shown_at - start) / finished * (len(jobs) - finished) if finished else 0
                        print(f"\r{total - len(jobs) + finished:,}/{total:,}, about {left / 60:.0f} min left   ",
                              end="", flush=True)
                print()
        except KeyboardInterrupt:
            print("\nStopped.")
        finally:
            pool.terminate()
            pool.join()

    values: dict[tuple, int] = rate(levels, replies, done, losses.values)
    write_ratings(levels, replies, values, args.depth)
    print(f"Ratings saved in {os.path.basename(RATINGS)}.")
    print(f"{losses.added:,} new certain losses, listed in {os.path.basename(LOSSES)}."
          if losses.added else "No new certain losses.")
    first: list[tuple] = [key for key in levels[1] if key in values]
    if first:
        print("Best first moves:", ", ".join(f"{levels[1][k]} ({shown(-values[k])})"
                                             for k in sorted(first, key=values.__getitem__)[:5]))
        line: str = ""          # both sides picking their best move from the start
        key: tuple = key_of(Game())
        while key in replies and all(child in values for child in replies[key]):
            key = min(replies[key], key=values.__getitem__)
            line = continue_with(line, key)
        if line:
            print(f'Best line: {line}   (for config.py: ai_openings: list[str] = ["{line}"])')
    else:
        print("The shorter openings are rated once every search below them is done.")


if __name__ == "__main__":
    main()
