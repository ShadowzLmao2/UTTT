# Finds the hardest position to solve for a number of open squares.
#
#     python hardPos.py 30                 Q/Ctrl+C: stop. N: next number at once
#                                                            (busy cores finish first; S: drop their positions)
#     python hardPos.py 30 --cores 4
#     python hardPos.py 30 --time 600     stop after 10 minutes
#     python hardPos.py 30 --tries 1000   stop after 1000 positions
#     python hardPos.py 30 --start CODE   build on a record
#     python hardPos.py --add CODE        save your position if it's in the top two
#     python hardPos.py 30 --no-shorten   don't shorten new record codes
#
# Several numbers cycle in order, each given --time and/or --tries, until Q:
#     python hardPos.py 2-81 --time 60
#     python hardPos.py 40-30 --tries 500
#     python hardPos.py 36,38,20-25 --time 600 --tries 1000   first limit wins
#     python hardPos.py 9-45 --time 600 --split 3   three at once
#     python hardPos.py                  resume
#     python hardPos.py --progress       totals
#
# No position is solved twice: totals and best positions are in progress.txt, solved ones in
# data/searched. A list resumes where it stopped (--restart: from the beginning).
#
# Score = solve time estimated from work counts, so luck and hardware don't matter.
# New positions mostly vary hard ones, likeliest first (learned).
# Records: records.txt (searches build on them), runners-up: second_records.txt.
# Stops when no new positions remain.
import os, sys
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core"))   # game and solver
import sys
import argparse
import hashlib
import itertools
import json
import math
import multiprocessing
import operator
import os
import random
import shutil
import signal
import time
from collections import deque
from contextlib import contextmanager
from collections.abc import Callable, Iterator, MutableSequence
from multiprocessing.pool import AsyncResult, Pool
from types import FrameType

import solver as sg
from solve_position import from_moves
from game import Game, Move, WINS, FULL
from build_solver import CORE, DATA, ROOT, TEXT

PROGRESS: str = os.path.join(TEXT, "progress.txt")
NEEDS_TIME: int = 40        # above this may never finish
KEEP: int = 10              # best kept to build on
FRESH: float = 0.25         # share from new random games
GIVE_UP: int = 100_000      # give up after this many repeats
QUEUE: int = 4               # positions waiting per core
SAMPLE: int = 16             # candidates per choice
EXPLORE: float = 0.2         # share picked blindly
LEARN_FIRST: int = 40        # results before guessing
QUEUE_SECONDS: float = 0.1   # work kept waiting per core
QUEUE_MOST: int = 500        # most waiting per core
BATCH: int = 16              # positions sent to a core at a time
SEND_EVERY: float = 0.02     # seconds a core holds back results
IDLE_SHOWN: float = 1.0      # idle this long shows as waiting
RECORDS: str = os.path.join(TEXT, "records.txt")
SECOND: str = os.path.join(os.path.dirname(RECORDS), "second_records.txt")


SEARCHED: str = os.path.join(DATA, "searched")    # solved files per open count


def position_id(key: tuple[int, ...]) -> bytes:
    # 8-byte id, stable across runs.
    return hashlib.blake2b(repr(key).encode(), digest_size=8).digest()


def searched_file(empties: int) -> str:
    return os.path.join(SEARCHED, f"{empties}.bin")


def load_searched(empties: int) -> set[bytes]:
    try:
        with open(searched_file(empties), "rb") as file:
            data: bytes = file.read()
    except FileNotFoundError:
        return set()
    return {data[i:i + 8] for i in range(0, len(data) - len(data) % 8, 8)}


def add_searched(empties: int, ids: list[bytes]) -> None:
    os.makedirs(SEARCHED, exist_ok=True)
    with open(searched_file(empties), "ab") as file:
        cut: int = file.tell() % 8      # partial write
        if cut:
            file.truncate(file.tell() - cut)
        file.write(b"".join(ids))


def replay(moves: list[Move]) -> Game:
    game: Game = Game()
    for move in moves:
        game.play(*move)
    return game


def candidate(rng: random.Random, empties: int, parents: list[list[Move]]) -> tuple[list[Move], Game] | None:
    # (moves, game) with `empties` open, or None.
    moves: list[Move] = []
    if parents and rng.random() > FRESH:
        parent: list[Move] = rng.choice(parents)
        moves = parent[:max(0, len(parent) - rng.randint(1, 16))]
    game: Game = replay(moves)
    x: list[int]
    o: list[int]
    x, o = game.marks
    free: tuple[tuple[int, ...], ...] = sg.BITS      # free[mask]: set bits
    left: int = sg.playable_empties(game)
    while left > empties and not game.over:
        move: Move
        target: int | None = game.target
        if target is None:      # free choice
            move = rng.choice([(b, c) for b in free[511 & ~game.closed] for c in free[511 & ~(x[b] | o[b])]])
        else:                   # one board: no list needed
            cells: tuple[int, ...] = free[511 & ~(x[target] | o[target])]
            move = target, cells[int(rng.random() * len(cells))]
        game.play(*move)
        moves.append(move)
        board: int = move[0]
        left -= 1
        if game.closed >> board & 1:    # closed board's squares
            left -= len(free[511 & ~(x[board] | o[board])])
    # closing a board can skip past the target
    if game.over or left != empties:
        return None
    return moves, game


def features(game: Game) -> list[float]:
    # Features hinting at hardness.
    open_boards: list[int] = [b for b in range(9) if not game.closed >> b & 1]
    live: list[int] = [0, 0]        # boards each can still win
    threats: list[int] = [0, 0]     # squares that would win a board
    for b in open_boards:
        for p in (0, 1):
            mine: int = game.marks[p][b]
            theirs: int = game.marks[1 - p][b]
            live[p] += WINS[FULL & ~theirs]
            threats[p] += len(sg.BITS[sg.COMPLETES[mine] & ~theirs])
    me: int = game.player
    return [1.0, len(open_boards), live[me], live[1 - me], threats[me], threats[1 - me],
            len(sg.BITS[game.won[me]]), len(sg.BITS[game.won[1 - me]]), game.target is None]


