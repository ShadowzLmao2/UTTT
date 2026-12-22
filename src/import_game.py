# Lets the user type in a position square by square, into the state in functions.py.

import functions
from functions import askNumber, checkSmallWin, checkgameDone, grid, largeGrid

def askForBoardState() -> None:
    #takes from 9 to 81 inputs to complete, need a better solution
    #players are 1 (moves first) and 2, 0 means nobody
    for y in range(1,4):
        for x in range(1,4):
            winner: int = askNumber(f"Which player won board x{x} y{y}? (0-2): ", 0, 2)
            if winner != 0:
                functions.confirmSmallWin(x, y, winner)
                continue
            for miniY in range(1,4):
                for miniX in range(1,4):
                    grid[(x-1)*3+miniX-1][(y-1)*3+miniY-1] = askNumber(f"Which player has tile x{miniX} y{miniY}? (0-2): ", 0, 2)
            for player in (1,2):
                if largeGrid[x-1+(y-1)*3] == 0:
                    checkSmallWin(x, y, player)
    functions.turn = askNumber("Whose turn is it? (1-2): ", 1, 2)
    #if the chosen board is finished, or 0 is entered, the player can move anywhere
    functions.pastMoveX = askNumber("x of the board to play in (0 for any): ", 0, 3)
    functions.pastMoveY = askNumber("y of the board to play in (0 for any): ", 0, 3)
    #look for a winner before a draw, or a full board hides player 2's win
    for player in (1,2):
        if functions.hasLine(largeGrid, player):
            checkgameDone(player)
            break
    else:
        checkgameDone(1)
