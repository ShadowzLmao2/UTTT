# Learns which moves the C solver should try first, and saves it to weights.bin.
#
#     python train_weights.py                          train until you stop it
#     python train_weights.py --hours 2                stop after 2 hours
#     python train_weights.py --hours 1 --seconds 90   the times are added up
#     python train_weights.py --restart                forget what made it worse before
#
# How it learns: when a move works (wins, or draws when winning is impossible)
# after other moves were tried and failed, the working move's weights go up and the
# failed moves' weights go down. If the first move works, or every move fails,
# nothing changes. (A position where every move draws stops at the first one.)
#
# It always starts from weights.bin, and trains in rounds. After each round the
# result is tested, and if it searches fewer positions than weights.bin on both the
# test positions and on new ones, it is saved at once. If it is worse overall, it
# is thrown away, and the changes it made are remembered in train_history.xz: from
# then on, weights move less in those directions. The memory fades with each
# rejected round, so nothing is ruled out for good.
# Delete weights.bin to go back to the hand-made ordering. Needs gcc.
#
# Training and testing run on all your cores (--cores sets how many). Each core
# learns from its own positions, and what they learned is averaged after every
# 100 positions a core. Cores take those positions one at a time from a shared
# count, so one that gets easy positions does more instead of waiting.
#
# Q (or Ctrl+C) stops training, after testing what the last round learned. Press it
# again to quit straight away.
#
# Improvement is shown for this session and in total (against the hand-made
# ordering) at the start, after each save and at the end. It is measured on
# positions that are never used to decide what gets saved, so it isn't flattering.
#
# "work" is the same score hardest_pos.py gives: lower is better.
import os, sys
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core"))   # game and solver
import sys
sys.dont_write_bytecode = True  # no __pycache__ folders
import argparse
import array
import ctypes
import json
import lzma
import math
import multiprocessing
import os
import random
import shutil
import signal
import subprocess
import time
from collections.abc import Callable
from typing import Any

import fast_solve
import hardest_pos
import solve_game as sg
from game import Game

LOW = (1 << 63) - 1
COUNT = fast_solve.WEIGHT_COUNT
TABLE = 1 << 22                     # solver table entries for each core
Weights = ctypes.c_int16 * COUNT
HISTORY = os.path.join(fast_solve.DATA, "train_history.xz")
FADE = 0.8          # how much of the memory of a bad change is left after the next one
HOLD = 32           # a remembered change of this size halves the movement that way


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


def build_trainer() -> str:
    # Build the C solver with the learning code turned on. Returns the library's path.
    if not fast_solve.find_gcc():
        sys.exit("gcc was not found. On Windows: winget install BrechtSanders.WinLibs.POSIX.UCRT")
    path = os.path.join(fast_solve.CORE, "uttt_train.dll" if os.name == "nt" else "uttt_train.so")
    extra = ["-static"] if os.name == "nt" else ["-fPIC"]
    subprocess.run(["gcc", "-O3", "-march=native", "-shared", "-pthread", "-DUTTT_LIB", "-DUTTT_TRAIN",
                    *extra, os.path.join(fast_solve.CORE, "uttt.c"), "-o", path], check=True)
    return path


def open_trainer(path: str):
    lib = ctypes.CDLL(path)
    u64, i = ctypes.c_uint64, ctypes.c_int
    lib.uttt_init.argtypes = [u64]
    lib.uttt_search.argtypes = [u64] * 4 + [i] * 8 + [fast_solve.CHECK, ctypes.POINTER(i), ctypes.POINTER(u64)]
    if not lib.uttt_init(TABLE):
        raise MemoryError("not enough memory for the table: try fewer --cores")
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


# ---- what runs on the other cores ----

class Worker(Watch):
    # A Watch that reads the presses counted by the main process.
    def __init__(self, flag) -> None:
        super().__init__()
        self.flag = flag

    def stopped(self) -> bool:
        return self.flag.value >= self.limit


worker: tuple       # (library, Worker, work rate), set in each worker process
taken: Any              # positions of this batch the cores have started on, shared by all


