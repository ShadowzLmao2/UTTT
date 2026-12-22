# Entry point for the text version. `--solve` starts solve mode (analyze.py) instead.
#
#     python main.py                       two people play
#     python main.py --ai o                you are X, the computer is O (or --ai x)
#     python main.py --ai both             the computer plays both sides
#     python main.py --ai both --depth 8   look exactly 8 moves ahead

import sys
sys.dont_write_bytecode = True  # no __pycache__ folders
import functions
from functions import drawGrid, isBoardOpen, openMove, takeMove
from functions import askForBoardState
from config import ask_to_import


def current_game():
    # The position in functions.py, as the Game the computer player reads.
    from game import FULL, WINS, Game
    game = Game()
    for b in range(9):
        owner: int = functions.largeGrid[b]
        if owner:
            game.won[owner - 1] |= 1 << b
        else:
            for c in range(9):
                value: int = functions.grid[b % 3 * 3 + c % 3][b // 3 * 3 + c // 3]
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


def computer_turn(depth: int | None) -> None:
    from lookahead import choose_move
    letter: str = "XO"[(functions.turn == 2) != functions.x_and_o_numbers]
    print(f"{letter} is thinking...", flush=True)
    board, cell = choose_move(current_game(), depth)
    x, y = board % 3 + 1, board // 3 + 1
    xInput, yInput = cell % 3 + 1, cell // 3 + 1
    print(f"{letter} plays board x{x} y{y}, square x{xInput} y{yInput}")
    functions.placeMove(x, y, xInput, yInput)


def options() -> tuple[tuple[int, ...], int | None]:
    # The players the computer controls (1 moves first) and how far it looks.
    import argparse
    parser = argparse.ArgumentParser(description="Play Ultimate Tic-Tac-Toe in the terminal.")
    parser.add_argument("--ai", choices=("x", "o", "both"), type=str.lower, help="what the computer plays")
    parser.add_argument("--depth", type=int, help="moves the computer looks ahead")
    args = parser.parse_args()
    if args.depth is not None and args.depth < 1:
        parser.error("--depth must be at least 1")
    first, second = (2, 1) if functions.x_and_o_numbers else (1, 2)    # who is X, who is O
    return {None: (), "x": (first,), "o": (second,), "both": (1, 2)}[args.ai], args.depth

def main() -> None:
    if "--solve" in sys.argv:  # solve-only mode, nothing is played
        import analyze
        analyze.main()
        return
    computer, depth = options()
    try:
        if ask_to_import:
            answer: str = input("Would you like to import a game? (y/n): ").strip().lower()
            if answer == "q":
                raise functions.QuitGame
            if answer == "y":
                askForBoardState()
        print("Press Ctrl+C to stop." if len(computer) == 2 else "Type q at any time to end the game.")
        drawGrid()
        while not functions.gameDone:
            x: int
            y: int
            x, y = functions.pastMoveX, functions.pastMoveY
            if functions.turn in computer:
                computer_turn(depth)
            elif x != 0 and y != 0 and isBoardOpen(x, y):
                takeMove()
            else:
                openMove()
    except (functions.QuitGame, KeyboardInterrupt, EOFError):
        print("\nGame ended.")

if __name__ == "__main__":
    main()
