from config import *
#from solve_game import *
grid = (
    ([0]*9),
    ([0]*9),
    ([0]*9),
    ([0]*9),
    ([0]*9),
    ([0]*9),
    ([0]*9),
    ([0]*9),
    ([0]*9))
largeGrid = ([0]*9)
pastMoveX = 0 # board the next player must play in, 0 = anywhere
pastMoveY = 0
turn = 1
gameDone = False

def drawGrid():
    for y in range(0,9):
        for x in range(0,9):
            if grid[x][y] == 0:
                print("-", end="")
            elif grid[x][y] == 1 and not x_and_o_numbers:
                print("X", end="")
            elif grid[x][y] == 2 and not x_and_o_numbers:
                print("O", end="")
            elif grid[x][y] == 2 and x_and_o_numbers:
                print("X", end="")
            else:
                print("O", end="")
            if (x == 2 or x == 5) and not simplify_table:
                print("| ", end="")
            if x < 8 and not simplify_table:
                print("|", end="")
        print("")
        if (y == 2 or y == 5) and not simplify_table:
            print("---------------------")

class QuitGame(Exception):
    pass

def askNumber(prompt, low=1, high=3):
    while True:
        text = input(prompt).strip()
        if text.lower() == "q":
            raise QuitGame
        try:
            number = int(text)
        except ValueError:
            number = None
        if number is not None and low <= number <= high:
            return number
        print("Invalid input")

def isBoardOpen(x, y): #x and y are 1 to 3
    if largeGrid[x-1+(y-1)*3] != 0:
        return False
    for miniX in range((x-1)*3, x*3):
        for miniY in range((y-1)*3, y*3):
            if grid[miniX][miniY] == 0:
                return True
    return False

def openMove():
    while True:
        x1 = askNumber("x1: ")
        y1 = askNumber("y1: ")
        x2 = askNumber("x2: ")
        y2 = askNumber("y2: ")
        if isBoardOpen(x1, y1) and grid[(x1-1)*3+x2-1][(y1-1)*3+y2-1] == 0:
            break
        print("Invalid location")
    placeMove(x1, y1, x2, y2)

def takeMove():
    while True:
        xInput = askNumber("x: ")
        yInput = askNumber("y: ")
        if grid[(pastMoveX-1)*3+xInput-1][(pastMoveY-1)*3+yInput-1] == 0:
            break
        print("Invalid location")
    placeMove(pastMoveX, pastMoveY, xInput, yInput)

def placeMove(x, y, xInput, yInput):
    global pastMoveX
    global pastMoveY
    grid[(x-1)*3+xInput-1][(y-1)*3+yInput-1] = turn
    checkSmallWin(x, y, turn)
    checkgameDone(turn)
    pastMoveX = xInput
    pastMoveY = yInput
    switchPlayer()
    drawGrid()

def switchPlayer():
    global turn
    if turn == 1:
        turn = 2
    else:
        turn = 1
    return
    
def hasLine(cells, player): #cells is a list of 9, row by row
    lines = ((0,1,2), (3,4,5), (6,7,8), (0,3,6), (1,4,7), (2,5,8), (0,4,8), (2,4,6))
    return any(all(cells[i] == player for i in line) for line in lines)

def checkgameDone(turn):
    global gameDone
    if hasLine(largeGrid, turn):
        gameDone = True
        if (turn == 1) != x_and_o_numbers:
            print("Game Over: X win")
        else:
            print("Game Over: O win")
    elif not any(isBoardOpen(x, y) for x in range(1,4) for y in range(1,4)):
        gameDone = True
        print("Game Over: Draw")

def checkSmallWin(x,y,turn):
    cells = [grid[(x-1)*3+miniX][(y-1)*3+miniY] for miniY in range(3) for miniX in range(3)]
    if hasLine(cells, turn):
        confirmSmallWin(x,y,turn)

def confirmSmallWin(x,y,turn):
    largeGrid[x-1+(y-1)*3] = turn
    for miniY in range(0,3):
        for miniX in range(0,3):
            grid[miniX+(x*3-3)][miniY+(y*3-3)] = turn

def countEmptySpaces():
    count = 0
    global grid
    for y in range(0,9):
        for x in range(0,9):
            if grid[x][y] == 0:
                count+=1
    return count