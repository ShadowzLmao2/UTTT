# Terminal games. `--solve` starts solve mode (solve_position.py) instead.
#
#     python play_terminal.py                       two people play
#     python play_terminal.py --ai o                you are X, the computer is O (or --ai x)
#     python play_terminal.py --ai both             the computer plays both sides
#     python play_terminal.py --ai both --depth 8   look exactly 8 moves ahead
#     python play_terminal.py --3x3                 ordinary 3x3 tic-tac-toe

import os, sys
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core"))   # game and solver
import sys
sys.dont_write_bytecode = True  # no __pycache__ folders
from config import *


# ---- Rules and state for the text version of the game ----
# This is separate from game.py, and numbers things differently:
#   grid[x][y]  x = column 0-8, y = row 0-8. 0 = empty, 1 or 2 = player.
#   largeGrid   winner of each small board, row by row (0 = none).
#   Board and square inputs (x, y) are 1-3.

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


# ---- A separate, ordinary 3x3 tic-tac-toe game (--3x3) ----
# standardGrid[x][y]: x = column, y = row. Functions taking x, y expect 1-3.

firstMove: bool = True
filledXY: list[int] = [-1,-1]
standardDone: bool = False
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
    global standardDone
    if y == 1 and standardGrid[x-1][1] == pTurn and standardGrid[x-1][2] == pTurn:
        standardDone = True
    elif y == 2 and standardGrid[x-1][0] == pTurn and standardGrid[x-1][2] == pTurn:
        standardDone = True
    elif y == 3 and standardGrid[x-1][0] == pTurn and standardGrid[x-1][1] == pTurn:
        standardDone = True
    if x == 1 and standardGrid[1][y-1] == pTurn and standardGrid[2][y-1] == pTurn:
        standardDone = True
    elif x == 2 and standardGrid[0][y-1] == pTurn and standardGrid[2][y-1] == pTurn:
        standardDone = True
    elif x == 3 and standardGrid[0][y-1] == pTurn and standardGrid[1][y-1] == pTurn:
        standardDone = True
    #Diagonal wins
    if x == y and all(standardGrid[i][i] == pTurn for i in range(3) if i != x-1):
        standardDone = True
    if x + y == 4 and all(standardGrid[i][2-i] == pTurn for i in range(3) if i != x-1):
        standardDone = True
    if standardDone == True:
        endGame()
    elif countBlankSpaces() == 0:
        standardDone = True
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
    while standardDone == False:
        makeMove()
    return

# Run after the turn passes. Ends the game early if the next player has a
# winning square, or fills in the last empty square for them.
def isGameWinnable() -> None: 
    global filledXY
    global pTurn
    if standardDone:
        return
    if countBlankSpaces() == 1:
        fillStandardGrid()
        checkWin(pTurn, filledXY[0] + 1, filledXY[1] + 1)
    for y in range(0,3):
        for x in range(0,3):
            if standardDone:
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


# ---- Playing against the computer, and starting the program ----


def current_game():
    # The position in py, as the Game the computer player reads.
    from game import FULL, WINS, Game
    game = Game()
    for b in range(9):
        owner: int = largeGrid[b]
        if owner:
            game.won[owner - 1] |= 1 << b
        else:
            for c in range(9):
                value: int = grid[b % 3 * 3 + c % 3][b // 3 * 3 + c // 3]
                if value:
                    game.marks[value - 1][b] |= 1 << c
        if owner or game.marks[0][b] | game.marks[1][b] == FULL:
            game.closed |= 1 << b
    game.player = turn - 1
    for p in (0, 1):
        if WINS[game.won[p]]:
            game.winner = p
    if pastMoveX and pastMoveY:
        b = (pastMoveY - 1) * 3 + pastMoveX - 1
        if not game.closed >> b & 1:
            game.target = b
    return game


def computer_turn(depth: int | None) -> None:
    from rate_moves import choose_move
    letter: str = "XO"[(turn == 2) != x_and_o_numbers]
    print(f"{letter} is thinking...", flush=True)
    board, cell = choose_move(current_game(), depth)
    x, y = board % 3 + 1, board // 3 + 1
    xInput, yInput = cell % 3 + 1, cell // 3 + 1
    print(f"{letter} plays board x{x} y{y}, square x{xInput} y{yInput}")
    placeMove(x, y, xInput, yInput)


def options() -> tuple[tuple[int, ...], int | None]:
    # The players the computer controls (1 moves first) and how far it looks.
    import argparse
    parser = argparse.ArgumentParser(description="Play Ultimate Tic-Tac-Toe in the terminal.")
    parser.add_argument("--ai", choices=("x", "o", "both"), type=str.lower, help="what the computer plays")
    parser.add_argument("--depth", type=int, help="moves the computer looks ahead")
    args = parser.parse_args()
    if args.depth is not None and args.depth < 1:
        parser.error("--depth must be at least 1")
    first, second = (2, 1) if x_and_o_numbers else (1, 2)    # who is X, who is O
    return {None: (), "x": (first,), "o": (second,), "both": (1, 2)}[args.ai], args.depth

def main() -> None:
    if "--solve" in sys.argv:  # solve-only mode, nothing is played
        import solve_position
        solve_position.main()
        return
    if "--3x3" in sys.argv:
        try:
            playStandardTTT()
        except (QuitGame, KeyboardInterrupt, EOFError):
            print("\nGame ended.")
        return
    computer, depth = options()
    try:
        if ask_to_import:
            answer: str = input("Would you like to import a game? (y/n): ").strip().lower()
            if answer == "q":
                raise QuitGame
            if answer == "y":
                askForBoardState()
        print("Press Ctrl+C to stop." if len(computer) == 2 else "Type q at any time to end the game.")
        drawGrid()
        while not gameDone:
            x: int
            y: int
            x, y = pastMoveX, pastMoveY
            if turn in computer:
                computer_turn(depth)
            elif x != 0 and y != 0 and isBoardOpen(x, y):
                takeMove()
            else:
                openMove()
    except (QuitGame, KeyboardInterrupt, EOFError):
        print("\nGame ended.")

if __name__ == "__main__":
    main()
