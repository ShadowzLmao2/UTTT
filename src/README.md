# UTTT

**Solving Ultimate Tic-Tac-Toe is the aim.**

The goal is to create opening theory and include the already solved endgame code to make the best AI assistant and opponent.

## Contents

- [About](#about)
- [Set up](#set-up)
- [Play](#play)
- [GUI](#gui)
- [Saving results](#saving-results)
- [Analysis tools](#analysis-tools)
- [Records](#records)
- [Settings](#settings)
- [Notation](#notation)
- [Number of positions](#number-of-positions)

## About

The scope of the project includes:

- showing the amount of possible positions per turn and in total ([below](#number-of-positions))
- improving any program that solves the endgame by expanding the depth
- proving the best openings and temporarily good openings (until it is solved)
- ideally not using Monte Carlo code because I don't want to read it

Why this is coded in Python: this is my first Python project and I wanted to learn how to code in Python. Now I vibecode in this. It's almost entirely vibecoded.

## Set up

Run all commands from the `src` folder. You need Python 3.10 or newer.

```sh
pip install pygame                                 # for the window
winget install BrechtSanders.WinLibs.POSIX.UCRT    # Windows, if you don't have gcc
python build.py                                    # build the C solver
```

The solver runs without building, but it is much faster built.

> **When to build again:** after `uttt.c` changes, after moving the project to another computer, or if the built library is missing. Close any open solver windows first.

## Play

| Command | What it does |
|---|---|
| `python gui.py` | Window with solver hints |
| `python main.py` | Two players in the terminal |
| `python main.py --ai o` | You are X, the AI is O |
| `python main.py --ai x` | The AI is X, you are O |
| `python main.py --ai both` | The AI plays itself |
| `python main.py --ai both --depth 8` | The AI looks exactly 8 moves ahead |
| `python standardttt.py` | Ordinary 3x3 tic-tac-toe |

Without `--depth`, the AI decides how far to look based on how long it takes. Press Ctrl+C to stop a game.

## GUI

### Mouse

| Action | Result |
|---|---|
| Left click a square | Play a move |
| Left click a setting in the controls list | Switch it, the same as its key (`-` and `+` change the AI depth) |
| Left click a move in the history | Go back to the position after that move (later moves are removed) |
| Mouse wheel | Scroll the move history |

### Keys

| Key | Action |
|---|---|
| Arrow keys | Choose a square (the first press shows the cursor) |
| Enter | Play the chosen square |
| O | Rotate Board, when the button is showing |
| Page Up / Page Down | Scroll the move history |
| Ctrl+Z | Undo |
| R | Restart |
| Space | Auto move: a winning move if one is found, or a drawing move if a draw is best. Otherwise a move not known to lose, if there is one |
| L | Load a position from its code |
| Ctrl+V | Load a copied position code straight away |
| I | Choose what the AI plays: O, then X, then both, then off |
| + / - | Change how many moves ahead the AI looks (1 to 20) |
| H | Hints on or off |
| T | Top left on or off |
| A | Auto draw on or off |
| D | Dark mode |
| C | Color blind mode |
| M | Print the moves so far as `board-square` pairs |
| P | Print the position code |
| F11 | Fullscreen |
| Esc | Quit |

### Top left

With top left on, only one of each set of rotated or mirrored moves is highlighted. If you play one of the others early on, a **Rotate Board** button turns the board so your move is on the highlighted square.

### Playing against the AI

- The AI looks `AI_DEPTH` moves ahead (10 to start with, set at the top of `gui.py`).
- Once 30 or fewer squares are open, it solves exactly if it can within 5 seconds.
- Undo goes back to your own turn.
- When the AI plays both sides, undoing or clicking the history switches it off.
- Turn hints off (H) so the results do not give the answers away.

The GUI keeps checking the other moves after it finds a win. To stop at the first win, set `stop_at_win = True` in `config.py`.

## Saving results

The GUI remembers solved results while it is open. Rotated and mirrored positions share them.

### On your device

Set `save_evaluations = True` in `config.py`. Results are written about once a minute and when you close the window.

### On GitHub

Each session's new results are uploaded as a new file, then removed from your device. Existing files are never changed.

1. Create a separate private repository with a README in it.
2. Create a fine-grained token for only that repository, with **Contents: Read and write**.
3. Run `setx GITHUB_TOKEN "your-token"` (Windows), then open a new terminal.
4. Set `github_evaluations = "yourname/repository"` in `config.py`.

Never put the token in a file in a repository. If an upload fails, the results stay on your device and are uploaded later.

## Analysis tools

### Solve a position

```sh
python analyze.py              # enter a position code, or b to type in a board
python analyze.py --cores 6    # choose how many CPU cores
python main.py --solve         # same as analyze.py
```

### Look a few moves ahead

```sh
python lookahead.py                   # rate every move from the start, 10 moves ahead
python lookahead.py CODE              # from a position code
python lookahead.py CODE --depth 12   # look further (much slower)
```

Each player's turn counts as one move. `WIN in N`, `LOSS in N` and `DRAW` are certain with best play. A number is only an estimate, where above 0 favors the player moving. Mirrored and rotated moves are listed once.

### Build a table of best moves

```sh
python prove.py                  # start or carry on from the empty board
python prove.py --from CODE      # work on one position
python prove.py --lookup CODE    # show the stored move
python prove.py --leaf 36        # open squares at which the exact solver takes over
```

### Test and time the solver

```sh
python test_solve.py                          # check the answers are still correct
python benchmark.py                           # default timing test
python benchmark.py 30 33 36 --cores 6        # choose open squares and CPU cores
python benchmark.py --games 20 --limit 60     # more games, longer time limit
```

Press Q to stop a solve in `analyze.py`, the record search or a retest, or to stop `prove.py`. Use Ctrl+C to stop `lookahead.py` and `benchmark.py`.

## Records

```sh
python hardest_pos.py 30                  # search until you press Q (N finishes up and moves on; N again skips)
python hardest_pos.py 30 --time 600       # stop after 10 minutes
python hardest_pos.py 30 --tries 1000     # stop after solving 1000 positions
python hardest_pos.py 30 --cores 6        # choose how many CPU cores
python hardest_pos.py 30 --start CODE     # build on a position of your choice
python hardest_pos.py 30 --no-shorten     # do not shorten new record codes (on by default)
python hardest_pos.py 2-81 --time 60      # 60 seconds per number, then start over
python hardest_pos.py 9-45 --time 600 --split 3   # three numbers at once, sharing the cores
python hardest_pos.py                     # carry on where you stopped
python retest.py                                 # re-time all saved records (overwrites them)
python shorten.py CODE                          # find a shorter code for a position
python shorten.py                               # shorten all saved codes
```

The number is how many squares are open. Add `--restart` to start a list of numbers from the beginning again.

The hardest position is the one with the highest score (positions the solver searched), so luck with timing doesn't matter. The search can't check every possible position: it samples them, mostly by changing hard ones, and learns which look promising. Rotated and mirrored copies of a position already tried are skipped.

The hardest position for each number is saved in `hardest_pos_records.txt` and the second hardest in `hardest_pos_second_records.txt`.

## Settings

All of these are in `config.py`.

| Setting | What it does when turned on |
|---|---|
| `simplify_table` | Makes the terminal board take up less space |
| `ask_to_import` | Asks whether you want to type in a position first |
| `x_and_o_numbers` | Swaps X and O in the terminal games |
| `track_moves` | Records the moves in the 3x3 game |
| `display_moves` | Lists the moves at the end of the 3x3 game |
| `auto_draw` | Ends the game as a draw once nobody can win |
| `stop_at_win` | Stops the GUI checking other moves once it finds a win |
| `save_evaluations` | Keeps the GUI's results between runs |
| `github_evaluations` | A repository name (not on/off) for keeping results on GitHub |

## Notation

Boards and squares are numbered 1-9 in reading order:

```
1 2 3
4 5 6
7 8 9
```

A position code is one digit per move: the square played. When the player may move anywhere (including the first turn), write the board digit and then the square digit.

For example, `554` means X plays the middle square of the middle board, then O plays square 4 of that board.

## Number of positions

Possible positions after each turn. Positions that match after rotating, flipping or transposing the board count once.

| Turn | Positions |
|---:|---:|
| 1 | 15 |
| 2 | 102 |
| 3 | 822 |
| 4 | 6,920 |
| 5 | 58,282 |
| 6 | 481,966 |
| 7 | 3,877,983 |
| 8 | 30,286,965 |
| 9 | 228,174,997 |
