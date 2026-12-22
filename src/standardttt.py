# A separate, ordinary 3x3 tic-tac-toe game in the terminal.
# standardGrid[x][y]: x = column, y = row. Functions taking x, y expect 1-3.

import sys
sys.dont_write_bytecode = True  # no __pycache__ folders
from config import *
from functions import askNumber, QuitGame
from convert_matrix import rotateSmall
firstMove: bool = True
filledXY: list[int] = [-1,-1]
gameDone: bool = False
pTurn: int = 1
standardGrid: tuple[list[int], ...] = (
    ([0]*3),
    ([0]*3),
    ([0]*3))
playedX: list[int] = (([0]*9))
playedY: list[int] = (([0]*9))
currentMove: int = 0

def drawStandard() -> None:
    for y in range(0,3):
        for x in range(0,3):
            if standardGrid[x][y] == 0:
                print("-", end="")
            elif standardGrid[x][y] == 1 and not x_and_o_numbers:
                print("X", end="")
            elif standardGrid[x][y] == 2 and not x_and_o_numbers:
                print("O", end="")
            elif standardGrid[x][y] == 2 and x_and_o_numbers:
                print("X", end="")
            else:
                print("O", end="")
            if x == 2:
                print("")
            else:
                print("|", end="")

# Would a mark by pTurn at (x, y) complete a line? Only the other two squares
# of each line are checked. If so, or if the board is full, the game ends.
def checkWin(pTurn: int, x: int, y: int) -> None:
    global gameDone
    if y == 1 and standardGrid[x-1][1] == pTurn and standardGrid[x-1][2] == pTurn:
        gameDone = True
    elif y == 2 and standardGrid[x-1][0] == pTurn and standardGrid[x-1][2] == pTurn:
        gameDone = True
    elif y == 3 and standardGrid[x-1][0] == pTurn and standardGrid[x-1][1] == pTurn:
        gameDone = True
    if x == 1 and standardGrid[1][y-1] == pTurn and standardGrid[2][y-1] == pTurn:
        gameDone = True
    elif x == 2 and standardGrid[0][y-1] == pTurn and standardGrid[2][y-1] == pTurn:
        gameDone = True
    elif x == 3 and standardGrid[0][y-1] == pTurn and standardGrid[1][y-1] == pTurn:
        gameDone = True
    #Diagonal wins
    if x == y and all(standardGrid[i][i] == pTurn for i in range(3) if i != x-1):
        gameDone = True
    if x + y == 4 and all(standardGrid[i][2-i] == pTurn for i in range(3) if i != x-1):
        gameDone = True
    if gameDone == True:
        endGame()
    elif countBlankSpaces() == 0:
        gameDone = True
        drawStandard()
        print("Game Over: Draw")
        if display_moves:
            showMoves()
    return 

def endGame() -> None:
    if (pTurn == 1 and not x_and_o_numbers) or (pTurn == 2 and x_and_o_numbers):
        print("Game Over: X win")
    elif (pTurn == 2 and not x_and_o_numbers) or (pTurn == 1 and x_and_o_numbers):
        print("Game Over: O win")
    if display_moves:
        showMoves()
    return

def makeMove() -> None:
    global currentMove
    while True:
        x: int = askNumber("x: ")
        y: int = askNumber("y: ")
        if standardGrid[x-1][y-1] == 0:
            break
        print("Invalid location")
    if track_moves:
        playedX[currentMove] = x
        playedY[currentMove] = y
        currentMove += 1
    standardGrid[x-1][y-1] = pTurn
    drawStandard()
    checkWin(pTurn, x, y)
    switch3x3Player()
    isGameWinnable()

def switch3x3Player() -> None:
    global pTurn
    if pTurn == 1:
        pTurn = 2
    else:
        pTurn = 1
    return
    
def playStandardTTT() -> None:
    drawStandard()
    while gameDone == False:
        makeMove()
    return

# Run after the turn passes. Ends the game early if the next player has a
# winning square, or fills in the last empty square for them.
def isGameWinnable() -> None: 
    global filledXY
    global pTurn
    if gameDone:
        return
    if countBlankSpaces() == 1:
        fillStandardGrid()
        checkWin(pTurn, filledXY[0] + 1, filledXY[1] + 1)
    for y in range(0,3):
        for x in range(0,3):
            if gameDone:
                return
            if standardGrid[x][y] == 0:
                checkWin(pTurn, (x + 1), (y + 1))
    return

def countBlankSpaces() -> int:
    count: int = 0
    for y in range(0,3):
        for x in range(0,3):
            if standardGrid[x][y] == 0:
                count+=1
    return count
    
def fillStandardGrid() -> None:
    global filledXY
    for y in range(0,3):
        for x in range(0,3):
            if standardGrid[x][y] == 0:
                standardGrid[x][y] = pTurn
                filledXY[0] = x
                filledXY[1] = y
                print()
                return
    return

def showMoves() -> None:
    for x in range(0,currentMove):
        print("Move ",(x+1),": (",playedX[x],", ",playedY[x],")", sep="")
    if filledXY[0] != -1: #only if the last space was filled automatically
        print("Move ", (currentMove+1),": (",(filledXY[0] + 1),", ",(filledXY[1] + 1),")", sep="")
    return

if __name__ == "__main__":
    try:
        playStandardTTT()
    except (QuitGame, KeyboardInterrupt, EOFError):
        print("\nGame ended.")
