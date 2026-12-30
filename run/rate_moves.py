# Rates every move a fixed depth ahead.
#
#     python rate_moves.py                  from the start, 10 ahead
#     python rate_moves.py CODE
#     python rate_moves.py CODE --depth 8   in turns
#
# Win/loss/draw only when certain; else an estimate (> 0 favours the mover). One per mirror set.
import os, sys
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core"))   # game and solver
import sys
import argparse
import config
import functools
import random
import time
from collections.abc import Callable

import solver as sg
from solve_position import from_moves
from game import FULL, LINES, Game, Move
from hardPos import repeat_key      # the same for mirrored positions
import multiprocessing
import os
import signal
from game import Game
from hardPos import keyboard
from solver import DEFAULT_CORES
from build_solver import TEXT

WIN: int = 1_000_000            # win, minus 1 per move
NEAR: int = WIN - 1000          # beyond: certain result
THINK_SECONDS: float = 0.3      # AI deepens until this slow
SOLVE_EMPTIES: int = 30         # try exact below this
SOLVE_SECONDS: float = 5        # for at most this long
VALUE: tuple[int, ...] = (3, 2, 3, 2, 4, 2, 3, 2, 3)    # corner, edge, centre values
Table = dict[tuple, tuple[int, int, int]]               # (low, high, best move index)


def moves_in(game: Game) -> list[Move]:
    boards: tuple[int, ...] = sg.BITS[FULL & ~game.closed] if game.target is None else (game.target,)
    return [(b, c) for b in boards for c in sg.BITS[FULL & ~(game.marks[0][b] | game.marks[1][b])]]


def evaluate(game: Game) -> int:
    # Heuristic for the mover, in hundredths.
    totals: list[int] = [0, 0]
    drawn: int = game.closed & ~(game.won[0] | game.won[1])
    for p in (0, 1):
        blocked: int = game.won[1 - p] | drawn
        for line in LINES:          # lines still possible
            if not line & blocked:
                totals[p] += (5, 60, 300, 0)[(line & game.won[p]).bit_count()]
        for b in sg.BITS[game.won[p]]:
            totals[p] += 40 * VALUE[b]
        for b in sg.BITS[FULL & ~game.closed]:
            threats: int = sg.COMPLETES[game.marks[p][b]] & ~game.marks[1 - p][b]
            totals[p] += VALUE[b] * (6 * threats.bit_count() + game.marks[p][b].bit_count())
    me: int = game.player
    return totals[me] - totals[1 - me] + (40 if game.target is None else 0)


def search(game: Game, depth: int, alpha: int, beta: int, leaf: Callable[[Game], int], table: Table) -> int:
    # Alpha-beta; `leaf` scores at depth 0.
    if game.winner is not None:
        return -WIN             # the player who just moved has won
    if game.closed == FULL:
        return 0
    if depth == 0:
        return leaf(game)
    key: tuple = (sg.position_key(game), depth)
    low, high, first = table.get(key, (-WIN, WIN, 0))
    if low >= beta or low == high:
        return low
    if high <= alpha:
        return high
    moves: list[Move] = moves_in(game)
    order: list[int] = list(range(len(moves)))
    order.insert(0, order.pop(first))       # the best move from last time
    best: int = -WIN - 1
    best_index: int = first
    floor: int = alpha
    for i in order:
        game.play(*moves[i])
        # +1 for the step off wins
        value: int = -search(game, depth - 1, -beta - (beta > NEAR) + (beta < -NEAR),
                             -floor - (floor > NEAR) + (floor < -NEAR), leaf, table)
        game.undo()
        value -= (value > NEAR) - (value < -NEAR)   # one move further away
        if value > best:
            best, best_index = value, i
        floor = max(floor, value)
        if floor >= beta:
            break
    if best <= alpha:
        table[key] = (low, best, best_index)
    elif best >= beta:
        table[key] = (best, high, best_index)
    else:
        table[key] = (best, best, best_index)
    return best


