# Looks for the hardest position to solve with a given number of open squares.
#
#     python hardest_positions.py 30                 press Q (or Ctrl+C) to stop and see the best
#                                                            press N to go on to the next number
#     python hardest_positions.py 30 --cores 4       use 4 CPU cores
#     python hardest_positions.py 30 --time 600     stop after 10 minutes
#     python hardest_positions.py 30 --tries 1000   stop after solving 1000 positions
#     python hardest_positions.py 30 --start CODE   carry on from an earlier record
#
# Several numbers: it works through them in the order written, giving each one the
# --time and/or --tries, then starts over, until you press Q.
#     python hardest_positions.py 2-81 --time 60
#     python hardest_positions.py 40-30 --tries 500
#     python hardest_positions.py 36,38,20-25 --time 600 --tries 1000   whichever comes first
#     python hardest_positions.py                  carry on where you stopped
# The place is saved in hardest_positions_progress.txt. Running the same list again also
# carries on; add --restart to go back to the beginning. A different list starts
# at its beginning and replaces the saved place.
#
# Hardness is the score: the number of positions the solver searches, starting with
# an empty table. Unlike the time, it doesn't change with luck or the device (only
# when the solver changes). Most new
# positions are made by changing the last few moves of a hard one.
# It also learns what hard positions look like, and solves the likeliest ones first.
# The record for each number of open squares is saved in hardest_positions_records.txt,
# and the next search for that number carries on from it (--start overrides this).
# The second hardest is saved in hardest_positions_second_records.txt.
# It stops by itself once it can't find any new positions, which only happens when
# there are very few of them (nearly all squares open).
import sys
sys.dont_write_bytecode = True  # no __pycache__ folders
import argparse
import hashlib
import json
import math
import multiprocessing
import os
import random
import shutil
import signal
import time
from contextlib import contextmanager
from collections.abc import Callable, Iterator, MutableSequence
from multiprocessing.pool import AsyncResult

import solve_game as sg
from analyze import from_moves
from game import Game, Move, WINS, FULL

PROGRESS: str = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hardest_positions_progress.txt")
NEEDS_TIME: int = 40        # above this many open squares a position may never finish
KEEP: int = 10              # how many of the hardest positions to build on
FRESH: float = 0.25         # share of positions made from a new random game
GIVE_UP: int = 100_000      # stop after this many tries in a row find nothing new
QUEUE: int = 4               # positions waiting per core
SAMPLE: int = 16             # candidates compared to choose the next one to solve
EXPLORE: float = 0.2         # share chosen blindly, so the guesses don't narrow too far
LEARN_FIRST: int = 40        # results needed before the guesses are used
RECORDS: str = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hardest_positions_records.txt")
SECOND: str = os.path.join(os.path.dirname(RECORDS), "hardest_positions_second_records.txt")


def replay(moves: list[Move]) -> Game:
    game: Game = Game()
    for move in moves:
        game.play(*move)
    return game


def candidate(rng: random.Random, empties: int, parents: list[list[Move]]) -> tuple[list[Move], Game] | None:
    # Moves and position with exactly `empties` open squares, or None if this try missed.
    moves: list[Move] = []
    if parents and rng.random() > FRESH:
        parent: list[Move] = rng.choice(parents)
        moves = parent[:max(0, len(parent) - rng.randint(1, 16))]
    game: Game = replay(moves)
    x: list[int]
    o: list[int]
    x, o = game.marks
    free: tuple[tuple[int, ...], ...] = sg.BITS      # free[mask] lists the bits set in mask
    left: int = sg.playable_empties(game)
    while left > empties and not game.over:
        move: Move
        target: int | None = game.target
        if target is None:      # any empty square on any open board
            move = rng.choice([(b, c) for b in free[511 & ~game.closed] for c in free[511 & ~(x[b] | o[b])]])
        else:                   # only one board, so there is no list to build
            cells: tuple[int, ...] = free[511 & ~(x[target] | o[target])]
            move = target, cells[int(rng.random() * len(cells))]
        game.play(*move)
        moves.append(move)
        board: int = move[0]
        left -= 1
        if game.closed >> board & 1:    # the rest of that board is no longer playable
            left -= len(free[511 & ~(x[board] | o[board])])
    # closing a board removes several squares at once, which can skip past the number
    if game.over or left != empties:
        return None
    return moves, game


