# UTTT

**Solving Ultimate Tic-Tac-Toe is the aim.**

The goal is to create opening theory and include the already solved endgame code to make the best AI assistant and opponent.

## Play it

**https://shadowzlmao2.github.io/UTTT/**

Works in any browser, on a computer or a phone. Nothing to install.

1. Open the link. You are X, X goes first, and the computer plays O on Hard.
2. Tap a square to move. The square you pick inside a small board decides which board your opponent plays in next: top-left square sends them to the top-left board.
3. If that board is already won or full, they can play in any open board.
4. Win a small board with three in a row. Win the game with three small boards in a row.

Under the board:

- **New**, **Undo**, **Redo**: start over or step through the moves.
- **Hints**: rate the moves you can make.
- The first list picks the opponent: computer as O or X, two players, online, analysis board, or computer vs computer.
- The second list picks the strength: Easy, Medium or Hard.

**With a friend online:** pick *Online with a friend*, press *Create a game* and send them the code (or use *Share*). They type it in and press *Join*.

When several moves are mirror images or rotations of each other, the website's computer plays the one nearest the top left. **Show mirror moves** fades the repeats, so you can see which moves are really different.

Either player can press **Offer draw**. The game is drawn if the other presses **Accept draw**; **Decline**, or making a move, turns it down.

## Main menu and online play

The desktop GUI (`UTTT.pyw` or `python run/gui.py`) opens on a menu: play the computer (then pick X, which goes first, or O), two players, play online, analysis board, or computer vs computer. Press **N**, or use Settings, to get back to it. To skip it and start on the board, set `main_menu = False` in `core/config.py`; **N** still opens it.

