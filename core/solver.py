# Pure Python exact solver.
#
# solve(game) returns (result, (board, cell)) for the player to move: 1 win, 0 draw, -1 loss.
# None if the game is over or has over max_empties playable squares.
#
# Each player's 81 squares are one int (square = board * 9 + cell). Closed boards' squares are never
# read, so they store the winner: all set for them, clear for the other, or both set if drawn.
# "Dead" boards are ones a player can no longer win.
import gc
from itertools import islice
from time import perf_counter, sleep
from game import WINS, FULL
from collections.abc import Callable
from game import Game, Move

Entry = tuple[int, int, int]  # (low, high, best move)
State = tuple[int, int, int, int, int, int, int, int]  # the arguments of search()
PositionKey = tuple[int | None, ...]

MAX_EMPTIES: int = 40            # limit for the GUI hint
WORK_SECONDS: float = 0.05        # when throttled, search this long,
REST_SECONDS: float = 0.15        # then sleep (about 1/4 of a core)
MAX_TABLE: int = 3_000_000       # entries before the table is emptied
COMPLETES: tuple[int, ...] = tuple(sum(1 << c for c in range(9) if not m >> c & 1 and WINS[m | 1 << c])
                  for m in range(512))  # squares that would finish a line
BITS: tuple[tuple[int, ...], ...] = tuple(tuple(c for c in range(9) if m >> c & 1) for m in range(512))
CELL_OF: tuple[int, ...] = tuple(move % 9 for move in range(81))
BOARD_BIT: tuple[int, ...] = tuple(1 << move // 9 for move in range(81))
MOVE_BIT: tuple[int, ...] = tuple(1 << move for move in range(81))
MOBILITY: tuple[int, ...] = tuple(-10 * (9 - len(BITS[m])) for m in range(512))  # fewer replies score higher


def _build_twos() -> list[int]:
    # TWOS[mine << 9 | used]: cells giving `mine` two in a row with the third free.
    # `used` includes `mine`.
    twos: list[int] = [0] * (512 * 512)
    for mine in range(512):
        pairs: list[tuple[int, int]] = [(1 << c, COMPLETES[mine | 1 << c]) for c in range(9)]
        rest: int
        theirs: int
        rest = theirs = 511 & ~mine
        while True:         # all opponent squares
            used: int = mine | theirs
            twos[mine << 9 | used] = sum(bit for bit, third in pairs
                                         if not used & bit and third & ~used)
            if not theirs:
                break
            theirs = (theirs - 1) & rest
    return twos


def _build_moves() -> list[tuple[tuple[int, int, bool], ...]]:
    # MOVES[mine << 9 | used]: (cell, score, closes) per free square. Score counts wins and
    # twos; closes means the board is won or filled.
    twos: list[int] = _build_twos()
    moves: list[tuple[tuple[int, int, bool], ...]] = [()] * (512 * 512)
    shared: dict[tuple[int, int, bool], tuple[int, int, bool]] = {}
    for mine in range(512):
        rest: int
        theirs: int
        rest = theirs = 511 & ~mine
        while True:
            used: int = mine | theirs
            index: int = mine << 9 | used
            entries: list[tuple[int, int, bool]] = []
            for c in BITS[511 & ~used]:
                won: int = COMPLETES[mine] >> c & 1
                score: int = 200 * won + 40 * (twos[index] >> c & 1)
                move = (c, score, bool(won) or used | 1 << c == 511)
                entries.append(shared.setdefault(move, move))
            moves[index] = tuple(entries)
            if not theirs:
                break
            theirs = (theirs - 1) & rest
    return moves


MOVES: list[tuple[tuple[int, int, bool], ...]] = []    # filled below if there is no C library
# all squares of a set of boards
SQUARES: tuple[int, ...] = tuple(sum(FULL << 9 * b for b in BITS[m]) for m in range(512))
# shared entry tuples, to save memory
ENTRIES: tuple[tuple[tuple[Entry, ...], ...], ...] = tuple(tuple(tuple((low, high, move) for move in (*range(81), -1))
                      for high in (0, 1, -1)) for low in (0, 1, -1))

table: dict[int, Entry] = {}                  # position -> (low, high, move)
nodes: int = 0
expanded: int = 0           # C solver only, for the score
probes: int = 0
deadline: float = float("inf")     # search() gives up after this time
pause_at: float = float("inf")     # next rest time (inf = never)


class OutOfTime(Exception):
    pass


def check_in() -> None:
    # Stops at the deadline, or rests when throttled.
    global pause_at
    now: float = perf_counter()
    if now > deadline:
        raise OutOfTime
    if now >= pause_at:
        sleep(REST_SECONDS)
        pause_at = perf_counter() + WORK_SECONDS


SHIFT: tuple[int, ...] = tuple(move // 9 * 9 for move in range(81))
BOARD_MASK: tuple[int, ...] = tuple(FULL << s for s in SHIFT)
killers: list[int] = [-1] * 10           # last cutoff move per target
# target's key bits; -1 (any) is last
TARGET_KEY: tuple[int, ...] = tuple((t + 1) << 162 for t in (*range(9), -1))


def playable_empties(game: Game) -> int:
    # Empty squares on open boards.
    x, o = game.marks
    closed: int = game.closed
    total: int = 0
    for b in range(9):
        if not closed >> b & 1:
            total += 9 - (x[b] | o[b]).bit_count()
    return total


def pack(game: Game) -> State:
    # Game -> search() arguments:
    # (mine, theirs, my_dead, their_dead, my_won, their_won, closed, target).
    p: int = game.player
    mine: int
    theirs: int
    mine = theirs = 0
    for b in range(9):
        my_marks: int
        their_marks: int
        my_marks, their_marks = game.marks[p][b], game.marks[1 - p][b]
        if game.closed >> b & 1:    # winner encoding, see top
            i_won: int
            they_won: int
            i_won, they_won = game.won[p] >> b & 1, game.won[1 - p] >> b & 1
            my_marks = 0 if they_won else FULL
            their_marks = 0 if i_won else FULL
        mine |= my_marks << 9 * b
        theirs |= their_marks << 9 * b
    dead: list[int] = [0, 0]
    for player in (p, 1 - p):
        for b in range(9):
            if game.closed >> b & 1:
                lost: bool = not game.won[player] >> b & 1
            else:       # every line is blocked
                lost = not WINS[FULL & ~game.marks[1 - player][b]]
            dead[player] |= lost << b
    return (mine, theirs, dead[p], dead[1 - p], game.won[p], game.won[1 - p], game.closed,
            -1 if game.target is None else game.target)


def make_key(mine: int, theirs: int, my_dead: int, their_dead: int, my_won: int, their_won: int, closed: int, target: int) -> int:
    # Key, up to 166 bits. Won boards show in the squares; on dead boards only occupancy matters.
    for b in BITS[my_dead & their_dead & ~closed]:
        taken: int = (mine | theirs) & FULL << 9 * b
        mine |= taken
        theirs |= taken
    return mine | theirs << 81 | (target + 1) << 162


# Negamax: 1, 0 or -1 for `mine` within alpha..beta.
# Draw checks, table lookup, score moves, try them.
def search(mine: int, theirs: int, my_dead: int, their_dead: int, my_won: int, their_won: int, closed: int, target: int, alpha: int, beta: int,
           # defaults are locals: faster
           wins: tuple[bool, ...] = WINS, full: int = FULL, bits: tuple[tuple[int, ...], ...] = BITS, completes: tuple[int, ...] = COMPLETES,
           cells_of: tuple[int, ...] = CELL_OF, get: Callable[[int], Entry | None] = table.get,
           board_bit: tuple[int, ...] = BOARD_BIT, move_bit: tuple[int, ...] = MOVE_BIT, mobility: tuple[int, ...] = MOBILITY,
           moves_of: list[tuple[tuple[int, int, bool], ...]] = MOVES, entries: tuple[tuple[tuple[Entry, ...], ...], ...] = ENTRIES,
           shift_of: tuple[int, ...] = SHIFT, board_mask: tuple[int, ...] = BOARD_MASK,
           tt: dict[int, Entry] = table, killer: list[int] = killers,
           target_key: tuple[int, ...] = TARGET_KEY, squares: tuple[int, ...] = SQUARES) -> int:
    # Alpha-beta; assumes no winner yet.
    global nodes
    nodes += 1
    if not nodes & 1023:    # now and then
        check_in()
    if closed == full:
        return 0

    # Neither side able to win is an early draw.
    if not wins[full & ~my_dead]:
        if alpha >= 0 or not wins[full & ~their_dead]:
            return 0
    elif beta <= 0 and not wins[full & ~their_dead]:
        return 0

    # make_key() inlined for speed
    taken: int = mine | theirs
    k_mine: int
    k_theirs: int
    k_mine, k_theirs = mine, theirs
    useless: int = my_dead & their_dead & ~closed
    if useless:
        filled: int = taken & squares[useless]
        k_mine |= filled
        k_theirs |= filled
    key: int = k_mine | k_theirs << 81 | target_key[target]
    entry: Entry | None = get(key)
    if entry:
        low: int
        high: int
        first: int
        low, high, first = entry
        if low >= beta or low == high:
            return low
        if high <= alpha:
            return high
    else:
        low, high, first = -1, 1, -1

    # Where can the opponent win next move?
    their_finishing: int = completes[their_won]
    threats: int = 0             # the squares that would do it
    for b in bits[their_finishing & ~closed]:
        shift: int = 9 * b
        threats |= (completes[theirs >> shift & full] << shift) & ~taken

    # Order moves best first, dropping those that lose at once.
    finishing: int = completes[my_won]
    last: int = killer[target + 1]
    scored: list[int] = []
    for b in (bits[full & ~closed] if target < 0 else (target,)):
        shift = 9 * b
        m: int = mine >> shift & full
        used: int = m | theirs >> shift & full
        if finishing >> b & 1:
            wins_board: int = completes[m] & ~used
            if wins_board:
                tt[key] = entries[1][1][shift + bits[wins_board][0]]
                return 1        # wins the whole game right now
        for c, score, closes in moves_of[m << 9 | used]:
            move: int = shift + c
            shut: int = closed | board_bit[move] if closes else closed
            if shut >> c & 1:   # opponent may play anywhere
                if threats:
                    left: int = threats & ~move_bit[move]
                    if closes:
                        left &= ~board_mask[move]
                    if left:
                        continue
                score -= 200
            elif b == c:
                if threats and threats >> shift & full & ~(1 << c):
                    continue
                score += mobility[taken >> shift & full] + 10
            else:
                if threats and threats >> 9 * c & full:
                    continue
                # fewer replies is better
                score += mobility[taken >> 9 * c & full]
            if move == last:
                score += 10     # caused a cutoff nearby
            if move == first:
                score += 10_000     # last best move first
            # one int sorts faster than a pair
            scored.append(score << 7 | move)
    if not scored:              # every move loses
        tt[key] = entries[-1][-1][-1]
        return -1
    scored.sort(reverse=True)

    a: int = low if low > alpha else alpha
    best: int
    best_move: int
    best, best_move = -2, -1
    # Copies, so nothing to undo.
    for packed in scored:
        move = packed & 127
        c: int = cells_of[move]
        shift = shift_of[move]
        new_mine: int = mine | move_bit[move]
        new_theirs: int
        new_won: int
        new_closed: int
        new_theirs, new_won, new_closed = theirs, my_won, closed
        new_dead: int
        new_their_dead: int
        new_dead, new_their_dead = my_dead, their_dead
        m = new_mine >> shift & full
        if wins[m]:
            new_won |= board_bit[move]
            new_closed |= board_bit[move]
            new_their_dead |= board_bit[move]
            new_mine |= board_mask[move]         # all mine
            new_theirs &= ~board_mask[move]
        elif m | theirs >> shift & full == full:
            new_closed |= board_bit[move]
            new_dead |= board_bit[move]
            new_their_dead |= board_bit[move]
            new_mine |= board_mask[move]         # drawn: set for both
            new_theirs |= board_mask[move]
        elif not wins[full & ~m]:
            new_their_dead |= board_bit[move]    # no line possible here
        value: int
        if wins[full & ~new_dead] or wins[full & ~new_their_dead]:
            value = -search(new_theirs, new_mine, new_their_dead, new_dead, their_won, new_won, new_closed,
                            -1 if new_closed >> c & 1 else c, -beta, -a)
        else:
            value = 0       # nobody can win
        if value > best:
            best, best_move = value, move
            if value > a:
                a = value
                if a >= beta:
                    killer[target + 1] = move
                    break

    # Store a bound or the exact value.
    if best >= beta:
        low = best
    elif best <= alpha or best <= low:
        high = best
    else:
        low = high = best
    if len(tt) >= MAX_TABLE:    # full: drop every other entry
        for old in list(islice(tt, 0, None, 2)):
            del tt[old]
    tt[key] = entries[low][high][best_move]
    return best


# 8 rotations/mirrors of a 3x3 grid (square i -> PERM[i]). Boards and cells must turn
# together, since the cell picks the next board.
SYMMETRIES: tuple[tuple[int, ...], ...] = tuple(
    tuple(3 * y2 + x2 for y in range(3) for x in range(3) for x2, y2 in [turn(x, y)])
    for turn in (lambda x, y: (x, y), lambda x, y: (2 - y, x), lambda x, y: (2 - x, 2 - y),
                 lambda x, y: (y, 2 - x), lambda x, y: (2 - x, y), lambda x, y: (x, 2 - y),
                 lambda x, y: (y, x), lambda x, y: (2 - y, 2 - x)))
# IMAGES[s][mask]: mask after symmetry s
IMAGES: tuple[tuple[int, ...], ...] = tuple(
    tuple(sum(1 << perm[i] for i in BITS[m]) for m in range(512)) for perm in SYMMETRIES)
EARLY_MOVES: int = 3    # cull copies for first 3 moves only


def moves_played(game: Game) -> int:
    # From the board, as imports have no history. Any closed board means late.
    if game.closed:
        return 81
    return sum(len(BITS[m]) for player in game.marks for m in player)


def unique_moves(game: Game) -> list[Move]:
    # One move per mirrored set, using symmetries the position already has.
    same: list[tuple[int, ...]] = []
    for perm, image in zip(SYMMETRIES, IMAGES):
        if ((game.target is None or perm[game.target] == game.target)
                and all(marks[perm[b]] == image[marks[b]] for marks in game.marks for b in range(9))):
            same.append(perm)
    moves: list[Move] = []
    covered: set[Move] = set()
    for b in range(9):
        for c in range(9):
            if game.is_legal(b, c) and (b, c) not in covered:
                moves.append((b, c))
                covered.update((perm[b], perm[c]) for perm in same)
    return moves


def value(game: Game, alpha: int, beta: int) -> int:
    # search(), skipping early copies.
    if moves_played(game) >= EARLY_MOVES:
        return search(*pack(game), alpha, beta)
    best: int = -1
    for move in unique_moves(game):
        game.play(*move)
        try:    # undo even if stopped
            best = max(best, -value(game, -beta, -max(alpha, best)))
        finally:
            game.undo()
        if best >= beta:
            break
    return best


def solve(game: Game, max_empties: int = MAX_EMPTIES, seconds: float = float("inf"),
          throttle: bool = False) -> tuple[int, Move] | None:
    # None if over, too early, or not solved in `seconds`.
    global deadline, pause_at
    if game.over or playable_empties(game) > max_empties:
        return None
    deadline = perf_counter() + seconds
    pause_at = perf_counter() + WORK_SECONDS if throttle else float("inf")
    try:
        return solve_now(game)
    except OutOfTime:
        return None
    finally:
        deadline = pause_at = float("inf")


def reaches(game: Game, goal: int, seconds: float = float("inf"), throttle: bool = False) -> bool | None:
    # Can the mover reach `goal` (1 win, 0 draw)? None if over or out of time.
    global deadline, pause_at
    if game.over:
        return None
    killers[:] = [-1] * 10
    deadline = perf_counter() + seconds
    pause_at = perf_counter() + WORK_SECONDS if throttle else float("inf")
    try:
        return value(game, goal - 1, goal) >= goal
    except OutOfTime:
        return None
    finally:
        deadline = pause_at = float("inf")


def solve_now(game: Game) -> "tuple[int, tuple[int, int]]":
    # No limits.
    if game.over:
        raise ValueError("the game is already over")
    killers[:] = [-1] * 10      # keeps timings independent
    if moves_played(game) < EARLY_MOVES:
        moves: list[Move] = unique_moves(game)
        for goal in (1, 0):
            for early in moves:
                game.play(*early)
                try:
                    reached: bool = -value(game, -goal, 1 - goal) >= goal
                finally:
                    game.undo()
                if reached:
                    return goal, early
        return -1, moves[0]
    state: State = pack(game)
    key: int = make_key(*state)
    # No reference cycles, so skip garbage collection.
    collecting: bool = gc.isenabled()
    gc.disable()
    try:
        return _solve_late(game, state, key)
    finally:
        if collecting:
            gc.enable()


def _solve_late(game: Game, state: State, key: int) -> tuple[int, Move]:
    # Past the opening: asking "can I win?" then "can I draw?" beats one search.
    for goal in (1, 0):
        if search(*state, goal - 1, goal) >= goal:
            move: int = table.get(key, (0, 0, -1))[2]    # the move search() settled on
            if move >= 0:
                return goal, divmod(move, 9)
            break       # nobody can win: no move stored
    else:
        goal: int = -1       # every move loses
    return goal, next((b, c) for b in range(9) for c in range(9) if game.is_legal(b, c))


def position_key(game: Game) -> PositionKey:
    return pack(game) + (game.player, game.winner, game.over)


def notation(move: Move) -> str:
    # (board, cell) -> two digits, 1-9.
    board: int
    cell: int
    board, cell = move
    return f"{board + 1}{cell + 1}"


def encode(game: Game, moves: list[Move]) -> str:
    # Compact notation: one digit per move, plus the board when free to choose.
    digits: str
    played: int
    digits, played = "", 0
    for move in moves:
        digits += notation(move) if game.target is None else notation(move)[1]
        game.play(*move)
        played += 1
    for _ in range(played):
        game.undo()
    return digits


# use the C search if built (build_solver.py)
import sys
from os.path import abspath, dirname, join
sys.path.append(join(dirname(abspath(__file__)), "..", "run"))   # build_solver
import build_solver
shared: tuple[Callable, Callable, Callable, Callable] | None = None     # for threads, set by build_solver
team: tuple[Callable, Callable] | None = None       # (join, size), if built with team_search
fast_shorten: Callable[..., tuple[list[Move] | None, bool]] | None = None   # C shorten, set by build_solver
fast_progress: Callable[[], tuple[float, int]] | None = None            # C progress, set by build_solver
fast_candidates: Callable[..., list] | None = None      # for hardPos.py
fast_lookahead: Callable[..., int] | None = None       # for rate_moves.py
fast_lookwindow: Callable[..., int] | None = None   # exact only inside a window
fast_think: "Callable | None" = None      # computer player: rate_moves.best_move()
think_value: int = 0      # last fast_think() rating
build_solver.install(sys.modules[__name__])
if shared is None:      # only the Python search() needs these, and they take a while
    MOVES.extend(_build_moves())


# ---- Multi-core solving ----
# Cores try different replies: threads sharing a table with the C library, else processes.
import copy
import multiprocessing
import os
import queue
import signal
import threading
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from collections.abc import Callable
from multiprocessing.pool import Pool
from multiprocessing.sharedctypes import Synchronized
from typing import Any
sg: Any = sys.modules[__name__]      # code below calls the solver sg

_ready: "Synchronized"  # set by _get_pool()

DEFAULT_CORES: int = os.cpu_count() or 1     # every thread this computer has
SINGLE_CORE_EMPTIES: int = 24    # too quick to split

_pool: Pool | None = None
_pool_cores: int = 0


def _start_worker(table_size: int, warm_up: Callable[[], None] | None, ready: "Synchronized") -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # main handles Ctrl+C
    sg.MAX_TABLE = table_size                     # split memory between cores
    if warm_up:
        warm_up()
    with ready.get_lock():
        ready.value += 1


def _work(move: Move, position: Game, goal: int) -> tuple[Move, int, int]:
    # Worker: can `position`'s mover reach the goal?
    sg.nodes = 0
    value: int = sg.value(position, goal - 1, goal)
    return move, value, sg.nodes


def shutdown() -> None:
    # Kill workers and their searches.
    global _pool
    if sg.shared:
        sg.shared[3]()          # forget the shared table
    if _pool:
        _pool.terminate()
        _pool.join()
        _pool = None


def _get_pool(cores: int, warm_up: Callable[[], None] | None = None) -> Pool:
    global _pool, _pool_cores, _ready
    if _pool is None or _pool_cores != cores:
        shutdown()
        _ready = multiprocessing.Value("i", 0)     # workers ready
        _pool = multiprocessing.Pool(cores, _start_worker,
                                     (sg.MAX_TABLE // cores, warm_up, _ready))
        _pool_cores = cores
    return _pool


def prepare(cores: int, warm_up: Callable[[], None]) -> None:
    # Start workers and wait for warm_up().
    if sg.shared:
        return          # threads need none
    _get_pool(cores, warm_up)
    while _ready.value < cores:
        time.sleep(0.01)


def _ordered(game: Game) -> list[Move]:
    # Legal moves, likely best first.
    me: int = game.player
    scored: list[tuple[int, Move]] = []
    for board in range(9):
        for cell in range(9):
            if not game.is_legal(board, cell):
                continue
            mine: int = game.marks[me][board]
            score: int = 0
            if WINS[mine | 1 << cell]:
                score += 200
                if WINS[game.won[me] | 1 << board]:
                    score += 10_000
            game.play(board, cell)
            if not game.over:
                if game.target is None:
                    score -= 200
                else:
                    taken: int = game.marks[0][game.target] | game.marks[1][game.target]
                    score -= 10 * (9 - bin(taken).count("1"))
                    theirs: int = game.marks[1 - me][game.target]
                    if (sg.COMPLETES[theirs] & ~taken and WINS[game.won[1 - me] | 1 << game.target]):
                        score -= 10_000     # they can win the game at once
            game.undo()
            scored.append((score, (board, cell)))
    scored.sort(key=lambda item: -item[0])
    return [move for _, move in scored]


def solve_parallel(game: Game, cores: int = DEFAULT_CORES) -> tuple[int, Move]:
    # Same format as solve_now.
    if game.over:
        raise ValueError("the game is already over")
    if cores <= 1 or sg.playable_empties(game) <= SINGLE_CORE_EMPTIES:
        return sg.solve_now(game)

    if sg.shared:
        sg.shared[0]()
    me: int = game.player
    for board, cell in (moves := _ordered(game)):
        if WINS[game.marks[me][board] | 1 << cell] and WINS[game.won[me] | 1 << board]:
            return 1, (board, cell)
    if sg.moves_played(game) < sg.EARLY_MOVES:
        kept: list[Move] = sg.unique_moves(game)    # skip rotated and mirrored copies
        moves = [move for move in moves if move in kept]

    if sg.shared:
        set_shared = getattr(sg, "set_shared", None)    # bigger small table while threads share it
        if set_shared:
            set_shared(1)
        try:
            for goal in (1, 0):     # win first, then draw
                found: Move | None
                if sg.team and sg.moves_played(game) >= sg.EARLY_MOVES:
                    found = _together(game, goal, cores)
                else:
                    found = _split(game, moves, goal, cores)
                if found:
                    return goal, found
            return -1, moves[0]
        finally:
            if set_shared:
                set_shared(0)

    for goal in (1, 0):     # win first, then draw
        for move in moves:
            game.play(*move)
            try:
                reached: bool = goal == 0 if game.over else _every_reply(game, goal, cores)
            finally:
                game.undo()
            if reached:
                return goal, move
    return -1, moves[0]


def _together(game: Game, goal: int, cores: int) -> Move | None:
    # Every core searches the position itself, leaving moves another core is on for later
    # (ABDADA). They share the table, and the first to finish answers for all.
    assert sg.shared and sg.team
    abort = sg.shared[2]
    join, size = sg.team
    stop = threading.Event()
    size(cores)
    try:
        with ThreadPoolExecutor(cores) as threads:
            running: set[Future] = {threads.submit(join, game, goal, stop) for _ in range(cores)}
            answer: tuple[int, int] | None = None
            try:
                while running:
                    sg.check_in()       # lets solve mode stop on q
                    done, running = wait(running, timeout=0.1, return_when=FIRST_COMPLETED)
                    for future in done:
                        value, move, count = future.result()
                        sg.nodes += count
                        if value != -2 and answer is None:      # -2: stopped
                            answer = value, move
                            stop.set()
                            abort(1)
            finally:
                stop.set()
                abort(1)
                wait(running)
                abort(0)
    finally:
        size(0)
    assert answer
    value, move = answer
    return divmod(move, 9) if value >= goal else None


class _Line:
    # One of our moves while it is being checked: the position after it and the replies left.
    def __init__(self, move: Move, after: Game, replies: list[Game]) -> None:
        self.move, self.after = move, after
        self.waiting: list[Game] = replies
        self.left: int = len(replies)
        self.stops: list[threading.Event] = []
        self.whole: bool = False        # a core has taken it whole


def _split(game: Game, moves: list[Move], goal: int, cores: int) -> Move | None:
    # A move that reaches the goal, or None. C library only.
    # Half the cores share the replies of the likeliest move, which all need answering if it
    # works. The others each take a later move whole, which wastes nothing when none work.
    assert sg.shared
    _, work, abort, _ = sg.shared
    lines: list[_Line] = []
    for move in moves:
        game.play(*move)
        try:
            if game.over:
                if goal == 0 or game.winner is not None:
                    return move
                continue
            replies: list[Game] = []
            for reply in _ordered(game):
                game.play(*reply)
                lost: bool = game.winner is not None or (game.over and goal > 0)
                if not lost and not game.over:
                    replies.append(copy.deepcopy(game))
                game.undo()
                if lost:
                    break
            else:
                if not replies:
                    return move
                lines.append(_Line(move, copy.deepcopy(game), replies))
        finally:
            game.undo()

    running: dict[Future, tuple[_Line, bool, threading.Event]] = {}    # line, whole?, stop
    share: int = cores - cores // 2
    with ThreadPoolExecutor(cores) as threads:
        def submit(line: _Line, position: Game, whole: bool) -> None:
            stop = threading.Event()
            line.stops.append(stop)
            running[threads.submit(work, position, 1 - goal if whole else goal, stop)] = line, whole, stop

        def start() -> bool:
            lead: _Line = lines[0]
            on_lead: int = sum(line is lead and not whole and not stop.is_set()
                               for line, whole, stop in running.values())
            if lead.waiting and on_lead < share:
                submit(lead, lead.waiting.pop(0), False)
                return True
            for line in lines[1:] + lines[:1]:
                if not line.whole and line.left == len(line.waiting):   # untouched
                    line.whole = True
                    submit(line, line.after, True)
                    return True
            for line in lines:
                if line.waiting:
                    submit(line, line.waiting.pop(0), False)
                    return True
            return False

        def drop(line: _Line) -> None:
            for stop in line.stops:
                stop.set()

        try:
            while lines:
                sg.check_in()       # lets solve mode stop on q
                while len(running) < cores and start():
                    pass
                done, _ = wait(running, timeout=0.1, return_when=FIRST_COMPLETED)
                for future in done:
                    line, whole, stop = running.pop(future)
                    value, count = future.result()
                    sg.nodes += count
                    if stop.is_set() or line not in lines:
                        continue            # abandoned: its result means nothing
                    if value >= 1 - goal if whole else value < goal:
                        lines.remove(line)
                        drop(line)
                        continue
                    line.left -= 1
                    if whole or not line.left:
                        return line.move
        finally:
            for line in lines:
                drop(line)
            abort(1)            # stop unneeded searches
            wait(running)
            abort(0)
    return None


def _every_reply(game: Game, goal: int, cores: int) -> bool:
    # Can we reach the goal against every reply? Cores share them.
    jobs: list[tuple[Move, Game]] = []
    for reply in _ordered(game):
        game.play(*reply)
        try:
            if game.winner is not None or (game.over and goal > 0):
                return False        # this reply refutes it
            if not game.over:
                jobs.append((reply, copy.deepcopy(game)))
        finally:
            game.undo()

    results: queue.Queue[tuple[Move, int, int] | BaseException] = queue.Queue()
    running: int = 0
    try:
        pool: Pool = _get_pool(cores)
        while jobs or running:
            sg.check_in()       # lets solve mode stop on q
            while jobs and running < cores:
                move: Move
                position: Game
                move, position = jobs.pop(0)
                pool.apply_async(_work, (move, position, goal),
                                 callback=results.put, error_callback=results.put)
                running += 1
            try:
                answer: tuple[Move, int, int] | BaseException = results.get(timeout=0.1)  # short waits keep Ctrl+C working
            except queue.Empty:
                continue
            if isinstance(answer, BaseException):
                raise answer
            value: int
            count: int
            _, value, count = answer
            running -= 1
            sg.nodes += count
            if value < goal:        # one refutation is enough
                if running:         # the rest is wasted work
                    shutdown()
                return False
    except BaseException:
        shutdown()
        raise
    return True
