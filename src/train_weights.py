# Learns which moves the C solver should try first, and saves it to weights.bin.
#
#     python train_weights.py                 train for 30 minutes
#     python train_weights.py --minutes 120   train longer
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
#
# Q (or Ctrl+C) stops training at once, then checks what was learned and saves it
# if it is better. Press it again to quit straight away without saving.
#
# "work" is the same score hardest_pos.py gives: lower is better.
import sys
sys.dont_write_bytecode = True  # no __pycache__ folders
import argparse
import array
import ctypes
import math
import os
import random
import shutil
import signal
import subprocess
import time
from collections.abc import Callable

import build
import fast_solve
import hardest_pos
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
    lib.uttt_search.argtypes = [u64] * 4 + [i] * 8 + [fast_solve.CHECK, ctypes.POINTER(i), ctypes.POINTER(u64)]
    if not lib.uttt_init(sg.MAX_TABLE):
        sys.exit("not enough memory for the table")
    return lib


class Stopped(Exception):
    pass


class Watch:
    # Counts presses of Q and Ctrl+C. The C search asks it every few milliseconds
    # whether to give up.
    def __init__(self) -> None:
        self.presses = 0
        self.limit = 1              # presses that stop the search running now
        self.note = "Quitting."     # what to say at the first press
        self.pressed: Callable[[], bool] = lambda: False
        self.looked = 0.0
        self.check = fast_solve.CHECK(lambda: int(self.stopped()))

    def press(self) -> None:
        self.presses += 1
        say(self.note if self.presses == 1 else "Quitting.")

    def stopped(self) -> bool:
        if time.monotonic() - self.looked >= 0.05:
            self.looked = time.monotonic()
            if self.pressed():
                self.press()
        return self.presses >= self.limit


def show(text: str) -> None:
    # Redraw the progress line. Skipped if the output is going to a file.
    if sys.stdout.isatty():
        width = shutil.get_terminal_size().columns - 1
        print(f"\r{text[:width]:<{width}}", end="\r" if not text else "", flush=True)


def say(text: str) -> None:
    show("")
    print(text, flush=True)


def bar(share: float) -> str:
    filled = int(min(1.0, max(0.0, share)) * 20)
    return f"[{'#' * filled}{'-' * (20 - filled)}]"


def solve(lib, state, watch: Watch, rate: float) -> tuple[int, int, int]:
    # (result, positions searched, work score), from an empty table.
    lib.uttt_clear()
    lib.uttt_new_solve()
    counts = (ctypes.c_uint64 * 2)()
    lib.uttt_work(counts)       # start the counts from zero
    mine, theirs, *rest = state
    move, searched = ctypes.c_int(), ctypes.c_uint64()
    total, result = 0, -1
    for goal in (1, 0):
        if watch.stopped():
            raise Stopped
        value = lib.uttt_search(mine & LOW, mine >> 63, theirs & LOW, theirs >> 63, *rest, goal - 1, goal,
                                watch.check, ctypes.byref(move), ctypes.byref(searched))
        if value == -2:         # told to give up
            raise Stopped
        total += searched.value
        if value >= goal:
            result = goal
            break
    lib.uttt_work(counts)
    nanoseconds = hardest_pos.EXPANDED_NS * counts[0] + hardest_pos.PROBE_NS * counts[1]
    return result, total, max(1, round(nanoseconds * rate / 1000))


def measure(lib, weights, tests: list, watch: Watch, rate: float, label: str) -> list[tuple[int, int, int]]:
    # Solve the test positions with these weights and learning off.
    lib.uttt_set_weights(Weights(*weights), COUNT)
    lib.uttt_train_depth(0)
    found: list = []
    work = 0
    for state in tests:
        show(f"{label} {bar(len(found) / len(tests))} {len(found)}/{len(tests)}  work {work:,}")
        found.append(solve(lib, state, watch, rate))
        work += found[-1][2]
    show("")
    return found


def work_of(results: list) -> int:
    return sum(work for _, _, work in results)


def compare(before: list, after: list) -> tuple[float, float]:
    # (all positions searched, typical position), after divided by before.
    if [r for r, _, _ in before] != [r for r, _, _ in after]:
        sys.exit("The answers changed, which should be impossible. Nothing was saved.")
    total = sum(n for _, n, _ in after) / sum(n for _, n, _ in before)
    typical = math.exp(sum(math.log((a + 1) / (b + 1)) for (_, b, _), (_, a, _) in zip(before, after)) / len(before))
    return total, typical


def percent(ratio: float) -> str:
    return f"{abs(ratio - 1):.1%} {'fewer' if ratio < 1 else 'more'}"


