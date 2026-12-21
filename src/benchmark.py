"""Makes random games and times the solver on them, going further back each step.

    python benchmark.py                        default test
    python benchmark.py 20 25 30               choose the open-square counts
    python benchmark.py --games 20 --limit 60  more games, longer time limit
    python benchmark.py 30 33 --cores 6        use 6 CPU cores
    python benchmark.py --warmup 5             warm up for longer (0 turns it off)
"""
import sys
sys.dont_write_bytecode = True  # no __pycache__ folders
import _thread
import argparse
import functools
import random
import statistics
import threading
import time
import parallel
import solve_game as sg
from game import Game


def random_game(rng, empties):
    """Play random moves until at most `empties` squares are playable.
    Returns the game and its (board, cell) moves."""
    while True:
        game, moves = Game(), []
        while not game.over:
            if sg.playable_empties(game) <= empties:
                return game, moves
            legal = [(b, c) for b in range(9) for c in range(9) if game.is_legal(b, c)]
            move = rng.choice(legal)
            moves.append(move)
            game.play(*move)


def warm_up(seconds):
    """Solve throwaway positions, so Python is at full speed before timing starts."""
    rng = random.Random(0)
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        game, _ = random_game(rng, rng.randint(18, 27))
        sg.table.clear()
        sg.solve(game, 27, seconds=max(0, end - time.perf_counter()))
    sg.table.clear()
    sg.nodes = 0


def timed_solve(game, limit, cores, warmup):
    """Return (seconds, finished). Gives up after `limit` seconds."""
    timed_out = threading.Event()

    def stop():
        timed_out.set()
        _thread.interrupt_main()  # works on Windows too

    parallel.shutdown()  # fresh workers, so no game helps the next one
    sg.table.clear()
    if cores > 1:           # new workers are cold, so warm them up before the clock starts
        parallel.prepare(cores, functools.partial(warm_up, warmup))
    timer = threading.Timer(limit, stop)
    start = time.perf_counter()
    try:
        timer.start()
        parallel.solve_parallel(game, cores)
        timer.cancel()
    except KeyboardInterrupt:
        timer.cancel()
        if not timed_out.is_set():
            raise  # you pressed Ctrl+C
    return time.perf_counter() - start, not timed_out.is_set()


def main():
    parser = argparse.ArgumentParser(description="Time the solver on random games.")
    parser.add_argument("empties", type=int, nargs="*", default=[24, 27, 30, 33, 36, 38, 40])
    parser.add_argument("--games", type=int, default=10, help="games per step")
    parser.add_argument("--limit", type=float, default=30, help="seconds per game")
    parser.add_argument("--seed", type=int, default=1, help="change to get different games")
    parser.add_argument("--cores", type=int, default=1, help="CPU cores to use")
    parser.add_argument("--warmup", type=float, default=2, help="seconds of warm-up")
    args = parser.parse_args()
    if args.games < 1 or args.limit <= 0:
        parser.error("--games and --limit must be above 0")

    print(f"Warming up for {args.warmup:g} s...", flush=True)
    warm_up(args.warmup)
    print("open  typical    slowest   unfinished")
    slowest_moves, slowest_time = [], 0
    try:
        for empties in args.empties:
            rng = random.Random(args.seed * 1000 + empties)
            times, unfinished = [], 0
            for _ in range(args.games):
                game, moves = random_game(rng, empties)
                seconds, finished = timed_solve(game, args.limit, args.cores, args.warmup)
                times.append(seconds)
                unfinished += not finished
                if seconds > slowest_time:
                    slowest_time, slowest_moves = seconds, moves
            print(f"{empties:>4}  {statistics.median(times):>7.2f}s  {max(times):>7.2f}s   "
                  f"{unfinished}/{args.games}", flush=True)
            if unfinished > args.games / 2:
                print("Most games ran out of time, so stopping here.")
                break
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        parallel.shutdown()
    if slowest_moves:
        print(f"\nSlowest game ({slowest_time:.2f}s), paste into solve mode:")
        print(sg.encode(Game(), slowest_moves))


if __name__ == "__main__":
    main()
