# A machine-learned player for the early game. Once 36 open squares are left, the
# exact solver says who wins with perfect play.
#
#     python early_ai.py                        train until you press Q
#     python early_ai.py train --hours 2 --seconds 30
#     python early_ai.py simulate 20            play 20 games, then solve each one
#     python early_ai.py test                   how much better than simple players is it?
#
# What it learns: a number for every way one small board can look (and for how the
# big board looks). Added up, they guess who will win. It plays the move with the
# best guess, and after each game every position in it is nudged towards the
# solver's answer. What it has learned is saved in early_ai_weights.xz, and
# training carries on from there. Needs the C solver: run python build.py once.
import sys
sys.dont_write_bytecode = True  # no __pycache__ folders
import argparse
import array
import collections
import lzma
import math
import multiprocessing
import os
import random
import signal
import time

import lookahead
import solve_game as sg
from game import FULL, Game, Move
from hardest_pos import keyboard

FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "early_ai_weights.xz")
PATTERNS = 19683                    # ways to fill a small board: 3^9
KIND = (0, 1, 0, 1, 2, 1, 0, 1, 0)  # corner, edge or centre board
BIG = 4 * PATTERNS                  # where each group of weights starts
TARGET = BIG + 4 ** 9
SIZE = TARGET + 10                  # one for each target board, and one for "any"
RATE = 0.1                          # how far one position moves the guess
EXPLORE = 0.15                      # share of random moves while training, to see new games
TABLE = 1 << 22                     # solver table entries for each core

