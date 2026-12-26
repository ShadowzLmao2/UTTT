# Works on solving the game and builds a lookup table: position -> best move.
#
#     python build_table.py                  start (or carry on) from the empty board, q stops
#     python build_table.py --from CODE      work on one position instead
#     python build_table.py --lookup CODE    print the stored move for a position
#     python build_table.py --leaf 36        open squares at which the exact solver takes over
#
# It uses proof-number search (df-pn) to answer "can the player to move at the
# start force a win?", and the exact solver for late positions.
# book.xz has one entry per position: the position and the move, nothing else.
#   - exactly solved positions: the best move (lost positions are left out)
#   - above that: a move that forces a win, or for the defender one that stops
#     the opponent from winning
# progress.xz holds the unfinished search, so it carries on where it stopped.
import os, sys
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core"))   # game and solver
import sys
sys.dont_write_bytecode = True  # no __pycache__ folders
import argparse
import lzma
import os
import pickle
import time
from itertools import islice

import solver as sg
from solve_position import from_moves
from game import Game, Move
from build_solver import DATA

# ---- position storage: packs a position, its result and best move into 18 bytes ----
# The player to move is stored as X, so loaded positions always have X to move.

SIZE: int = 18
CLOSED: int = 3 ** 9      # codes after the open boards: mine, theirs, drawn


def pack(game: Game, result: int, move: Move) -> bytes:
    me: int = game.player
    n: int = 0
    for b in range(9):
        if game.closed >> b & 1:
            code = CLOSED + (0 if game.won[me] >> b & 1 else 1 if game.won[1 - me] >> b & 1 else 2)
        else:
            code = sum(((game.marks[me][b] >> c & 1) + 2 * (game.marks[1 - me][b] >> c & 1)) * 3 ** c
                       for c in range(9))
        n = n * (CLOSED + 3) + code
    n = n * 10 + (9 if game.target is None else game.target)
    n = n * 3 + result + 1
    n = n * 81 + move[0] * 9 + move[1]
    return n.to_bytes(SIZE, "little")


def unpack(data: bytes) -> tuple[Game, int, Move]:
    n: int = int.from_bytes(data, "little")
    n, move = divmod(n, 81)
    n, result = divmod(n, 3)
    n, target = divmod(n, 10)
    game: Game = Game()
    game.target = None if target == 9 else target
    for b in reversed(range(9)):
        n, code = divmod(n, CLOSED + 3)
        if code >= CLOSED:
            game.closed |= 1 << b
            if code < CLOSED + 2:
                game.won[code - CLOSED] |= 1 << b
        else:
            for c in range(9):
                code, mark = divmod(code, 3)
                if mark:
                    game.marks[mark - 1][b] |= 1 << c
    return game, result - 1, divmod(move, 9)


# ---- smallest files: sort, keep only the differences, then compress ----

def write_positions(path: str, records: list[bytes]) -> None:
    # Replaces the file with these pack() records. Their order is not kept.
    out: bytearray = bytearray()
    last: int = 0
    for n in sorted({int.from_bytes(r, "little") for r in records}):
        gap: int = n - last
        last = n
        while gap >= 128:       # 7 bits per byte, high bit = more to come
            out.append(gap & 127 | 128)
            gap >>= 7
        out.append(gap)
    with open(path + ".tmp", "wb") as file:
        file.write(lzma.compress(bytes(out), preset=9))
    os.replace(path + ".tmp", path)     # a crash can't leave half a file


def read_positions(path: str) -> list[bytes]:
    with open(path, "rb") as file:
        data: bytes = lzma.decompress(file.read())
    records: list[bytes] = []
    n = gap = shift = 0
    for byte in data:
        gap |= (byte & 127) << shift
        shift += 7
        if byte < 128:
            n += gap
            records.append(n.to_bytes(SIZE, "little"))
            gap = shift = 0
    return records


# ---- the proof search ----

