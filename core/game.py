# Ultimate Tic-Tac-Toe rules. Boards and cells are numbered 0-8, row by row.
# Each small board is stored as a 9-bit number per player, which is fast to check.

Move = tuple[int, int]  # (board, cell)

LINES: tuple[int, ...] = (0o007, 0o070, 0o700, 0o111, 0o222, 0o444, 0o421, 0o124)
WINS: tuple[bool, ...] = tuple(any(m & line == line for line in LINES) for m in range(512))
FULL: int = 0o777


# One game. Bit n of a 9-bit number stands for cell n (or board n).
# `x >> n & 1` reads a bit, `x |= 1 << n` sets it.
class Game:
    def __init__(self) -> None:
        self.marks: list[list[int]] = [[0] * 9, [0] * 9]  # marks[player][board]
        self.won: list[int] = [0, 0]                # boards each player has won
        self.closed: int = 0                  # boards that are won or full
        self.player: int = 0                  # 0 is X, 1 is O
        self.target: int | None = None               # board to play in, None means any
        self.winner: int | None = None
        self.history: list[tuple[int, int, int, int, int | None]] = []
        self.auto_draw: bool = False     # end the game once nobody can win

    @property
    def over(self) -> bool:
        if self.winner is not None or self.closed == FULL:
            return True
        return self.auto_draw and not (self.can_win(0) or self.can_win(1))

    def can_win(self, player: int) -> bool:
        # True if this player could still get three boards in a row.
        possible: int = self.won[player]
        for board in range(9):
            # an open board is possible if some line on it has no opposing mark
            if not self.closed >> board & 1 and WINS[FULL & ~self.marks[1 - player][board]]:
                possible |= 1 << board
        return WINS[possible]

    # True if the player to move may play this square.
    def is_legal(self, board: int, cell: int) -> bool:
        if self.over or self.closed >> board & 1:
            return False
        if self.target is not None and board != self.target:
            return False
        return not (self.marks[0][board] | self.marks[1][board]) >> cell & 1

    # Make a move. Returns False, changing nothing, if it is illegal.
    def play(self, board: int, cell: int) -> bool:
        if not self.is_legal(board, cell):
            return False
        p: int = self.player
        # Save only what this move can change, so undo() can restore it.
        self.history.append((board, self.marks[p][board], self.won[p], self.closed, self.target))
        self.marks[p][board] |= 1 << cell
        if WINS[self.marks[p][board]]:
            self.won[p] |= 1 << board
            self.closed |= 1 << board
            if WINS[self.won[p]]:
                self.winner = p
        elif self.marks[0][board] | self.marks[1][board] == FULL:
            self.closed |= 1 << board
        # The cell just played picks the next board, unless that board is closed.
        self.target = None if self.closed >> cell & 1 else cell
        self.player = 1 - p
        return True

    # Take back the last move. Does nothing at the start of a game.
    def undo(self) -> None:
        if not self.history:
            return
        p: int
        self.player = p = 1 - self.player
        board: int
        board, self.marks[p][board], self.won[p], self.closed, self.target = self.history.pop()
        self.winner = None
