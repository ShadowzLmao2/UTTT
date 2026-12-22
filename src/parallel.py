"""Solves a position on several CPU cores by giving each core different first moves."""
import multiprocessing
import os
import queue
import signal
import time
import solve_game as sg
from game import WINS

DEFAULT_CORES = max(1, (os.cpu_count() or 2) // 2)  # physical cores on most PCs
SINGLE_CORE_EMPTIES = 24    # quicker positions aren't worth splitting up

_pool = None
_pool_cores = 0


def _start_worker(table_size, warm_up, ready):
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # only the main program handles Ctrl+C
    sg.MAX_TABLE = table_size                     # share the memory limit between cores
    if warm_up:
        warm_up()
    with ready.get_lock():
        ready.value += 1


def _work(move, state: "tuple[int, int, int, int, int, int, int, int]", goal: int):
    sg.nodes = 0
    value = -sg.search(*state, -goal, 1 - goal)
    return move, value, sg.nodes


def shutdown():
    """Stop the worker processes and anything they are still solving."""
    global _pool
    if _pool:
        _pool.terminate()
        _pool.join()
        _pool = None


def _get_pool(cores, warm_up=None):
    global _pool, _pool_cores, _ready
    if _pool is None or _pool_cores != cores:
        shutdown()
        _ready = multiprocessing.Value("i", 0)     # workers that have finished starting
        _pool = multiprocessing.Pool(cores, _start_worker,
                                     (sg.MAX_TABLE // cores, warm_up, _ready))
        _pool_cores = cores
    return _pool


def prepare(cores, warm_up):
    """Start the workers now and wait until each has run warm_up()."""
    _get_pool(cores, warm_up)
    while _ready.value < cores:
        time.sleep(0.01)


def solve_parallel(game, cores=DEFAULT_CORES):
    """Same answer format as solve_game.solve_now: (result, (board, cell))."""
    if game.over:
        raise ValueError("the game is already over")
    if cores <= 1 or sg.playable_empties(game) <= SINGLE_CORE_EMPTIES:
        return sg.solve_now(game)

    jobs, draws = [], []    # draws: moves that fill the last board without winning
    me = game.player
    for board in range(9):
        for cell in range(9):
            if not game.is_legal(board, cell):
                continue
            if WINS[game.marks[me][board] | 1 << cell] and WINS[game.won[me] | 1 << board]:
                return 1, (board, cell)
            game.play(board, cell)
            if game.over:
                draws.append((board, cell))
            else:
                # tries winning a board first and giving a free choice last
                order = (game.won[me] >> board & 1) * 2 - (game.target is None)
                jobs.append((order, (board, cell), sg.pack(game)))
            game.undo()
    jobs.sort(key=lambda job: -job[0])

    for goal in (1, 0):     # first "can I force a win?", then "can I force a draw?"
        if goal == 0 and draws:
            return 0, draws[0]
        move = _first_success(jobs, goal, cores)
        if move:
            return goal, move
    return -1, jobs[0][1]


def _first_success(jobs, goal, cores):
    """Return a move that reaches the goal (1 win, 0 draw), or None."""
    waiting, results = list(jobs), queue.Queue()
    running, first = 0, True
    try:
        pool = _get_pool(cores)
        while waiting or running:
            # the first move runs alone, as it is often the only one needed
            while waiting and running < (1 if first else cores):
                _, move, state = waiting.pop(0)
                pool.apply_async(_work, (move, state, goal),
                                 callback=results.put, error_callback=results.put)
                running += 1
            try:
                answer = results.get(timeout=0.1)  # short waits keep Ctrl+C working
            except queue.Empty:
                continue
            if isinstance(answer, BaseException):
                raise answer
            move, value, count = answer
            running, first = running - 1, False
            sg.nodes += count
            if value >= goal:
                if running:         # the rest is wasted work
                    shutdown()
                return move
    except BaseException:
        shutdown()
        raise
    return None