def start_worker(path: str, flag, rate: float, count) -> None:
    global worker, taken
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    worker, taken = (open_trainer(path), Worker(flag), rate), count


def next_position(batch: int) -> int | None:
    # The number of the next position nobody has started, or None if there is none.
    with taken.get_lock():
        if taken.value >= batch:
            return None
        taken.value += 1
        return taken.value - 1


def learn_task(weights: bytes, seed: int, batch: int, open_range, learn_filled: int, end: float):
    # Learn from positions of the batch until the cores have started them all,
    # starting from these weights. Gives the new weights, the positions done and
    # their work.
    lib, watch, rate = worker
    watch.limit = 1
    buffer = Weights.from_buffer_copy(weights)
    lib.uttt_set_weights(buffer, COUNT)
    lib.uttt_train_depth(learn_filled)
    done = work = 0
    try:
        while time.time() < end and (number := next_position(batch)) is not None:
            state = positions(seed + number, 1, *open_range)[0]
            work += solve(lib, state, watch, rate)[2]
            done += 1
    except Stopped:
        pass
    lib.uttt_get_weights(buffer)
    return bytes(buffer), done, work


def test_task(weights: bytes, state):
    # Solve one test position with learning off. None if told to stop.
    lib, watch, rate = worker
    watch.limit = 2
    lib.uttt_set_weights(Weights.from_buffer_copy(weights), COUNT)
    lib.uttt_train_depth(0)
    try:
        return solve(lib, state, watch, rate)
    except Stopped:
        return None


# ---- the main process ----

class Team:
    def __init__(self, pool, cores: int, flag, taken) -> None:
        self.pool, self.cores, self.flag, self.taken = pool, cores, flag, taken

    def wait(self, jobs: list, watch: Watch, progress: Callable[[int], str]) -> list:
        # The results of all the jobs. Passes key presses on to the workers.
        while True:
            stop = watch.stopped()
            self.flag.value = watch.presses
            if stop and watch.limit > 1:
                raise Stopped
            ready = sum(job.ready() for job in jobs)
            if ready == len(jobs):
                return [job.get() for job in jobs]
            show(progress(ready))
            time.sleep(0.05)


def measure(team: Team, weights: list, tests: list, watch: Watch, label: str,
            likely: list | None = None) -> list[list[tuple[int, int, int]]]:
    # Solve the test positions with each of these weights, all spread over the
    # cores together. `likely` holds earlier results for the same positions: the
    # biggest go first, so that one isn't left running alone at the end.
    order = list(range(len(tests)))
    if likely:
        order.sort(key=lambda i: likely[i][1], reverse=True)
    packed = [bytes(Weights(*w)) for w in weights]
    jobs: dict = {}
    for i in order:
        for n, data in enumerate(packed):
            jobs[n, i] = team.pool.apply_async(test_task, (data, tests[i]))
    team.wait(list(jobs.values()), watch, lambda n: f"{label} {bar(n / len(jobs))} {n}/{len(jobs)}")
    show("")
    found = [[jobs[n, i].get() for i in range(len(tests))] for n in range(len(packed))]
    if any(None in results for results in found):
        raise Stopped
    return found


def combine(start, results: list[bytes]):
    # Each weight moves by the average change of the cores that changed it.
    total: dict[int, list[int]] = {}
    old = start[:]
    for packed in results:
        for i, (before, after) in enumerate(zip(old, Weights.from_buffer_copy(packed))):
            if before != after:
                entry = total.setdefault(i, [0, 0])
                entry[0] += after - before
                entry[1] += 1
    merged = Weights(*old)
    for i, (change, count) in total.items():
        merged[i] = old[i] + round(change / count)
    return merged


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


def improvement(before: list, now: list) -> str:
    # How many fewer (or more) positions are searched now than before.
    if before == now:
        return "no change"
    whole, typical = compare(before, now)
    return f"{percent(whole)} positions searched in total, {percent(typical)} on a typical position"


def show_progress(hand_made: list, start: list, now: list) -> None:
    say(f"    Improvement this session: {improvement(start, now)}")
    say(f"    Improvement in total:     {improvement(hand_made, now)}  (against no training)")


