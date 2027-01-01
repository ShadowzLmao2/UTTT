# The learning AI: win / draw / loss odds from a small neural net.
#
#     python run/learn.py                      learn by playing itself until Q
#     python run/learn.py train --minutes 30
#     python run/learn.py match 100 --depth 8  learned AI against the search AI
#
# Inputs: facts about the big board and a 2 and 4 move search (inputs()). The net has 16
# hidden values and gives the chances for the player to move.
# Training plays to 36 open squares, the exact solver says who wins with perfect play, and
# the net moves toward that. Games you finish against the AI in the GUI are learned too.
# The GUI uses it for the eval bar (E) and as the "Learned" AI (S). Weights: data/odds.json.

import os, sys
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core"))   # game and solver
import argparse
import json
import math
import multiprocessing
import random
import signal
import time
from types import ModuleType

import rate_moves
import solver as sg
from game import FULL, Game, Move
from build_solver import DATA
import hardPos
from hardPos import keyboard

FILE = os.path.join(DATA, "odds.json")
PLAYED = os.path.join(DATA, "played.txt")           # finished GUI games, not learned yet
LEARNED = os.path.join(DATA, "played_learned.txt")  # and the ones already used
OPEN = 36           # the solver labels positions from here
LAST = 28           # down to here
EXPLORE = 0.1       # random moves while training
RATE = 0.0003        # learning rate
REPLAY = 20000      # recent positions kept, to learn from again


def inputs(game: Game) -> list[float]:
    # What the net sees, for the player to move. The same for mirrored boards.
    me, other = game.player, 1 - game.player
    drawn = game.closed & ~(game.won[0] | game.won[1])
    static = math.tanh(rate_moves.evaluate(game) / 200)
    progress = 1 - sg.playable_empties(game) / 81
    live, two, threats = [0, 0], [0, 0], [0, 0]
    for side, player in enumerate((me, other)):
        blocked = game.won[1 - player] | drawn
        for line in rate_moves.LINES:       # big-board lines still possible
            if not line & blocked:
                live[side] += 1
                two[side] += (line & game.won[player]).bit_count() == 2
        for board in sg.BITS[FULL & ~game.closed]:
            threats[side] += bool(sg.COMPLETES[game.marks[player][board]] & ~game.marks[1 - player][board])
    mine, theirs = game.won[me].bit_count(), game.won[other].bit_count()
    found = [static, static * progress, static * abs(static), progress, progress * progress,
             live[0] / 8, live[1] / 8, (live[0] / 8) ** 2, (live[1] / 8) ** 2, two[0], two[1],
             mine, theirs, (mine - theirs) * progress, threats[0] / 9, threats[1] / 9,
             drawn.bit_count(), float(game.target is None), float(min(live) == 0),
             float(max(live) == 0), abs(static)]
    moves = rate_moves.moves_in(game)
    for depth in (2, 4):
        (kind, score), _ = rate_moves.best_moves(game, moves, depth)
        found.append(math.copysign(1.0, kind) if abs(kind) == 3 else
                     max(-0.99, min(0.99, math.tanh(score / 200))))
        found.append(float(kind))
    return found


class Net:
    def __init__(self, path: str = FILE) -> None:
        with open(path) as file:
            saved = json.load(file)
        self.games: int = saved["games"]
        self.mean: list[float] = saved["mean"]
        self.scale: list[float] = saved["scale"]
        self.hidden: list[list[float]] = saved["hidden"]    # weights, then bias
        self.out: list[list[float]] = saved["out"]          # loss, draw, win

    def save(self, path: str = FILE) -> None:
        def rounded(rows: list[list[float]]) -> list[list[float]]:
            return [[round(w, 6) for w in row] for row in rows]
        with open(path + ".tmp", "w") as file:
            json.dump({"games": self.games, "mean": self.mean, "scale": self.scale,
                       "hidden": rounded(self.hidden), "out": rounded(self.out)}, file)
        os.replace(path + ".tmp", path)     # atomic swap

    def forward(self, found: list[float]) -> tuple[list[float], list[float], list[float]]:
        # (scaled inputs, hidden values, chances of loss, draw, win)
        x = [(v - m) / s for v, m, s in zip(found, self.mean, self.scale)]
        x.append(1.0)
        h = [math.tanh(sum(w * v for w, v in zip(row, x))) for row in self.hidden]
        h.append(1.0)
        z = [sum(w * v for w, v in zip(row, h)) for row in self.out]
        top = max(z)
        e = [math.exp(v - top) for v in z]
        total = sum(e)
        return x, h, [v / total for v in e]

    def learn(self, found: list[float], result: int, rate: float = RATE) -> float:
        # One step toward result (-1, 0, 1 for the mover). Returns how surprised it was.
        x, h, chances = self.forward(found)
        wanted = result + 1
        error = [chances[k] - (k == wanted) for k in range(3)]
        back = [sum(error[k] * self.out[k][j] for k in range(3)) * (1 - h[j] * h[j])
                for j in range(len(self.hidden))]
        for k in range(3):
            step = rate * error[k]
            self.out[k] = [w - step * v for w, v in zip(self.out[k], h)]
        for j, slope in enumerate(back):
            step = rate * slope
            self.hidden[j] = [w - step * v for w, v in zip(self.hidden[j], x)]
        return -math.log(max(chances[wanted], 1e-9))


