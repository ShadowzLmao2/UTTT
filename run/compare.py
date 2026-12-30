# Times the C solver before and after changes, on the same positions.
#
#     python run/compare.py              old solver against the current one
#     python run/compare.py --flags      also try some compiler options
#     python run/compare.py --tables     also try other small-table sizes
#     python run/compare.py --busy 12    12 solves at once, like hardPos.py
#     python run/compare.py --split      one solve on every core (with --tables)
#
# Each version is built in a temporary folder the way build_solver.py builds it,
# so your own build is not touched. Close other programs while it runs.
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "core"), os.path.join(ROOT, "run")]
import argparse
import random
import shutil
import subprocess
import tempfile
import time
import urllib.request

OLD = "1eeb389"     # the commit before the 2026-12-30 changes
OLD_URL = "https://raw.githubusercontent.com/ShadowzLmao2/UTTT/{}/core/uttt.c"
# (open squares, positions, seed)
SETS = ((32, 100, 102), (34, 100, 103), (36, 40, 104), (38, 12, 105))
SPLIT_SETS = ((38, 12, 105), (40, 8, 106))       # big enough to share between cores


def worker(split: bool) -> None:
    # Run inside a built copy: prints "seconds positions".
    import solver as sg
    from game import Game
    games = []
    for empties, count, seed in SPLIT_SETS if split else SETS:
        rng = random.Random(seed)
        found = 0
        while found < count:
            game = Game()
            while not game.over and sg.playable_empties(game) > empties:
                game.play(*rng.choice([(b, c) for b in range(9) for c in range(9) if game.is_legal(b, c)]))
            if not game.over:
                games.append(game)
                found += 1
    total, nodes = 0.0, 0
    for game in games:
        sg.table.clear()
        sg.nodes = 0
        start = time.perf_counter()
        if split:
            sg.solve_parallel(game)
        else:
            sg.solve(game, 81)
        total += time.perf_counter() - start
        nodes += sg.nodes
    print("RESULT", total, nodes)


def old_source() -> str:
    # From git, or from GitHub if this folder is not a clone.
    try:
        return subprocess.run(["git", "show", OLD + ":core/uttt.c"], cwd=ROOT, check=True,
                              capture_output=True, text=True).stdout
    except (OSError, subprocess.CalledProcessError):
        with urllib.request.urlopen(OLD_URL.format(OLD), timeout=30) as reply:
            return reply.read().decode()


def build(folder: str, source: str, flags: "list[str]") -> None:
    skip = shutil.ignore_patterns("__pycache__", "uttt.dll", "uttt.so")
    for part in ("core", "run"):
        shutil.copytree(os.path.join(ROOT, part), os.path.join(folder, part), ignore=skip)
    os.mkdir(os.path.join(folder, "data"))
    weights = os.path.join(ROOT, "data", "weights.bin")
    if os.path.exists(weights):
        shutil.copy(weights, os.path.join(folder, "data"))
    with open(os.path.join(folder, "core", "uttt.c"), "w", newline="\n") as file:
        file.write(source.replace("\r\n", "\n"))
    script = os.path.join(folder, "run", "build_solver.py")
    if flags:
        with open(script, encoding="utf-8") as file:
            text = file.read()
        assert '"-march=native",' in text
        added = "".join(f' "{flag}",' for flag in flags)
        with open(script, "w", encoding="utf-8") as file:
            file.write(text.replace('"-march=native",', '"-march=native",' + added))
    done = subprocess.run([sys.executable, script], capture_output=True, text=True)
    if done.returncode or "Training failed" in done.stdout:
        raise RuntimeError(done.stdout + done.stderr)


def timed(folder: str, busy: int, split: bool) -> "tuple[float, int]":
    # Average seconds of `busy` simultaneous runs, and the positions searched.
    command = [sys.executable, os.path.join(folder, "run", "compare.py"), "--time"] + (["--split"] if split else [])
    running = [subprocess.Popen(command, stdout=subprocess.PIPE, text=True) for _ in range(busy)]
    seconds, nodes = 0.0, 0
    for process in running:
        output = process.communicate()[0]
        line = [line for line in output.splitlines() if line.startswith("RESULT")]
        if process.returncode or not line:
            raise RuntimeError("a timing run failed:\n" + output)
        seconds += float(line[0].split()[1])
        nodes = int(line[0].split()[2])
    return seconds / busy, nodes


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--flags", action="store_true")
    parser.add_argument("--tables", action="store_true")
    parser.add_argument("--busy", type=int, default=1)
    parser.add_argument("--split", action="store_true")
    parser.add_argument("--rounds", type=int, default=5)
    args = parser.parse_args()
    import build_solver
    if not build_solver.find_gcc():
        sys.exit("gcc was not found.")
    with open(os.path.join(ROOT, "core", "uttt.c"), encoding="utf-8") as file:
        now = file.read()
    versions = [("old", old_source(), []), ("current", now, [])]
    if os.name == "nt":
        # pass arguments in registers, as Linux does
        changed = now
        for name in ("static int search(Thread", "static int known_good("):
            assert name in changed
            changed = changed.replace(name, name.replace("static int", "static __attribute__((sysv_abi)) int"))
        versions.append(("current+sysv", changed, []))
    if args.flags:
        for flag in ("-funroll-loops", "-fipa-pta", "-fno-asynchronous-unwind-tables"):
            versions.append((flag, now, [flag]))
    if args.tables:
        for bits in (15, 16, 18, 19):
            versions.append((f"small table {32 << bits >> 20} MB", now, [f"-DSMALL_BITS={bits}"]))
    with tempfile.TemporaryDirectory() as top:
        built = []
        for number, (name, source, flags) in enumerate(versions):
            folder = os.path.join(top, str(number))
            print(f"Building {name}...", flush=True)
            try:
                build(folder, source, flags)
            except RuntimeError as problem:
                print(f"  could not build {name}:\n{problem}")
                continue
            built.append((name, folder))
        best: "dict[str, float]" = {}
        nodes: "dict[str, int]" = {}
        for round_number in range(args.rounds):
            print(f"Timing round {round_number + 1} of {args.rounds}...", flush=True)
            # in turn, so slow spells hit every version
            for name, folder in built:
                seconds, nodes[name] = timed(folder, args.busy, args.split)
                best[name] = min(seconds, best.get(name, seconds))
    first = built[0][0]
    print(f"\n{os.cpu_count()} threads, {args.busy} at once, best of {args.rounds}")
    print(f"{'version':34} {'seconds':>8} {'speed':>8} {'positions':>12}")
    for name, _ in built:
        print(f"{name:34} {best[name]:8.2f} {100 * (best[first] / best[name] - 1):+7.1f}% {nodes[name]:12,}")


if __name__ == "__main__":
    if "--time" in sys.argv:
        worker("--split" in sys.argv)
    else:
        main()