def load_history() -> tuple[dict, "array.array"]:
    # (counts of rounds, for each weight the changes that made things worse).
    counts = {"rounds": 0, "kept": 0, "rejected": 0, "positions": 0}
    bad = array.array("f", bytes(4 * COUNT))
    if os.path.exists(HISTORY):
        try:
            with lzma.open(HISTORY) as file:
                saved = json.loads(file.readline())
                values = array.array("f", file.read())
            if len(values) == COUNT:
                return {**counts, **saved}, values
        except (OSError, ValueError, lzma.LZMAError):
            pass
        say("train_history.xz can't be used, so it is started again.")
    return counts, bad


def save_history(counts: dict, bad: "array.array") -> None:
    # A new file is swapped in, so closing the window can't leave half a file.
    with lzma.open(HISTORY + ".tmp", "wb", preset=1) as file:
        file.write(json.dumps(counts).encode() + b"\n" + bad.tobytes())
    os.replace(HISTORY + ".tmp", HISTORY)


def hold_back(before, after, bad) -> None:
    # Shrink the parts of a change that go the same way as ones that made it worse.
    for i, (old, new, was) in enumerate(zip(before[:], after[:], bad)):
        if old != new and (new - old) * was > 0:
            after[i] = old + int((new - old) / (1 + abs(was) / HOLD))


def main() -> None:
    parser = argparse.ArgumentParser(description="Train the C solver's move-ordering weights. "
                                                 "Runs until you press Q unless a time is given.")
    parser.add_argument("--hours", type=float, default=0, help="stop after this many hours")
    parser.add_argument("--minutes", type=float, default=0, help="added to --hours")
    parser.add_argument("--seconds", type=float, default=0, help="added to --hours and --minutes")
    parser.add_argument("--cores", type=int, default=os.cpu_count() or 1, help="cores to use (default: all)")
    parser.add_argument("--restart", action="store_true", help="forget what made it worse before")
    parser.add_argument("--open", type=int, nargs=2, default=(30, 35), metavar=("LOW", "HIGH"),
                        help="open squares in the training positions (default 30 35)")
    parser.add_argument("--learn-filled", type=int, default=55,
                        help="only learn where at most this many squares are filled (default 55)")
    parser.add_argument("--check-every", type=int, default=2000, help="positions in a round")
    parser.add_argument("--tests", type=int, default=100, help="positions in each test set")
    args = parser.parse_args()
    if min(args.hours, args.minutes, args.seconds) < 0:
        parser.error("times can't be negative")
    args.cores = min(args.cores, 60)        # Windows can't wait on more processes
    if args.cores < 1:
        parser.error("--cores must be above 0")
    if args.check_every < 1 or args.tests < 1:
        parser.error("--check-every and --tests must be above 0")
    args.limit = args.hours * 3600 + args.minutes * 60 + args.seconds     # 0: forever
    if args.restart and os.path.exists(HISTORY):
        os.remove(HISTORY)

    path = build_trainer()
    rate = hardest_pos.factor()     # turns counts into the records' work score
    watch = Watch()
    flag = multiprocessing.RawValue(ctypes.c_int, 0)
    taken = multiprocessing.Value(ctypes.c_int, 0)
    old_handler = signal.signal(signal.SIGINT, lambda *_: watch.press())
    try:
        with multiprocessing.Pool(args.cores, start_worker, (path, flag, rate, taken)) as pool, \
                hardest_pos.keyboard() as pressed:
            watch.pressed = pressed
            train(args, Team(pool, args.cores, flag, taken), watch)
    except Stopped:
        say("Stopped. What was saved before this is kept.")
    finally:
        signal.signal(signal.SIGINT, old_handler)


