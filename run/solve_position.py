# Solve mode: enter a position, get the perfect-play result.
#     python solve_position.py [code] [--cores N]
import os, sys
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core"))   # game and solver
import sys
import copy
import os
import re
import time
import play_terminal as text_game     # rules for typed boards
import solver as sg
from game import Game, WINS, FULL
from collections.abc import Iterator
from game import Move
from build_solver import TEXT


# Slowest solved positions, for benchmark.py.
# slow_pos.txt: open squares, seconds, cores, code.
SLOW_FILE: str = os.path.join(TEXT, "slow_pos.txt")
KEEP: int = 3               # kept per open count
MIN_SECONDS: float = 1.0    # quicker ones aren't worth keeping
Row = tuple[float, int, str]        # seconds, cores, code


def load_slow() -> dict[int, list[Row]]:
    records: dict[int, list[Row]] = {}
    if os.path.exists(SLOW_FILE):
        with open(SLOW_FILE) as file:
            for line in file:
                parts = line.split()
                if len(parts) == 4 and parts[0].isdigit():
                    records.setdefault(int(parts[0]), []).append((float(parts[1]), int(parts[2]), parts[3]))
    return records


def add_slow(empties: int, seconds: float, code: str, cores: int = 1) -> bool:
    # Save or update; True if kept.
    records = load_slow()
    rows = records.get(empties, [])
    known = any(row[2] == code for row in rows)
    if not code or (not known and seconds < MIN_SECONDS):
        return False
    rows = [row for row in rows if row[2] != code]
    rows.append((seconds, cores, code))
    records[empties] = sorted(rows, reverse=True)[:KEEP]
    with open(SLOW_FILE + ".tmp", "w") as file:
        file.write("open  seconds  cores  code\n")
        for number in sorted(records):
            for taken, used, saved in records[number]:
                file.write(f"{number:>4}  {taken:>7.2f}  {used:>5}  {saved}\n")
    os.replace(SLOW_FILE + ".tmp", SLOW_FILE)
    return any(row[2] == code for row in records[empties])


def code_of(game: Game) -> str:
    # Code of a position, or "".
    if sum(bin(m).count("1") for marks in game.marks for m in marks) != len(game.history):
        from retest import shorten     # typed board: find moves
        return shorten("", 10, game)[0]
    copied: Game = copy.deepcopy(game)
    moves: list[Move] = []
    while copied.history:
        board: int = copied.history[-1][0]
        after: int = copied.marks[1 - copied.player][board]
        copied.undo()
        moves.append((board, (after ^ copied.marks[copied.player][board]).bit_length() - 1))
    return sg.encode(Game(), moves[::-1])


# Print as 9x9 text.
def show(game: Game) -> None:
    for y in range(9):
        row: str = ""
        for x in range(9):
            b: int
            c: int
            b, c = y // 3 * 3 + x // 3, y % 3 * 3 + x % 3
            mark: str = "-"
            for p in (0, 1):
                if (game.marks[p][b] >> c | game.won[p] >> b) & 1:
                    mark = "XO"[p]
            row += mark + (" | " if x in (2, 5) else "")
        print(row)
        if y in (2, 5):
            print("----+-----+----")


def from_moves(text: str) -> Game:
    # Game from digits, e.g. '554'.
    digits: str = "".join(text.split())
    if not re.fullmatch(r"[1-9]*", digits):
        raise ValueError("moves are written with the digits 1-9 only")
    game: Game
    rest: Iterator[str]
    game, rest = Game(), iter(digits)
    for digit in rest:
        if game.over:
            raise ValueError("there are moves after the end of the game")
        if game.target is None:     # board digit, then square
            board: int
            digit: str | None
            board, digit = int(digit) - 1, next(rest, None)
            if digit is None:
                raise ValueError("the last move is missing its square")
        else:
            board = game.target
        if not game.play(board, int(digit) - 1):
            raise ValueError(f"illegal move: board {board + 1}, square {digit}")
    return game


