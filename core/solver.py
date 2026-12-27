# Exact solver for Ultimate Tic-Tac-Toe, using the rules in game.py. Pure Python.
#
# solve(game) returns (result, best_move) for the player to move:
# result is 1 (win), 0 (draw) or -1 (loss), best_move is (board, cell).
# It returns None if the game is over or has more than max_empties playable squares.
#
# For speed, the search packs all 81 squares of one player into a single integer
# (square = board * 9 + cell). The search never reads the squares of a closed board,
# so they record who closed it: all nine set for the winner and clear for the other
# player, or all nine set for both players if it was drawn.
# It also tracks "dead" boards: ones a player can no longer win.
import gc
from itertools import islice
from time import perf_counter, sleep
from game import WINS, FULL
from collections.abc import Callable
from game import Game, Move

Entry = tuple[int, int, int]  # (lowest possible, highest possible, best move)
State = tuple[int, int, int, int, int, int, int, int]  # the arguments of search()
PositionKey = tuple[int | None, ...]

MAX_EMPTIES: int = 40            # limit for the automatic hint in the GUI
WORK_SECONDS: float = 0.05        # when throttled, search this long,
REST_SECONDS: float = 0.15        # then sleep this long (about a quarter of one core)
MAX_TABLE: int = 3_000_000       # remembered positions before the table is emptied
COMPLETES: tuple[int, ...] = tuple(sum(1 << c for c in range(9) if not m >> c & 1 and WINS[m | 1 << c])
                  for m in range(512))  # squares that would finish a line