**Online with a friend:** one player picks *Play Online* → *Create a Game* (on the web page: *Online with a friend*) and shares the 12-character code; the other types it and joins. The PC version and the web version can play each other, and neither needs anything installed. Moves go through [EMQX's free public relay](https://www.emqx.com/en/mqtt/public-mqtt5-broker), encrypted and signed from end to end. The code is the password: share it only with the person you want to play. Without it, nobody (the relay included) can read the game or add moves to it. The relay can still see that two addresses are talking, and could block them. The players never connect to each other directly. Two-person games (online or on one computer) show no eval or hints and nothing is solved.

## Play in a browser or on a phone

See [MOBILE.md](MOBILE.md) for installing it as an app.

`docs/index.html` is the game as one web page, with the C solver compiled to WebAssembly. Open the file in a browser, or put it online with GitHub Pages: in the repository's **Settings → Pages**, choose **Deploy from a branch**, branch `main`, folder `/docs`. The address is then `https://shadowzlmao2.github.io/UTTT/`.

It has both players or the computer on either side, three strengths, hints on each move, the eval bar, undo and redo. It does not have the desktop GUI's saved results, position loading or learned AI. It solves exactly once 32 or fewer squares are open on Hard.

To rebuild it after changing `core/uttt.c`, a switch in `core/config.py`, `data/weights.bin` or `web/page.html`, run `python run/build_web.py` (needs clang and wasm-ld from LLVM).

## Use your computer's solver from your phone

On the computer, build the solver once (`python build_solver.py` in `run`), then:

```sh
python phone.py
```

It prints a link and a 12-character code.

- **From anywhere:** open the link on your phone once, or type the code into the box on the web page. The page remembers it. Questions and answers go through the same encrypted relay as online play, so no shared network, router setting or extra app is needed. This uses the website, so GitHub Pages has to be on (see above).
- **Same Wi-Fi, without the website:** open the `http://` address it also prints, and allow Python on private networks if Windows asks. This way is not encrypted; do not forward the port on your router.

The phone sends every position by itself and shows the computer's answer: exact up to 46 open squares (`--limit`), a deeper estimate before that. On Hard, the computer player uses the proven move. Answers are also printed and kept in `text/phone.txt`. Keep the code to yourself (it is in `data/pc_code.txt`): anyone with it can make your computer solve positions. The computer has to stay on and awake.

## Contents

- [Play it](#play-it)
- [About](#about)
- [Set up](#set-up)
- [Play](#play)
- [GUI](#gui)
- [Saving results](#saving-results)
- [Analysis tools](#analysis-tools)
- [Records](#records)
- [Slowest positions](#slowest-positions)
- [Files](#files)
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

Run all commands from the `run` folder. You need Python 3.10 or newer.

```sh
pip install pygame                                 # for the window
winget install BrechtSanders.WinLibs.POSIX.UCRT    # Windows, if you don't have gcc
python build_solver.py                                    # build the C solver
```

The solver runs without building, but it is much faster built.

> **When to build again:** after `uttt.c` changes, after moving the project to another computer, or if the built library is missing. Close any open solver windows first.

## Play

| Command | What it does |
|---|---|
| `python gui.py` | Window with solver hints |
| `python play_terminal.py` | Two players in the terminal |
| `python play_terminal.py --ai o` | You are X, the AI is O |
| `python play_terminal.py --ai x` | The AI is X, you are O |
| `python play_terminal.py --ai both` | The AI plays itself |
| `python play_terminal.py --ai both --depth 8` | The AI looks exactly 8 moves ahead |
| `python play_terminal.py --3x3` | Ordinary 3x3 tic-tac-toe |

Without `--depth`, the AI decides how far to look based on how long it takes. Press Ctrl+C to stop a game.

## GUI

### Mouse

| Action | Result |
|---|---|
| Left click a square | Play a move |
| Left click a button | The same as pressing its key |
| Left click **AI Plays X** (or O) above the moves | The computer takes that side. Click it again to stop |
| Left click a move in the Moves list | Show the position after that move. Later moves stay, faded, so you can click forward again. Playing a different move replaces them |

### Keys

| Key | Action |
|---|---|
| Arrow keys | Choose a square (the first press shows the cursor) |
| Enter | Play the chosen square |
| O | Rotate Board, when the button is showing |
| Page Up / Page Down | Scroll the Moves list |
| Ctrl+Z | Undo |
| Ctrl+Shift+Z | Redo |
| R | Restart |
| Space | Auto move: the move with the best evaluation. A proven draw is only taken if no move that could still win is rated as high (ties are picked at random) |
| L | Load a position from its code |
| E | Set up a position: pick X, O or Erase (or press X, O, Backspace) and click squares, right click erases, choose who moves and where, then Enter (Esc cancels). Ctrl+Z undoes and Ctrl+Y or Ctrl+Shift+Z redoes. P then prints an 83 character code that L loads. The editor says whether a real game could reach the position. X won, O won and Draw mark a whole board, and the editor chooses what is inside it, and Fill in (F) adds marks to other boards when the position needs them to be reachable |
| Ctrl+V | Load a copied position code straight away |
| I | Choose what the AI plays: O, then X, then both, then off |
| + / - | Change how many moves ahead the AI and the evaluations look (1 to 20; starts at 15, and each 2 more is about 10 times slower) |
| H | Hints on or off |
| S | AI style: Search or Learned |
| T | Top left on or off |
| A | Auto draw on or off |
| D | Dark mode |
| C | Color blind mode |
| M | Print the moves so far as `board-square` pairs |
| P | Print the position code |
| W | Switch between the normal and small (720p) window |
| Page Up / Page Down | Page through the move history |
| F11 | Fullscreen |
| Esc | Open or close the settings screen (clicking outside it also closes it) |

The buttons on the right are for playing. The settings screen (Esc) has the computer player, game and display options, printing, and Quit. Every key above works without opening it.

### Evaluations

A move the solver has no answer for yet shows an evaluation from -1 to 1: above 0 is good for X, below 0 is good for O. It comes from looking ahead as far as the depth setting (15 to start with; evaluations round odd numbers down). On the board, each number is written in the color of the player it favors, stronger the further it is from 0. The depth reached so far is shown beside it. The bar stretches small leads so they can be seen, so go by the number for how big one is. Only ±1.00 is certain; anything between is an estimate, and early in the game it stays close to 0. What is found in later positions is passed back to the moves that led there, so it is still shown after an undo.

The eval bar left of the board works like a chess engine's: the light part is X's share and the dark part O's, with the size of the lead written at the leader's end (1-0, 0-1 or ½-½ once decided). It is hidden when hints are off.

### Top left

With top left on, only one of each set of rotated or mirrored moves is highlighted. If you play one of the others early on, a **Rotate Board** button turns the board so your move is on the highlighted square.

### Playing against the AI

- The AI looks `AI_DEPTH` moves ahead (15 to start with, set at the top of `gui.py`).
- Once 30 or fewer squares are open, it solves exactly if it can within 5 seconds.
- Undo goes back to your own turn, and redo goes forward to it.
- **AI Style** (S): Search is the usual AI. Learned uses a small neural net, about as strong as the search at depth 5, until 30 squares are open.
- Finished games against the AI are saved in `data/played.txt`, and the learned AI studies them the next time you train it.

### The learning AI

```
python run/learn.py                        # play itself and learn, until Q
python run/learn.py train --minutes 30
python run/learn.py match 100 --depth 6    # learned AI against the search AI
```

It plays itself to 36 open squares, the exact solver says who wins with perfect play, and the net moves toward that. To watch two AIs in the window, set AI Plays to Both. Weights are in `data/odds.json`.
- When the AI plays both sides, undoing, redoing or clicking the history switches it off.
- Turn hints off (H) so the results do not give the answers away.

The solver first checks every move for a win, so wins show early. A move that is not one says "No Win" until it is known to be a draw or a loss.

The GUI keeps checking the other moves after it finds a win. To stop at the first win, set `stop_at_win = True` in `core/config.py`.

## Saving results

The GUI remembers solved results while it is open. Rotated and mirrored positions share them.

### On your device

Saving is on by default (`save_evaluations` in `core/config.py`). Proven results, and the estimates (in `estimates.pkl.gz`), are written about once a minute and when you close the window.

### On GitHub

Each session's new results are uploaded as a new file, then removed from your device. Existing files are never changed.

1. Create a separate private repository with a README in it.
2. Create a fine-grained token for only that repository, with **Contents: Read and write**.
3. Run `setx GITHUB_TOKEN "your-token"` (Windows), then open a new terminal.
4. Set `github_evaluations = "yourname/repository"` in `core/config.py`.

Never put the token in a file in a repository. If an upload fails, the results stay on your device and are uploaded later.

## Analysis tools

### Solve a position

```sh
python solve_position.py              # enter a position code, or b to type in a board
python solve_position.py --cores 6    # choose how many CPU cores (default: all)
python play_terminal.py --solve         # same as solve_position.py
```

### Look a few moves ahead

```sh
python rate_moves.py                   # rate every move from the start, 10 moves ahead
python rate_moves.py CODE              # from a position code
python rate_moves.py CODE --depth 12   # look further (much slower)
```

Each player's turn counts as one move. `WIN in N`, `LOSS in N` and `DRAW` are certain with best play. A number is only an estimate, where above 0 favors the player moving. Mirrored and rotated moves are listed once.

### Build a table of best moves

```sh
python build_table.py                  # start or carry on from the empty board
python build_table.py --from CODE      # work on one position
python build_table.py --lookup CODE    # show the stored move
python build_table.py --leaf 36        # open squares at which the exact solver takes over
```

### Test and time the solver

```sh
python benchmark.py --test                          # check the answers are still correct
python benchmark.py --speedups                      # time each speed-up switch in config.py
python benchmark.py                           # default timing test
python benchmark.py 30 33 36 --cores 6        # choose open squares and CPU cores
python benchmark.py --games 20 --limit 60     # more games, longer time limit
python benchmark.py --seed 2                  # different random games
python benchmark.py --warmup 5                # warm up for longer (0 turns it off)
```

Press Q to stop a solve in `solve_position.py`, the record search or a retest, or to stop `build_table.py`. Use Ctrl+C to stop `rate_moves.py` and `benchmark.py`.

## Records

### Find hard positions

```sh
python run/hardPos.py 30                  # search until you press Q (N finishes up and moves on; N again skips)
python run/hardPos.py 30 --time 600       # stop after 10 minutes
python run/hardPos.py 30 --tries 1000     # stop after solving 1000 positions
python run/hardPos.py 30 --cores 6        # choose how many CPU cores
python run/hardPos.py 30 --start CODE     # build on a position of your choice
python run/hardPos.py --add CODE                # check your own position, save it if hard enough
python run/hardPos.py 30 --no-shorten     # do not shorten new record codes (on by default)
python run/hardPos.py 2-81 --time 60      # 60 seconds per number, then start over
python run/hardPos.py 40-30 --tries 500   # count down
python run/hardPos.py 36,38,20-25 --time 600 --tries 1000   # whichever limit comes first
python run/hardPos.py 9-45 --time 600 --split 3             # three numbers at once, sharing the cores
python run/hardPos.py                     # carry on where you stopped
```

The number is how many squares are open. Add `--restart` to start a list of numbers from the beginning again. Progress is saved in `progress.txt`. Every number of open squares also remembers its solved positions (in `data/searched`) and totals, so no position is solved twice. `python run/hardPos.py --progress` shows them.

The search cannot check every possible position. It samples them, mostly by changing hard ones, and learns which look promising. Rotated and mirrored copies of a position already tried are skipped.

The hardest position for each number is saved in `records.txt` and the second hardest in `second_records.txt`.

### Score

The score estimates how long a position takes to solve, in microseconds on a standard computer. The hardest position is the one with the highest score.

It is worked out from counts of the solver's work instead of a stopwatch, so it does not change with luck. It is an estimate: positions with close scores may time in the other order.

- The speed of each version of the code is measured once and saved in `speed.txt`. Close other programs while it measures.
- Copy that file with the code so another computer gives the same scores. Both computers need the C solver built.
- For the same position, a lower score means better code. Differences of a few percent between versions are not reliable.
- After changing `uttt.c`, run `python build_solver.py` before measuring anything.

### Retest

```sh
python run/retest.py                 # solve every record again
python run/retest.py 25 27 30        # only these numbers of open squares
python run/retest.py 9-20            # a range
python run/retest.py 40-30           # a range backwards
python run/retest.py 9-20 30,35      # ranges and numbers together
python run/retest.py --back          # look for harder records
python run/retest.py --back 9-28     # the same, for a range
python run/retest.py --fill          # improve outlier records
python run/retest.py --fill 20-35 --time 300   # a range, up to 300 s on each
```

Retesting **overwrites** each record's time and score, even if the new time is shorter. Copy the records file first to keep the old values.

With `--back`, wherever a record takes longer than the next one (which has more open squares), one move is taken back in every possible way and each result is solved. Any that beats a record is saved.

With `--fill`, an outlier is a record with a lower score than one with fewer open squares, or a missing number. X's and O's are removed from a harder record above it until the open squares match, and any harder result is saved. If that is not enough, it changes the last moves of hard records until the time runs out.

### Shorten codes

```sh
python run/retest.py --shorten CODE               # find a shorter code for a position
python run/retest.py --shorten                    # shorten all record codes
python run/retest.py --shorten CODE --time 120    # search longer (default 60 s per code)
```

## Slowest positions

`slow_pos.txt` keeps up to 3 of the slowest positions for each number of open squares, with the time, CPU cores used and code. A new one needs at least 1 second.

- `solve_position.py` adds a position that takes that long to solve.
- `benchmark.py` times the saved positions again, and adds slow random ones. It only updates the file when using 1 core.

These are ranked by measured time, so unlike the score they depend on the computer and vary between runs.

## Openings

`rate_moves.py --openings` has the AI rate every opening up to 5 moves (mirrored ones once).

```sh
python rate_moves.py --openings                # 5 moves, searching 12 moves past them
python rate_moves.py --openings --depth 14     # better ratings, much slower
python rate_moves.py --openings --moves 3      # quick
python rate_moves.py --openings --cores 4      # how many CPU cores to use
```

Press Q to stop. Finished searches are kept in `openings_search.txt`, so the next run at the same depth carries on. Ratings go to `openings.txt`. They are the AI's estimates, not proof. Where a search proves that a side loses, the opening is written to `openings_losses.txt` straight away and never searched again.

## Settings

All of these are in `core/config.py`.

`ai_openings` makes the GUI's AI follow openings. Each is a line of moves from the start of the game, for both players, in the [notation](#notation) below:

```python
ai_openings: list[str] = ["551", "559"]
```

While the game so far matches the start of a line, the AI plays its next move. The first matching line wins. After the line ends, or once you play something else, the AI thinks for itself.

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
| `small_optimizations` | Small speedups that need no extra memory, in `rate_moves.py --openings`. On by default |
| `more_cache` | Keeps repeated results in memory: a few hundred KB more for a 4-move listing, to save hundredths of a second. Off by default |
| `lazy_sort`, `split_scoring`, `hide_tls` | C solver speed-ups that have been timed. On by default |
| `history`, `reply_history` | C solver tries moves that worked before first. On by default |
| `own_small_table` | Cores sharing a solve each keep their own table for late positions. On by default |
| `small_table_mb`, `small_table_alone_mb` | Size of the late-position table: shared (4) and per thread (1), in MB |
| `team_search`, `side_killers`, `blockers`, `closed_boards`, `four_way` | C solver ideas that have not paid off. Off by default |
| `look_ahead`, `small_from`, `blockers_upto`, `team_upto` | C solver numbers to experiment with. 65, 59, 81 and 58 by default |

After changing a C solver setting, run `python build_solver.py` again.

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
| 10 | 1,662,247,775 |
15 is estimated to be 20 trillion

## Files

| Folder | What it holds |
|---|---|
| `run` | Every program you start, and the settings |
| `core` | The rules and the solver |
| `text` | Records and other readable results |
| `data` | Weights, books and saved evaluations |

| File | What it holds |
|---|---|
| `core/game.py` | Rules of the game |
| `core/solver.py` | The exact solver, also on several CPU cores |
| `core/uttt.c` | The same search in C |
| `run/build_solver.py` | Build and use the C solver |
| `run/gui.py` | The window, and saving its results |
| `run/play_terminal.py` | Terminal games |
| `run/solve_position.py` | Solve one position, and keep the slowest ones |
| `run/rate_moves.py` | Rate moves a few turns ahead, and rate openings |
| `run/build_table.py` | Build a table of best moves |
| `run/hardPos.py`, `run/retest.py` | Records, and shortening their codes |
| `run/benchmark.py` | Timing and correctness tests |
| `run/learn.py` | The learning AI: odds, training and matches |
| `run/train.py`, `run/train_early_ai.py` | Older training |
| `core/config.py` | Settings |
| `OPTIMIZATION_LOG.md` | Notes on past speed changes |

