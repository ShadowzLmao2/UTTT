# Times the solver on slow_pos.txt and random games. Slow random games are saved.
#
#     python benchmark.py --test                 check correctness
#     python benchmark.py --speedups             time every speed-up switch (config.py)
#     python benchmark.py --speedups --rounds 5  more rounds, steadier numbers
#     python benchmark.py --speedups --only blockers table    only versions so named
#     python benchmark.py                        default test
#     python benchmark.py 20 25 30               open-square counts
#     python benchmark.py --games 20 --limit 60  more games, longer limit
#     python benchmark.py 30 33 --cores 6
#     python benchmark.py --warmup 5             0 turns warmup off
import os, sys
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core"))   # game and solver
import sys
import _thread
import argparse
import functools
import random
import shutil
import statistics
import subprocess
import tempfile
import threading
import time
import solver as sg
from solve_position import Row, add_slow, from_moves, load_slow
from game import Game
from game import Move


def random_game(rng: random.Random, empties: int) -> tuple[Game, list[Move]]:
    # Random play to at most `empties` open. Returns (game, moves).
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
    # Warm up Python before timing.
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
    # (seconds, finished), up to `limit`.
    timed_out: threading.Event = threading.Event()

    def stop() -> None:
        timed_out.set()
        _thread.interrupt_main()  # works on Windows too

    sg.shutdown()  # fresh workers each game
    sg.table.clear()
    if cores > 1:           # warm them before timing
        sg.prepare(cores, functools.partial(warm_up, warmup))
    timer: threading.Timer = threading.Timer(limit, stop)
    start: float = time.perf_counter()
    try:
        timer.start()
        sg.solve_parallel(game, cores)
        timer.cancel()
    except KeyboardInterrupt:
        timer.cancel()
        if not timed_out.is_set():
            raise  # you pressed Ctrl+C
    return time.perf_counter() - start, not timed_out.is_set()


# --test: compare with plain search.
def legal(g: Game) -> list[Move]:
    return [(b, c) for b in range(9) for c in range(9) if g.is_legal(b, c)]


def brute(g: Game) -> int:
    if g.winner is not None:
        return -1
    if g.over:
        return 0
    best: int = -1
    for m in legal(g):
        g.play(*m)
        best = max(best, -brute(g))
        g.undo()
        if best == 1:
            break
    return best


def test() -> None:
    # Check answers, then time.
    rng: random.Random = random.Random(0)
    for _ in range(2000):
        g: Game = random_game(rng, rng.randint(1, 9))[0]
        sg.table.clear()
        result: int
        move: Move
        result, move = sg.solve_now(g)
        assert result == brute(g)
        g.play(*move)
        assert -brute(g) == result
    print("2000 positions match brute force")

    for empties in (4, 10, 15, 20):
        games: list[Game] = [random_game(rng, empties)[0] for _ in range(100)]
        times: list[float] = []
        for g in games:
            t: float = time.perf_counter()
            sg.table.clear()
            t = time.perf_counter()
            sg.solve(g, empties)
            times.append(time.perf_counter() - t)
        print(f"{empties} empties: average {sum(times)/len(times)*1000:.2f} ms, worst {max(times)*1000:.2f} ms", flush=True)


# --speedups: build the solver once per switch setting and time each on the same positions.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# (open squares, positions, seed)
SETS = ((32, 200, 102), (34, 200, 103), (36, 80, 104), (38, 24, 105))
SPLIT_SETS = ((38, 24, 105), (40, 16, 106), (42, 10, 9), (44, 6, 10))    # to share between cores
# switches that work together, timed in these combinations too
TOGETHER = (("team_search", "own_small_table"), ("history", "own_small_table"),
            ("history", "team_search", "own_small_table"))


def speed_worker(split: bool) -> None:
    # Run inside a built copy: prints seconds, positions searched and the answers.
    games: list[Game] = []
    for empties, count, seed in SPLIT_SETS if split else SETS:
        rng: random.Random = random.Random(seed)
        games += [random_game(rng, empties)[0] for _ in range(count)]
    total: float = 0.0
    nodes: int = 0
    answers: str = ""
    sg.MAX_TABLE = int(os.environ.get("UTTT_TABLE") or sg.MAX_TABLE)
    for game in games:
        sg.table.clear()
        sg.nodes = 0
        start: float = time.perf_counter()
        result: int = (sg.solve_parallel(game) if split else sg.solve_now(game))[0]
        total += time.perf_counter() - start
        nodes += sg.nodes
        answers += "LDW"[result + 1]
    print("RESULT", total, nodes, answers)