def can_end(game: Game, depth: int) -> bool:
    # False if the game can't end within `depth`.
    drawn: int = game.closed & ~(game.won[0] | game.won[1])
    to_close: int = 0
    needs: list[list[int]] = [[99] * 9, [99] * 9]     # marks needed per board
    for b in range(9):
        for p in (0, 1):
            if game.won[p] >> b & 1:
                needs[p][b] = 0
            elif not game.closed >> b & 1:
                needs[p][b] = min((3 - (line & game.marks[p][b]).bit_count()
                                   for line in LINES if not line & game.marks[1 - p][b]), default=99)
        if not game.closed >> b & 1:
            free: int = 9 - (game.marks[0][b] | game.marks[1][b]).bit_count()
            to_close += min(free, needs[0][b], needs[1][b])
    if to_close <= depth:
        return True
    for p in (0, 1):
        for line in LINES:
            if not line & (game.won[1 - p] | drawn):
                need: int = sum(needs[p][b] for b in sg.BITS[line])
                if 2 * need - (p == game.player) <= depth:      # they only get every other move
                    return True
    return False


def value_of(game: Game, depth: int, mover: int, unknown: int, table: Table) -> int:
    # Full-window search(), C if built. `unknown`: value of unfinished lines (0 = evaluate).
    if sg.fast_lookahead:
        return sg.fast_lookahead(game, depth, mover, unknown)
    leaf: Callable[[Game], int] = evaluate
    if unknown:
        leaf = lambda g: unknown if g.player == mover else -unknown
    return search(game, depth, -WIN, WIN, leaf, table)


def rate(game: Game, move: Move, depth: int, tables: list[Table]) -> tuple[tuple[int, int], str]:
    # (sort key, description) of a move.
    mover: int = game.player
    game.play(*move)
    # Unfinished as loss, then win; what holds is certain.
    bounds: list[int] = []
    if can_end(game, depth - 1):
        for table, unknown in zip(tables, (-WIN, WIN)):
            value: int = -value_of(game, depth - 1, mover, unknown, table)
            bounds.append(value - (value > NEAR) + (value < -NEAR))
    else:       # too early to be certain
        bounds = [-WIN, WIN]
    worst, best = bounds
    if worst > NEAR:
        answer = (3, worst), f"WIN in {WIN - worst}"
    elif best < -NEAR:
        answer = (-3, best), f"LOSS in {WIN + best}"
    elif worst == best == 0:
        answer = (0, 0), "DRAW"
    else:
        score: int = 0
        for d in range((depth - 1) % 2, depth, 2):      # shallow orders deeper
            score = -value_of(game, d, mover, 0, tables[2])
        score = max(-NEAR, min(NEAR, score))
        note: str = ", can't lose" if worst == 0 else ", can't win" if best == 0 else ""
        answer = (1 if worst == 0 else -1 if best == 0 else 0, score), f"{score / 100:+.2f}{note}"
    game.undo()
    return answer


def estimate(game: Game, depth: int, alpha: int, beta: int, table: Table) -> int:
    # Exact only inside alpha..beta.
    if sg.fast_lookwindow:
        return sg.fast_lookwindow(game, depth, alpha, beta)
    return search(game, depth, alpha, beta, evaluate, table)