def train(args, team: Team, watch: Watch) -> None:
    best = fast_solve.load_weights() or array.array("h", bytes(2 * COUNT))
    counts, bad = load_history()
    say("Preparing test positions... (Q quits)")
    picking = positions(2, args.tests, 34, 40)
    best_results = measure(team, [best], picking, watch, "preparing")[0]
    # The same positions every run, and never used to choose what is saved.
    report = positions(3, args.tests * 2, 34, 40)
    hand_made, start = measure(team, [array.array("h", bytes(2 * COUNT)), best], report, watch, "preparing")
    now = start
    say("So far:")
    show_progress(hand_made, start, now)

    rng = random.Random()
    previous = Weights(*best)
    end = time.time() + args.limit if args.limit else math.inf
    length = f"for {args.limit:,.0f} seconds" if args.limit else "until you stop it"
    say(f"Training {length} on {team.cores} cores. Q stops.")

    while time.time() < end and not watch.presses:
        number_of_round = counts["rounds"] + 1
        total = [0] * COUNT     # the average over the round is steadier than the latest
        snapshots = done = 0
        work = 0
        watch.limit = 1
        watch.note = "Testing what was learned. Press Q again to quit."
        try:
            while done < args.check_every and time.time() < end:
                left = min(100 * team.cores, args.check_every - done)
                packed = bytes(previous)
                team.taken.value = 0
                task = (packed, rng.randrange(1 << 62), left, args.open, args.learn_filled, end)
                jobs = [team.pool.apply_async(learn_task, task) for _ in range(team.cores)]
                each = f"  work {work // done:,} a position" if done else ""
                results = team.wait(jobs, watch, lambda _: f"round {number_of_round} "
                                    f"{bar((done + team.taken.value) / args.check_every)} "
                                    f"{done + team.taken.value:,} positions{each}")
                learned = sum(n for _, n, _ in results)
                if not learned:
                    break
                buffer = combine(previous, [packed for packed, n, _ in results if n])
                hold_back(previous, buffer, bad)
                ctypes.memmove(previous, buffer, ctypes.sizeof(buffer))
                total = [t + w for t, w in zip(total, buffer)]
                snapshots += 1
                done += learned
                work += sum(w for _, _, w in results)
                counts["positions"] += learned
        except Stopped:
            pass
        show("")
        if not snapshots:
            break

        watch.limit = 2     # one press lets the test finish
        watch.note = "Stopping after this test. Press Q again to quit."
        candidate = array.array("h", (round(t / snapshots) for t in total))
        after = measure(team, [candidate], picking, watch, "testing", best_results)[0]
        whole, typical = compare(best_results, after)
        say(f"Round {number_of_round} ({done:,} positions): {percent(whole)} searched in total, "
            f"{percent(typical)} on a typical position than weights.bin")
        if whole < 1 and typical < 1:       # check it on positions it wasn't picked on
            final = positions(random.SystemRandom().randrange(1 << 62), args.tests * 2, 34, 40)
            old, new = measure(team, [best, candidate], final, watch, "new positions")
            whole, typical = compare(old, new)
            say(f"    New positions: {percent(whole)} in total, {percent(typical)} typical")

        counts["rounds"] += 1
        if whole < 1 and typical < 1:
            counts["kept"] += 1
            best, best_results = candidate, after
            fast_solve.save_weights(best)
            say("    Better on both, so weights.bin is saved.")
            try:
                now = measure(team, [best], report, watch, "measuring improvement", start)[0]
                show_progress(hand_made, start, now)
            except Stopped:     # stopped twice: the weights are saved all the same
                now = None
        if whole * typical > 1:     # worse overall: remember it and go back
            counts["rejected"] += 1
            for i, (new_value, old_value) in enumerate(zip(candidate, best)):
                bad[i] = bad[i] * FADE + (new_value - old_value)
            say("    Worse, so it is thrown away and remembered.")
            ctypes.memmove(previous, Weights(*best), ctypes.sizeof(previous))
        elif not (whole < 1 and typical < 1):
            say("    Not clearly better yet, so training carries on.")
        save_history(counts, bad)
        if now is None:
            break

    say(f"So far: {counts['rounds']} rounds, {counts['kept']} saved, {counts['rejected']} thrown away, "
        f"{counts['positions']:,} positions. Run python fast_solve.py once if uttt.dll is older than weights.bin.")
    if now is not None:
        show_progress(hand_made, start, now)


if __name__ == "__main__":
    main()
