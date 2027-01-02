# Replaces solver.search() with uttt.c's, if built.
#
#     python build_solver.py     build (needs gcc; rerun after editing uttt.c)
import os, sys
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core"))   # game and solver
import array
import ctypes
import glob
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE = os.path.join(ROOT, "core")      # the rules and the solvers
DATA = os.path.join(ROOT, "data")      # weights, books and saved results
TEXT = os.path.join(ROOT, "text")      # records and other readable files
LIBRARY = os.path.join(CORE, "uttt.dll" if os.name == "nt" else "uttt.so")
LOW = (1 << 63) - 1
CHECK = ctypes.CFUNCTYPE(ctypes.c_int)

# weights from train.py
WEIGHTS_FILE = os.path.join(DATA, "weights.bin")
WEIGHT_COUNT = 19683 * 10 + 3


def save_weights(values) -> None:
    # Temp file first, so crashes are safe.
    with open(WEIGHTS_FILE + ".tmp", "wb") as file:
        file.write(zlib.compress(array.array("h", values).tobytes(), 9))
    os.replace(WEIGHTS_FILE + ".tmp", WEIGHTS_FILE)


def load_weights() -> "array.array | None":
    # None if missing or unusable.
    if not os.path.exists(WEIGHTS_FILE):
        return None
    try:
        with open(WEIGHTS_FILE, "rb") as file:
            values = array.array("h", zlib.decompress(file.read()))
    except (OSError, ValueError, zlib.error):
        values = array.array("h")
    if len(values) != WEIGHT_COUNT:
        print("weights.bin is damaged or out of date, so it is not used.", file=sys.stderr)
        return None
    return values


def find_gcc() -> bool:
    # True if gcc runs, adding it to PATH if needed.
    if shutil.which("gcc"):
        return True
    if os.name != "nt":
        return False
    local: str = os.environ.get("LOCALAPPDATA", "")
    program_files: str = os.environ.get("ProgramFiles", r"C:\Program Files")
    for pattern in (os.path.join(local, r"Microsoft\WinGet\Packages\*WinLibs*\mingw64\bin\gcc.exe"),
                    os.path.join(program_files, r"WinGet\Packages\*WinLibs*\mingw64\bin\gcc.exe"),
                    r"C:\msys64\ucrt64\bin\gcc.exe"):
        for found in glob.glob(pattern):
            os.environ["PATH"] = os.path.dirname(found) + os.pathsep + os.environ["PATH"]
            return True
    return False


SPEEDUPS = ("lazy_sort", "split_scoring", "hide_tls", "small_table_mb", "small_table_alone_mb",
            "blockers", "closed_boards", "four_way", "history", "side_killers",
            "look_ahead", "small_from", "blockers_upto", "team_search", "team_upto", "own_small_table", "reply_history")


def speedups() -> "dict[str, int]":
    # config.py's switches; UTTT_SPEEDUPS="name=1 ..." overrides them.
    import config
    values = {name: int(getattr(config, name)) for name in SPEEDUPS}
    for item in os.environ.get("UTTT_SPEEDUPS", "").split():
        name, value = item.split("=")
        values[name] = int(value)
    return values


def speedup_flags() -> "list[str]":
    values = speedups()
    bits = {1: 15, 2: 16, 4: 17, 8: 18, 16: 19}
    fixed = [f"-DSMALL_BITS={bits[values.pop('small_table_mb')]}",
             f"-DALONE_BITS={bits[values.pop('small_table_alone_mb')]}", f"-DLOOK_AHEAD={values.pop('look_ahead')}", f"-DSPLIT={values.pop('small_from')}",
             f"-DBLOCKERS_UPTO={values.pop('blockers_upto')}", f"-DOPT_TEAM={values.pop('team_search')}",
             f"-DTEAM_UPTO={values.pop('team_upto')}", f"-DOPT_OWN_SMALL={values.pop('own_small_table')}", f"-DOPT_REPLY_HISTORY={values.pop('reply_history')}"]
    return fixed + [f"-DOPT_{name.upper()}={value}" for name, value in values.items()]