def odds(net: Net, game: Game) -> tuple[float, float, float]:
    # Chances (X wins, draw, O wins) with good play from here.
    if game.over:
        return float(game.winner == 0), float(game.winner is None), float(game.winner == 1)
    loss, draw, win = net.forward(inputs(game))[2]
    return (win, draw, loss) if game.player == 0 else (loss, draw, win)


def choose(net: Net, game: Game, explore: float = 0.0, rng: "random.Random | ModuleType" = random) -> Move:
    # The learned AI's move: the best expected result (win 1, draw 0, loss -1).
    moves = rate_moves.moves_in(game)
    if rng.random() < explore:
        return rng.choice(moves)
    values: list[float] = []
    for move in moves:
        game.play(*move)
        if game.winner is not None:
            value = 2.0
        elif game.over:
            value = 0.0
        else:
            loss, _, win = net.forward(inputs(game))[2]     # for the opponent
            value = loss - win
        game.undo()
        values.append(value)
    best = max(values)
    return rng.choice([m for m, v in zip(moves, values) if v >= best - 0.01])


def solve_for_x(game: Game) -> int:
    # 1 X wins, 0 draw, -1 O.
    if game.over:
        return 0 if game.winner is None else 1 if game.winner == 0 else -1
    solved = sg.solve(game, 81)
    assert solved is not None
    return solved[0] if game.player == 0 else -solved[0]


def samples(moves: list[Move]) -> list[tuple[list[float], int]]:
    # (inputs, result for the mover) for each position in the game.
    game = Game()
    early: list[tuple[list[float], int]] = []      # (inputs, mover's sign)
    found: list[tuple[list[float], int]] = []
    result: int | None = None
    for move in moves:
        game.play(*move)
        if game.over or sg.playable_empties(game) < LAST:
            break
        sign = 1 if game.player == 0 else -1
        if sg.playable_empties(game) > OPEN:
            early.append((inputs(game), sign))
        else:
            label = solve_for_x(game)
            if result is None:
                result = label      # what the earlier positions led to
            found.append((inputs(game), label * sign))
    if result is None:              # ended, or stopped, before 36 open
        if game.over:
            result = solve_for_x(game)
        elif game.can_win(0) or game.can_win(1):
            return found            # unfinished
        else:
            result = 0              # auto draw
    return [(x, result * sign) for x, sign in early] + found


def self_play(net: Net, seed: int) -> list[Move]:
    # Each side is the learned AI (1 game in 4) or a short search, with some random moves.
    # The search is much faster, so more games get solved.
    rng = random.Random(seed)
    random.seed(seed)
    depths = [0 if rng.random() < 0.25 else rng.randint(1, 4) for _ in range(2)]   # 0: learned
    game, moves = Game(), []
    while not game.over and sg.playable_empties(game) >= LAST:
        depth = depths[game.player]
        if not depth:
            move = choose(net, game, EXPLORE, rng)
        elif rng.random() < EXPLORE:
            move = rng.choice(rate_moves.moves_in(game))
        else:
            move = rng.choice(rate_moves.best_moves(game, rate_moves.moves_in(game), depth)[1])
        game.play(*move)
        moves.append(move)
    return moves


def start_worker() -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    sg.MAX_TABLE = 1 << 22


def training_game(net: Net, seed: int, moves: list[Move] | None) -> list[tuple[list[float], int]]:
    return samples(moves if moves else self_play(net, seed))


def played_games() -> list[list[Move]]:
    # Games saved by the GUI: one per line, "board cell board cell ...".
    games: list[list[Move]] = []
    if os.path.exists(PLAYED):
        with open(PLAYED) as file:
            for line in file:
                numbers = [int(n) for n in line.split()]
                games.append(list(zip(numbers[::2], numbers[1::2])))
    return games


