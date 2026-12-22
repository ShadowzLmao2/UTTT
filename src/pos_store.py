# Packs a position, its result and best move into 18 bytes.
# The player to move is stored as X, so loaded positions always have X to move.
import lzma
import os

from game import Game, Move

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

def save(path: str, records: list[bytes]) -> None:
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


def load(path: str) -> list[bytes]:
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
