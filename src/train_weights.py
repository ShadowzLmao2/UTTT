# Learns which moves the C solver should try first, and saves it to weights.bin.
#
#     python train_weights.py                 train for 30 minutes
#     python train_weights.py --minutes 120   train longer (Ctrl+C stops early and still checks)
#     python train_weights.py --resume        start from the weights.bin you already have
#
# How it learns: when a move works (wins, or draws when winning is impossible)
# after other moves were tried and failed, the working move's weights go up and the
# failed moves' weights go down. If the first move works, or every move fails,
# nothing changes. (A position where every move draws stops at the first one.)
#
# The weights are only saved if they search fewer positions than what you have now,
# both on the positions used to pick them and on a final set never seen before.
# Delete weights.bin to go back to the hand-made ordering. Needs gcc.
import sys
sys.dont_write_bytecode = True  # no __pycache__ folders
import argparse
import array
import ctypes
import math
import os
import random
import subprocess
import time

import build
import fast_solve
import solve_game as sg
from game import Game

LOW = (1 << 63) - 1
COUNT = fast_solve.WEIGHT_COUNT
Weights = ctypes.c_int16 * COUNT


def positions(seed: int, count: int, low: int, high: int) -> list:
    # Random positions with low to high open squares, as the arguments of search().
    rng = random.Random(seed)
    found: list = []
    while len(found) < count:
        empties = rng.randint(low, high)
        game = Game()
        while not game.over and sg.playable_empties(game) > empties:
            game.play(*rng.choice([(b, c) for b in range(9) for c in range(9) if game.is_legal(b, c)]))
        if not game.over:
            found.append(sg.pack(game))
    return found


def load_trainer():
    # Build the C solver with the learning code turned on, and load it.
    if not build.find_gcc():
        sys.exit("gcc was not found. On Windows: winget install BrechtSanders.WinLibs.POSIX.UCRT")
    path = os.path.join(fast_solve.HERE, "uttt_train.dll" if os.name == "nt" else "uttt_train.so")
    extra = ["-static"] if os.name == "nt" else ["-fPIC"]
    subprocess.run(["gcc", "-O3", "-march=native", "-shared", "-pthread", "-DUTTT_LIB", "-DUTTT_TRAIN",
                    *extra, os.path.join(fast_solve.HERE, "uttt.c"), "-o", path], check=True)
    lib = ctypes.CDLL(path)
    u64, i = ctypes.c_uint64, ctypes.c_int
    lib.uttt_init.argtypes = [u64]
    lib.uttt_search.argtypes = [u64] * 4 + [i] * 8 + [ctypes.c_void_p, ctypes.POINTER(i), ctypes.POINTER(u64)]
    if not lib.uttt_init(sg.MAX_TABLE):
        sys.exit("not enough memory for the table")
    return lib


def solve(lib, state) -> tuple[int, int]:
    # (result, positions searched), from an empty table.
    lib.uttt_clear()
    lib.uttt_new_solve()
    mine, theirs, *rest = state
    move, searched = ctypes.c_int(), ctypes.c_uint64()
    total = 0
    for goal in (1, 0):
        value = lib.uttt_search(mine & LOW, mine >> 63, theirs & LOW, theirs >> 63, *rest, goal - 1, goal,
                                None, ctypes.byref(move), ctypes.byref(searched))
        total += searched.value
        if value >= goal:
            return goal, total
    return -1, total


def measure(lib, weights, tests: list) -> list[tuple[int, int]]:
    # Solve the test positions with these weights and learning off.
    lib.uttt_set_weights(Weights(*weights), COUNT)
    lib.uttt_train_depth(0)
    return [solve(lib, state) for state in tests]


def compare(before: list, after: list) -> tuple[float, float]:
    # (all positions searched, typical position), after divided by before.
    if [r for r, _ in before] != [r for r, _ in after]:
        sys.exit("The answers changed, which should be impossible. Nothing was saved.")
    total = sum(n for _, n in after) / sum(n for _, n in before)
    typical = math.exp(sum(math.log((a + 1) / (b + 1)) for (_, b), (_, a) in zip(before, after)) / len(before))
    return total, typical


def percent(ratio: float) -> str:
    return f"{abs(ratio - 1):.1%} {'fewer' if ratio < 1 else 'more'}"


def main() -> None:
    parser = argparse.ArgumentParser(description="Train the C solver's move-ordering weights.")
    parser.add_argument("--minutes", type=float, default=30, help="how long to train (default 30)")
    parser.add_argument("--resume", action="store_true", help="start from the current weights.bin")
    parser.add_argument("--open", type=int, nargs=2, default=(30, 35), metavar=("LOW", "HIGH"),
                        help="open squares in the training positions (default 30 35)")
    parser.add_argument("--learn-filled", type=int, default=55,
                        help="only learn where at most this many squares are filled (default 55)")
    parser.add_argument("--check-every", type=int, default=2000, help="positions between checks")
    parser.add_argument("--tests", type=int, default=100, help="positions in each test set")
    args = parser.parse_args()

    lib = load_trainer()
    current = fast_solve.load_weights() or array.array("h", bytes(2 * COUNT))
    print("Preparing test positions...", flush=True)
    picking = positions(2, args.tests, 34, 40)
    picking_before = measure(lib, current, picking)

    lib.uttt_set_weights(Weights(*(current if args.resume else [0] * COUNT)), COUNT)
    rng = random.Random()
    buffer = Weights()
    total = [0] * COUNT     # the average of the weights over time is steadier than the latest
    snapshots = done = 0
    checked = 0
    best, best_score = None, 1.0
    end = time.time() + args.minutes * 60
    print(f"Training for {args.minutes:g} minutes. Ctrl+C stops early.", flush=True)
    try:
        while time.time() < end:
            lib.uttt_train_depth(args.learn_filled)
            for state in positions(rng.randrange(1 << 62), 100, *args.open):
                solve(lib, state)
            done += 100
            lib.uttt_get_weights(buffer)
            total = [t + w for t, w in zip(total, buffer)]
            snapshots += 1
            if done - checked >= args.check_every or time.time() >= end:
                checked = done
                latest = Weights(*buffer)
                average = array.array("h", (round(t / snapshots) for t in total))
                whole, typical = compare(picking_before, measure(lib, average, picking))
                score = math.sqrt(whole * typical)
                print(f"{done} positions: {percent(whole)} searched in total, "
                      f"{percent(typical)} on a typical position", flush=True)
                if whole < 1 and typical < 1 and score < best_score:
                    best, best_score = average, score
                lib.uttt_set_weights(latest, COUNT)     # carry on where training was
    except KeyboardInterrupt:
        print("\nStopping.")

    if best is None:
        print("No check beat what you have now, so nothing was saved.")
        return
    print("Final check on new positions...", flush=True)
    final = positions(random.SystemRandom().randrange(1 << 62), args.tests * 2, 34, 40)
    whole, typical = compare(measure(lib, current, final), measure(lib, best, final))
    print(f"New positions: {percent(whole)} searched in total, {percent(typical)} on a typical position")
    if whole < 1 and typical < 1:
        fast_solve.save_weights(best)
        print("Saved weights.bin. Run python build.py once if uttt.dll is older than this file.")
    else:
        print("The gain did not hold up on new positions, so nothing was saved.")


if __name__ == "__main__":
    main()