# the 8 rotations and mirror images of a 3x3 board: where each square goes
TURNS = [tuple(3 * r + c for r, c in (turn(i // 3, i % 3) for i in range(9))) for turn in (
    lambda r, c: (r, c), lambda r, c: (c, 2 - r), lambda r, c: (2 - r, 2 - c), lambda r, c: (2 - c, r),
    lambda r, c: (r, 2 - c), lambda r, c: (2 - r, c), lambda r, c: (c, r), lambda r, c: (2 - c, 2 - r))]
TURNED = [[sum(1 << turn[i] for i in range(9) if bits >> i & 1) for bits in range(512)] for turn in TURNS]
BASE3 = [sum(3 ** i for i in range(9) if bits >> i & 1) for bits in range(512)]
BASE4 = [sum(4 ** i for i in range(9) if bits >> i & 1) for bits in range(512)]


def features(game: Game, turn: int = 0) -> list[int]:
    # The weights that describe the position, for the player to move, after
    # turning the whole board (turn 0 leaves it as it is).
    me = game.player
    mine, theirs = game.marks[me], game.marks[1 - me]
    where, bits = TURNS[turn], TURNED[turn]
    found: list[int] = []
    for b in sg.BITS[FULL & ~game.closed]:
        pattern = BASE3[bits[mine[b]]] + 2 * BASE3[bits[theirs[b]]]
        found.append(KIND[b] * PATTERNS + pattern)
        if b == game.target:        # the board that must be played on counts twice
            found.append(3 * PATTERNS + pattern)
    drawn = game.closed & ~(game.won[0] | game.won[1])
    found.append(BIG + BASE4[bits[game.won[me]]] + 2 * BASE4[bits[game.won[1 - me]]]
                 + 3 * BASE4[bits[drawn]])
    found.append(TARGET + (9 if game.target is None else where[game.target]))
    return found


def guess(weights: list[float], game: Game) -> float:
    # From -1 (the player to move loses) to 1 (the player to move wins).
    return math.tanh(sum(weights[i] for i in features(game)))


def choose(weights: list[float], game: Game, explore: float, rng: random.Random) -> Move:
    moves = lookahead.moves_in(game)
    if rng.random() < explore:
        return rng.choice(moves)
    best, best_value = moves[0], -math.inf
    for move in moves:
        game.play(*move)
        if game.winner is not None:
            value = 2.0
        elif game.over:
            value = 0.0
        else:
            value = -guess(weights, game)       # the opponent is to move now
        game.undo()
        value += rng.random() * 1e-6            # break ties differently each time
        if value > best_value:
            best, best_value = move, value
    return best


def early_game(players: list, open_squares: int) -> tuple[Game, list[Move]]:
    # Play until this few squares are open. players[0] is X.
    game, moves = Game(), []
    while not game.over and sg.playable_empties(game) > open_squares:
        move = players[game.player](game)
        game.play(*move)
        moves.append(move)
    return game, moves


def solve_moves(moves: list[Move]) -> tuple[list[Move], int]:
    # Runs on its own core. The result with perfect play: 1 X wins, 0 draw, -1 O wins.
    game = Game()
    for move in moves:
        game.play(*move)
    if game.winner is not None:
        return moves, 1 if game.winner == 0 else -1
    if game.over:
        return moves, 0
    solved = sg.solve(game, 81)
    assert solved is not None
    return moves, solved[0] if game.player == 0 else -solved[0]


def start_worker() -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    sg.MAX_TABLE = TABLE


def learn(weights: list[float], moves: list[Move], result: int) -> float:
    # Nudge every position of the game towards the result. Returns how far off the
    # guesses were (0 is perfect).
    game, error, count = Game(), 0.0, 0
    for move in moves:
        game.play(*move)
        if game.over:
            break
        wanted = result if game.player == 0 else -result
        value = guess(weights, game)
        error += (wanted - value) ** 2
        count += 1
        step = RATE * (wanted - value) * (1 - value * value)
        for turn in range(8):       # turned and mirrored boards teach the same thing
            found = features(game, turn)
            for i in found:
                weights[i] += step / len(found)
    return error / max(1, count)


def load() -> tuple[list[float], int]:
    # (weights, games learned from)
    if not os.path.exists(FILE):
        return [0.0] * SIZE, 0
    with lzma.open(FILE) as file:
        games = int(file.readline())
        values = array.array("f", file.read())
    if len(values) != SIZE:
        sys.exit(f"{FILE} is from a different version. Move it away to start again.")
    return values.tolist(), games


def save(weights: list[float], games: int) -> None:
    # A new file is swapped in, so closing the window can't leave half a file.
    with lzma.open(FILE + ".tmp", "wb", preset=1) as file:
        file.write(f"{games}\n".encode() + array.array("f", weights).tobytes())
    os.replace(FILE + ".tmp", FILE)


def run_games(pool, cores: int, count: float, make_players, open_squares: int, stop):
    # Gives (moves, result, extra) for up to `count` games. The early moves are
    # played here and the solving is shared between the cores.
    waiting: collections.deque = collections.deque()
    started = 0
    while True:
        while started < count and len(waiting) < cores * 2 and not stop():
            players, extra = make_players(started)
            moves = early_game(players, open_squares)[1]
            waiting.append((pool.apply_async(solve_moves, (moves,)), extra))
            started += 1
        if not waiting:
            return
        job, extra = waiting[0]
        while not job.ready():
            if stop():
                return
            job.wait(0.1)
        waiting.popleft()
        yield (*job.get(), extra)


def train(args, pool, pressed) -> None:
    weights, games = load()
    rng = random.Random()
    end = time.time() + args.limit if args.limit else math.inf
    stopped = False

    def stop() -> bool:
        nonlocal stopped
        stopped = stopped or pressed() or time.time() >= end
        return stopped

    def make_players(_):
        player = lambda game: choose(weights, game, EXPLORE, rng)
        return [player, player], None

    print(f"Training from {games:,} games. Q stops.", flush=True)
    results: collections.Counter = collections.Counter()
    errors: list[float] = []
    saved = reported = time.time()
    try:
        for moves, result, _ in run_games(pool, args.cores, math.inf, make_players, args.open, stop):
            errors.append(learn(weights, moves, result))
            results[result] += 1
            games += 1
            if time.time() - reported >= 10:
                reported = time.time()
                print(f"{games:,} games. Lately: X {results[1]}, draw {results[0]}, O {results[-1]}. "
                      f"Guess error {sum(errors) / len(errors):.3f} (lower is better)", flush=True)
                results.clear()
                errors.clear()
            if time.time() - saved >= 60:
                saved = time.time()
                save(weights, games)
    finally:
        save(weights, games)
        print(f"Saved after {games:,} games.")


def simulate(args, pool, pressed) -> None:
    weights, games = load()
    rng = random.Random()
    print(f"AI trained on {games:,} games plays itself to {args.open} open squares.", flush=True)

    def make_players(_):
        player = lambda game: choose(weights, game, args.random, rng)
        return [player, player], None

    results: collections.Counter = collections.Counter()
    names = {1: "X wins", 0: "draw  ", -1: "O wins"}
    for moves, result, _ in run_games(pool, args.cores, args.games, make_players, args.open, pressed):
        results[result] += 1
        print(f"{sum(results.values()):>4}  {names[result]}  {sg.encode(Game(), moves)}", flush=True)
    print(f"With perfect play from there: X wins {results[1]}, draws {results[0]}, O wins {results[-1]}")


def test(args, pool, pressed) -> None:
    weights, games = load()
    rng = random.Random(1)

    def ai(game: Game) -> Move:
        return choose(weights, game, args.random, rng)

    def random_player(game: Game) -> Move:
        return rng.choice(lookahead.moves_in(game))

    def simple_player(game: Game) -> Move:     # one move ahead with lookahead.py's hand-made guess
        if rng.random() < args.random:
            return random_player(game)

        def value(move: Move) -> float:
            game.play(*move)
            if game.winner is not None:
                found = 1e9
            else:
                found = 0 if game.over else -lookahead.evaluate(game)
            game.undo()
            return found + rng.random()

        return max(lookahead.moves_in(game), key=value)

    print(f"AI trained on {games:,} games. Each side gets X half the time.")
    for name, other in (("random moves", random_player), ("lookahead's guess", simple_player)):
        def make_players(number, other=other):
            side = number % 2
            return ([ai, other] if side == 0 else [other, ai]), side

        tally: collections.Counter = collections.Counter()
        for _, result, side in run_games(pool, args.cores, args.games, make_players, args.open, pressed):
            tally[result if side == 0 else -result] += 1
        played = sum(tally.values())
        if not played:
            return
        print(f"Against {name}: AI wins {tally[1]}, draws {tally[0]}, loses {tally[-1]} "
              f"(score {(tally[1] + tally[0] / 2) / played:.0%}, 50% is even)", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Machine-learned early game, solved from 36 open squares.")
    parser.add_argument("mode", nargs="?", default="train", choices=("train", "simulate", "test"))
    parser.add_argument("games", nargs="?", type=int, help="games for simulate (10) or test (200)")
    parser.add_argument("--hours", type=float, default=0, help="train for this long")
    parser.add_argument("--minutes", type=float, default=0, help="added to --hours")
    parser.add_argument("--seconds", type=float, default=0, help="added to --hours and --minutes")
    parser.add_argument("--open", type=int, default=36, help="solve with this many open squares (36)")
    parser.add_argument("--random", type=float, default=0.05,
                        help="share of random moves in simulate and test, so games differ (0.05)")
    parser.add_argument("--cores", type=int, default=os.cpu_count() or 1, help="cores used for solving")
    args = parser.parse_args()
    args.limit = args.hours * 3600 + args.minutes * 60 + args.seconds     # 0: until Q
    if min(args.hours, args.minutes, args.seconds) < 0 or args.cores < 1:
        parser.error("times can't be negative, and --cores must be above 0")
    if args.games is None:
        args.games = 200 if args.mode == "test" else 10
    if sg.shared is None:
        sys.exit("The C solver is needed, or each game would take far too long: run python build.py")

    with multiprocessing.Pool(args.cores, start_worker) as pool, keyboard() as pressed:
        try:
            {"train": train, "simulate": simulate, "test": test}[args.mode](args, pool, pressed)
        except KeyboardInterrupt:
            print("Stopped.")


if __name__ == "__main__":
    main()
