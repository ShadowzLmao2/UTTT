# Rules and state for the text version of the game (used by main.py).
# This is separate from game.py, and numbers things differently:
#   grid[x][y]  x = column 0-8, y = row 0-8. 0 = empty, 1 or 2 = player.
#   largeGrid   winner of each small board, row by row (0 = none).
#   Board and square inputs (x, y) are 1-3.

from config import *
#from solve_game import *
grid: tuple[list[int], ...] = (
    ([0]*9),
    ([0]*9),
    ([0]*9),
    ([0]*9),
    ([0]*9),
    ([0]*9),
    ([0]*9),
    ([0]*9),
    ([0]*9))
largeGrid: list[int] = ([0]*9)
pastMoveX: int = 0 # board the next player must play in, 0 = anywhere
pastMoveY: int = 0
turn: int = 1
gameDone: bool = False

def drawGrid() -> None:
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

# Ask until the user types a number from low to high. q quits.
def askNumber(prompt: str, low: int = 1, high: int = 3) -> int:
    while True:
        text: str = input(prompt).strip()
        if text.lower() == "q":
            raise QuitGame
        try:
            number: int | None = int(text)
        except ValueError:
            number = None
        if number is not None and low <= number <= high:
            return number
        print("Invalid input")

def isBoardOpen(x: int, y: int) -> bool: #x and y are 1 to 3
    if largeGrid[x-1+(y-1)*3] != 0:
        return False
    for miniX in range((x-1)*3, x*3):
        for miniY in range((y-1)*3, y*3):
            if grid[miniX][miniY] == 0:
                return True
    return False

# A turn where the player may choose any open board.
def openMove() -> None:
    while True:
        x1: int = askNumber("x1: ")
        y1: int = askNumber("y1: ")
        x2: int = askNumber("x2: ")
        y2: int = askNumber("y2: ")
        if isBoardOpen(x1, y1) and grid[(x1-1)*3+x2-1][(y1-1)*3+y2-1] == 0:
            break
        print("Invalid location")
    placeMove(x1, y1, x2, y2)

# A turn where the board is fixed by the previous move.
def takeMove() -> None:
    while True:
        xInput: int = askNumber("x: ")
        yInput: int = askNumber("y: ")
        if grid[(pastMoveX-1)*3+xInput-1][(pastMoveY-1)*3+yInput-1] == 0:
            break
        print("Invalid location")
    placeMove(pastMoveX, pastMoveY, xInput, yInput)

# Play square (xInput, yInput) of board (x, y), then pass the turn.
def placeMove(x: int, y: int, xInput: int, yInput: int) -> None:
    global pastMoveX
    global pastMoveY
    grid[(x-1)*3+xInput-1][(y-1)*3+yInput-1] = turn
    checkSmallWin(x, y, turn)
    checkgameDone(turn)
    pastMoveX = xInput
    pastMoveY = yInput
    switchPlayer()
    drawGrid()

def switchPlayer() -> None:
    global turn
    if turn == 1:
        turn = 2
    else:
        turn = 1
    return
    
def hasLine(cells: list[int], player: int) -> bool: #cells is a list of 9, row by row
    lines: tuple[tuple[int, int, int], ...] = ((0,1,2), (3,4,5), (6,7,8), (0,3,6), (1,4,7), (2,5,8), (0,4,8), (2,4,6))
    return any(all(cells[i] == player for i in line) for line in lines)

def canWin(player: int) -> bool:
    # True if this player could still get three boards in a row.
    possible: list[int] = list(largeGrid)
    for y in range(1,4):
        for x in range(1,4):
            if isBoardOpen(x, y):
                cells: list[int] = [grid[(x-1)*3+miniX][(y-1)*3+miniY] for miniY in range(3) for miniX in range(3)]
                # count empty squares as theirs: is there a line without the opponent?
                if hasLine([player if cell == 0 else cell for cell in cells], player):
                    possible[x-1+(y-1)*3] = player
    return hasLine(possible, player)

def checkgameDone(turn: int) -> None:
    global gameDone
    if hasLine(largeGrid, turn):
        gameDone = True
        if (turn == 1) != x_and_o_numbers:
            print("Game Over: X win")
        else:
            print("Game Over: O win")
    elif not any(isBoardOpen(x, y) for x in range(1,4) for y in range(1,4)) or (auto_draw and not (canWin(1) or canWin(2))):
        gameDone = True
        print("Game Over: Draw")

def checkSmallWin(x: int,y: int,turn: int) -> None:
    cells: list[int] = [grid[(x-1)*3+miniX][(y-1)*3+miniY] for miniY in range(3) for miniX in range(3)]
    if hasLine(cells, turn):
        confirmSmallWin(x,y,turn)

# Record the board's winner and fill all its squares with their mark.
def confirmSmallWin(x: int,y: int,turn: int) -> None:
    largeGrid[x-1+(y-1)*3] = turn
    for miniY in range(0,3):
        for miniX in range(0,3):
            grid[miniX+(x*3-3)][miniY+(y*3-3)] = turn

def countEmptySpaces() -> int:
    count: int = 0
    global grid
    for y in range(0,9):
        for x in range(0,9):
            if grid[x][y] == 0:
                count+=1
    return count

def askForBoardState() -> None:
    # Lets the user type in a position square by square.
    global turn, pastMoveX, pastMoveY
    #takes from 9 to 81 inputs to complete, need a better solution
    #players are 1 (moves first) and 2, 0 means nobody
    for y in range(1,4):
        for x in range(1,4):
            winner: int = askNumber(f"Which player won board x{x} y{y}? (0-2): ", 0, 2)
            if winner != 0:
                confirmSmallWin(x, y, winner)
                continue
            for miniY in range(1,4):
                for miniX in range(1,4):
                    grid[(x-1)*3+miniX-1][(y-1)*3+miniY-1] = askNumber(f"Which player has tile x{miniX} y{miniY}? (0-2): ", 0, 2)
            for player in (1,2):
                if largeGrid[x-1+(y-1)*3] == 0:
                    checkSmallWin(x, y, player)
    turn = askNumber("Whose turn is it? (1-2): ", 1, 2)
    #if the chosen board is finished, or 0 is entered, the player can move anywhere
    pastMoveX = askNumber("x of the board to play in (0 for any): ", 0, 3)
    pastMoveY = askNumber("y of the board to play in (0 for any): ", 0, 3)
    #look for a winner before a draw, or a full board hides player 2's win
    for player in (1,2):
        if hasLine(largeGrid, player):
            checkgameDone(player)
            break
    else:
        checkgameDone(1)