BOOK: str = os.path.join(DATA, "book.xz")
PROGRESS: str = os.path.join(DATA, "progress.xz")
INF: int = 10 ** 15         # proof number of something that can't be done
SAVE_EVERY: float = 300     # seconds
MAX_ENTRIES: int = 3_000_000    # unfinished positions kept before half are dropped

TERNARY: tuple[int, ...] = tuple(sum(3 ** c for c in sg.BITS[m]) for m in range(512))
INVERSE: tuple[tuple[int, ...], ...] = tuple(
    tuple(perm.index(i) for i in range(9)) for perm in sg.SYMMETRIES)


def canonical(game: Game) -> tuple[int, int]:
    # (code, symmetry): rotated and mirrored copies of a position share a code.
    me: int = game.player
    mine, theirs = game.marks[me], game.marks[1 - me]
    codes: list[int] = []
    for b in range(9):
        if game.closed >> b & 1:
            codes.append(CLOSED + (0 if game.won[me] >> b & 1 else 1 if game.won[1 - me] >> b & 1 else 2))
        else:
            codes.append(-1)
    best: int = -1
    symmetry: int = 0
    for s, (perm, image, back) in enumerate(zip(sg.SYMMETRIES, sg.IMAGES, INVERSE)):
        n: int = 0
        for new in range(9):
            b = back[new]
            code = codes[b]
            if code < 0:
                code = TERNARY[image[mine[b]]] + 2 * TERNARY[image[theirs[b]]]
            n = n * (CLOSED + 3) + code
        n = n * 10 + (9 if game.target is None else perm[game.target])
        if best < 0 or n < best:
            best, symmetry = n, s
    return best, symmetry


book: dict[int, int] = {}                   # code -> move (board * 9 + cell)
table: dict[int, tuple[int, int]] = {}      # code * 2 + attacking -> (proof, disproof)
solved_leaves: int = 0
saved_at: float = time.monotonic()
started: float = time.monotonic()


def remember(game: Game, move: Move, strong: bool) -> None:
    # strong: the move is known to be at least as good as any stored one
    code, s = canonical(game)
    if strong or code not in book:
        book[code] = sg.SYMMETRIES[s][move[0]] * 9 + sg.SYMMETRIES[s][move[1]]


def lookup(game: Game) -> Move | None:
    code, s = canonical(game)
    if code not in book:
        return None
    board, cell = divmod(book[code], 9)
    return INVERSE[s][board], INVERSE[s][cell]


def save() -> None:
    global saved_at
    write_positions(BOOK, [(code * 81 + move).to_bytes(SIZE, "little") for code, move in book.items()])
    with lzma.open(PROGRESS + ".tmp", "wb", preset=1) as file:
        pickle.dump(table, file)
    os.replace(PROGRESS + ".tmp", PROGRESS)
    saved_at = time.monotonic()


def load() -> None:
    if os.path.exists(BOOK):
        for record in read_positions(BOOK):
            code, move = divmod(int.from_bytes(record, "little"), 81)
            book[code] = move
    if os.path.exists(PROGRESS):
        with lzma.open(PROGRESS, "rb") as file:   # only load a file you made: pickle can run code
            table.update(pickle.load(file))


def legal_moves(game: Game) -> list[Move]:
    return [(b, c) for b in range(9) for c in range(9) if game.is_legal(b, c)]


def first_guess(game: Game, attacking: bool, leaf: int) -> tuple[int, int]:
    # (proof, disproof) for a position that has not been looked at.
    if game.winner is not None:
        return INF, 0                       # the player to move has lost
    if game.over or (attacking and not game.can_win(game.player)):
        return (INF, 0) if attacking else (0, INF)
    if sg.playable_empties(game) <= leaf:
        return 1, 1
    return 1, len(legal_moves(game))        # fewer replies looks easier to prove


def solve_leaf(game: Game, attacking: bool) -> tuple[int, int]:
    global solved_leaves
    result, move = sg.solve_now(game)
    solved_leaves += 1
    if len(sg.table) > 500_000:             # keep memory level
        sg.table.clear()
        sg.table[-1] = (0, 0, -1)           # tells fast_solve to keep its own table
    if result >= 0:
        remember(game, move, True)
    return (0, INF) if result >= (1 if attacking else 0) else (INF, 0)