def best_moves(game: Game, moves: list[Move], depth: int) -> tuple[tuple[int, int], list[Move]]:
    # Best key and its moves. Faster than rating all; put good moves first.
    mover: int = game.player
    tables: list[Table] = [{}, {}, {}]
    top: tuple[int, int] = (-9, 0)
    best: list[Move] = []
    for move in moves:
        game.play(*move)
        worst, most = -WIN, WIN
        if can_end(game, depth - 1):
            bounds: list[int] = []
            for table, unknown in zip(tables, (-WIN, WIN)):
                value: int = -value_of(game, depth - 1, mover, unknown, table)
                bounds.append(value - (value > NEAR) + (value < -NEAR))
            worst, most = bounds
        key: tuple[int, int] | None = None
        if worst > NEAR:
            key = (3, worst)
        elif most < -NEAR:
            key = (-3, most)
        elif worst == most == 0:
            key = (0, 0)
        else:
            kind: int = 1 if worst == 0 else -1 if most == 0 else 0
            if kind >= top[0]:
                # only ties need exactness
                beta: int = 1 - top[1] if kind == top[0] and -NEAR < top[1] < NEAR else WIN
                # shallow first for ordering
                for d in range((depth - 1) % 2 or 2, depth - 1, 2):
                    estimate(game, d, -WIN, WIN, tables[2])
                score: int = -estimate(game, depth - 1, -WIN, beta, tables[2])
                key = (kind, max(-NEAR, min(NEAR, score)))
        game.undo()
        if key is not None and key > top:
            top, best = key, [move]
        elif key == top:
            best.append(move)
    return top, best


def different(game: Game) -> list[Move]:
    # Legal moves minus mirrored copies.
    found: dict[tuple, Move] = {}
    for move in moves_in(game):
        game.play(*move)
        found.setdefault(repeat_key(game), move)
        game.undo()
    return list(found.values())


def choose_move(game: Game, fixed: int | None = None,
                report: Callable[[bool, float], None] | None = None) -> Move:
    # GUI's move: exact near the end, else `fixed` depth or deepen while quick.
    # report(solving, fraction) shows progress.
    start: float = time.perf_counter()
    if sg.playable_empties(game) <= SOLVE_EMPTIES:
        if report:
            report(True, 0.0)
        answer: tuple[int, Move] | None = sg.solve(game, 81, SOLVE_SECONDS)
        if answer and answer[0] >= 0:       # lost: resist longest
            return answer[1]
        start = time.perf_counter()
    moves: list[Move] = different(game)
    best: list[Move] = []
    depth: int = 2 if fixed is None else 2 - fixed % 2     # ends exactly on `fixed`
    while len(moves) > 1:
        # best first
        top, best = best_moves(game, sorted(moves, key=lambda move: move not in best), depth)
        if report and fixed:
            report(False, depth / fixed)
        # stop on certain win, asked depth, or too slow
        limit: float = THINK_SECONDS if sg.fast_lookahead else THINK_SECONDS / 3
        if top[0] == 3 or depth >= (fixed or 81) or (fixed is None and time.perf_counter() - start > limit):
            break
        depth += 2
    best = [move for move in moves if move in best] or moves
    return random.choice(best)      # vary equal moves


# ---- Openings (--openings) ----
# Rates positions up to 5 moves in.
#
#     python rate_moves.py --openings                      12 moves past them
#     python rate_moves.py --openings --depth 14           better, slower
#     python rate_moves.py --openings --moves 3            quicker
#     python rate_moves.py --openings --cores 4
#
# The last positions are searched; earlier ones assume best play. Q stops; progress is in
# openings_search.txt, ratings in openings.txt. Certain losses go to openings_losses.txt
# and are never searched again.

SEARCHES: str = os.path.join(TEXT, "openings_search.txt")   # one line per finished search
RATINGS: str = os.path.join(TEXT, "openings.txt")
LOSSES: str = os.path.join(TEXT, "openings_losses.txt")     # one line per certain result

def key_of(game: Game) -> tuple:
    # Same for mirrors.
    copies: list[tuple] = []
    for perm, image in zip(sg.SYMMETRIES, sg.IMAGES):
        marks: list[int] = [0] * 18
        for p in (0, 1):
            for b in range(9):
                marks[p * 9 + perm[b]] = image[game.marks[p][b]]
        copies.append((tuple(marks), -1 if game.target is None else perm[game.target]))
    return min(copies)