def train(args, net: Net) -> None:
    mine = played_games()
    end = time.time() + args.limit if args.limit else math.inf
    print(f"Net has learned from {net.games:,} games. Training on {args.cores} cores.")
    if mine:
        print(f"Also learning from {len(mine)} game(s) you played in the GUI.")
    print("Surprise: how unexpected the real results were. Lower is better; blind guessing is about 1.09.")
    print("Q to stop.", flush=True)
    rng = random.Random()
    old: list[tuple[list[float], int]] = []         # replay buffer
    recent: list[float] = []                        # surprise, on positions not yet learned
    waiting: list = []
    saved = shown = time.time()
    done = learned_mine = 0
    with multiprocessing.Pool(args.cores, start_worker) as pool, keyboard() as pressed:
        try:
            while not pressed() and time.time() < end:
                while len(waiting) < args.cores * 2:
                    game = mine.pop() if mine else None
                    waiting.append((pool.apply_async(training_game, (net, rng.randrange(1 << 62), game)),
                                    game is not None))
                waiting[0][0].wait(0.05)
                for job in [job for job in waiting if job[0].ready()]:
                    waiting.remove(job)
                    new = job[0].get()
                    learned_mine += job[1]
                    for found, result in new:
                        recent.append(net.learn(found, result))
                    for found, result in rng.sample(old, min(len(old), len(new))):
                        net.learn(found, result)
                    old.extend(new)
                    del old[:-REPLAY]
                    net.games += 1
                    done += 1
                del recent[:-20000]
                if time.time() - shown >= 1 and recent:
                    shown = time.time()
                    hardPos.show([f"{net.games:,} games ({done:,} now). "
                                  f"Surprise {sum(recent) / len(recent):.3f}.", "Q to stop."])
                if time.time() - saved >= 60:
                    saved = time.time()
                    net.save()
        except KeyboardInterrupt:
            pass
        finally:
            net.save()
            hardPos.show([])
    if learned_mine:        # don't learn them twice
        with open(PLAYED) as file:
            lines = file.readlines()
        used, kept = lines[-learned_mine:], lines[:-learned_mine]
        with open(LEARNED, "a") as file:
            file.writelines(used)
        with open(PLAYED, "w") as file:
            file.writelines(kept)
        if not kept:
            os.remove(PLAYED)
    print(f"Saved after {net.games:,} games.")


def match_game(net: Net, number: int, depth: int) -> int:
    # One game to the solved result: 1 learned wins, 0 draw, -1 search AI.
    rng = random.Random(number)
    random.seed(number)
    side = number % 2       # learned AI's side
    game = Game()
    for _ in range(4):      # random start, the same for both colours
        game.play(*random.Random(number // 2 * 97 + len(game.history)).choice(rate_moves.moves_in(game)))
    while not game.over and sg.playable_empties(game) > OPEN:
        if game.player == side:
            game.play(*choose(net, game, 0.0, rng))
        else:
            game.play(*rate_moves.choose_move(game, depth))
    result = solve_for_x(game)
    return result if side == 0 else -result


def match(args, net: Net) -> None:
    print(f"Learned AI ({net.games:,} games) against the search AI at depth {args.depth}, "
          f"{args.games} games, judged by the solver at {OPEN} open squares.", flush=True)
    tally = {1: 0, 0: 0, -1: 0}
    with multiprocessing.Pool(args.cores, start_worker) as pool:
        jobs = [pool.apply_async(match_game, (net, number, args.depth)) for number in range(args.games)]
        for count, job in enumerate(jobs, 1):
            tally[job.get()] += 1
            hardPos.show([f"{count}/{args.games}: learned wins {tally[1]}, draws {tally[0]}, "
                          f"loses {tally[-1]}."])
    hardPos.show([])
    print(f"Learned AI wins {tally[1]}, draws {tally[0]}, loses {tally[-1]} "
          f"(score {(tally[1] + tally[0] / 2) / args.games:.0%}, 50% is even).")


def main() -> None:
    parser = argparse.ArgumentParser(description="The learning AI.")
    parser.add_argument("mode", nargs="?", default="train", choices=("train", "match"))
    parser.add_argument("games", nargs="?", type=int, default=100, help="games for match (100)")
    parser.add_argument("--hours", type=float, default=0, help="train for this long (default: until Q)")
    parser.add_argument("--minutes", type=float, default=0, help="added to --hours")
    parser.add_argument("--depth", type=int, default=6, help="search AI's depth in match (6)")
    parser.add_argument("--cores", type=int, default=os.cpu_count() or 1, help="cores to use (default: all)")
    args = parser.parse_args()
    args.limit = args.hours * 3600 + args.minutes * 60
    args.cores = min(args.cores, 60)        # Windows process limit
    if sg.shared is None:
        sys.exit("The C solver is needed: run python run/build_solver.py")
    {"train": train, "match": match}[args.mode](args, Net())


if __name__ == "__main__":
    main()
