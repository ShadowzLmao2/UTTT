# Checks solve() against a plain search with no shortcuts, then times it.
import sys
sys.dont_write_bytecode = True  # no __pycache__ folders
import random, time
from game import Game
import solve_game as sg
from game import Move


def legal(g: Game) -> list[Move]:
    return [(b, c) for b in range(9) for c in range(9) if g.is_legal(b, c)]


def brute(g: Game) -> int:
    if g.winner is not None:
        return -1
    if g.over:
        return 0
    best: int = -1
    for m in legal(g):
        g.play(*m)
        best = max(best, -brute(g))
        g.undo()
        if best == 1:
            break
    return best


def random_position(rng: random.Random, empties: int) -> Game:
    while True:
        g: Game = Game()
        while not g.over:
            if sg.playable_empties(g) <= empties:
                return g
            g.play(*rng.choice(legal(g)))


rng: random.Random = random.Random(0)
for _ in range(500):
    g: Game = random_position(rng, rng.randint(1, 9))
    sg.table.clear()
    result: int
    move: Move
    result, move = sg.solve_now(g)
    assert result == brute(g)
    g.play(*move)
    assert -brute(g) == result
print("500 positions match brute force")

for empties in (4, 10, 15, 20):
    games: list[Game] = [random_position(rng, empties) for _ in range(20)]
    times: list[float] = []
    for g in games:
        t: float = time.perf_counter()
        sg.table.clear()
        t = time.perf_counter()
        sg.solve(g, empties)
        times.append(time.perf_counter() - t)
    print(f"{empties} empties: average {sum(times)/20*1000:.2f} ms, worst {max(times)*1000:.2f} ms", flush=True)
