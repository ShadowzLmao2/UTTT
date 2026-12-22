# Entry point for the text version. `--solve` starts solve mode (analyze.py) instead.

import sys
sys.dont_write_bytecode = True  # no __pycache__ folders
import functions
from functions import drawGrid, isBoardOpen, openMove, takeMove
from import_game import askForBoardState
from config import ask_to_import

def main() -> None:
    if "--solve" in sys.argv:  # solve-only mode, nothing is played
        import analyze
        analyze.main()
        return
    try:
        if ask_to_import:
            answer: str = input("Would you like to import a game? (y/n): ").strip().lower()
            if answer == "q":
                raise functions.QuitGame
            if answer == "y":
                askForBoardState()
        print("Type q at any time to end the game.")
        drawGrid()
        while not functions.gameDone:
            x: int
            y: int
            x, y = functions.pastMoveX, functions.pastMoveY
            if x != 0 and y != 0 and isBoardOpen(x, y):
                takeMove()
            else:
                openMove()
    except (functions.QuitGame, KeyboardInterrupt, EOFError):
        print("\nGame ended.")

if __name__ == "__main__":
    main()
