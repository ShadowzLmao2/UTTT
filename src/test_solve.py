"""Checks solve() against a plain search with no shortcuts, then times it."""
import sys
sys.dont_write_bytecode = True  # no __pycache__ folders
import random, time
from game import Game
import solve_game as sg


def legal(g):
    return [(b, c) for b in range(9) for c in range(9) if g.is_legal(b, c)]


def brute(g):
    if g.winner is not None:
        return -1
    if g.over:
        return 0
    best = -1
    for m in legal(g):
        g.play(*m)
        best = max(best, -brute(g))
        g.undo()
        if best == 1:
            break
    return best


def random_position(rng, empties):
    while True:
        g = Game()
        while not g.over:
            if sg.playable_empties(g) <= empties:
                return g
            g.play(*rng.choice(legal(g)))


rng = random.Random(0)
for _ in range(500):
    g = random_position(rng, rng.randint(1, 9))
    sg.table.clear()
    result, move = sg.solve_now(g)
    assert result == brute(g)
    g.play(*move)
    assert -brute(g) == result
print("500 positions match brute force")

for empties in (4, 10, 15, 20):
    games = [random_position(rng, empties) for _ in range(20)]
    times = []
    for g in games:
        t = time.perf_counter()
        sg.table.clear()
        t = time.perf_counter()
        sg.solve(g, empties)
        times.append(time.perf_counter() - t)
    print(f"{empties} empties: average {sum(times)/20*1000:.2f} ms, worst {max(times)*1000:.2f} ms", flush=True)