def features(game: Game) -> list[float]:
    # Simple facts about a position that may hint at how hard it is.
    open_boards: list[int] = [b for b in range(9) if not game.closed >> b & 1]
    live: list[int] = [0, 0]        # open boards each player can still win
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
    # Learns to guess the log of the score from the features, by
    # least squares over every result so far.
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
        # Gaussian elimination. The 1s added on the diagonal keep it solvable.
        rows: list[list[float]] = [row + [value] for row, value in zip(self.xx, self.xy)]
        for i, pivot in enumerate(rows):
            for other in rows:
                if other is not pivot:
                    factor: float = other[i] / pivot[i]
                    other[:] = [a - factor * b for a, b in zip(other, pivot)]
        self.weights = [row[-1] / row[i] for i, row in enumerate(rows)]

    def guess(self, x: list[float]) -> float:
        return sum(w * a for w, a in zip(self.weights, x))


def repeat_key(game: Game) -> tuple[int, ...]:
    # The same for a position and all its rotated and mirrored copies. As for the
    # solver, only the winner matters on a closed board.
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
           seen: set[tuple[int, ...]]) -> tuple[tuple[list[Move], tuple[int, ...]] | None, int]:
    # The most promising of several new candidates as (moves, repeat key), and how
    # many tries gave nothing new. The C library does the slow part when it is built.
    blind: bool = model.count < LEARN_FIRST or rng.random() < EXPLORE
    tries: int = 1 if blind else SAMPLE
    if sg.fast_candidates:
        new = [c for c in sg.fast_candidates(rng, empties, parents, FRESH, tries) if c[1] not in seen]
        if not new:
            return None, tries
        moves, key, _ = max(new, key=lambda option: model.guess(option[2]))
        return (moves.unpack(), key), 0
    options: list[tuple[list[Move], tuple[int, ...], Game]] = []
    for _ in range(tries):
        found: tuple[list[Move], Game] | None = candidate(rng, empties, parents)
        if found is not None:
            key = repeat_key(found[1])
            if key not in seen:
                options.append((found[0], key, found[1]))
    if not options:
        return None, tries
    best = max(options, key=lambda option: model.guess(features(option[2])))
    return (best[0], best[1]), 0


def moves_of(code: str) -> list[Move]:
    # The moves written by a digit code, as solve mode reads it.
    game: Game = from_moves(code)
    moves: list[Move] = []
    while game.history:
        board: int = game.history[-1][0]
        after: int = game.marks[1 - game.player][board]
        game.undo()
        moves.append((board, (after ^ game.marks[game.player][board]).bit_length() - 1))
    return moves[::-1]


# Progress of the position each worker is solving, shared with the main program.
# Three numbers per worker: when it started (0 = idle), share done and
# which question it is on (1 = can it win, 2 = can it draw).
progress: MutableSequence[float] = []      # empty outside a worker
slot: int = 0               # this worker's first number in `progress`
reported: float = 0.0       # when this worker last reported
plain_check_in: Callable[[], None] = sg.check_in


def share_done() -> tuple[float, int]:
    # How far the search is through its tree, read from the moves each level of
    # search() is on: finished moves at the top, then within the current move,
    # and so on down. Also which of the two questions is being searched.
    if sg.fast_progress:        # the C search keeps track of this itself
        return sg.fast_progress()
    frames = []
    frame = sys._getframe()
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
    # Stands in for the solver's check_in() in a worker, to report now and then.
    global reported
    plain_check_in()
    now: float = time.monotonic()
    if now - reported >= 0.2:
        reported = now
        progress[slot + 1], progress[slot + 2] = share_done()