BITS: tuple[tuple[int, ...], ...] = tuple(tuple(c for c in range(9) if m >> c & 1) for m in range(512))
CELL_OF: tuple[int, ...] = tuple(move % 9 for move in range(81))
BOARD_BIT: tuple[int, ...] = tuple(1 << move // 9 for move in range(81))
MOVE_BIT: tuple[int, ...] = tuple(1 << move for move in range(81))
MOBILITY: tuple[int, ...] = tuple(-10 * (9 - len(BITS[m])) for m in range(512))  # fewer replies score higher


def _build_twos() -> list[int]:
    # TWOS[mine << 9 | used]: cells that would give `mine` two in a row
    # with the third square free. `used` always includes `mine`.
    twos: list[int] = [0] * (512 * 512)
    for mine in range(512):
        pairs: list[tuple[int, int]] = [(1 << c, COMPLETES[mine | 1 << c]) for c in range(9)]
        rest: int
        theirs: int
        rest = theirs = 511 & ~mine
        while True:         # every way the opponent can hold the other squares
            used: int = mine | theirs
            twos[mine << 9 | used] = sum(bit for bit, third in pairs
                                         if not used & bit and third & ~used)
            if not theirs:
                break
            theirs = (theirs - 1) & rest
    return twos


TWOS: list[int] = _build_twos()


def _build_moves() -> list[tuple[tuple[int, int, bool], ...]]:
    # MOVES[mine << 9 | used]: for each free square (cell, score, closes), where
    # score counts winning the board and making two in a row, and closes says
    # the move wins or fills the board. `used` always includes `mine`.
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
                score: int = 200 * won + 40 * (TWOS[index] >> c & 1)
                move = (c, score, bool(won) or used | 1 << c == 511)
                entries.append(shared.setdefault(move, move))
            moves[index] = tuple(entries)
            if not theirs:
                break
            theirs = (theirs - 1) & rest
    return moves


MOVES: list[tuple[tuple[int, int, bool], ...]] = _build_moves()
# every square of the boards in a 9-bit set
SQUARES: tuple[int, ...] = tuple(sum(FULL << 9 * b for b in BITS[m]) for m in range(512))
# one shared tuple for each possible table entry, so entries take no extra memory
ENTRIES: tuple[tuple[tuple[Entry, ...], ...], ...] = tuple(tuple(tuple((low, high, move) for move in (*range(81), -1))
                      for high in (0, 1, -1)) for low in (0, 1, -1))

table: dict[int, Entry] = {}                  # position -> (lowest possible, highest possible, best move)
nodes: int = 0
expanded: int = 0           # counted by the C solver only, for the score
probes: int = 0
deadline: float = float("inf")     # search() gives up after this time
pause_at: float = float("inf")     # search() next rests at this time (inf = never)


class OutOfTime(Exception):
    pass


def check_in() -> None:
    # Called by search() now and then, to stop at the deadline or rest when throttled.
    global pause_at
    now: float = perf_counter()
    if now > deadline:
        raise OutOfTime
    if now >= pause_at:
        sleep(REST_SECONDS)
        pause_at = perf_counter() + WORK_SECONDS


SHIFT: tuple[int, ...] = tuple(move // 9 * 9 for move in range(81))
BOARD_MASK: tuple[int, ...] = tuple(FULL << s for s in SHIFT)
killers: list[int] = [-1] * 10           # per target board: the last move that caused a cutoff
# the target's part of a table key; target -1 (any board) reads the last item
TARGET_KEY: tuple[int, ...] = tuple((t + 1) << 162 for t in (*range(9), -1))


def playable_empties(game: Game) -> int:
    # Empty squares on boards that are still open.
    return sum(9 - bin(game.marks[0][b] | game.marks[1][b]).count("1")
               for b in range(9) if not game.closed >> b & 1)


def pack(game: Game) -> State:
    # Turn a Game into the arguments of search():
    # (mine, theirs, my_dead, their_dead, my_won, their_won, closed, target).
    p: int = game.player
    mine: int
    theirs: int
    mine = theirs = 0
    for b in range(9):
        my_marks: int
        their_marks: int
        my_marks, their_marks = game.marks[p][b], game.marks[1 - p][b]
        if game.closed >> b & 1:    # record who closed it (see the top of the file)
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
            else:       # every line on this board already has an opposing mark
                lost = not WINS[FULL & ~game.marks[1 - player][b]]
            dead[player] |= lost << b
    return (mine, theirs, dead[p], dead[1 - p], game.won[p], game.won[1 - p], game.closed,
            -1 if game.target is None else game.target)


def make_key(mine: int, theirs: int, my_dead: int, their_dead: int, my_won: int, their_won: int, closed: int, target: int) -> int:
    # The table key, at most 166 bits: 81 per player and 4 for the target.
    # Who won which board is already in the squares. On an open board nobody can
    # win, only which squares are taken still matters, not who took them.
    for b in BITS[my_dead & their_dead & ~closed]:
        taken: int = (mine | theirs) & FULL << 9 * b
        mine |= taken
        theirs |= taken
    return mine | theirs << 81 | (target + 1) << 162


# Returns 1 (win), 0 (draw) or -1 (loss) for the side to move (`mine`),
# within the window alpha..beta. Negamax: a child's value is negated.
# Order of work: draw checks, table lookup, score the moves, try them.
def search(mine: int, theirs: int, my_dead: int, their_dead: int, my_won: int, their_won: int, closed: int, target: int, alpha: int, beta: int,
           # default arguments are local variables, which Python reads faster
           wins: tuple[bool, ...] = WINS, full: int = FULL, bits: tuple[tuple[int, ...], ...] = BITS, completes: tuple[int, ...] = COMPLETES,
           cells_of: tuple[int, ...] = CELL_OF, get: Callable[[int], Entry | None] = table.get,
           board_bit: tuple[int, ...] = BOARD_BIT, move_bit: tuple[int, ...] = MOVE_BIT, mobility: tuple[int, ...] = MOBILITY,
           moves_of: list[tuple[tuple[int, int, bool], ...]] = MOVES, entries: tuple[tuple[tuple[Entry, ...], ...], ...] = ENTRIES,
           shift_of: tuple[int, ...] = SHIFT, board_mask: tuple[int, ...] = BOARD_MASK,
           tt: dict[int, Entry] = table, killer: list[int] = killers,
           target_key: tuple[int, ...] = TARGET_KEY, squares: tuple[int, ...] = SQUARES) -> int:
    # Negamax with alpha-beta pruning. Only for positions where nobody has won.
    global nodes
    nodes += 1
    if not nodes & 1023:    # now and then
        check_in()
    if closed == full:
        return 0

    # Can each side still get three boards in a row? This settles many positions early.
    if not wins[full & ~my_dead]:
        if alpha >= 0 or not wins[full & ~their_dead]:
            return 0
    elif beta <= 0 and not wins[full & ~their_dead]:
        return 0

    # same as make_key(), written out here because function calls are slow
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

    # Where could the opponent win the whole game with their next move?
    their_finishing: int = completes[their_won]
    threats: int = 0             # the squares that would do it
    for b in bits[their_finishing & ~closed]:
        shift: int = 9 * b
        threats |= (completes[theirs >> shift & full] << shift) & ~taken

    # Score each move so the most promising are searched first. Moves that let
    # the opponent win at once are left out.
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
                # fewer replies for the opponent is better
                score += mobility[taken >> 9 * c & full]
            if move == last:
                score += 10     # ended a search early in a similar spot
            if move == first:
                score += 10_000     # try the best move found last time first
            # score and move in one number, which sorts faster than a pair
            scored.append(score << 7 | move)
    if not scored:              # every move loses
        tt[key] = entries[-1][-1][-1]
        return -1
    scored.sort(reverse=True)

    a: int = low if low > alpha else alpha
    best: int
    best_move: int
    best, best_move = -2, -1
    # Make each move on copies of the numbers, so there is nothing to undo.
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
            new_their_dead |= board_bit[move]    # they can't make a line here any more
        value: int
        if wins[full & ~new_dead] or wins[full & ~new_their_dead]:
            value = -search(new_theirs, new_mine, new_their_dead, new_dead, their_won, new_won, new_closed,
                            -1 if new_closed >> c & 1 else c, -beta, -a)
        else:
            value = 0       # neither side can get three boards in a row
        if value > best:
            best, best_move = value, move
            if value > a:
                a = value
                if a >= beta:
                    killer[target + 1] = move
                    break

    # Store what was learned: a lower bound, an upper bound or the exact value.
    if best >= beta:
        low = best
    elif best <= alpha or best <= low:
        high = best
    else:
        low = high = best
    if len(tt) >= MAX_TABLE:    # full: forget every other entry, keeping the rest
        for old in list(islice(tt, 0, None, 2)):
            del tt[old]
    tt[key] = entries[low][high][best_move]
    return best


# The 8 ways to rotate or mirror a 3x3 grid, as "square i moves to PERM[i]".
# A symmetry must turn the boards and the squares inside them the same way,
# because a square's number says which board is played next.
SYMMETRIES: tuple[tuple[int, ...], ...] = tuple(
    tuple(3 * y2 + x2 for y in range(3) for x in range(3) for x2, y2 in [turn(x, y)])
    for turn in (lambda x, y: (x, y), lambda x, y: (2 - y, x), lambda x, y: (2 - x, 2 - y),
                 lambda x, y: (y, 2 - x), lambda x, y: (2 - x, y), lambda x, y: (x, 2 - y),
                 lambda x, y: (y, x), lambda x, y: (2 - y, 2 - x)))
# IMAGES[s][mask] is a 9-bit mask after symmetry s
IMAGES: tuple[tuple[int, ...], ...] = tuple(
    tuple(sum(1 << perm[i] for i in BITS[m]) for m in range(512)) for perm in SYMMETRIES)
EARLY_MOVES: int = 3    # copies are only culled while choosing the first 3 moves of a game


def moves_played(game: Game) -> int:
    # Counted from the board, as an imported game has no history. A board
    # can't close in the first few moves, so any closed board means "late".
    if game.closed:
        return 81
    return sum(len(BITS[m]) for player in game.marks for m in player)


def unique_moves(game: Game) -> list[Move]:
    # The legal moves, keeping one from each set of rotated or mirrored copies.
    # Only symmetries that leave the current position unchanged count.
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
    # Like search(), for an unfinished game, but skips copies in the first moves.
    if moves_played(game) >= EARLY_MOVES:
        return search(*pack(game), alpha, beta)
    best: int = -1
    for move in unique_moves(game):
        game.play(*move)
        try:    # undo even if the search is stopped part way
            best = max(best, -value(game, -beta, -max(alpha, best)))
        finally:
            game.undo()
        if best >= beta:
            break
    return best


def solve(game: Game, max_empties: int = MAX_EMPTIES, seconds: float = float("inf"),
          throttle: bool = False) -> tuple[int, Move] | None:
    # Like solve_now, but returns None if the game is over, it is too early,
    # or no answer is found within `seconds`.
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
    # One half of solve(): can the player to move get at least `goal` (1 a win,
    # 0 a draw)? None if the game is over or no answer is found within `seconds`.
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
    # Solve any unfinished game, however long that takes.
    if game.over:
        raise ValueError("the game is already over")
    killers[:] = [-1] * 10      # so earlier solves do not change the timing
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
    # The search makes no reference cycles, so Python's garbage collector would
    # only waste time checking its many short-lived lists.
    collecting: bool = gc.isenabled()
    gc.disable()
    try:
        return _solve_late(game, state, key)
    finally:
        if collecting:
            gc.enable()


def _solve_late(game: Game, state: State, key: int) -> tuple[int, Move]:
    # solve_now() for positions past the opening.
    # Two yes/no questions are quicker than one three-way search:
    # first "can I force a win?", and only if not, "can I force a draw?"
    for goal in (1, 0):
        if search(*state, goal - 1, goal) >= goal:
            move: int = table.get(key, (0, 0, -1))[2]    # the move search() settled on
            if move >= 0:
                return goal, divmod(move, 9)
            break       # no move stored: neither side can get three boards in a row
    else:
        goal: int = -1       # every move loses
    return goal, next((b, c) for b in range(9) for c in range(9) if game.is_legal(b, c))


def position_key(game: Game) -> PositionKey:
    return pack(game) + (game.player, game.winner, game.over)


def notation(move: Move) -> str:
    # (board, cell) -> two digits, each 1-9 in reading order.
    board: int
    cell: int
    board, cell = move
    return f"{board + 1}{cell + 1}"


def encode(game: Game, moves: list[Move]) -> str:
    # Write (board, cell) moves, starting from `game`, in the compact notation:
    # one digit per move, plus the board first when the player may move anywhere.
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


# use the C search (uttt.c) if it has been built, see build_solver.py
import sys
from os.path import abspath, dirname, join
sys.path.append(join(dirname(abspath(__file__)), "..", "run"))   # build_solver
import build_solver
shared: tuple[Callable, Callable, Callable, Callable] | None = None     # set by build_solver: what solver.py needs to use threads
fast_shorten: Callable[..., tuple[list[Move] | None, bool]] | None = None   # set by build_solver: retest_records.py's search in C
fast_progress: Callable[[], tuple[float, int]] | None = None            # set by build_solver: how far the C search is
fast_candidates: Callable[..., list] | None = None      # set by build_solver, for find_hard_positions.py
fast_lookahead: Callable[..., int] | None = None       # set by build_solver, for rate_moves.py
fast_lookwindow: Callable[..., int] | None = None   # the same, exact only inside a window
fast_think: "Callable | None" = None      # the computer player, see rate_moves.best_move()
think_value: int = 0      # the rating from the last fast_think()
build_solver.install(sys.modules[__name__])


# ---- Solving on several CPU cores ----
# Solves a position on several CPU cores by giving each core different replies
# to the move being tried. With the C library the cores are threads that share one
# table; without it they are separate processes.
import copy
import multiprocessing
import os
import queue
import signal
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from collections.abc import Callable
from multiprocessing.pool import Pool
from multiprocessing.sharedctypes import Synchronized
from typing import Any
sg: Any = sys.modules[__name__]      # what follows calls the solver above as sg

_ready: "Synchronized"  # set by _get_pool()

DEFAULT_CORES: int = max(1, (os.cpu_count() or 2) // 2)  # physical cores on most PCs
SINGLE_CORE_EMPTIES: int = 24    # quicker positions aren't worth splitting up

_pool: Pool | None = None
_pool_cores: int = 0


def _start_worker(table_size: int, warm_up: Callable[[], None] | None, ready: "Synchronized") -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # only the main program handles Ctrl+C
    sg.MAX_TABLE = table_size                     # share the memory limit between cores
    if warm_up:
        warm_up()
    with ready.get_lock():
        ready.value += 1


def _work(move: Move, position: Game, goal: int) -> tuple[Move, int, int]:
    # Runs in a worker: can the player to move in `position` reach the goal?
    sg.nodes = 0
    value: int = sg.value(position, goal - 1, goal)
    return move, value, sg.nodes


def shutdown() -> None:
    # Stop the worker processes and anything they are still solving.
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
        _ready = multiprocessing.Value("i", 0)     # workers that have finished starting
        _pool = multiprocessing.Pool(cores, _start_worker,
                                     (sg.MAX_TABLE // cores, warm_up, _ready))
        _pool_cores = cores
    return _pool


def prepare(cores: int, warm_up: Callable[[], None]) -> None:
    # Start the workers now and wait until each has run warm_up().
    if sg.shared:
        return          # threads need no starting or warming up
    _get_pool(cores, warm_up)
    while _ready.value < cores:
        time.sleep(0.01)


def _ordered(game: Game) -> list[Move]:
    # The legal moves, likely best first, scored much as search() scores them.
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
    # Same answer format as solver.solve_now: (result, (board, cell)).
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

    for goal in (1, 0):     # first "can I force a win?", then "can I force a draw?"
        for move in moves:
            game.play(*move)
            try:
                reached: bool = goal == 0 if game.over else _every_reply(game, goal, cores)
            finally:
                game.undo()
            if reached:
                return goal, move
    return -1, moves[0]


def _on_threads(positions: list[Game], goal: int, cores: int) -> bool:
    # True if every position reaches the goal, searching `cores` at a time.
    assert sg.shared        # only called when the C library is loaded
    _, work, abort, _ = sg.shared
    with ThreadPoolExecutor(cores) as threads:
        running: set = set()
        try:
            while positions or running:
                sg.check_in()       # lets solve mode stop on q
                while positions and len(running) < cores:
                    running.add(threads.submit(work, positions.pop(0), goal))
                done, running = wait(running, timeout=0.1, return_when=FIRST_COMPLETED)
                for future in done:
                    value, count = future.result()
                    sg.nodes += count
                    if value < goal:
                        return False
        finally:
            abort(1)            # stop the searches no longer needed
            wait(running)
            abort(0)
    return True


def _every_reply(game: Game, goal: int, cores: int) -> bool:
    # The opponent is to move. Can we reach the goal (1 win, 0 draw) whatever
    # they reply? Every reply has to be checked, so the cores share them out.
    jobs: list[tuple[Move, Game]] = []
    for reply in _ordered(game):
        game.play(*reply)
        try:
            if game.winner is not None or (game.over and goal > 0):
                return False        # this reply ends it short of the goal
            if not game.over:
                jobs.append((reply, copy.deepcopy(game)))
        finally:
            game.undo()

    if sg.shared:
        return _on_threads([position for _, position in jobs], goal, cores)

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
            if value < goal:        # one good reply is enough to reject the move
                if running:         # the rest is wasted work
                    shutdown()
                return False
    except BaseException:
        shutdown()
        raise
    return True
