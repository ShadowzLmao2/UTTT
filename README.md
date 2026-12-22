# UTTT
Solving Ultimate Tic-Tac-Toe is the aim
The goal is to create opening theory and include the already solved endgame code to make the best AI assistant and opponent. 
The scope of the project includes:
- showing the amount of possible positions per turn and in total below 
- improving any program that solves the endgame by expanding the depth
- proving the best openings and temporarily good openings (until it is solved)
- ideally not using Monte Carlo code because I don't want to read it

Why this is coded in Python: this is my first Python project and wanted to learn how to code in Python
Now I vibecode in this. It's almost entirely vibecoded.

Notation: boards and squares are numbered 1-9 in reading order (1 2 3 on top, 5 in the middle). A game is one digit per move: the square played. When the player may move anywhere (including the first turn), write the board digit and then the square digit. For example, `554` means X plays the middle square of the middle board, then O plays square 4 of that board.
    
Number of possible gamestates per move (positions that match after rotating, flipping or transposing the board count once):
- Turn 1: 15
- Turn 2: 102
- Turn 3: 822
- Turn 4: 6,920
- Turn 5: 58,282
- Turn 6: 481,966
- Turn 7: 3,877,983
- Turn 8: 30,286,965
- Turn 9: 228,174,997

## How to run
### Set up (once)
The solver runs without this, but it is much faster with the C code built. It needs gcc.
    winget install BrechtSanders.WinLibs.POSIX.UCRT    # Windows, if you don't have gcc
    python build.py                                    # run again after changing uttt.c

### Play
    python gui.py                  # window with solver hints (first: pip install pygame)
    python main.py                 # two players in the terminal
    python standardttt.py          # ordinary 3x3 tic-tac-toe

### Solve a position
    python analyze.py              # enter a game code, or b to type in a board
    python analyze.py --cores 6    # choose how many CPU cores

### Test and time the solver
    python test_solve.py                         # check the answers are still correct
    python benchmark.py 30 33 36 --cores 6       # time the solver
    python retest_records.py 25 27 30            # re-time saved records (overwrites them)

### Records
    python hardest_solvable_position.py 30 --time 600    # search for hard positions for 10 minutes
    python shorten.py CODE                               # find a shorter code for a position
    python shorten.py --records                          # shorten all saved codes

Press q to stop a solve in analyze.py, the record search or a retest. Use Ctrl+C to stop benchmark.py.