def verdict(whole: float, typical: float) -> str:
    # What a result means. Searching fewer positions is better, and weights are
    # only kept if they do on both measures.
    if whole < 1 and typical < 1:
        return "GOOD: fewer positions searched on both measures"
    if whole > 1 and typical > 1:
        return "BAD: more positions searched on both measures"
    if whole < 1:
        return "NOT GOOD ENOUGH: better in total, but not on a typical position"
    if typical < 1:
        return "NOT GOOD ENOUGH: better on a typical position, but not in total"
    return "NO BETTER than your current weights"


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
    rate = hardest_pos.factor()     # turns counts into the records' work score
    watch = Watch()
    old_handler = signal.signal(signal.SIGINT, lambda *_: watch.press())
    try:
        with hardest_pos.keyboard() as pressed:
            watch.pressed = pressed
            train(args, lib, watch, rate)
    except Stopped:
        say("Nothing was saved.")
    finally:
        signal.signal(signal.SIGINT, old_handler)


def train(args, lib, watch: Watch, rate: float) -> None:
    current = fast_solve.load_weights() or array.array("h", bytes(2 * COUNT))
    say("Preparing test positions... (Q quits)")
    picking = positions(2, args.tests, 34, 40)
    picking_before = measure(lib, current, picking, watch, rate, "preparing")

    lib.uttt_set_weights(Weights(*(current if args.resume else [0] * COUNT)), COUNT)
    rng = random.Random()
    buffer = Weights()
    total = [0] * COUNT     # the average of the weights over time is steadier than the latest
    snapshots = done = 0
    checked = 0
    best, best_score = None, 1.0
    recent = 0              # average work score of the last 100 training positions

    def check() -> None:
        # Test the average weights, keeping them if they are the best so far.
        nonlocal checked, best, best_score
        watch.limit = 2     # one press lets this check finish
        watch.note = "Stopping after this check. Press Q again to quit without saving."
        checked = done
        latest = Weights(*buffer)
        average = array.array("h", (round(t / snapshots) for t in total))
        after = measure(lib, average, picking, watch, rate, "checking")
        whole, typical = compare(picking_before, after)
        score = math.sqrt(whole * typical)
        say(f"{done} positions: {percent(whole)} searched in total, {percent(typical)} on a typical position, "
            f"work {work_of(after):,} (current weights {work_of(picking_before):,})")
        outcome = verdict(whole, typical)
        if whole < 1 and typical < 1:
            if score < best_score:
                best, best_score = average, score
                outcome += ". Best so far, so it is kept for the final check."
            else:
                outcome += ", but an earlier check was better."
        say(f"    {outcome}")
        lib.uttt_set_weights(latest, COUNT)     # carry on where training was

    seconds = args.minutes * 60
    end = time.time() + seconds
    say(f"Training for {args.minutes:g} minutes. Q stops early.")
    while time.time() < end and not watch.presses:
        watch.limit = 1
        watch.note = "Checking what was learned. Press Q again to quit without saving."
        lib.uttt_train_depth(args.learn_filled)
        work = 0
        try:
            for number, state in enumerate(positions(rng.randrange(1 << 62), 100, *args.open)):
                average_work = f"  work {recent:,} a position" if recent else ""
                show(f"training {bar(1 - (end - time.time()) / seconds)} {done + number:,} positions{average_work}")
                work += solve(lib, state, watch, rate)[2]
        except Stopped:
            break
        recent = round(work / 100)
        done += 100
        lib.uttt_get_weights(buffer)
        total = [t + w for t, w in zip(total, buffer)]
        snapshots += 1
        if done - checked >= args.check_every:
            check()
    show("")
    if done > checked:      # learned something since the last check
        check()

    if best is None:
        say("No check beat what you have now, so nothing was saved.")
        return
    watch.limit = 2
    watch.note = "Finishing the final check. Press Q again to quit without saving."
    say("Final check on new positions...")
    final = positions(random.SystemRandom().randrange(1 << 62), args.tests * 2, 34, 40)
    before = measure(lib, current, final, watch, rate, "final, old")
    after = measure(lib, best, final, watch, rate, "final, new")
    whole, typical = compare(before, after)
    say(f"New positions: {percent(whole)} searched in total, {percent(typical)} on a typical position, "
        f"work {work_of(after):,} (current weights {work_of(before):,})")
    say(f"    {verdict(whole, typical)}")
    if whole < 1 and typical < 1:
        fast_solve.save_weights(best)
        say("Saved weights.bin. Run python build.py once if uttt.dll is older than this file.")
    else:
        say("The gain did not hold up on new positions, so nothing was saved.")


if __name__ == "__main__":
    main()
