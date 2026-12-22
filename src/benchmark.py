# Times the solver on the saved slow positions (slow_pos.txt) and a few
# random games at each step, going further back each time. Slow random games are
# added to the file, and with 1 core the saved times are brought up to date.
#
#     python benchmark.py                        default test
#     python benchmark.py 20 25 30               choose the open-square counts
#     python benchmark.py --games 20 --limit 60  more games, longer time limit
#     python benchmark.py 30 33 --cores 6        use 6 CPU cores
#     python benchmark.py --warmup 5             warm up for longer (0 turns it off)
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
import slow_records
import solve_game as sg
from analyze import from_moves
from game import Game
from game import Move


def random_game(rng: random.Random, empties: int) -> tuple[Game, list[Move]]:
    # Play random moves until at most `empties` squares are playable.
    # Returns the game and its (board, cell) moves.
    while True:
        game: Game
        moves: list[Move]
        game, moves = Game(), []
        while not game.over:
            if sg.playable_empties(game) <= empties:
                return game, moves
            legal: list[Move] = [(b, c) for b in range(9) for c in range(9) if game.is_legal(b, c)]
            move: Move = rng.choice(legal)
            moves.append(move)
            game.play(*move)


def warm_up(seconds: float) -> None:
    # Solve throwaway positions, so Python is at full speed before timing starts.
    rng: random.Random = random.Random(0)
    end: float = time.perf_counter() + seconds
    while time.perf_counter() < end:
        game: Game
        game, _ = random_game(rng, rng.randint(18, 27))
        sg.table.clear()
        sg.solve(game, 27, seconds=max(0, end - time.perf_counter()))
    sg.table.clear()
    sg.nodes = 0


def timed_solve(game: Game, limit: float, cores: int, warmup: float) -> tuple[float, bool]:
    # Return (seconds, finished). Gives up after `limit` seconds.
    timed_out: threading.Event = threading.Event()

    def stop() -> None:
        timed_out.set()
        _thread.interrupt_main()  # works on Windows too

    parallel.shutdown()  # fresh workers, so no game helps the next one
    sg.table.clear()
    if cores > 1:           # new workers are cold, so warm them up before the clock starts
        parallel.prepare(cores, functools.partial(warm_up, warmup))
    timer: threading.Timer = threading.Timer(limit, stop)
    start: float = time.perf_counter()
    try:
        timer.start()
        parallel.solve_parallel(game, cores)
        timer.cancel()
    except KeyboardInterrupt:
        timer.cancel()
        if not timed_out.is_set():
            raise  # you pressed Ctrl+C
    return time.perf_counter() - start, not timed_out.is_set()


def main() -> None:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description="Time the solver on random games.")
    parser.add_argument("empties", type=int, nargs="*", default=[])
    parser.add_argument("--games", type=int, default=3, help="random games per step")
    parser.add_argument("--limit", type=float, default=30, help="seconds per game")
    parser.add_argument("--seed", type=int, default=1, help="change to get different games")
    parser.add_argument("--cores", type=int, default=1, help="CPU cores to use")
    parser.add_argument("--warmup", type=float, default=2, help="seconds of warm-up")
    args: argparse.Namespace = parser.parse_args()
    if args.games < 1 or args.limit <= 0:
        parser.error("--games and --limit must be above 0")
    if not all(1 <= n <= 81 for n in args.empties):
        parser.error("open squares must be 1-81")

    records: dict[int, list[slow_records.Row]] = slow_records.load()
    if not args.empties:
        args.empties = sorted({24, 27, 30, 33, 36, 38, 40} | set(records))

    print(f"Warming up for {args.warmup:g} s...", flush=True)
    warm_up(args.warmup)
    print("open   saved (slowest first)    random: typical  slowest  unfinished")
    slowest_moves: list[Move]
    slowest_time: float
    slowest_moves, slowest_time = [], 0
    try:
        for empties in args.empties:
            rng: random.Random = random.Random(args.seed * 1000 + empties)
            saved: list[str] = []
            for before, _, code in records.get(empties, []):
                taken: float
                done: bool
                taken, done = timed_solve(from_moves(code), args.limit, args.cores, args.warmup)
                saved.append(f"{taken:.2f}s" if done else f">{args.limit:g}s")
                if args.cores == 1:     # an unfinished one keeps its longer time
                    slow_records.add(empties, taken if done else max(before, taken), code)
            times: list[float]
            unfinished: int
            times, unfinished = [], 0
            for _ in range(args.games):
                game: Game
                moves: list[Move]
                game, moves = random_game(rng, empties)
                seconds: float
                finished: bool
                seconds, finished = timed_solve(game, args.limit, args.cores, args.warmup)
                times.append(seconds)
                unfinished += not finished
                if args.cores == 1:
                    slow_records.add(empties, seconds, sg.encode(Game(), moves))
                if seconds > slowest_time:
                    slowest_time, slowest_moves = seconds, moves
            print(f"{empties:>4}   {' '.join(saved) or '-':<30} {statistics.median(times):>7.2f}s  {max(times):>7.2f}s   "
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
