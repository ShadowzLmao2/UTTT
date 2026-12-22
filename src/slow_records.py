# Keeps the positions that took longest to solve, for benchmark.py.
# slow_pos.txt has the slowest few for each number of open squares:
# open squares, seconds, CPU cores used, game code.
import copy
import os

from game import Game, Move

FILE: str = os.path.join(os.path.dirname(os.path.abspath(__file__)), "slow_pos.txt")
KEEP: int = 3               # positions kept for each number of open squares
MIN_SECONDS: float = 1.0    # quicker ones aren't worth keeping
Row = tuple[float, int, str]        # seconds, cores, code


def load() -> dict[int, list[Row]]:
    records: dict[int, list[Row]] = {}
    if os.path.exists(FILE):
        with open(FILE) as file:
            for line in file:
                parts = line.split()
                if len(parts) == 4 and parts[0].isdigit():
                    records.setdefault(int(parts[0]), []).append((float(parts[1]), int(parts[2]), parts[3]))
    return records


def add(empties: int, seconds: float, code: str, cores: int = 1) -> bool:
    # Save a position, or give a saved one its new time. True if it is in the file now.
    records = load()
    rows = records.get(empties, [])
    known = any(row[2] == code for row in rows)
    if not code or (not known and seconds < MIN_SECONDS):
        return False
    rows = [row for row in rows if row[2] != code]
    rows.append((seconds, cores, code))
    records[empties] = sorted(rows, reverse=True)[:KEEP]
    with open(FILE + ".tmp", "w") as file:
        file.write("open  seconds  cores  code\n")
        for number in sorted(records):
            for taken, used, saved in records[number]:
                file.write(f"{number:>4}  {taken:>7.2f}  {used:>5}  {saved}\n")
    os.replace(FILE + ".tmp", FILE)
    return any(row[2] == code for row in records[empties])


def code_of(game: Game) -> str:
    # The game code of a position, or "" if none can be found.
    import solve_game as sg
    if sum(bin(m).count("1") for marks in game.marks for m in marks) != len(game.history):
        from shorten import shorten     # typed in as a board, so find moves that reach it
        return shorten("", 10, game)[0]
    copied: Game = copy.deepcopy(game)
    moves: list[Move] = []
    while copied.history:
        board: int = copied.history[-1][0]
        after: int = copied.marks[1 - copied.player][board]
        copied.undo()
        moves.append((board, (after ^ copied.marks[copied.player][board]).bit_length() - 1))
    return sg.encode(Game(), moves[::-1])