class Model:
    # Least squares guess of log score.
    def __init__(self) -> None:
        size: int = len(features(Game()))
        self.xx: list[list[float]] = [[float(i == j) for j in range(size)] for i in range(size)]
        self.xy: list[float] = [0.0] * size
        self.weights: list[float] = [0.0] * size
        self.count: int = 0

    def learn(self, x: list[float], score: int) -> None:
        y: float = math.log(score + 1)
        for i, a in enumerate(x):
            self.xy[i] += a * y
            for j, b in enumerate(x):
                self.xx[i][j] += a * b
        self.count += 1
        if self.count % 20 == 0:
            self.fit()

    def fit(self) -> None:
        # Gaussian elimination; diagonal 1s keep it solvable.
        rows: list[list[float]] = [row + [value] for row, value in zip(self.xx, self.xy)]
        for i, pivot in enumerate(rows):
            for other in rows:
                if other is not pivot:
                    factor: float = other[i] / pivot[i]
                    other[:] = [a - factor * b for a, b in zip(other, pivot)]
        self.weights = [row[-1] / row[i] for i, row in enumerate(rows)]

    def guess(self, x: list[float]) -> float:
        return sum(map(operator.mul, self.weights, x))


def repeat_key(game: Game) -> tuple[int, ...]:
    # Same for mirrors; closed boards count only the winner.
    keys: list[tuple[int, ...]] = []
    for perm, image in zip(sg.SYMMETRIES, sg.IMAGES):
        boards: list[int] = [0] * 9
        for b in range(9):
            if game.closed >> b & 1:
                boards[perm[b]] = 1 << 18 | (game.won[0] >> b & 1) | (game.won[1] >> b & 1) << 1
            else:
                boards[perm[b]] = image[game.marks[0][b]] | image[game.marks[1][b]] << 9
        keys.append((*boards, -1 if game.target is None else perm[game.target], game.player))
    return min(keys)


def choose(rng: random.Random, empties: int, parents: list[list[Move]], model: Model,
           seen: set[bytes]) -> tuple[tuple[list[Move], tuple[int, ...], list] | None, int]:
    # Best of several candidates: ((moves, key, features), wasted tries).
    blind: bool = model.count < LEARN_FIRST or rng.random() < EXPLORE
    tries: int = 1 if blind else SAMPLE
    if sg.fast_candidates:
        new = sg.fast_candidates(rng, empties, parents, FRESH, tries)
        if len(new) > 1:        # best guess first, so that few need an id
            new = sorted(new, key=lambda option: model.guess(option[2]), reverse=True)
        for moves, key, facts in new:
            if position_id(key) not in seen:
                return (moves.unpack(), key, facts), 0
        return None, tries
    options: list[tuple[list[Move], tuple[int, ...], list]] = []
    for _ in range(tries):
        found: tuple[list[Move], Game] | None = candidate(rng, empties, parents)
        if found is not None:
            key = repeat_key(found[1])
            if position_id(key) not in seen:
                options.append((found[0], key, features(found[1])))
    if not options:
        return None, tries
    return max(options, key=lambda option: model.guess(option[2])), 0


def moves_of(code: str) -> list[Move]:
    # Moves of a digit code.
    game: Game = from_moves(code)
    moves: list[Move] = []
    while game.history:
        board: int = game.history[-1][0]
        after: int = game.marks[1 - game.player][board]
        game.undo()
        moves.append((board, (after ^ game.marks[game.player][board]).bit_length() - 1))
    return moves[::-1]


# Per worker: start time (0 idle), share done, question (1 win, 2 draw).
progress: MutableSequence[float] = []      # empty outside a worker
slot: int = 0               # worker's slot
dead: MutableSequence[int] = [0] * 64   # searches whose queued positions to skip
reported: float = 0.0       # when this worker last reported
plain_check_in: Callable[[], None] = sg.check_in


def share_done() -> tuple[float, int]:
    # Progress from each search() level, and which question.
    if sg.fast_progress:        # C tracks this itself
        return sg.fast_progress()
    frames = []
    frame: FrameType | None = sys._getframe()
    while frame:
        if frame.f_code is sg.search.__code__:
            frames.append(frame.f_locals)
        frame = frame.f_back
    done: float = 0.0
    weight: float = 1.0
    for values in reversed(frames):     # from the top of the tree
        if "packed" not in values or "scored" not in values:
            break
        scored: list[int] = values["scored"]
        done += weight * scored.index(values["packed"]) / len(scored)
        weight /= len(scored)
    question: int = 2 if frames and frames[-1]["beta"] == 0 else 1
    return done, question


def report_check_in() -> None:
    # Worker's check_in(), to report progress.
    global reported
    plain_check_in()
    now: float = time.monotonic()
    if now - reported >= 0.2:
        reported = now
        progress[slot + 1], progress[slot + 2] = share_done()
        send_results()      # don't sit on them during a long position


def start_worker(shared, flags) -> None:
    global progress, dead
    dead = flags
    signal.signal(signal.SIGINT, signal.SIG_IGN)    # only the main program handles it
    progress = shared
    sg.check_in = report_check_in


def core_bar(shared) -> str:
    # What one core is doing. A bar appears once its position has taken over 1 s.
    # Short gaps between positions don't count as waiting.
    began, done, question = shared[:3]
    now: float = time.monotonic()
    if began <= 0:
        return "waiting" if began == 0 or now + began >= IDLE_SHOWN else "on quick positions"
    if now - began < 1 or not question:
        return "on quick positions"
    filled: int = int(done * 20)
    goal: str = "win?" if question == 1 else "draw?"
    return f"[{'#' * filled}{'-' * (20 - filled)}] {done:4.0%} {goal:<5} {now - began:.0f} s"


# ---- score ----
# Estimated microseconds on a standard computer, from exact work counts, weighted per kind of
# work (predicts time about 2x better than positions). Scaled by code speed, measured once and
# saved in SPEED: keep it with the code. Lower score for a position = better code.
EXPANDED_NS: float = 124.0      # moves listed
PROBE_NS: float = 289.0         # lookahead probe
POSITION_NS: float = 161.0      # if counts are missing
SPEED: str = os.path.join(TEXT, "speed.txt")
STANDARD_SECONDS: float = 0.05     # on a standard computer
_factor: float = 0.0


def work() -> float:
    # Standard seconds of work since reset.
    if sg.expanded:
        return (EXPANDED_NS * sg.expanded + PROBE_NS * sg.probes) * 1e-9
    return POSITION_NS * sg.nodes * 1e-9    # Python or old C build