def variants() -> "list[tuple[str, str]]":
    # (name, UTTT_SPEEDUPS): your settings, then each switch changed on its own.
    import build_solver
    now: dict[str, int] = build_solver.speedups()
    found: list[tuple[str, str]] = [("your settings", "")]
    for name in build_solver.SPEEDUPS:
        if name in ("small_table_mb", "small_table_alone_mb"):
            kind: str = "shared" if name == "small_table_mb" else "alone"
            found += [(f"small table {kind} {mb} MB", f"{name}={mb}") for mb in (1, 2, 4, 8) if mb != now[name]]
        elif name == "team_upto":
            continue
        elif name == "blockers_upto":
            found += [(f"blockers up to {depth} filled", f"blockers=1 {name}={depth}") for depth in (62, 70)]
        elif name in ("look_ahead", "small_from"):
            values = (0, 71) if name == "look_ahead" else (55, 59, 63)
            found += [(f"{name} {value}", f"{name}={value}") for value in values if value != now[name]]
        elif name != "hide_tls" or os.name != "nt":
            found.append((f"{name} {'off' if now[name] else 'on'}", f"{name}={1 - now[name]}"))
    for names in TOGETHER:
        if sum(not now[name] for name in names) > 1:     # else one switch covers it
            found.append(("new: " + " + ".join(names), " ".join(f"{name}=1" for name in names)))
    # sg.MAX_TABLE, set when timing rather than when building
    found += [(f"main table {entries / 1e6:g}M entries", f"table={entries}") for entries in (1_500_000, 6_000_000)]
    return found


def build_copy(folder: str, settings: str) -> None:
    # Your files, built with these settings, without touching your own build.
    settings = " ".join(item for item in settings.split() if not item.startswith("table="))
    skip = shutil.ignore_patterns("__pycache__", "uttt.dll", "uttt.so")
    for part in ("core", "run"):
        shutil.copytree(os.path.join(ROOT, part), os.path.join(folder, part), ignore=skip)
    os.mkdir(os.path.join(folder, "data"))
    weights: str = os.path.join(ROOT, "data", "weights.bin")
    if os.path.exists(weights):
        shutil.copy(weights, os.path.join(folder, "data"))
    done = subprocess.run([sys.executable, os.path.join(folder, "run", "build_solver.py")],
                          capture_output=True, text=True, env={**os.environ, "UTTT_SPEEDUPS": settings})
    if done.returncode or "Training failed" in done.stdout:
        raise RuntimeError(done.stdout + done.stderr)


def speed_run(folder: str, busy: int, split: bool, table: str) -> "tuple[float, int, str]":
    # `busy` runs at once: average seconds, positions, answers.
    command: list[str] = [sys.executable, os.path.join(folder, "run", "benchmark.py"),
                          "--speed-worker"] + (["--split"] if split else [])
    running = [subprocess.Popen(command, stdout=subprocess.PIPE, text=True, env={**os.environ, "UTTT_TABLE": table})
               for _ in range(busy)]
    seconds: float = 0.0
    nodes: int = 0
    answers: str = ""
    try:
        for process in running:
            output: str = process.communicate()[0]
            lines: list[str] = [line for line in output.splitlines() if line.startswith("RESULT")]
            if process.returncode or not lines:
                raise RuntimeError("a timing run failed:\n" + output)
            _, taken, searched, answers = lines[0].split()
            seconds += float(taken)
            nodes = int(searched)
    finally:
        for process in running:
            if process.poll() is None:
                process.kill()
    return seconds / busy, nodes, answers


