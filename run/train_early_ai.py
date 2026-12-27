# A machine-learned player for the early game. Once 36 open squares are left, the
# exact solver says who wins with perfect play.
#
#     python train_early_ai.py                        train until you press Q
#     python train_early_ai.py train --hours 2 --seconds 30
#     python train_early_ai.py simulate 20            play 20 games, then solve each one
#     python train_early_ai.py test                   how much better than simple players is it?
#
# How it works: a position is described by how each open small board looks (the
# board you must play on is counted again), how the big board looks, and which
# board is next. Each of those has its own number, the "weight". Added up, the
# weights guess who will win, from -1 (the player to move loses) to 1 (wins).
# In each training game the AI plays both sides until 36 squares are open, mostly
# picking the move with the best guess (15% of moves are random, to see new
# games). The exact solver then says who wins from there, and the weights of
# every position in the game (and its mirror images) are nudged towards that.
#
# What it saves: data/early_ai_weights.xz, holding the number of games learned
# from and the weights. No games or positions are stored. Only training changes
# it: it is saved about once a minute and when you stop, and the next run carries
# on from it. Move or delete the file to start over.
# Needs the C solver: run python build_solver.py once.
#
# Each core plays, solves and learns from its own games, all changing one shared
# set of weights. --cores sets how many to use (all of them unless you say).
import os, sys
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core"))   # game and solver
import sys
import argparse
import array
import collections
import ctypes
import lzma
import math
import multiprocessing
import os
import random
import signal
import time
from typing import Any

import rate_moves
import solver as sg
from game import FULL, Game, Move
import find_hard_positions
from find_hard_positions import keyboard
from build_solver import DATA

FILE = os.path.join(DATA, "early_ai_weights.xz")
PATTERNS = 19683                    # ways to fill a small board: 3^9
KIND = (0, 1, 0, 1, 2, 1, 0, 1, 0)  # corner, edge or centre board
BIG = 4 * PATTERNS                  # where each group of weights starts
TARGET = BIG + 4 ** 9
SIZE = TARGET + 10                  # one for each target board, and one for "any"
CHECK_GAMES = 100                   # games against each simple player, at the start and end
RATE = 0.1                          # how far one position moves the guess
Weights = Any       # a list, or the block shared by the cores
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


def guess(weights: Weights, game: Game) -> float:
    # From -1 (the player to move loses) to 1 (the player to move wins).
    return math.tanh(sum(weights[i] for i in features(game)))


def choose(weights: Weights, game: Game, explore: float, rng: random.Random) -> Move:
    moves = rate_moves.moves_in(game)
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


def solve_game(game: Game) -> int:
    # The result with perfect play: 1 X wins, 0 draw, -1 O wins.
    if game.winner is not None:
        return 1 if game.winner == 0 else -1
    if game.over:
        return 0
    solved = sg.solve(game, 81)
    assert solved is not None
    return solved[0] if game.player == 0 else -solved[0]


shared: Weights             # in each worker: the weights every core reads and changes


def start_worker(weights) -> None:
    global shared
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    sg.MAX_TABLE = TABLE
    shared = memoryview(weights).cast("B").cast("f")


def play_task(kind: str, number: int, seed: int, explore: float, open_squares: int):
    # One whole game on one core: play, solve, and if training, learn from it.
    # Gives (moves, result, guess error, the side the AI had in a test).
    rng = random.Random(seed)

    def ai(game: Game) -> Move:
        return choose(shared, game, explore, rng)

    def random_player(game: Game) -> Move:
        return rng.choice(rate_moves.moves_in(game))

    def simple_player(game: Game) -> Move:     # one move ahead with rate_moves.py's hand-made guess
        if rng.random() < explore:
            return random_player(game)

        def value(move: Move) -> float:
            game.play(*move)
            if game.winner is not None:
                found = 1e9
            else:
                found = 0 if game.over else -rate_moves.evaluate(game)
            game.undo()
            return found + rng.random()

        return max(rate_moves.moves_in(game), key=value)

    side = number % 2
    players = [ai, ai]
    if kind in ("random", "lookahead"):     # a test: the AI has X every other game
        players[1 - side] = random_player if kind == "random" else simple_player
    game, moves = early_game(players, open_squares)
    result = solve_game(game)
    error = learn(shared, moves, result) if kind == "train" else 0.0
    return moves, result, error, side


def learn(weights: Weights, moves: list[Move], result: int) -> float:
    # Nudge every position of the game towards the result. Returns how far off the
    # guesses were on average, in percent of a game point (a win is 1 point, a draw
    # half): 0 is perfect, and always guessing "draw" is off by up to 50.
    game, error, count = Game(), 0.0, 0
    for move in moves:
        game.play(*move)
        if game.over:
            break
        wanted = result if game.player == 0 else -result
        value = guess(weights, game)
        error += abs(wanted - value) * 50     # -1..1 to 0..100%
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


def save(weights: Weights, games: int) -> None:
    # A new file is swapped in, so closing the window can't leave half a file.
    with lzma.open(FILE + ".tmp", "wb", preset=1) as file:
        file.write(f"{games}\n".encode() + array.array("f", weights).tobytes())
    os.replace(FILE + ".tmp", FILE)


