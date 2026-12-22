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

Run these from the `src` folder.

### Set up (once)
The solver runs without this, but it is much faster with the C code built. It needs gcc.

    winget install BrechtSanders.WinLibs.POSIX.UCRT    # Windows, if you don't have gcc
    python build.py                                    # run again after changing uttt.c

### Play

    python gui.py                  # window with solver hints (first: pip install pygame)
    python main.py                 # two players in the terminal
    python standardttt.py          # ordinary 3x3 tic-tac-toe

### GUI controls
Left click plays a move.

| Key | Action |
|---|---|
| Ctrl+Z, R | Undo, restart |
| Space | Auto move: a winning move if one is found, or a drawing move if a draw is best. Otherwise a move not known to lose, if there is one |
| I | Play against the computer: it takes O, press again for X, again to turn it off |
| +, - | Change how many moves ahead the computer looks (1 to 20) |
| H, T, A | Hints, top left, auto draw on or off |
| D, C | Dark mode, color blind mode |
| M | Print the moves so far as `board-square` pairs |
| P | Print the position in the game code notation above |
| F11, Esc | Fullscreen, quit |

With top left on, only one of each set of rotated or mirrored moves is highlighted. If you play one of the others early on, a "Rotate board" button turns the board so your move is on the highlighted square.

Against the computer, undo goes back to your own turn. It looks `AI_DEPTH` moves ahead (10 to start with, set at the top of `gui.py`; + and - change it while playing), and solves exactly once 30 or fewer squares are open, if it can within 5 seconds. Turn hints off (H) so the results do not give the answers away.

The GUI keeps checking the other moves after it finds a win. To stop at the first win, set `stop_at_win = True` in `config.py`.

### Solve a position

    python analyze.py              # enter a game code, or b to type in a board
    python analyze.py --cores 6    # choose how many CPU cores

### Look a few moves ahead

    python lookahead.py                   # rate every move from the start, 10 moves ahead
    python lookahead.py CODE              # from a game code
    python lookahead.py CODE --depth 12   # look further (much slower)

Each player's turn counts as one move. `WIN in N`, `LOSS in N` and `DRAW` are certain with best play. A number is only an estimate, where above 0 favors the player moving. Mirrored and rotated moves are listed once. Press Ctrl+C to stop.

### Test and time the solver

    python test_solve.py                         # check the answers are still correct
    python benchmark.py 30 33 36 --cores 6       # time the solver
    python retest_records.py 25 27 30            # re-time saved records (overwrites them)

### Records

    python hardest_positions.py 30                # search for hard positions until you press q (n moves to the next number)
    python hardest_positions.py 30 --time 600     # stop after 10 minutes
    python hardest_positions.py 30 --tries 1000   # stop after solving 1000 positions
    python hardest_positions.py 30 --cores 6      # choose how many CPU cores
    python hardest_positions.py 30 --start CODE   # build on a position of your choice
    python hardest_positions.py 2-81 --time 60    # 60 seconds per number, then start over
    python hardest_positions.py                   # carry on where you stopped
    python shorten.py CODE                                # find a shorter code for a position
    python shorten.py --records                           # shorten all saved codes

The number is how many squares are open. The hardest position is the one with the highest score (positions the solver searched), so luck with timing doesn't matter. It can't check every possible position: it samples them, mostly by changing hard ones, and learns which look promising. Rotated and mirrored copies of a position already tried are skipped. There is no time limit per position, and one still being solved when the search stops is dropped.

The hardest position for each number is saved in `hardest_positions_records.txt` and the second hardest in `hardest_positions_second_records.txt`. A later search builds on the saved record.

Press q to stop a solve in analyze.py, the record search or a retest. Use Ctrl+C to stop benchmark.py.

### Build a table of best moves

    python prove.py --from CODE      # solve from a position and store moves (q stops)
    python prove.py --lookup CODE    # show the stored move