def list_openings(length: int) -> tuple[list[dict[tuple, str]], dict[tuple, list[tuple]]]:
    # levels[n]: positions after n moves; replies[key]: next positions.
    levels: list[dict[tuple, str]] = [{key_of(Game()): ""}]
    replies: dict[tuple, list[tuple]] = {}
    for _ in range(length):
        level: dict[tuple, str] = {}
        for key, code in levels[-1].items():
            game: Game = from_moves(code) if code else Game()
            found: dict[tuple, None] = {}
            before: list[Move] = moves_of(code) if config.small_optimizations else []     # read once, not per child
            for move in moves_in(game):
                game.play(*move)
                child: tuple = key_of(game)
                if child not in level:
                    level[child] = sg.encode(Game(), [*(before or moves_of(code)), move])
                found[child] = None
                game.undo()
            replies[key] = list(found)
        levels.append(level)
    return levels, replies


def read_moves(code: str) -> list[Move]:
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


# With more_cache, a code is read only once. Callers must not change the list they get.
moves_of: Callable[[str], list[Move]] = (functools.lru_cache(maxsize=4096)(read_moves)
                                         if config.more_cache else read_moves)


def continue_with(code: str, child: tuple) -> str:
    # Extend `code` to reach `child`.
    game: Game = from_moves(code) if code else Game()
    for move in moves_in(game):
        game.play(*move)
        found: bool = key_of(game) == child
        game.undo()
        if found:
            return sg.encode(Game(), [*moves_of(code), move])
    return code


def start_openings_worker() -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)    # main handles Ctrl+C


def opening_search(job: tuple[str, int]) -> tuple[str, int]:
    # Rating for the mover.
    code, depth = job
    game: Game = from_moves(code)
    return code, value_of(game, depth, game.player, 0, {})


def load_searches(depth: int) -> dict[str, int]:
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
    # Certain openings, kept in LOSSES.

    def __init__(self, levels: list[dict[tuple, str]], replies: dict[tuple, list[tuple]]) -> None:
        self.replies: dict[tuple, list[tuple]] = replies
        self.codes: dict[tuple, str] = {key: code for level in levels for key, code in level.items()}
        self.parents: dict[tuple, list[tuple]] = {}
        for parent, children in replies.items():
            for child in children:
                self.parents.setdefault(child, []).append(parent)
        self.values: dict[tuple, int] = {}      # certain, for the mover
        self.added: int = 0
        if os.path.exists(LOSSES):
            with open(LOSSES) as file:
                for line in file:
                    parts: list[str] = line.split()
                    try:        # code, loser, rating
                        self.values[key_of(from_moves(parts[0]))] = int(parts[2])
                    except (IndexError, ValueError):
                        pass    # header or cut line

    def add(self, key: tuple, value: int) -> None:
        # Record it, and shorter openings it decides.
        if key in self.values or -NEAR <= value <= NEAR:
            return
        self.values[key] = value
        code: str = self.codes[key]
        if code:
            moves: int = len(moves_of(code))
            # mover wins = last mover lost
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


def rate_openings(levels: list[dict[tuple, str]], replies: dict[tuple, list[tuple]], done: dict[str, int],
         certain: dict[tuple, int]) -> dict[tuple, int]:
    # Rating wherever all replies are done.
    values: dict[tuple, int] = {key: done[code] for key, code in levels[-1].items() if code in done}
    values.update({key: certain[key] for key in levels[-1] if key in certain})
    for level in reversed(levels[:-1]):
        for key in level:
            children: list[tuple] = replies[key]
            if key in certain:
                values[key] = certain[key]
            elif all(child in values for child in children):
                value: int = max(-values[child] for child in children)
                # one move further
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
                    if children:    # worst reply for last mover
                        best = continue_with(code, min(children, key=values.__getitem__))
                    rows.append((-values[key], code, best))
            rows.sort(key=lambda row: (-row[0], row[1]))
            file.write(f"\n{length} move{'s' if length > 1 else ''}: {len(rows)} of {len(levels[length])} rated\n")
            file.writelines(f"{shown(value):>7}  {code:<8}{'best reply gives ' + best if best else ''}\n"
                            for value, code, best in rows)