def run_games(pool, args, kind: str, count: float, explore: float, stop):
    # Gives what play_task() returns for up to `count` games, as each one finishes,
    # with every core kept busy.
    seeds = random.Random(1 if kind in ("random", "lookahead") else None)
    waiting: list = []
    started = 0
    while True:
        while started < count and len(waiting) < args.cores * 2 and not stop():
            job = (kind, started, seeds.randrange(1 << 62), explore, args.open)
            waiting.append(pool.apply_async(play_task, job))
            started += 1
        if not waiting or stop():
            return
        ready = [job for job in waiting if job.ready()]
        if not ready:
            waiting[0].wait(0.02)
        for job in ready:
            waiting.remove(job)
            yield job.get()


def stats(args, pool, pressed, weights: Weights, games: int, label: str) -> None:
    # Games learned from, and the score against two simple players. The games are
    # seeded the same way every time, and nothing is learned from them.
    print(f"{label}: {games:,} games learned from. Testing (Q skips)...", flush=True)
    scores: list[str] = []
    for name, kind in (("random moves", "random"), ("lookahead's guess", "lookahead")):
        tally: collections.Counter = collections.Counter()
        for _, result, _, side in run_games(pool, args, kind, CHECK_GAMES, args.random, pressed):
            tally[result if side == 0 else -result] += 1
        if sum(tally.values()) < CHECK_GAMES:
            print("    Test skipped.", flush=True)
            return
        scores.append(f"{(tally[1] + tally[0] / 2) / CHECK_GAMES:.0%} against {name}")
    print(f"    Score: {', '.join(scores)} (50% is even).", flush=True)


def train(args, pool, pressed, weights: Weights, games: int) -> None:
    stats(args, pool, pressed, weights, games, "Start")
    end = time.time() + args.limit if args.limit else math.inf
    stopped = False

    def stop() -> bool:
        nonlocal stopped
        stopped = stopped or pressed() or time.time() >= end
        return stopped

    print(f"Training from {games:,} games on {args.cores} cores.")
    print("Guesses off by: average miss in the expected score (win 100%, draw 50%, loss 0%). Lower is better.")
    print(f"Plays to {args.open} open squares, asks the solver who wins, then adjusts its weights.")
    print(f"Saves only those weights and the game count, to {FILE}", flush=True)
    results: collections.Counter = collections.Counter()
    errors: list[float] = []
    saved = reported = time.time()
    since = 0       # games since the last report
    try:
        for _, result, error, _ in run_games(pool, args, "train", math.inf, EXPLORE, stop):
            errors.append(error)
            results[result] += 1
            games += 1
            since += 1
            if time.time() - reported >= 1:       # redrawn in place
                find_hard_positions.show([
                    f"{games:,} games, {since / (time.time() - reported):.0f}/s. "
                    f"X {results[1]}, draw {results[0]}, O {results[-1]}. "
                    f"Guesses off by {sum(errors) / len(errors):.1f}%.", "Q to stop."])
                reported, since = time.time(), 0
                results.clear()
                errors.clear()
            if time.time() - saved >= 60:
                saved = time.time()
                save(weights, games)
    except KeyboardInterrupt:       # Ctrl+C ends training like Q does
        pass
    finally:
        save(weights, games)
        find_hard_positions.show([])
        print(f"Saved the weights after {games:,} games.")
    stats(args, pool, pressed, weights, games, "End")


def simulate(args, pool, pressed, weights: Weights, games: int) -> None:
    print(f"AI trained on {games:,} games plays itself to {args.open} open squares.", flush=True)
    results: collections.Counter = collections.Counter()
    names = {1: "X wins", 0: "draw  ", -1: "O wins"}
    for moves, result, _, _ in run_games(pool, args, "simulate", args.games, args.random, pressed):
        results[result] += 1
        print(f"{sum(results.values()):>4}  {names[result]}  {sg.encode(Game(), moves)}", flush=True)
    print(f"With perfect play from there: X wins {results[1]}, draws {results[0]}, O wins {results[-1]}")


def test(args, pool, pressed, weights: Weights, games: int) -> None:
    print(f"AI trained on {games:,} games. Each side gets X half the time.")
    for name, kind in (("random moves", "random"), ("lookahead's guess", "lookahead")):
        tally: collections.Counter = collections.Counter()
        for _, result, _, side in run_games(pool, args, kind, args.games, args.random, pressed):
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
    parser.add_argument("--cores", type=int, default=os.cpu_count() or 1, help="cores to use (default: all)")
    args = parser.parse_args()
    args.limit = args.hours * 3600 + args.minutes * 60 + args.seconds     # 0: until Q
    if min(args.hours, args.minutes, args.seconds) < 0 or args.cores < 1:
        parser.error("times can't be negative, and --cores must be above 0")
    if args.games is None:
        args.games = 200 if args.mode == "test" else 10
    if sg.shared is None:
        sys.exit("The C solver is needed, or each game would take far too long: run python build_solver.py")

    args.cores = min(args.cores, 60)        # Windows can't wait on more processes

    loaded, games = load()
    block = multiprocessing.RawArray(ctypes.c_float, SIZE)
    weights = memoryview(block).cast("B").cast("f")
    weights[:] = array.array("f", loaded)
    with multiprocessing.Pool(args.cores, start_worker, (block,)) as pool, keyboard() as pressed:
        try:
            {"train": train, "simulate": simulate, "test": test}[args.mode](args, pool, pressed, weights, games)
        except KeyboardInterrupt:
            print("Stopped.")


if __name__ == "__main__":
    main()