def reset_work() -> None:
    sg.nodes = sg.expanded = sg.probes = 0


def code_version() -> str:
    # Changes when the solver does.
    digest = hashlib.sha256(b"C" if sg.shared else b"Python")
    names: list[str] = [os.path.join(CORE, "solver.py")]
    if sg.shared:
        names += [os.path.join(CORE, "uttt.c"), os.path.join(ROOT, "run", "build_solver.py"),
                  os.path.join(DATA, "weights.bin")]    # built files differ per computer
    for path in names:
        if os.path.exists(path):
            with open(path, "rb") as file:
                digest.update(file.read().replace(b"\r\n", b"\n"))
    if sg.shared:
        import build_solver
        digest.update(" ".join(build_solver.speedup_flags()).encode())
    return digest.hexdigest()[:16]


def reference_loop() -> None:
    # Fixed benchmark of this computer.
    x: int = 1
    cells: list[int] = [0] * 65536
    for _ in range(300_000):
        x = (x * 1103515245 + 12345) & 0x7FFFFFFF
        cells[x >> 15] ^= x


def measure_speed() -> float:
    # Actual vs predicted time, adjusted for this computer.
    print("Measuring the speed of this version of the solver (done once)...", flush=True)
    rng: random.Random = random.Random(1)
    wanted: list[int] = [34] * 8 + [37] * 3 if sg.shared else [28] * 8
    games: list[Game] = []
    while wanted:
        game: Game = Game()
        while not game.over and sg.playable_empties(game) > wanted[-1]:
            game.play(*rng.choice([(b, c) for b in range(9) for c in range(9) if game.is_legal(b, c)]))
        if not game.over:
            wanted.pop()
            games.append(game)
    solver: float = float("inf")
    standard: float = float("inf")
    # fastest of several: least noise
    for _ in range(9):
        start: float = time.perf_counter()
        reference_loop()
        standard = min(standard, time.perf_counter() - start)
        reset_work()
        seconds: float = 0.0
        for game in games:
            sg.table.clear()
            start = time.perf_counter()
            sg.solve_now(game)
            seconds += time.perf_counter() - start
        solver = min(solver, seconds / work())
    sg.table.clear()
    reset_work()
    return solver * STANDARD_SECONDS / standard


def factor() -> float:
    global _factor
    if not _factor:
        version: str = code_version()
        saved: dict[str, float] = {}
        if os.path.exists(SPEED):
            with open(SPEED) as file:
                saved = {parts[0]: float(parts[1]) for parts in map(str.split, file) if len(parts) == 2}
        if version not in saved:
            saved[version] = float(f"{measure_speed():.6g}")
            with open(SPEED, "w") as file:
                file.writelines(f"{key} {value}\n" for key, value in saved.items())
        _factor = saved[version]
    return _factor


def measure(moves: list[Move]) -> tuple[list[Move], float, int]:
    rate: float = factor()      # before solving: it uses the solver
    # Worker: solve, give time and score.
    sg.table.clear()
    reset_work()
    if progress:
        progress[slot + 1] = progress[slot + 2] = 0
        progress[slot] = time.monotonic()
    start: float = time.perf_counter()
    sg.solve(replay(moves), 81)     # no time limit
    seconds: float = time.perf_counter() - start
    if progress:
        progress[slot] = -time.monotonic()      # idle since now
    return moves, seconds, max(1, round(work() * rate * 1e6))


def solve_queued(number: int, moves: list[Move]) -> tuple[list[Move], float, int] | None:
    # Runs in a worker. None if that search has moved on, so nothing new starts for it.
    return None if dead[number % len(dead)] == number else measure(moves)


outbox: "multiprocessing.Queue | None" = None     # where a core's worker sends its results
results: list = []      # (job, answer) not sent yet
sent: float = 0.0       # when results were last sent


def send_results() -> None:
    global results, sent
    if results and outbox:
        outbox.put(results)
        results = []
    sent = time.monotonic()


def core_worker(inbox, answers, shared, flags) -> None:
    # A core's process: solve what it is sent, in order, and send back (seconds, score),
    # None for a position it skipped, or the error.
    global outbox
    outbox = answers
    start_worker(shared, flags)
    waiting: deque[tuple[int, int, list[Move]]] = deque()
    while True:
        if not waiting or not inbox.empty():
            waiting.extend(inbox.get())     # sleeps here when there is nothing to do
        job, number, moves = waiting.popleft()
        try:
            found: tuple[list[Move], float, int] | None = solve_queued(number, moves)
            results.append((job, found and found[1:]))
        except Exception as error:
            results.append((job, error))
        if not waiting or time.monotonic() - sent >= SEND_EVERY:
            send_results()


def load_records(path: str = RECORDS) -> dict[int, list[str]]:
    # open -> [open, seconds, code, (score)].
    records: dict[int, list[str]] = {}
    if os.path.exists(path):
        score_first: bool = False       # old column order
        used: float = 1.0               # their speed
        counted: bool = True            # older scores counted positions
        with open(path) as file:
            for line in file:
                parts: list[str] = line.split()
                if "code" in parts:
                    score_first = parts[-1] == "code"
                for name, value in zip(parts, parts[1:]):
                    if name in ("speed", "work") and value != "code":   # header
                        used, counted = float(value), False
                    elif name == "score" and value != "code":   # the older score, from positions
                        used, counted = float(value), True
                if len(parts) not in (3, 4) or not parts[0].isdigit():
                    continue
                if score_first and len(parts) == 4:
                    number, seconds, score, code = parts
                    parts = [number, seconds, code]
                    if score != "-":
                        parts.append(score.replace(",", ""))
                if len(parts) == 4:     # rescale to this code's speed
                    stored: float = float(parts[3].replace(",", ""))
                    if counted:     # rough until retested
                        stored *= POSITION_NS / 1000
                    parts[3] = str(max(1, round(stored * factor() / used)))
                records[int(parts[0])] = parts
    return records


def timing(seconds: float) -> str:
    # Five digits: 0.0040, 93.700, 393.12.
    for places in (4, 3, 2, 1, 0):
        text: str = f"{seconds:.{places}f}"
        if len(text.replace(".", "")) <= 5:
            break
    return text