def speedup_series(rounds: int, only: list[str]) -> None:
    import build_solver
    if not build_solver.find_gcc():
        sys.exit("gcc was not found.")
    threads: int = os.cpu_count() or 1
    # (title, solves at once, one solve on every core)
    tests: list[tuple[str, int, bool]] = [("1 solve", 1, False), (f"{threads} solves at once", threads, False),
                                          (f"1 solve on {threads} threads", 1, True)]
    lines: list[str] = []

    def say(line: str = "") -> None:
        print(line, flush=True)
        lines.append(line)

    with tempfile.TemporaryDirectory() as top:
        built: list[tuple[str, str, str]] = []
        chosen = [(name, settings) for number, (name, settings) in enumerate(variants())
                  if not number or not only or any(word in name for word in only)]
        for number, (name, settings) in enumerate(chosen):
            folder: str = os.path.join(top, str(number))
            print(f"Building {name}...", flush=True)
            try:
                build_copy(folder, settings)
                table: str = "".join(item[6:] for item in settings.split() if item.startswith("table="))
                built.append((name, folder, table))
            except RuntimeError as problem:
                say(f"could not build {name}:\n{problem}")
        right: dict[bool, str] = {}
        for title, busy, split in tests:
            best: dict[str, float] = {}
            nodes: dict[str, int] = {}
            wrong: set[str] = set()
            for number in range(rounds):
                print(f"{title}: round {number + 1} of {rounds}...", flush=True)
                for name, folder, table in built:       # in turn, so slow spells hit them all
                    seconds, nodes[name], answers = speed_run(folder, busy, split, table)
                    best[name] = min(seconds, best.get(name, seconds))
                    if answers != right.setdefault(split, answers):
                        wrong.add(name)
            base: str = built[0][0]
            say(f"\n{title} (best of {rounds})")
            say(f"{'version':30} {'seconds':>8} {'faster':>8} {'positions':>13}")
            for name, _, _ in built:
                say(f"{name:30} {best[name]:8.2f} {100 * (best[base] / best[name] - 1):+7.1f}% {nodes[name]:13,}"
                    + ("   WRONG ANSWERS" if name in wrong else ""))
        # are more solves at once worth it? (for hardPos.py)
        if threads > 2:
            say("\nsolves finished per second with your settings")
            for busy in sorted({threads // 2, threads * 3 // 4, threads}):
                seconds = speed_run(built[0][1], busy, False, built[0][2])[0]
                say(f"{busy:>3} at once: {busy * len(right[False]) / seconds:8.0f}")
    path: str = os.path.join(ROOT, "text", "speedups.txt")
    with open(path, "w", encoding="utf-8") as file:
        file.write("\n".join(lines) + "\n")
    print("\nSaved to", path)


def main() -> None:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description="Time the solver on random games.")
    parser.add_argument("--test", action="store_true", help="check the answers are correct")
    parser.add_argument("empties", type=int, nargs="*", default=[])
    parser.add_argument("--games", type=int, default=10, help="random games per step")
    parser.add_argument("--limit", type=float, default=30, help="seconds per game")
    parser.add_argument("--seed", type=int, default=1, help="change to get different games")
    parser.add_argument("--cores", type=int, default=1, help="CPU cores to use")
    parser.add_argument("--warmup", type=float, default=2, help="seconds of warm-up")
    parser.add_argument("--speedups", action="store_true", help="time each speed-up switch")
    parser.add_argument("--rounds", type=int, default=3, help="timing rounds for --speedups")
    parser.add_argument("--only", nargs="+", default=[], help="words picking --speedups versions")
    parser.add_argument("--speed-worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--split", action="store_true", help=argparse.SUPPRESS)
    args: argparse.Namespace = parser.parse_args()
    if args.speed_worker:
        speed_worker(args.split)
        return
    if args.speedups:
        speedup_series(max(1, args.rounds), args.only)
        return
    if args.test:
        test()
        return
    if args.games < 1 or args.limit <= 0:
        parser.error("--games and --limit must be above 0")
    if not all(1 <= n <= 81 for n in args.empties):
        parser.error("open squares must be 1-81")

    records: dict[int, list[Row]] = load_slow()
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
                if args.cores == 1:     # unfinished keeps longer time
                    add_slow(empties, taken if done else max(before, taken), code)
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
                    add_slow(empties, seconds, sg.encode(Game(), moves))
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
        sg.shutdown()
    if slowest_moves:
        print(f"\nSlowest game ({slowest_time:.2f}s), paste into solve mode:")
        print(sg.encode(Game(), slowest_moves))


if __name__ == "__main__":
    main()
