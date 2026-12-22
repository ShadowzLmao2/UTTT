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
import solve_game as sg
from game import WINS
from collections.abc import Callable
from multiprocessing.pool import Pool
from multiprocessing.sharedctypes import Synchronized
from game import Game, Move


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
    # Same answer format as solve_game.solve_now: (result, (board, cell)).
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
