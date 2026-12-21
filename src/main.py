import functions
from functions import drawGrid, isBoardOpen, openMove, takeMove
from import_game import askForBoardState
from config import ask_to_import

def main():
    if ask_to_import and input("Would you like to import a game? (y/n): ") == "y":
        askForBoardState()
    drawGrid()
    while not functions.gameDone:
        x, y = functions.pastMoveX, functions.pastMoveY
        if x != 0 and y != 0 and isBoardOpen(x, y):
            takeMove()
        else:
            openMove()

if __name__ == "__main__":
    main()
