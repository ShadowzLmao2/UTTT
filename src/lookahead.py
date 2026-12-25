# Looks a fixed number of moves ahead and rates every move in a position.
#
#     python lookahead.py                  from the start, 10 moves ahead
#     python lookahead.py CODE             from a position (the digit code solve mode reads)
#     python lookahead.py CODE --depth 8   each player's turn counts as one move
#
# A win, loss or draw is only reported when it is certain within that depth.
# Otherwise the move gets an estimate: above 0 favours the player moving now.
# Of moves that are rotations or mirrors of each other, only one is listed.
import sys
sys.dont_write_bytecode = True  # no __pycache__ folders
import argparse
import random
import time
from collections.abc import Callable

import solve_game as sg
from analyze import from_moves
from game import FULL, LINES, Game, Move
from hardest_pos import repeat_key      # the same for mirrored positions

WIN: int = 1_000_000            # a certain win, less 1 for each move it takes
NEAR: int = WIN - 1000          # anything past this is a certain win or loss
THINK_SECONDS: float = 0.3      # the AI looks deeper until a depth takes about this long in total
SOLVE_EMPTIES: int = 30         # with this few squares open, the AI tries to solve exactly
SOLVE_SECONDS: float = 5        # for at most this long
VALUE: tuple[int, ...] = (3, 2, 3, 2, 4, 2, 3, 2, 3)    # worth of each board: corner, edge, centre
Table = dict[tuple, tuple[int, int, int]]               # (low, high, best move index)


def moves_in(game: Game) -> list[Move]:
    boards: tuple[int, ...] = sg.BITS[FULL & ~game.closed] if game.target is None else (game.target,)
    return [(b, c) for b in boards for c in sg.BITS[FULL & ~(game.marks[0][b] | game.marks[1][b])]]


def evaluate(game: Game) -> int:
    # A guess for the player to move, in hundredths. Not a proof of anything.
    totals: list[int] = [0, 0]
    drawn: int = game.closed & ~(game.won[0] | game.won[1])
    for p in (0, 1):
        blocked: int = game.won[1 - p] | drawn
        for line in LINES:          # lines of boards this player can still complete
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
    # Alpha-beta for the player to move. `leaf` gives the value where the depth runs out.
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
        # widen the window by 1 to allow for the step taken off wins and losses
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
    # False if no line of `depth` moves could finish the game, so that there is
    # nothing certain to look for. Both tests only count the fewest marks needed.
    drawn: int = game.closed & ~(game.won[0] | game.won[1])
    to_close: int = 0
    needs: list[list[int]] = [[99] * 9, [99] * 9]     # marks each player still needs on each board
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
    # search() from the whole window, in C when the library is built. An unfinished
    # line is worth `unknown` to `mover`, or is evaluated when `unknown` is 0.
    if sg.fast_lookahead:
        return sg.fast_lookahead(game, depth, mover, unknown)
    leaf: Callable[[Game], int] = evaluate
    if unknown:
        leaf = lambda g: unknown if g.player == mover else -unknown
    return search(game, depth, -WIN, WIN, leaf, table)


def rate(game: Game, move: Move, depth: int, tables: list[Table]) -> tuple[tuple[int, int], str]:
    # (sort key, description) of a move, looking `depth` moves ahead including it.
    mover: int = game.player
    game.play(*move)
    # Count every unfinished line as lost, then as won. What still holds is certain.
    bounds: list[int] = []
    if can_end(game, depth - 1):
        for table, unknown in zip(tables, (-WIN, WIN)):
            value: int = -value_of(game, depth - 1, mover, unknown, table)
            bounds.append(value - (value > NEAR) + (value < -NEAR))
    else:       # too early for a certain result, so don't spend time looking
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
        for d in range((depth - 1) % 2, depth, 2):      # shallower first orders the deeper ones
            score = -value_of(game, d, mover, 0, tables[2])
        score = max(-NEAR, min(NEAR, score))
        note: str = ", can't lose" if worst == 0 else ", can't win" if best == 0 else ""
        answer = (1 if worst == 0 else -1 if best == 0 else 0, score), f"{score / 100:+.2f}{note}"
    game.undo()
    return answer


def different(game: Game) -> list[Move]:
    # The legal moves, leaving out rotated and mirrored copies of each other.
    found: dict[tuple, Move] = {}
    for move in moves_in(game):
        game.play(*move)
        found.setdefault(repeat_key(game), move)
        game.undo()
    return list(found.values())


def choose_move(game: Game, fixed: int | None = None,
                report: Callable[[bool, float], None] | None = None) -> Move:
    # The computer's move in the GUI. Solves exactly near the end. Otherwise looks
    # `fixed` moves ahead, or without it 2, 4, 6... moves while that stays quick.
    # `report(solving, fraction done)` lets the window show how far it has got.
    start: float = time.perf_counter()
    if sg.playable_empties(game) <= SOLVE_EMPTIES:
        if report:
            report(True, 0.0)
        answer: tuple[int, Move] | None = sg.solve(game, 81, SOLVE_SECONDS)
        if answer and answer[0] >= 0:       # if lost, look for the longest resistance below
            return answer[1]
        start = time.perf_counter()
    moves: list[Move] = different(game)
    best: list[Move] = moves
    depth: int = 2 if fixed is None else 2 - fixed % 2     # ends exactly on `fixed`
    while len(moves) > 1:
        tables: list[Table] = [{}, {}, {}]
        keys: list[tuple[int, int]] = [rate(game, move, depth, tables)[0] for move in moves]
        top: tuple[int, int] = max(keys)
        best = [move for move, key in zip(moves, keys) if key == top]
        if report and fixed:
            report(False, depth / fixed)
        # stop at a certain win, at the depth asked for, or (with none asked for)
        # when two moves deeper would take too long
        limit: float = THINK_SECONDS if sg.fast_lookahead else THINK_SECONDS / 3
        if top[0] == 3 or depth >= (fixed or 81) or (fixed is None and time.perf_counter() - start > limit):
            break
        depth += 2
    return random.choice(best)      # equally good moves: vary the games


def main() -> None:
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