def save_record(empties: int, seconds: float, code: str, score: int) -> bool:
    # True if new record. RECORDS keeps the best, SECOND the runner-up.
    records: dict[int, list[str]] = load_records()
    row: list[str] = [str(empties), timing(seconds), code, str(score)]
    old: list[str] | None = records.get(empties)
    if old and repeat_key(replay(moves_of(old[2]))) == repeat_key(replay(moves_of(code))):
        if len(old) > 3 and int(old[3]) >= score:
            return False        # same record: nothing moves
        old = None
    if not old or len(old) < 4 or score > int(old[3]):
        records[empties] = row
        write_records(records)
        if not old:
            return True
        row = old               # offer the beaten record to SECOND
    seconds_best: dict[int, list[str]] = load_records(SECOND)
    held: list[str] | None = seconds_best.get(empties)
    mine: int = int(row[3]) if len(row) > 3 else 0
    first: tuple[int, ...] = repeat_key(replay(moves_of(records[empties][2])))
    stale: bool = held is not None and repeat_key(replay(moves_of(held[2]))) == first
    if not held or stale or len(held) < 4 or mine > int(held[3]):
        seconds_best[empties] = row
        write_records(seconds_best, SECOND)
    return records[empties][2] == code


def write_records(records: dict[int, list[str]], path: str = RECORDS) -> None:
    # Aligned columns, code last.
    with open(path + ".tmp", "w") as file:       # atomic swap
        # speed converts other computers' files
        file.write(f"{'open':>4}  {'seconds':>9}  {'score_us':>13}  speed {factor()}  code\n")
        for number in sorted(records):
            row: list[str] = records[number]
            score: str = f"{int(row[3]):,}" if len(row) > 3 else "-"
            file.write(f"{row[0]:>4}  {timing(float(row[1])):>9}  {score:>13}  {row[2]}\n")
    os.replace(path + ".tmp", path)


next_wanted: bool = False    # N was pressed: move on to the next number
skip_wanted: bool = False    # S was pressed: drop positions left from earlier numbers


def stops(key: str) -> bool:
    # Handle one key press. True if it is Q.
    global next_wanted, skip_wanted
    if key.lower() == "n":
        next_wanted = True
    if key.lower() == "s":
        skip_wanted = True
    return key.lower() == "q"


@contextmanager
def keyboard() -> Iterator[Callable[[], bool]]:
    # Non-blocking "was Q pressed?"
    if not sys.stdin.isatty():      # no keyboard: Ctrl+C only
        yield lambda: False
    elif sys.platform == "win32":
        import msvcrt

        def pressed_windows() -> bool:
            while msvcrt.kbhit():
                if stops(msvcrt.getwch()):
                    return True
            return False

        yield pressed_windows
    else:
        import select
        import termios
        import tty

        def pressed() -> bool:
            while select.select([sys.stdin], [], [], 0)[0]:
                if stops(os.read(sys.stdin.fileno(), 1).decode(errors="ignore")):
                    return True
            return False

        old = termios.tcgetattr(sys.stdin)
        try:
            tty.setcbreak(sys.stdin.fileno())   # no Enter needed
            yield pressed
        finally:
            termios.tcsetattr(sys.stdin, termios.TCSADRAIN, old)


def describe(seconds: float, score: int | None = None) -> str:
    text: str = f"{timing(seconds)} s"
    return text if score is None else f"{text}  score {score:,} us"


