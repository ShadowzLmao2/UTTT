"""Makes random games and times the solver on them, going further back each step.

    python benchmark.py                        default test
    python benchmark.py 20 25 30               choose the open-square counts
    python benchmark.py --games 20 --limit 60  more games, longer time limit
    python benchmark.py 30 33 --cores 6        use 6 CPU cores
"""
import _thread
import argparse
import random
import statistics
import threading
import time
import parallel
import solve_game as sg
from game import Game


def random_game(rng, empties):
    """Play random moves until at most `empties` squares are playable.
    Returns the game and its moves in README notation."""
    while True:
        game, moves = Game(), []
        while not game.over:
            if sg.playable_empties(game) <= empties:
                return game, moves
            legal = [(b, c) for b in range(9) for c in range(9) if game.is_legal(b, c)]
            move = rng.choice(legal)
            moves.append(sg.notation(move))
            game.play(*move)


def timed_solve(game, limit, cores):
    """Return (seconds, finished). Gives up after `limit` seconds."""
    timed_out = threading.Event()

    def stop():
        timed_out.set()
        _thread.interrupt_main()  # works on Windows too

    parallel.shutdown()  # fresh workers, so no game helps the next one
    sg.table.clear()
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
    args = parser.parse_args()
    if args.games < 1 or args.limit <= 0:
        parser.error("--games and --limit must be above 0")

    print("open  typical    slowest   unfinished")
    slowest_moves, slowest_time = [], 0
    try:
        for empties in args.empties:
            rng = random.Random(args.seed * 1000 + empties)
            times, unfinished = [], 0
            for _ in range(args.games):
                game, moves = random_game(rng, empties)
                seconds, finished = timed_solve(game, args.limit, args.cores)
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
        print(" ".join(slowest_moves))


if __name__ == "__main__":
    main()