# Typed-in board as a Game.
def from_board() -> Game:
    # Ask for every square.
    for column in text_game.grid:
        column[:] = [0] * 9
    text_game.largeGrid[:] = [0] * 9
    text_game.gameDone = False
    text_game.askForBoardState()
    game: Game = Game()
    for b in range(9):
        left: int
        top: int
        left, top = b % 3 * 3, b // 3 * 3
        owner: int = text_game.largeGrid[b]
        if owner:
            game.won[owner - 1] |= 1 << b
        else:
            for c in range(9):
                value: int = text_game.grid[left + c % 3][top + c // 3]
                if value:
                    game.marks[value - 1][b] |= 1 << c
        if owner or game.marks[0][b] | game.marks[1][b] == FULL:
            game.closed |= 1 << b
    game.player = text_game.turn - 1
    for p in (0, 1):
        if WINS[game.won[p]]:
            game.winner = p
    if text_game.pastMoveX and text_game.pastMoveY:
        b: int = (text_game.pastMoveY - 1) * 3 + text_game.pastMoveX - 1
        if not game.closed >> b & 1:
            game.target = b
    return game


# Run report(); q stops.
def report_until_q(game: Game, cores: int) -> None:
    import hardPos as hardest     # it imports this file
    plain = sg.check_in
    with hardest.keyboard() as pressed:
        def check_in() -> None:
            plain()
            if pressed():
                raise KeyboardInterrupt
        sg.check_in = check_in
        try:
            report(game, cores)
        finally:
            sg.check_in = plain


# Print result, best move and a line.
def report(game: Game, cores: int = 1) -> None:
    show(game)
    if game.over:
        print("This game is already over.")
        return
    player: str = "XO"[game.player]
    empties: int = sg.playable_empties(game)
    print(f"{player} to move, {empties} playable squares. Solving (press q to stop)...")
    if empties > 38:
        print("This is a very early position, so it may never finish.")
    start: float
    sg.nodes, start = 0, time.perf_counter()
    result: int
    move: Move
    result, move = sg.solve_parallel(game, cores)
    seconds: float = time.perf_counter() - start
    words: dict[int, str] = {1: f"{player} wins", 0: "draw", -1: f"{player} loses"}
    print(f"Result with perfect play: {words[result]}")
    print(f"Best move: board {move[0] + 1}, square {move[1] + 1}   ({seconds:.3f} s, {sg.nodes:,} positions)")
    if seconds >= MIN_SECONDS and add_slow(empties, seconds, code_of(game), cores):
        print("Saved as one of the slowest positions, for benchmark.py.")
    line: list[Move]
    played: int
    line, played = [], 0
    while not game.over:
        move = sg.solve_parallel(game, cores)[1]
        line.append(move)
        game.play(*move)
        played += 1
    for _ in range(played):
        game.undo()
    print("One line of perfect play (add to the end of your code):", sg.encode(game, line))


def chosen_cores() -> int:
    # '--cores N'
    if "--cores" in sys.argv:
        try:
            return max(1, int(sys.argv[sys.argv.index("--cores") + 1]))
        except (IndexError, ValueError):
            print("--cores needs a number, using the default.")
    return sg.DEFAULT_CORES


def given_code() -> str:
    # A position written on the command line, or "".
    args: list[str] = sys.argv[1:]
    if "--cores" in args:
        at: int = args.index("--cores")
        del args[at:at + 2]
    return "".join(args)


def main() -> None:
    cores: int = chosen_cores()
    code: str = given_code()
    if code:        # solve that one and leave
        try:
            report_until_q(from_moves(code), cores)
        except ValueError as error:
            print(error)
        except KeyboardInterrupt:
            print("\nStopped solving.")
        finally:
            sg.shutdown()
        return
    print(f"Solve mode, using up to {cores} CPU cores. Type q to quit.")
    try:
        while True:
            text: str = input("\nEnter the moves so far, or 'b' to enter a board: ").strip()
            if text.lower() == "q":
                break
            try:
                report_until_q(from_board() if text.lower() == "b" else from_moves(text), cores)
            except ValueError as error:
                print(error)
            except KeyboardInterrupt:
                print("\nStopped solving.")
    except (text_game.QuitGame, KeyboardInterrupt, EOFError):
        pass
    finally:
        sg.shutdown()


if __name__ == "__main__":
    main()