def eta(tried: int, tries: int, finished: list[float], cores: int, time_left: float) -> str:
    # ETA to --tries from the latest quarter of times, +50%.
    if tried < LEARN_FIRST:
        return "ETA ..."
    recent: list[float] = finished[-max(20, len(finished) // 4):]
    each: float = 1.5 * sum(recent) / len(recent) / cores
    left: int = math.ceil(min((tries - tried) * each, time_left))
    return f"ETA {left // 3600}:{left // 60 % 60:02}:{left % 60:02}"


drawn: list[str] = []       # lines now on screen


def show(lines: list[str], above: str = "") -> None:
    # Redraw the bottom block without flashing; `above` stays.
    global drawn
    if not sys.stdout.isatty():     # to a file: only `above`
        if above:
            print(above, flush=True)
        return
    size: os.terminal_size = shutil.get_terminal_size()
    width: int = size.columns - 1       # a full line would wrap
    lines = lines[-max(1, size.lines - 1):]     # scrolled lines can't redraw
    up: str = f"\x1b[{len(drawn) - 1}F" if len(drawn) > 1 else "\r"
    kept: str = above + "\x1b[K\n" if above else ""
    block: str = "\n".join(line[:width] + "\x1b[K" for line in lines)
    print(up + kept + block + "\x1b[J", end="", flush=True)
    drawn = lines


def announce(message: str) -> None:
    # Print above the progress lines.
    show(drawn, message)


def add_code(code: str, shorten_it: bool) -> None:
    # Solve a given code; save if top two. ValueError if unusable.
    code = "".join(code.split())
    moves: list[Move] = moves_of(code)
    game: Game = replay(moves)
    if game.over:
        raise ValueError("that game is already over")
    empties: int = sg.playable_empties(game)
    old: list[str] | None = load_records().get(empties)
    print(f"{empties} open squares. Solving, which can take a long time (Ctrl+C to stop)...", flush=True)
    seconds: float
    score: int
    _, seconds, score = measure(moves)
    print(f"Yours:   {describe(seconds, score)}")
    if old:
        print(f"Record:  {describe(float(old[1]), int(old[3]) if len(old) > 3 else None)}")
    best: bool = save_record(empties, seconds, code, score)
    second: list[str] | None = load_records(SECOND).get(empties)
    if best:
        print(f"New record for {empties} open squares, saved.")
        if shorten_it:
            shortener.add(empties, code)
            shortener.finish()
    elif second and second[2] == code:
        print("Not a record, but the second hardest. Saved in the second records.")
    else:
        print("Not saved: it is not harder than what is already there.")


class Shortener:
    # Shortens new record codes in its own process.
    def __init__(self) -> None:
        self.on: bool = True        # --no-shorten turns it off
        self.pool: Pool | None = None
        self.job: AsyncResult | None = None
        self.current: tuple[int, str] = (0, "")     # current
        self.waiting: dict[int, str] = {}           # newest per number

    def add(self, empties: int, code: str) -> None:
        if self.on:
            self.waiting[empties] = code

    def step(self) -> None:
        if self.job and self.job.ready():
            shorter: str = self.job.get()[0]
            self.job = None
            empties, code = self.current
            records: dict[int, list[str]] = load_records()
            # unless beaten meanwhile
            if len(shorter) < len(code) and empties in records and records[empties][2] == code:
                records[empties][2] = shorter
                write_records(records)
                announce(f"{empties} open: record shortened from {len(code)} to {len(shorter)} characters  {shorter}")
        if not self.job and self.waiting:
            from retest import try_shorten     # avoids a circular import
            if self.pool is None:
                self.pool = multiprocessing.Pool(1, signal.signal, (signal.SIGINT, signal.SIG_IGN))
            self.current = self.waiting.popitem()
            self.job = self.pool.apply_async(try_shorten, ((self.current[1], 60.0),))

    def finish(self) -> None:
        # Finish and close; Ctrl+C skips.
        try:
            if self.job or self.waiting:
                print("Shortening the new records (Ctrl+C to skip)...", flush=True)
            while self.job or self.waiting:
                self.step()
                time.sleep(0.05)
        except KeyboardInterrupt:
            print("Skipped.")
        finally:
            if self.pool:
                self.pool.terminate()
                self.pool.join()


shortener: Shortener = Shortener()


def start_from(empties: int, code: str) -> list[Move]:
    # Moves to build on; ValueError if unsuitable.
    start: list[Move] = moves_of(code)
    record: Game = replay(start)
    if record.over or sg.playable_empties(record) != empties:
        raise ValueError(f"it has {sg.playable_empties(record)} open squares, not {empties}, or the game is over")
    return start


job_numbers = itertools.count()


class Core:
    # One worker process. It stays from one number to the next, so a new search can
    # use the other cores while this one finishes what it was solving.
    def __init__(self, number: int, flags) -> None:
        self.number, self.flags = number, flags
        self.jobs: dict[int, "Search"] = {}     # given to it and not answered, oldest first
        self.unsent: list[tuple[int, int, list[Move]]] = []
        self.start()

    def start(self) -> None:
        self.shared = multiprocessing.Array("d", 3, lock=False)
        self.inbox: multiprocessing.Queue = multiprocessing.Queue()
        self.outbox: multiprocessing.Queue = multiprocessing.Queue()
        self.process = multiprocessing.Process(
            target=core_worker, args=(self.inbox, self.outbox, self.shared, self.flags), daemon=True)
        self.process.start()

    def submit(self, search: "Search", moves: list[Move], key: tuple[int, ...], facts: list) -> None:
        job: int = next(job_numbers)
        self.jobs[job] = search
        search.jobs[job] = (moves, key, facts)
        self.unsent.append((job, search.number, moves))
        if len(self.unsent) >= BATCH:
            self.send()

    def send(self) -> None:
        if self.unsent:
            self.inbox.put(self.unsent)
            self.unsent = []

    def receive(self) -> None:
        # Pass the answers that have arrived to their searches.
        while not self.outbox.empty():
            for job, answer in self.outbox.get():
                if isinstance(answer, Exception):
                    raise answer
                self.jobs.pop(job).answers.append((job, answer))
        if self.jobs and not self.process.is_alive() and self.outbox.empty():
            raise RuntimeError(f"core {self.number} stopped working")

    def restart(self) -> None:
        # Drop whatever it is solving.
        self.close()
        for job, search in self.jobs.items():
            search.jobs.pop(job, None)
        self.jobs, self.unsent = {}, []
        self.start()

    def close(self) -> None:
        self.process.terminate()
        self.process.join()
        for queue in (self.inbox, self.outbox):
            queue.cancel_join_thread()
            queue.close()


class Crew:
    def __init__(self, cores: int) -> None:
        self.flags = multiprocessing.Array("q", 64, lock=False)
        self.cores: list[Core] = [Core(number, self.flags) for number in range(1, cores + 1)]
        self.searches: int = 0      # searches made so far, to number them

    def close(self) -> None:
        for core in self.cores:
            core.close()


class Search:
    # The search for the hardest position with one number of open squares, on its
    # cores. step() is called over and over until it is over() and hands them on.
    def __init__(self, empties: int, crew: Crew, cores: list[Core], time_limit: float | None,
                 tries: int | None, start: list[Move], given: bool, brief: bool,
                 earlier: tuple[int, float] = (0, 0.0)) -> None:
        # given: start came from --start. earlier: (tried, seconds) before.
        self.empties, self.cores, self.start, self.brief = empties, cores, start, brief
        crew.searches += 1
        self.number: int = crew.searches
        self.flags = crew.flags
        self.winding: bool = False      # time is up or N was pressed: nothing new starts
        self.ticked: float = time.monotonic()    # when step() last ran
        self.earlier = earlier
        self.tries: int | None = None if tries is None else tries - earlier[0]
        self.rng: random.Random = random.Random()
        self.best: list[tuple[float, list[Move], int]] = []    # (seconds, moves, score), best first
        self.seen: set[bytes] = load_searched(empties)    # solved in earlier runs
        self.model: Model = Model()
        self.jobs: dict[int, tuple[list[Move], tuple[int, ...], list]] = {}    # not answered yet
        self.answers: list[tuple[int, tuple[float, int] | None]] = []        # to be collected
        self.tried: int = 0
        self.skipped: bool = False       # N was pressed
        self.misses: int = 0             # tries since the last new position
        self.finished: list[float] = []  # solve times
        saved: list[str] | None = load_records().get(empties)
        given = given or saved is not None and len(saved) < 4 and bool(start)   # no score: solve it again
        if not given and saved:    # record to beat
            self.best.append((float(saved[1]), start, int(saved[3])))
            self.seen.add(position_id(repeat_key(replay(start))))
            if not brief:
                print(f"Record to beat: {describe(self.best[0][0], self.best[0][2])}  {saved[2]}")
        done: dict = load_counts().get(str(empties), {})
        self.done_before: tuple[int, float] = (done.get("tried", 0), done.get("seconds", 0.0))
        if not brief and self.done_before[0]:
            print(f"Carrying on: {self.done_before[0]:,} positions solved before, "
                  f"in {self.done_before[1]:,.0f} s. They are not solved again.")
        for code, seconds, score in done.get("best", []):     # to build on
            moves: list[Move] = moves_of(code)
            if all(entry[1] != moves for entry in self.best):
                self.best.append((seconds, moves, score))
        self.best.sort(key=lambda entry: entry[2], reverse=True)
        self.saved_tried: int = 0
        self.saved_at: float = time.monotonic()
        self.began: float = time.monotonic()
        self.end: float = float("inf") if time_limit is None else self.began + time_limit - earlier[1]
        self.time_limit: float | None = time_limit
        if given:  # solve this one first, so it can be built on
            game: Game = replay(start)
            key: tuple[int, ...] = repeat_key(game)
            self.seen.add(position_id(key))
            cores[0].submit(self, start, key, features(game))
            cores[0].send()

    def totals(self) -> tuple[int, float]:
        # (tried, seconds) over all runs.
        return (self.earlier[0] + self.tried,
                round(self.earlier[1] + time.monotonic() - self.began, 1))

    def wind_down(self) -> None:
        # Start nothing new, but finish what the cores are solving now.
        self.winding = True
        self.flags[self.number % len(self.flags)] = self.number

    def collect(self) -> None:
        answers, self.answers = self.answers, []
        solved: list[bytes] = []
        for job, answer in answers:
            moves, key, facts = self.jobs.pop(job)
            if answer is None:      # it never started
                continue
            seconds, score = answer
            self.tried += 1
            self.finished.append(seconds)
            solved.append(position_id(key))
            self.model.learn(facts, score)
            if not self.best or score > self.best[0][2]:
                announce(f"{self.empties} open: {describe(seconds, score)}  {sg.encode(Game(), moves)}")
            self.best.append((seconds, moves, score))
            self.best.sort(key=lambda entry: entry[2], reverse=True)
            del self.best[KEEP:]
            if any(entry[1] == moves for entry in self.best[:2]):     # first or second
                code: str = sg.encode(Game(), moves)
                if save_record(self.empties, seconds, code, score):
                    shortener.add(self.empties, code)
        if solved:
            add_searched(self.empties, solved)      # at once, in case of a crash

    def save(self) -> None:
        # Add progress since last save.
        counts: dict = load_counts()
        done: dict = counts.get(str(self.empties), {})
        now: float = time.monotonic()
        counts[str(self.empties)] = {
            "tried": done.get("tried", 0) + self.tried - self.saved_tried,
            "seconds": round(done.get("seconds", 0.0) + now - self.saved_at, 1),
            "best": [[sg.encode(Game(), moves), seconds, score] for seconds, moves, score in self.best]}
        self.saved_tried, self.saved_at = self.tried, now
        save_counts(counts)

    def fill(self) -> None:
        # Queue more positions for the cores.
        # not behind a position of an earlier search: that core joins once it is done
        free: list[Core] = self.free()
        if not free:
            return
        parents: list[list[Move]] = [entry[1] for entry in self.best]
        if self.start and self.start not in parents:
            parents.append(self.start)
        # enough waiting to outlast a turn of the main loop, however quick they are
        recent: list[float] = self.finished[-50:]
        each: float = sum(recent) / len(recent) if recent else QUEUE_SECONDS
        depth: int = min(QUEUE_MOST, max(QUEUE, round(QUEUE_SECONDS / max(each, 1e-6))))
        until: float = time.monotonic() + 0.02      # not too long at once, so Q is checked often
        while time.monotonic() < until:
            core: Core = min(free, key=lambda each: len(each.jobs))
            if len(core.jobs) >= depth or (
                    self.tries is not None and self.tried + len(self.jobs) >= self.tries):
                break
            found: tuple[list[Move], tuple[int, ...], list] | None
            wasted: int
            found, wasted = choose(self.rng, self.empties, parents, self.model, self.seen)
            if found is None:
                self.misses += wasted
                if self.misses >= GIVE_UP:
                    break
                continue
            self.misses = 0
            self.seen.add(position_id(found[1]))
            core.submit(self, *found)
        for each_core in free:
            each_core.send()

    def step(self) -> None:
        self.collect()
        now: float = time.monotonic()
        if not self.free():     # its clock stands still until a core can take its positions
            self.began += now - self.ticked
            self.end += now - self.ticked
        self.ticked = now
        if now >= self.end and not self.winding:
            self.wind_down()
        if not self.over():
            self.fill()

    def free(self) -> list[Core]:
        # Its cores that aren't still solving something from an earlier number.
        # (a core's jobs are oldest first, so the first one tells)
        return [core for core in self.cores if next(iter(core.jobs.values()), self) is self]

    def over(self) -> bool:
        # True once it has nothing more to hand out, though cores may still be on it.
        return (self.winding or self.misses >= GIVE_UP
                or (self.tries is not None and self.tried + len(self.jobs) >= self.tries))

    def lines(self, alone: bool) -> list[str]:
        # `alone`: no other number is being searched, so it is named once, on top.
        now: float = time.monotonic()
        status: str = f"{self.tried:,} tried."
        if self.tries is not None:
            left: str = eta(self.tried, self.tries, self.finished, len(self.cores), self.end - now)
            status = f"{left}, {self.tried:,}/{self.tries:,} tried."
        if self.time_limit is not None:      # a bar for the time used up
            used: float = max(0.0, min(1.0, (self.earlier[1] + now - self.began) / self.time_limit))
            filled: int = int(used * 20)
            status = f"time [{'#' * filled}{'-' * (20 - filled)}] {used:4.0%}  {status}"
        name: str = f"{self.empties:>2} open"
        lines: list[str] = [f"{self.empties} open"] if alone else []
        for core in self.cores:
            what: str = core_bar(core.shared)
            old: Search = next(iter(core.jobs.values()), self)
            if old is not self:
                what = f"finishing {old.empties} open  {what}"
            lines.append(("" if alone else f"{name}, ") + f"core {core.number:>2}: {what}")
        return lines + [status if alone else f"{name}: {status}"]

    def report(self) -> None:
        took: float = max(0.0, time.monotonic() - self.began)
        if self.brief and not self.tried:       # left before it got anywhere
            return
        if self.brief:
            hardest: str = describe(self.best[0][0], self.best[0][2]) if self.best else "nothing finished"
            print(f"  {self.empties} open: {self.tried:,} tried in {took:.1f} s. Hardest: {hardest}", flush=True)
            return
        print(f"\n{self.empties} open, this run: {self.tried:,} tried in {took:.1f} s")
        if not self.best:
            print("Nothing finished.")
            return
        seconds, moves, score = self.best[0]
        if not self.tried:
            print("Nothing new finished.")
        print(f"\nBest of {self.tried:,}: {describe(seconds, score)}")
        print(sg.encode(Game(), moves))


def run_searches(crew: Crew, running: list[Search | None], refill: Callable[[], None],
                 stop_pressed: Callable[[], bool], tick: Callable[[], None]) -> bool:
    # Run the searches in `running` side by side. refill() may put new ones in the
    # empty (None) places. A search that has nothing more to hand out leaves its
    # place at once, and is reported when its last positions are done.
    # Returns True if you asked it to stop.
    global next_wanted, skip_wanted
    next_wanted = skip_wanted = False
    stopped: bool = False
    finishing: list[Search] = []
    drawn: float = 0.0          # when the bottom lines were last drawn
    saved: float = time.monotonic()     # when the totals were last saved
    if os.name == "nt":
        os.system("")   # enables redraw on Windows
    try:
        while True:
            for core in crew.cores:
                core.receive()
            refill()
            active: list[Search] = [search for search in running if search]
            if not active and not finishing:
                break
            if stop_pressed():
                stopped = True
                break
            if next_wanted:     # move on at once
                next_wanted = False
                for search in active:
                    search.wind_down()
                    search.skipped = True
            if skip_wanted:     # drop what earlier searches are still solving
                skip_wanted = False
                for core in crew.cores:
                    if any(search in finishing for search in core.jobs.values()):
                        core.restart()
            tick()
            if time.monotonic() - saved >= 5:       # in case the window is closed
                saved = time.monotonic()
                for search in active + finishing:
                    search.save()
            shortener.step()
            for i, placed in enumerate(running):
                if placed:
                    placed.step()
                    if placed.over():
                        finishing.append(placed)
                        running[i] = None
            for search in finishing[:]:
                search.collect()
                if time.monotonic() >= search.end and not search.winding:
                    search.wind_down()
                if not search.jobs:
                    finishing.remove(search)
                    show([])
                    search.save()
                    search.report()
            if time.monotonic() - drawn >= 0.25:
                drawn = time.monotonic()
                shown: list[Search] = [search for search in running if search]
                lines: list[str] = [line for search in shown for line in search.lines(len(shown) == 1)]
                if not shown:       # nothing left to start: show who is still busy
                    lines = [f"core {core.number:>2}: finishing {next(iter(core.jobs.values())).empties} open  {core_bar(core.shared)}"
                             for core in crew.cores if core.jobs]
                if lines:
                    show(lines + ["Q to stop, N for the next number, S to drop positions left over."])
            time.sleep(0.005)
    except KeyboardInterrupt:
        stopped = True
    finally:
        show([])
    if stopped:
        for search in finishing + [search for search in running if search]:
            search.save()
            search.report()
    return stopped


def parse_order(text: str) -> list[int]:
    # "2-81", "40-30", "36,38,20-25".
    order: list[int] = []
    for part in text.split(","):
        ends: list[int] = [int(end) for end in part.split("-")]
        if len(ends) > 2 or not all(1 <= end <= 81 for end in ends):
            raise ValueError
        step: int = 1 if ends[-1] >= ends[0] else -1
        order.extend(range(ends[0], ends[-1] + step, step))
    return order


def load_progress() -> dict | None:
    try:
        with open(PROGRESS) as file:
            return json.load(file)
    except (OSError, ValueError):
        return None


def save_progress(state: dict) -> None:
    # Keeps the per-number totals.
    state = {**state, "counts": load_counts()}
    write_progress(state)


def load_counts() -> dict:
    return (load_progress() or {}).get("counts", {})


def save_counts(counts: dict) -> None:
    write_progress({**(load_progress() or {}), "counts": counts})


def write_progress(state: dict) -> None:
    with open(PROGRESS + ".tmp", "w") as file:      # atomic swap
        json.dump(state, file, indent=1)
    os.replace(PROGRESS + ".tmp", PROGRESS)


def show_progress() -> None:
    counts: dict = load_counts()
    records: dict[int, list[str]] = load_records()
    if not counts:
        print("No searches have been saved yet.")
        return
    print("open      solved      hours  record (s)")
    for number in sorted(counts, key=int):
        record: list[str] | None = records.get(int(number))
        print(f"{number:>4}  {counts[number]['tried']:>10,}  {counts[number]['seconds'] / 3600:>9.2f}"
              f"  {record[1] if record else '-':>10}")


def cycle(state: dict, cores: int) -> None:
    # Cycle through numbers, state["split"] at once.
    order: list[int] = parse_order(state["order"])
    limit: float | None = state["time"]
    tries: int | None = state["tries"]
    split: int = max(1, min(state.get("split", 1), cores, len(set(order))))
    if "active" not in state:       # new or old-format state
        state["active"] = []
        if state["tried"] or state["spent"]:
            state["active"] = [[state["index"], state["lap"], state["tried"], state["spent"]]]
            state["index"] += 1
            if state["index"] >= len(order):
                state["index"], state["lap"] = 0, state["lap"] + 1
    waiting: list[list] = state.pop("active")      # [index, lap, tried, spent]
    running: list[Search | None] = [None] * split
    places: list[list] = [[] for _ in range(split)]     # [index, lap] of each
    saved_at: float = 0.0
    crew: Crew = Crew(cores)
    teams: list[list[Core]] = [crew.cores[i::split] for i in range(split)]    # each place's cores

    def keep() -> None:
        active = [places[i] + list(search.totals()) for i, search in enumerate(running) if search]
        save_progress({**state, "active": active + waiting})

    def tick() -> None:     # periodic save
        nonlocal saved_at
        if time.monotonic() - saved_at >= 5:
            saved_at = time.monotonic()
            keep()

    def refill() -> None:
        changed: bool = False
        for i in range(split):
            while running[i] is None:
                if waiting:
                    index, lap, tried, spent = waiting[0]
                else:
                    index, lap, tried, spent = state["index"], state["lap"], 0, 0.0
                empties: int = order[index]
                if any(search and search.empties == empties for search in running):
                    break       # no duplicate number
                if waiting:
                    waiting.pop(0)
                else:
                    state["index"] += 1
                    if state["index"] >= len(order):
                        state["index"], state["lap"] = 0, state["lap"] + 1
                if (limit is not None and spent >= limit) or (tries is not None and tried >= tries):
                    continue
                share: int = len(teams[i])
                show([])
                print(f"Lap {lap}, {index + 1}/{len(order)}: {empties} open on {share} "
                      f"core{'' if share == 1 else 's'}.", flush=True)
                start: list[Move] = []
                record: list[str] | None = load_records().get(empties)
                if record:
                    try:
                        start = start_from(empties, record[2])
                    except ValueError as error:
                        print(f"  Ignoring the saved record: {error}")
                places[i] = [index, lap]
                running[i] = Search(empties, crew, teams[i], limit, tries, start, False, True, (tried, spent))
                changed = True
        if changed:
            keep()

    def finished() -> None:
        keep()
        left = [places[i] for i, search in enumerate(running) if search] + [w[:2] for w in waiting]
        where: str = ", ".join(f"{order[index]} open (lap {lap})" for index, lap in left)
        print(f"\nStopped at {where}. Run with no numbers to carry on.")

    with keyboard() as stop_pressed:
        try:
            run_searches(crew, running, refill, stop_pressed, tick)
        finally:
            finished()
            crew.close()


def main() -> None:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description="Find a hard position to solve.")
    parser.add_argument("empties", nargs="?",
                        help="open squares (1-81): one number, a range like 2-81, or a list like 40,38,20-25")
    parser.add_argument("--cores", type=int, default=os.cpu_count() or 1)
    parser.add_argument("--start", metavar="CODE", help="digit code of an earlier record to build on")
    parser.add_argument("--add", metavar="CODE",
                        help="check a position of your own and save it if it is one of the two hardest")
    parser.add_argument("--time", type=float, help="stop after this many seconds (for each number, if several)")
    parser.add_argument("--tries", type=int, help="stop after solving this many positions (for each number)")
    parser.add_argument("--split", type=int,
                        help="search this many numbers at once, sharing the cores (several numbers only)")
    parser.add_argument("--shorten", action=argparse.BooleanOptionalAction,
                        help="shorten the code of each new record (on unless --no-shorten)")
    parser.add_argument("--progress", action="store_true", help="show what has been searched, and stop")
    parser.add_argument("--restart", action="store_true", help="go back to the start of the list")
    args: argparse.Namespace = parser.parse_args()
    if args.progress:
        show_progress()
        return
    factor()    # measure before workers load the CPU
    if args.cores < 1:
        parser.error("--cores must be above 0")
    if args.time is not None and args.time <= 0:
        parser.error("--time must be above 0")
    if args.tries is not None and args.tries < 1:
        parser.error("--tries must be above 0")
    if args.split is not None and args.split < 1:
        parser.error("--split must be above 0")

    if args.add is not None:
        if args.empties is not None or args.start is not None:
            parser.error("--add takes only a code")
        shortener.on = args.shorten is not False
        try:
            add_code(args.add, shortener.on)
        except ValueError as error:
            parser.error(f"--add: {error}")
        except KeyboardInterrupt:
            print("\nStopped, nothing saved.")
        return

    saved: dict | None = load_progress()
    text: str
    if args.empties is not None:
        text = args.empties
    elif saved is not None and "order" in saved:
        text = saved["order"]
    else:
        parser.error("there is nothing to carry on; give numbers, e.g. 2-81 --time 60")
    try:
        order: list[int] = parse_order(text)
    except ValueError:
        parser.error("open squares must be 1-81, written like 30, 2-81 or 40,38,20-25")

    if args.empties is not None and len(order) == 1:     # a single search; no saved place
        shortener.on = args.shorten is not False
        start: list[Move] = []
        code: str | None = args.start
        source: str = "--start"
        if code is None and order[0] in load_records():
            code = load_records()[order[0]][2]
            source = "saved record"
        if code is not None:
            try:
                start = start_from(order[0], code)
            except ValueError as error:
                parser.error(f"{source}: {error}")
        crew: Crew = Crew(args.cores)
        empties: int = order[0]
        given: bool = args.start is not None
        running: list[Search | None] = [None]
        search: Search | None = None

        def refill() -> None:       # the first search, and another after each N
            nonlocal search, empties, given, start
            if running[0] or (search and (not search.skipped or empties == 81)):
                return
            if search:              # N: carry on with one more open square
                empties += 1
                given, start = False, []
                record: list[str] | None = load_records().get(empties)
                if record:
                    try:
                        start = start_from(empties, record[2])
                    except ValueError as error:
                        print(f"Ignoring the saved record: {error}")
            show([])
            print(f"\n{empties} open, {args.cores} cores. Q to stop, N for next.", flush=True)
            search = running[0] = Search(empties, crew, crew.cores, args.time, args.tries, start, given, False)

        try:
            with keyboard() as stop_pressed:
                run_searches(crew, running, refill, stop_pressed, lambda: None)
        finally:
            crew.close()
        shortener.finish()
        return

    if args.start is not None:
        parser.error("--start only works with a single number")
    same: bool = saved is not None and saved.get("order") == text
    resume: bool = same and not args.restart
    state: dict = {"order": text, "time": None, "tries": None, "index": 0, "lap": 1, "tried": 0, "spent": 0.0}
    if resume and saved is not None:
        state = saved
    elif args.restart and saved is not None and same:
        state.update(time=saved["time"], tries=saved["tries"])
    if args.time is not None or args.tries is not None:     # new limits replace the old ones
        state["time"], state["tries"] = args.time, args.tries
    if state["time"] is None and state["tries"] is None:
        parser.error("with several numbers, give --time and/or --tries for each one")
    if state["time"] is None and max(order) > NEEDS_TIME:
        parser.error(f"above {NEEDS_TIME} open squares a position may never finish, so give --time too")
    if args.split is not None:
        state["split"] = args.split
    if args.shorten is not None:
        state["shorten"] = args.shorten
    shortener.on = state.get("shorten", True)
    cycle(state, args.cores)
    shortener.finish()


if __name__ == "__main__":
    main()