def build() -> None:
    # Profile-guided: build, solve some positions, rebuild.
    extra = ["-static"] if os.name == "nt" else ["-fPIC"]
    command = ["gcc", "-O3", "-march=native", "-s", "-shared", "-pthread", "-DUTTT_LIB", *extra, *speedup_flags(),
               os.path.join(CORE, "uttt.c")]
    with tempfile.TemporaryDirectory() as folder:
        # Build in the temp folder; passing a Windows path to gcc fails.
        name: str = os.path.basename(LIBRARY)

        def compile_with(option: str) -> None:
            subprocess.run([*command, "-o", name, option], check=True, cwd=folder)
            shutil.copy(os.path.join(folder, name), LIBRARY)

        try:
            compile_with("-fprofile-generate")
            print("Training for a few seconds...")
            subprocess.run([sys.executable, os.path.abspath(__file__), "--train"], check=True, timeout=300)
            if not any(file.endswith(".gcda") for file in os.listdir(folder)):
                raise OSError("the training run recorded nothing")
            # also optimizes unprofiled code
            subprocess.run([*command, "-o", name, "-fprofile-use", "-fprofile-partial-training"],
                           check=True, cwd=folder)
            shutil.copy(os.path.join(folder, name), LIBRARY)
        except (OSError, subprocess.SubprocessError) as problem:
            print(f"Training failed ({problem}), building without it.")
            subprocess.run([*command, "-o", LIBRARY], check=True)
    print("Built", LIBRARY)


def train() -> None:
    import random
    import solver as sg
    from game import Game
    rng = random.Random(1)
    wanted = [34] * 12 + [37] * 3
    while wanted:
        game = Game()
        while not game.over and sg.playable_empties(game) > wanted[-1]:
            game.play(*rng.choice([(b, c) for b in range(9) for c in range(9) if game.is_legal(b, c)]))
        if not game.over:
            wanted.pop()
            sg.table.clear()
            sg.solve_now(game)


class Packed:
    # Moves, converted only if picked.
    def __init__(self, moves, start: int, length: int) -> None:
        self.moves, self.start, self.length = moves, start, length

    def unpack(self) -> list[tuple[int, int]]:
        return [divmod(move, 9) for move in self.moves[self.start:self.start + self.length]]