def openings_main() -> None:
    parser = argparse.ArgumentParser(description="Rate openings with the AI's search.")
    parser.add_argument("--moves", type=int, default=5, help="length of the openings (default 5)")
    parser.add_argument("--depth", type=int, default=12, help="moves to search past each opening (default 12)")
    parser.add_argument("--cores", type=int, default=DEFAULT_CORES, help="CPU cores to use")
    args = parser.parse_args()
    if not 1 <= args.moves <= 6 or not 1 <= args.depth <= 30 or args.cores < 1:
        parser.error("--moves must be 1-6, --depth 1-30 and --cores at least 1")
    if not sg.fast_lookahead:
        sys.exit("This needs the C solver. Run: python build_solver.py")

    print("Listing openings...", flush=True)
    levels, replies = list_openings(args.moves)
    done: dict[str, int] = load_searches(args.depth)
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
        pool = multiprocessing.Pool(args.cores, start_openings_worker)
        try:
            with keyboard() as pressed, open(SEARCHES, "a") as file:
                results = pool.imap_unordered(opening_search, jobs)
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

    values: dict[tuple, int] = rate_openings(levels, replies, done, losses.values)
    write_ratings(levels, replies, values, args.depth)
    print(f"Ratings saved in {os.path.basename(RATINGS)}.")
    print(f"{losses.added:,} new certain losses, listed in {os.path.basename(LOSSES)}."
          if losses.added else "No new certain losses.")
    first: list[tuple] = [key for key in levels[1] if key in values]
    if first:
        print("Best first moves:", ", ".join(f"{levels[1][k]} ({shown(-values[k])})"
                                             for k in sorted(first, key=values.__getitem__)[:5]))
        line: str = ""          # both play best
        key: tuple = key_of(Game())
        while key in replies and all(child in values for child in replies[key]):
            key = min(replies[key], key=values.__getitem__)
            line = continue_with(line, key)
        if line:
            print(f'Best line: {line}   (for config.py: ai_openings: list[str] = ["{line}"])')
    else:
        print("The shorter openings are rated once every search below them is done.")


def main() -> None:
    if "--openings" in sys.argv:
        sys.argv.remove("--openings")
        openings_main()
        return
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description="Look a few moves ahead.")
    parser.add_argument("code", nargs="?", default="", help="position as a digit code")
    parser.add_argument("--depth", type=int, default=10, help="moves to look ahead (default 10)")
    args: argparse.Namespace = parser.parse_args()
    if args.depth < 1:
        parser.error("--depth must be at least 1")
    try:
        game: Game = from_moves(args.code) if args.code else Game()
    except ValueError as error:
        parser.error(str(error))
    if game.winner is not None or game.closed == FULL:
        print("That game is already over.")
        return
    moves: list[Move] = different(game)
    print(f"{'XO'[game.player]} to move, {len(moves)} moves, looking {args.depth} ahead. Ctrl+C to stop.")
    tables: list[Table] = [{}, {}, {}]
    results: list[tuple[tuple[int, int], Move, str]] = []
    start: float = time.perf_counter()
    try:
        for move in moves:
            key, text = rate(game, move, args.depth, tables)
            results.append((key, move, text))
            print(f"  board {move[0] + 1}, sq {move[1] + 1}   {text}", flush=True)
    except KeyboardInterrupt:
        print("Stopped early.")
    if results:
        key, move, text = max(results, key=lambda result: result[0])
        print(f"\nBest: board {move[0] + 1}, sq {move[1] + 1} ({text}), {time.perf_counter() - start:.1f} s")


if __name__ == "__main__":
    main()