def search(game: Game, attacking: bool, leaf: int, proof_limit: int, disproof_limit: int) -> None:
    # df-pn: work below this position until one of its numbers reaches its limit.
    # "proof" is the work still needed to show the player to move gets what they
    # want (a win if attacking, otherwise not losing).
    key: int = canonical(game)[0] * 2 + attacking
    sg.check_in()
    if sg.playable_empties(game) <= leaf:
        table[key] = solve_leaf(game, attacking)
        return
    children: list[tuple[Move, int, tuple[int, int]]] = []
    for move in legal_moves(game):
        game.play(*move)
        child: int = canonical(game)[0] * 2 + (not attacking)
        children.append((move, child, first_guess(game, not attacking, leaf)))
        game.undo()

    while True:
        numbers = [table.get(child, guess) for _, child, guess in children]
        proof: int = min(d for _, d in numbers)
        disproof: int = min(INF, sum(p for p, _ in numbers))
        best: int = min(range(len(numbers)), key=lambda i: numbers[i][1])
        if len(table) >= MAX_ENTRIES:       # dropped ones are just worked out again
            for old in list(islice(table, 0, None, 2)):
                del table[old]
        table[key] = proof, disproof
        if proof == 0:
            remember(game, children[best][0], attacking)
        if proof >= proof_limit or disproof >= disproof_limit:
            return
        second: int = min((d for i, (_, d) in enumerate(numbers) if i != best), default=INF)
        child_proof: int = INF if disproof_limit >= INF else disproof_limit - disproof + numbers[best][0]
        child_disproof: int = min(proof_limit, second + second // 4 + 1)    # switch less often
        game.play(*children[best][0])
        try:
            search(game, not attacking, leaf, child_proof, child_disproof)
        finally:
            game.undo()


def run(game: Game, leaf: int) -> None:
    import find_hard_positions as hardest     # for its q key reader
    key: int = canonical(game)[0] * 2 + 1
    plain = sg.check_in
    shown: float = 0.0
    with hardest.keyboard() as pressed:
        def check_in() -> None:
            nonlocal shown
            plain()
            if pressed():
                raise KeyboardInterrupt
            now: float = time.monotonic()
            if now - shown >= 1:
                shown = now
                print(f"\r{now - started:,.0f} s  {solved_leaves:,} endgames solved  {len(book):,} moves stored ",
                      end="", flush=True)
            if now - saved_at >= SAVE_EVERY:
                save()

        sg.check_in = check_in
        try:
            print("Working. Press q to stop and save.")
            search(game, True, leaf, INF, INF)
            if table[key][0] == 0:
                print("\nProved: the player to move can force a win.")
            else:                               # no win, so look for a draw
                search(game, False, leaf, INF, INF)
                print("\nProved: the player to move can force a draw, not a win."
                      if table[canonical(game)[0] * 2][0] == 0 else "\nProved: the player to move loses.")
        except KeyboardInterrupt:
            print("\nStopped.")
        finally:
            sg.check_in = plain
            save()
            print(f"Saved {len(book):,} moves to {BOOK}.")


def main() -> None:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description="Build a table of best moves.")
    parser.add_argument("--from", dest="start", default="", help="digit code to work from")
    parser.add_argument("--lookup", help="digit code to look up")
    parser.add_argument("--leaf", type=int, default=34, help="open squares for the exact solver")
    args: argparse.Namespace = parser.parse_args()
    try:
        game: Game = from_moves(args.start if args.lookup is None else args.lookup)
    except ValueError as error:
        parser.error(str(error))
    if game.over:
        parser.error("that game is already over")
    load()
    if args.lookup is None:
        run(game, args.leaf)
        return
    move: Move | None = lookup(game)
    print("Not in the table." if move is None else f"Board {move[0] + 1}, square {move[1] + 1}")


if __name__ == "__main__":
    main()