def install(sg) -> None:
    # Call with the solver module.
    if not os.path.exists(LIBRARY):
        return
    lib = ctypes.CDLL(LIBRARY)
    if not hasattr(lib, "uttt_shorten"):
        print("uttt.c has changed: run python build_solver.py to rebuild it.", file=sys.stderr)
        return
    u64, i = ctypes.c_uint64, ctypes.c_int
    weights = load_weights()
    if weights is not None:
        if hasattr(lib, "uttt_set_weights"):
            lib.uttt_set_weights((ctypes.c_int16 * WEIGHT_COUNT).from_buffer(weights), WEIGHT_COUNT)
        else:
            print("Run python build_solver.py to use the learned weights.", file=sys.stderr)
    lib.uttt_init.argtypes = [u64]
    if hasattr(lib, "uttt_set_shared"):
        sg.set_shared = lib.uttt_set_shared
    lib.uttt_search.argtypes = [u64] * 4 + [i] * 8 + [CHECK, ctypes.POINTER(i), ctypes.POINTER(u64)]
    size = 0

    def ready() -> None:
        # Create or clear table (main thread).
        nonlocal size
        if size != sg.MAX_TABLE:        # made on first use
            if not lib.uttt_init(sg.MAX_TABLE):
                raise MemoryError("no room for the table")
            size = sg.MAX_TABLE
        if not sg.table:                # clear() clears C's too
            lib.uttt_clear()
            lib.uttt_new_solve()
            sg.table[-1] = (0, 0, -1)   # marks C table as in use

    def run(state, alpha, beta, check) -> tuple[int, int, int]:
        # (result, move, positions). Thread safe.
        mine, theirs, *rest = state
        move, searched = i(), u64()
        value = lib.uttt_search(mine & LOW, mine >> 63, theirs & LOW, theirs >> 63,
                                *rest, alpha, beta, check, ctypes.byref(move), ctypes.byref(searched))
        return value, move.value, searched.value

    def search(mine, theirs, my_dead, their_dead, my_won, their_won, closed, target, alpha, beta):
        ready()
        error = []

        @CHECK
        def check() -> int:             # deadline, throttle, Q, Ctrl+C
            if error:
                return 1
            try:
                sg.check_in()
                return 0
            except BaseException as caught:
                error.append(caught)
                return 1

        # Ctrl+C is lost if raised here
        plain = signal.getsignal(signal.SIGINT)
        catch = plain is signal.default_int_handler and threading.current_thread() is threading.main_thread()
        if catch:
            signal.signal(signal.SIGINT, lambda *_: error.append(KeyboardInterrupt()))
        state = (mine, theirs, my_dead, their_dead, my_won, their_won, closed, target)
        value, move, searched = run(state, alpha, beta, check)
        if catch:
            signal.signal(signal.SIGINT, plain)
        sg.nodes += searched
        if hasattr(lib, "uttt_work"):      # old builds lack it
            done = (u64 * 2)()
            lib.uttt_work(done)
            sg.expanded += done[0]
            sg.probes += done[1]
        if error:
            raise error[0]
        # solver reads the root move from its table
        key = sg.make_key(*state)
        sg.table[key] = (-1, 1, move)
        return value

    def work(position, goal: int, stop: "threading.Event") -> tuple[int, int]:
        # For threads: (result, positions). Setting `stop` abandons it.
        value, _, searched = run(sg.pack(position), goal - 1, goal, CHECK(stop.is_set))
        return value, searched

    lib.uttt_shorten.argtypes = [ctypes.POINTER(i), i, i, ctypes.c_double, ctypes.POINTER(i)]

    def shorten(marks, target: int, limit: int, seconds: float, stop=None):
        # Side thread keeps Ctrl+C working.
        moves, answer = (i * 81)(), []
        flat = (i * 18)(*marks[0], *marks[1])
        thread = threading.Thread(daemon=True, target=lambda: answer.append(
            lib.uttt_shorten(flat, target, limit, seconds, moves)))
        thread.start()
        while thread.is_alive():
            thread.join(0.1)
            if stop and stop():     # Q: stop, keep best
                lib.uttt_abort(1)
                thread.join()
                lib.uttt_abort(0)
        if not answer or answer[0] == -2:
            raise MemoryError("no room for the table")
        total = sum(bin(m).count("1") for player in marks for m in player)
        found = [divmod(move, 9) for move in moves[:total]] if answer[0] in (1, 2) else None
        return found, answer[0] in (0, 1)     # 2: may not be shortest

    if hasattr(lib, "uttt_candidates"):
        ints = ctypes.POINTER(i)
        lib.uttt_candidates.argtypes = [ints, ints, i, i, ctypes.c_double, i, ints,
                                        ctypes.POINTER(u64), ints, ints, ints, ints]
        perms = (i * 72)(*(cell for perm in sg.SYMMETRIES for cell in perm))

        def candidates(rng, empties: int, parents, fresh: float, tries: int):
            # [(moves, key, features)] for hits.
            flat = (i * (81 * len(parents)))()
            for k, game in enumerate(parents):
                flat[k * 81:k * 81 + len(game)] = [b * 9 + c for b, c in game]
            sizes = (i * len(parents))(*(len(game) for game in parents))
            moves, lengths = (i * (81 * tries))(), (i * tries)()
            keys, facts = (i * (11 * tries))(), (i * (9 * tries))()
            state = u64(rng.getrandbits(64) | 1)
            hits = lib.uttt_candidates(flat, sizes, len(parents), empties, fresh, tries, perms,
                                       ctypes.byref(state), moves, lengths, keys, facts)
            return [(Packed(moves, k * 81, lengths[k]), tuple(keys[k * 11:k * 11 + 11]),
                     facts[k * 9:k * 9 + 9]) for k in range(hits)]

        sg.fast_candidates = candidates
    else:
        print("uttt.c has changed: run python build_solver.py to rebuild it.", file=sys.stderr)

    if hasattr(lib, "uttt_lookahead"):
        ints = ctypes.POINTER(i)
        lib.uttt_lookahead.argtypes = [ints, i, i, i, ints]

        def lookahead(game, depth: int, mover: int, unknown: int) -> int:
            state = (i * 24)(*game.marks[0], *game.marks[1], *game.won, game.closed, game.player,
                             -1 if game.target is None else game.target,
                             -1 if game.winner is None else game.winner)
            value, answer = i(), []
            # side thread, for Ctrl+C
            thread = threading.Thread(daemon=True, target=lambda: answer.append(
                lib.uttt_lookahead(state, depth, mover, unknown, ctypes.byref(value))))
            thread.start()
            while thread.is_alive():
                thread.join(0.1)
            if not answer or not answer[0]:
                raise MemoryError("no room for the table")
            return value.value

        sg.fast_lookahead = lookahead

        if hasattr(lib, "uttt_lookwindow"):
            lib.uttt_lookwindow.argtypes = [ints, i, i, i, ints]

            def lookwindow(game, depth: int, alpha: int, beta: int) -> int:
                state = (i * 24)(*game.marks[0], *game.marks[1], *game.won, game.closed, game.player,
                                 -1 if game.target is None else game.target,
                                 -1 if game.winner is None else game.winner)
                value, answer = i(), []
                thread = threading.Thread(daemon=True, target=lambda: answer.append(
                    lib.uttt_lookwindow(state, depth, alpha, beta, ctypes.byref(value))))
                thread.start()
                while thread.is_alive():
                    thread.join(0.1)
                if not answer or not answer[0]:
                    raise MemoryError("no room for the table")
                return value.value

            sg.fast_lookwindow = lookwindow
    else:
        print("uttt.c has changed: run python build_solver.py to rebuild it.", file=sys.stderr)

    if hasattr(lib, "uttt_think"):
        ints = ctypes.POINTER(i)
        lib.uttt_think.argtypes = [ints, i, u64, ints, ints]

        def think(game, depth: int, seed: int, report=None):
            state = (i * 24)(*game.marks[0], *game.marks[1], *game.won, game.closed, game.player,
                             -1 if game.target is None else game.target,
                             -1 if game.winner is None else game.winner)
            done, value, answer = i(0), i(), []
            thread = threading.Thread(daemon=True, target=lambda: answer.append(
                lib.uttt_think(state, depth, seed, ctypes.byref(done), ctypes.byref(value))))
            thread.start()
            while thread.is_alive():
                thread.join(0.05)
                if report:
                    report(done.value)
            if not answer or answer[0] < 0:
                raise MemoryError("no room for the table")
            sg.think_value = value.value    # for the mover
            return divmod(answer[0], 9)

        sg.fast_think = think

    def clear() -> None:
        sg.table.clear()
        lib.uttt_clear()

    if hasattr(lib, "uttt_done"):
        lib.uttt_done.argtypes = [ctypes.POINTER(i)]
        lib.uttt_done.restype = ctypes.c_double

        def progress() -> tuple[float, int]:
            question = i()
            return lib.uttt_done(ctypes.byref(question)), question.value

        sg.fast_progress = progress
    else:
        print("uttt.c has changed: run python build_solver.py to get the progress bars.", file=sys.stderr)

    def join(position, goal: int, stop: "threading.Event") -> tuple[int, int, int]:
        # One thread of a team: (result, move, positions).
        return run(sg.pack(position), goal - 1, goal, CHECK(stop.is_set))

    if hasattr(lib, "uttt_team"):       # built with team_search
        sg.team = (join, lib.uttt_team)

    sg.search = search
    sg.shared = (ready, work, lib.uttt_abort, clear)
    sg.fast_shorten = shorten


if __name__ == "__main__":
    if "--train" in sys.argv:
        train()
        sys.exit()
    if not find_gcc():
        sys.exit("gcc was not found. On Windows: winget install BrechtSanders.WinLibs.POSIX.UCRT")
    try:
        build()
    except (OSError, subprocess.CalledProcessError) as problem:
        sys.exit(f"Could not build: {problem}\nClose any running solver windows and try again.")
