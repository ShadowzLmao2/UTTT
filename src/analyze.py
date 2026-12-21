"""Solve-only mode: enter a position and get the result with perfect play. No playing."""
import sys
sys.dont_write_bytecode = True  # no __pycache__ folders
import re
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
    """Build a game from its digits, e.g. '554'. Spaces are ignored."""
    digits = "".join(text.split())
    if not re.fullmatch(r"[1-9]*", digits):
        raise ValueError("moves are written with the digits 1-9 only")
    game, rest = Game(), iter(digits)
    for digit in rest:
        if game.over:
            raise ValueError("there are moves after the end of the game")
        if game.target is None:     # this digit is the board, the next is the square
            board, digit = int(digit) - 1, next(rest, None)
            if digit is None:
                raise ValueError("the last move is missing its square")
        else:
            board = game.target
        if not game.play(board, int(digit) - 1):
            raise ValueError(f"illegal move: board {board + 1}, square {digit}")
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
    print(f"Best move: board {move[0] + 1}, square {move[1] + 1}   ({seconds:.3f} s, {sg.nodes:,} positions)")
    line, played = [], 0
    while not game.over:
        move = parallel.solve_parallel(game, cores)[1]
        line.append(move)
        game.play(*move)
        played += 1
    for _ in range(played):
        game.undo()
    print("One line of perfect play (add to the end of your code):", sg.encode(game, line))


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
