"""Solve-only mode: enter a position and get the result with perfect play. No playing."""
import re
import sys
import time
import functions
import parallel
import solve_game as sg
from game import Game, WINS, FULL
from import_game import askForBoardState


def show(game):
    for y in range(9):
        row = ""
        for x in range(9):
            b, c = y // 3 * 3 + x // 3, y % 3 * 3 + x % 3
            mark = "-"
            for p in (0, 1):
                if (game.marks[p][b] >> c | game.won[p] >> b) & 1:
                    mark = "XO"[p]
            row += mark + (" | " if x in (2, 5) else "")
        print(row)
        if y in (2, 5):
            print("----+-----+----")


def from_moves(text):
    """Build a game from README notation, e.g. '1.2222,12 2.22,33'."""
    game = Game()
    for word in re.split(r"[\s,]+", re.sub(r"\d+\.", " ", text).strip()):
        if re.fullmatch(r"[1-3]{4}", word):
            bx, by, x, y = (int(d) - 1 for d in word)
            board = by * 3 + bx
        elif re.fullmatch(r"[1-3]{2}", word) and game.target is not None:
            x, y = (int(d) - 1 for d in word)
            board = game.target
        else:
            raise ValueError(f"can't read move '{word}'")
        if not game.play(board, y * 3 + x):
            raise ValueError(f"illegal move '{word}'")
    return game


def from_board():
    """Ask for every square, using the existing import questions."""
    for column in functions.grid:
        column[:] = [0] * 9
    functions.largeGrid[:] = [0] * 9
    functions.gameDone = False
    askForBoardState()
    game = Game()
    for b in range(9):
        left, top = b % 3 * 3, b // 3 * 3
        owner = functions.largeGrid[b]
        if owner:
            game.won[owner - 1] |= 1 << b
        else:
            for c in range(9):
                value = functions.grid[left + c % 3][top + c // 3]
                if value:
                    game.marks[value - 1][b] |= 1 << c
        if owner or game.marks[0][b] | game.marks[1][b] == FULL:
            game.closed |= 1 << b
    game.player = functions.turn - 1
    for p in (0, 1):
        if WINS[game.won[p]]:
            game.winner = p
    if functions.pastMoveX and functions.pastMoveY:
        b = (functions.pastMoveY - 1) * 3 + functions.pastMoveX - 1
        if not game.closed >> b & 1:
            game.target = b
    return game


def report(game, cores=1):
    show(game)
    if game.over:
        print("This game is already over.")
        return
    player = "XO"[game.player]
    empties = sg.playable_empties(game)
    print(f"{player} to move, {empties} playable squares. Solving (Ctrl+C to stop)...")
    if empties > 38:
        print("This is a very early position, so it may never finish.")
    sg.nodes, start = 0, time.perf_counter()
    result, move = parallel.solve_parallel(game, cores)
    seconds = time.perf_counter() - start
    words = {1: f"{player} wins", 0: "draw", -1: f"{player} loses"}
    print(f"Result with perfect play: {words[result]}")
    print(f"Best move: {sg.notation(move)}   ({seconds:.3f} s, {sg.nodes:,} positions)")
    line, played = [], 0
    while not game.over:
        move = parallel.solve_parallel(game, cores)[1]
        line.append(sg.notation(move))
        game.play(*move)
        played += 1
    print("One line of perfect play:", " ".join(line))
    for _ in range(played):
        game.undo()


def chosen_cores():
    """Read '--cores N' from the command line."""
    if "--cores" in sys.argv:
        try:
            return max(1, int(sys.argv[sys.argv.index("--cores") + 1]))
        except (IndexError, ValueError):
            print("--cores needs a number, using the default.")
    return parallel.DEFAULT_CORES


def main():
    cores = chosen_cores()
    print(f"Solve mode, using up to {cores} CPU cores. Type q to quit.")
    try:
        while True:
            text = input("\nEnter the moves so far, or 'b' to enter a board: ").strip()
            if text.lower() == "q":
                break
            try:
                report(from_board() if text.lower() == "b" else from_moves(text), cores)
            except ValueError as error:
                print(error)
            except KeyboardInterrupt:
                print("\nStopped solving.")
    except (functions.QuitGame, KeyboardInterrupt, EOFError):
        pass
    finally:
        parallel.shutdown()


if __name__ == "__main__":
    main()