def start_worker(shared, counter) -> None:
    global progress, slot
    signal.signal(signal.SIGINT, signal.SIG_IGN)    # only the main program handles it
    progress = shared
    with counter.get_lock():
        slot = counter.value % (len(shared) // 3) * 3
        counter.value += 1
    sg.check_in = report_check_in


def core_bars(shared) -> list[str]:
    # One line per core. A bar appears once its position has taken over 1 s.
    lines: list[str] = []
    for i in range(0, len(shared), 3):
        began, done, question = shared[i:i + 3]
        name: str = f"core {i // 3 + 1:<2}"
        seconds: float = time.monotonic() - began
        if not began:
            lines.append(f"{name} waiting")
        elif seconds < 1 or not question:
            lines.append(f"{name} on quick positions")
        else:
            filled: int = int(done * 20)
            goal: str = "win?" if question == 1 else "draw?"
            lines.append(f"{name} [{'#' * filled}{'-' * (20 - filled)}] {done:4.0%} {goal:<5} {seconds:.0f} s")
    return lines


# ---- the score ----
# score = positions searched x the code's cost per position. It is the estimated
# solve time in microseconds on a standard computer. Lower means better code.
# The position count is exact. The cost per position is measured ONCE for each
# version of the code and saved, so the same code always gives the same score.
SPEED: str = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hardest_positions_speed.txt")
STANDARD_SECONDS: float = 0.05     # reference_loop() on the standard computer
_factor: float = 0.0


def code_version() -> str:
    # Changes when the solver does.
    here: str = os.path.dirname(os.path.abspath(__file__))
    digest = hashlib.sha256(b"C" if sg.shared else b"Python")
    names: list[str] = ["solve_game.py"]
    if sg.shared:
        names += ["uttt.c", "fast_solve.py", "uttt.dll" if os.name == "nt" else "uttt.so"]
    for name in names:
        path: str = os.path.join(here, name)
        if os.path.exists(path):
            with open(path, "rb") as file:
                digest.update(file.read())
    return digest.hexdigest()[:16]


def reference_loop() -> None:
    # Fixed work that never changes, to allow for how fast this computer is.
    x: int = 1
    cells: list[int] = [0] * 65536
    for _ in range(300_000):
        x = (x * 1103515245 + 12345) & 0x7FFFFFFF
        cells[x >> 15] ^= x


def measure_speed() -> float:
    # Microseconds (on the standard computer) per position searched.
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
    # the fastest of several rounds, as anything slower was interrupted by something
    for _ in range(9):
        start: float = time.perf_counter()
        reference_loop()
        standard = min(standard, time.perf_counter() - start)
        sg.nodes = 0
        seconds: float = 0.0
        for game in games:
            sg.table.clear()
            start = time.perf_counter()
            sg.solve_now(game)
            seconds += time.perf_counter() - start
        solver = min(solver, seconds / sg.nodes)
    sg.table.clear()
    sg.nodes = 0
    return solver * 1e6 * STANDARD_SECONDS / standard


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
    rate: float = factor()      # before solving, as measuring uses the solver
    # Runs in a worker. Solve one position and report its time and score.
    sg.table.clear()
    sg.nodes = 0
    if progress:
        progress[slot + 1] = progress[slot + 2] = 0
        progress[slot] = time.monotonic()
    start: float = time.perf_counter()
    sg.solve(replay(moves), 81)     # no time limit
    seconds: float = time.perf_counter() - start
    if progress:
        progress[slot] = 0
    return moves, seconds, max(1, round(sg.nodes * rate))


def load_records(path: str = RECORDS) -> dict[int, list[str]]:
    # The saved rows of a records file, by number of open squares, each as
    # [open, seconds, code] or [open, seconds, code, score].
    records: dict[int, list[str]] = {}
    if os.path.exists(path):
        score_first: bool = False       # older files put the code before the score
        used: float = 1.0               # their speed; 1 = scores are plain position counts
        with open(path) as file:
            for line in file:
                parts: list[str] = line.split()
                if "code" in parts:
                    score_first = parts[-1] == "code"
                for part in parts:
                    if part.startswith("score "):
                        used = float(part[6:])
                if len(parts) not in (3, 4) or not parts[0].isdigit():
                    continue
                if score_first and len(parts) == 4:
                    number, seconds, score, code = parts
                    parts = [number, seconds, code]
                    if score != "-":
                        parts.append(score.replace(",", ""))
                if len(parts) == 4:     # restate the score at this code's speed
                    stored: float = float(parts[3].replace(",", ""))
                    parts[3] = str(max(1, round(stored * factor() / used)))
                records[int(parts[0])] = parts
    return records


def timing(seconds: float) -> str:
    # Five digits, so the records line up: 0.0040, 3.0300, 93.700, 393.12.
    for places in (4, 3, 2, 1, 0):
        text: str = f"{seconds:.{places}f}"
        if len(text.replace(".", "")) <= 5:
            break
    return text


def save_record(empties: int, seconds: float, code: str, score: int) -> None:
    # Keep the two hardest positions for each number of open squares: the highest
    # score in RECORDS and the next in SECOND. A beaten record moves down to SECOND.
    records: dict[int, list[str]] = load_records()
    row: list[str] = [str(empties), timing(seconds), code, str(score)]
    old: list[str] | None = records.get(empties)
    if old and repeat_key(replay(moves_of(old[2]))) == repeat_key(replay(moves_of(code))):
        if len(old) > 3 and int(old[3]) >= score:
            return              # the record again, so there is nothing to move down
        old = None
    if not old or len(old) < 4 or score > int(old[3]):
        records[empties] = row
        write_records(records)
        if not old:
            return
        row = old               # offer the beaten record to SECOND
    seconds_best: dict[int, list[str]] = load_records(SECOND)
    held: list[str] | None = seconds_best.get(empties)
    mine: int = int(row[3]) if len(row) > 3 else 0
    first: tuple[int, ...] = repeat_key(replay(moves_of(records[empties][2])))
    stale: bool = bool(held) and repeat_key(replay(moves_of(held[2]))) == first
    if not held or stale or len(held) < 4 or mine > int(held[3]):
        seconds_best[empties] = row
        write_records(seconds_best, SECOND)


def write_records(records: dict[int, list[str]], path: str = RECORDS) -> None:
    # Columns are lined up, with the code last because its length varies.
    with open(path + ".tmp", "w") as file:       # then swap, so a crash loses nothing
        file.write(f"{'open':>4}  {'seconds':>9}  {f'score {factor()}':>13}  code\n")
        for number in sorted(records):
            row: list[str] = records[number]
            score: str = f"{int(row[3]):,}" if len(row) > 3 else "-"
            file.write(f"{row[0]:>4}  {timing(float(row[1])):>9}  {score:>13}  {row[2]}\n")
    os.replace(path + ".tmp", path)


next_wanted: bool = False    # N was pressed: move on to the next number


def stops(key: str) -> bool:
    # Handle one key press. True if it is Q.
    global next_wanted
    if key.lower() == "n":
        next_wanted = True
    return key.lower() == "q"


@contextmanager
def keyboard() -> Iterator[Callable[[], bool]]:
    # Gives a function that says whether Q has been pressed, without waiting.
    if not sys.stdin.isatty():      # no keyboard to read: Ctrl+C still works
        yield lambda: False
    elif os.name == "nt":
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
            tty.setcbreak(sys.stdin.fileno())   # keys arrive without pressing Enter
            yield pressed
        finally:
            termios.tcsetattr(sys.stdin, termios.TCSADRAIN, old)


def describe(seconds: float, score: int | None = None) -> str:
    text: str = f"{timing(seconds)} s"
    return text if score is None else f"{text}  score {score:,}"


def eta(tried: int, tries: int, finished: list[float], cores: int, time_left: float) -> str:
    # Time left to reach --tries. Positions get harder as the search goes on, so
    # this uses only the latest quarter of the solve times, raised by half.
    # --time may end it sooner.
    if tried < LEARN_FIRST:
        return "ETA ..."
    recent: list[float] = finished[-max(20, len(finished) // 4):]
    each: float = 1.5 * sum(recent) / len(recent) / cores
    left: int = math.ceil(min((tries - tried) * each, time_left))
    return f"ETA {left // 3600}:{left // 60 % 60:02}:{left % 60:02}"


drawn_lines: int = 0        # how many lines show() last drew


def show(lines: list[str]) -> None:
    # Redraw the block of lines at the bottom in place; an empty list erases it.
    # Skipped when the output goes to a file.
    global drawn_lines
    if not sys.stdout.isatty():
        return
    size: os.terminal_size = shutil.get_terminal_size()
    width: int = size.columns - 1       # a full line would wrap
    lines = lines[-max(1, size.lines - 1):]     # can't redraw what has scrolled away
    up: str = f"\x1b[{drawn_lines - 1}F" if drawn_lines > 1 else "\r"
    print(up + "\x1b[J" + "\n".join(line[:width] for line in lines), end="", flush=True)
    drawn_lines = len(lines)


def start_from(empties: int, code: str) -> list[Move]:
    # The moves of a code to build on. Raises ValueError if it doesn't suit.
    start: list[Move] = moves_of(code)
    record: Game = replay(start)
    if record.over or sg.playable_empties(record) != empties:
        raise ValueError(f"it has {sg.playable_empties(record)} open squares, not {empties}, or the game is over")
    return start


def search_for(empties: int, cores: int, time_limit: float | None, tries: int | None,
               start: list[Move], given: bool, stop_pressed: Callable[[], bool],
               tally: dict, tick: Callable[[], None], brief: bool) -> bool:
    # Look for the hardest position with `empties` open squares. `given` means
    # `start` came from --start. `tally` is kept up to date with the positions
    # tried and seconds spent. Returns True if you asked it to stop.
    global next_wanted
    next_wanted = False
    stopped: bool = False
    rng: random.Random = random.Random()
    best: list[tuple[float, list[Move], int]] = []    # seconds, moves, score; hardest first
    seen: set[tuple[int, ...]] = set()
    model: Model = Model()
    jobs: list[AsyncResult] = []
    tried: int = 0
    saved: list[str] | None = load_records().get(empties)
    given = given or bool(saved) and len(saved) < 4 and bool(start)   # no score: solve it again
    if not given and saved:    # already solved: it is the one to beat
        best.append((float(saved[1]), start, int(saved[3])))
        seen.add(repeat_key(replay(start)))
        if not brief:
            print(f"Record to beat: {describe(best[0][0], best[0][2])}  {saved[2]}")
    misses: int = 0             # tries since the last new position
    if not brief:
        print(f"{empties} open, {cores} cores. Q to stop, N for next.", flush=True)
    if os.name == "nt":
        os.system("")   # lets Windows terminals redraw lines
    shared = multiprocessing.Array("d", cores * 3, lock=False)
    pool = multiprocessing.Pool(cores, start_worker, (shared, multiprocessing.Value("i", 0)))
    began: float = time.monotonic()
    end: float = float("inf")
    drawn: float = 0.0          # when the bottom line was last drawn
    finished: list[float] = []  # seconds each solved position took, in order
    try:
        if time_limit is not None:
            end = began + time_limit
        if given:  # solve this one first, so it can be built on
            seen.add(repeat_key(replay(start)))
            jobs.append(pool.apply_async(measure, (start,)))
        while True:
                if stop_pressed():
                    stopped = True
                    break
                if next_wanted:
                    break
                tally["tried"], tally["seconds"] = tried, time.monotonic() - began
                tick()
                if time.monotonic() >= end:
                    break
                if tries is not None and tried >= tries:
                    break
                if misses >= GIVE_UP and not jobs:
                    break
                parents: list[list[Move]] = [entry[1] for entry in best]
                if start and start not in parents:
                    parents.append(start)
                for _ in range(200):        # a few tries at a time, so Q is checked often
                    if len(jobs) >= cores * QUEUE or (tries is not None and tried + len(jobs) >= tries):
                        break
                    found: tuple[list[Move], tuple[int, ...]] | None
                    wasted: int
                    found, wasted = choose(rng, empties, parents, model, seen)
                    if found is None:
                        misses += wasted
                        continue
                    misses = 0
                    seen.add(found[1])
                    jobs.append(pool.apply_async(measure, (found[0],)))
                for job in [j for j in jobs if j.ready()]:
                    jobs.remove(job)
                    moves, seconds, score = job.get()
                    tried += 1
                    finished.append(seconds)
                    model.learn(features(replay(moves)), score)
                    if not best or score > best[0][2]:
                        show([])
                        code = sg.encode(Game(), moves)
                        print(f"{describe(seconds, score)}  {code}", flush=True)
                    best.append((seconds, moves, score))
                    best.sort(key=lambda entry: entry[2], reverse=True)
                    del best[KEEP:]
                    if any(entry[1] == moves for entry in best[:2]):     # first or second
                        save_record(empties, seconds, sg.encode(Game(), moves), score)
                if time.monotonic() - drawn >= 0.25:
                    drawn = time.monotonic()
                    status: str = f"{tried:,} tried. Q to stop, N for next."
                    if tries is not None:
                        left: str = eta(tried, tries, finished, cores, end - drawn)
                        status = f"{left}, {tried:,}/{tries:,} tried. Q to stop, N for next."
                    if time_limit is not None:      # a bar for the time used up
                        used: float = min(1.0, (drawn - began) / time_limit)
                        filled: int = int(used * 20)
                        status = f"time [{'#' * filled}{'-' * (20 - filled)}] {used:4.0%}  {status}"
                    show(core_bars(shared) + [status])
                # wait only when there is enough queued, so workers are never left idle
                if jobs and (len(jobs) >= cores * QUEUE or misses >= GIVE_UP):
                    jobs[0].wait(0.01)
    except KeyboardInterrupt:
        stopped = True
    finally:
        tally["tried"], tally["seconds"] = tried, time.monotonic() - began
        show([])
        pool.terminate()
        pool.join()

    took: float = time.monotonic() - began
    if brief:
        hardest: str = describe(best[0][0], best[0][2]) if best else "nothing finished"
        print(f"  {tried:,} tried in {took:.1f} s. Hardest: {hardest}", flush=True)
        return stopped
    print(f"\nThis run: {tried:,} tried in {took:.1f} s")
    if not best:
        print("Nothing finished.")
        return stopped
    seconds, moves, score = best[0]
    if not tried:
        print("Nothing new finished.")
    print(f"\nBest of {tried:,}: {describe(seconds, score)}")
    print(sg.encode(Game(), moves))
    return stopped


def parse_order(text: str) -> list[int]:
    # "2-81", "40-30" (counting down) or "36,38,20-25", in the order written.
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
    with open(PROGRESS + ".tmp", "w") as file:      # then swap, so a crash loses nothing
        json.dump(state, file, indent=1)
    os.replace(PROGRESS + ".tmp", PROGRESS)


def cycle(state: dict, cores: int) -> None:
    # Work through the numbers in order, over and over, until stopped.
    order: list[int] = parse_order(state["order"])
    limit: float | None = state["time"]
    tries: int | None = state["tries"]
    saved_at: float = 0.0
    before: tuple[int, float] = (0, 0.0)    # tried and seconds from earlier runs
    tally: dict = {"tried": 0, "seconds": 0.0}

    def keep() -> None:
        state["tried"] = before[0] + tally["tried"]
        state["spent"] = round(before[1] + tally["seconds"], 1)
        save_progress(state)

    def tick() -> None:     # save now and then, in case the window is closed
        nonlocal saved_at
        if time.monotonic() - saved_at >= 5:
            saved_at = time.monotonic()
            keep()

    with keyboard() as stop_pressed:
        stopped: bool = False
        try:
            while not stopped:
                empties: int = order[state["index"]]
                before = (state["tried"], state["spent"])
                tally.update(tried=0, seconds=0.0)
                left: float | None = None if limit is None else limit - before[1]
                more: int | None = None if tries is None else tries - before[0]
                if (left is None or left > 0) and (more is None or more > 0):
                    print(f"Lap {state['lap']}, {state['index'] + 1}/{len(order)}: {empties} open. Q to stop, N for next.", flush=True)
                    start: list[Move] = []
                    record: list[str] | None = load_records().get(empties)
                    if record:
                        try:
                            start = start_from(empties, record[2])
                        except ValueError as error:
                            print(f"  Ignoring the saved record: {error}")
                    stopped = search_for(empties, cores, left, more, start, False, stop_pressed, tally, tick, True)
                    if stopped:
                        break
                # this number is finished: move on
                tally.update(tried=0, seconds=0.0)
                before = (0, 0.0)
                state["index"] += 1
                if state["index"] >= len(order):
                    state["index"], state["lap"] = 0, state["lap"] + 1
                keep()
        except KeyboardInterrupt:
            pass
        finally:
            keep()
    print(f"\nStopped at {order[state['index']]} open, lap {state['lap']}. Run with no numbers to carry on.")


def main() -> None:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description="Find a hard position to solve.")
    parser.add_argument("empties", nargs="?",
                        help="open squares (1-81): one number, a range like 2-81, or a list like 40,38,20-25")
    parser.add_argument("--cores", type=int, default=os.cpu_count() or 1)
    parser.add_argument("--start", metavar="CODE", help="digit code of an earlier record to build on")
    parser.add_argument("--time", type=float, help="stop after this many seconds (for each number, if several)")
    parser.add_argument("--tries", type=int, help="stop after solving this many positions (for each number)")
    parser.add_argument("--restart", action="store_true", help="go back to the start of the list")
    args: argparse.Namespace = parser.parse_args()
    factor()    # measure now if needed, while no workers are competing for the CPU
    if args.cores < 1:
        parser.error("--cores must be above 0")
    if args.time is not None and args.time <= 0:
        parser.error("--time must be above 0")
    if args.tries is not None and args.tries < 1:
        parser.error("--tries must be above 0")

    saved: dict | None = load_progress()
    text: str
    if args.empties is not None:
        text = args.empties
    elif saved is not None:
        text = saved["order"]
    else:
        parser.error("there is nothing to carry on; give numbers, e.g. 2-81 --time 60")
    try:
        order: list[int] = parse_order(text)
    except ValueError:
        parser.error("open squares must be 1-81, written like 30, 2-81 or 40,38,20-25")

    if args.empties is not None and len(order) == 1:     # a single search; no saved place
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
        with keyboard() as stop_pressed:
            empties: int = order[0]
            given: bool = args.start is not None
            while True:
                stopped: bool = search_for(empties, args.cores, args.time, args.tries, start, given,
                                           stop_pressed, {}, lambda: None, False)
                if stopped or not next_wanted or empties == 81:
                    return
                empties += 1            # N: carry on with one more open square
                given, start = False, []
                record: list[str] | None = load_records().get(empties)
                if record:
                    try:
                        start = start_from(empties, record[2])
                    except ValueError as error:
                        print(f"Ignoring the saved record: {error}")
                print()

    if args.start is not None:
        parser.error("--start only works with a single number")
    resume: bool = saved is not None and saved["order"] == text and not args.restart
    state: dict = {"order": text, "time": None, "tries": None, "index": 0, "lap": 1, "tried": 0, "spent": 0.0}
    if resume and saved is not None:
        state = saved
    elif args.restart and saved is not None and saved["order"] == text:
        state.update(time=saved["time"], tries=saved["tries"])
    if args.time is not None or args.tries is not None:     # new limits replace the old ones
        state["time"], state["tries"] = args.time, args.tries
    if state["time"] is None and state["tries"] is None:
        parser.error("with several numbers, give --time and/or --tries for each one")
    if state["time"] is None and max(order) > NEEDS_TIME:
        parser.error(f"above {NEEDS_TIME} open squares a position may never finish, so give --time too")
    cycle(state, args.cores)


if __name__ == "__main__":
    main()
