# Game rules. Boards and cells are 0-8, row by row; each board is a 9-bit mask per player.

Move = tuple[int, int]  # (board, cell)

LINES: tuple[int, ...] = (0o007, 0o070, 0o700, 0o111, 0o222, 0o444, 0o421, 0o124)
WINS: tuple[bool, ...] = tuple(any(m & line == line for line in LINES) for m in range(512))
FULL: int = 0o777


# `x >> n & 1` reads bit (cell) n, `x |= 1 << n` sets it.
class Game:
    __slots__ = ("marks", "won", "closed", "player", "target", "winner", "history", "auto_draw")

    def __init__(self) -> None:
        self.marks: list[list[int]] = [[0] * 9, [0] * 9]  # marks[player][board]
        self.won: list[int] = [0, 0]                # boards each player has won
        self.closed: int = 0                  # boards that are won or full
        self.player: int = 0                  # 0 is X, 1 is O
        self.target: int | None = None               # board to play in, None means any
        self.winner: int | None = None
        self.history: list[tuple[int, int, int, int, int | None]] = []
        self.auto_draw: bool = False     # end the game once nobody can win

    def __deepcopy__(self, memo: dict) -> "Game":
        # By hand: many times faster than the general way. History entries never change.
        new: Game = Game.__new__(Game)
        new.marks = [self.marks[0][:], self.marks[1][:]]
        new.won = self.won[:]
        new.history = self.history[:]
        new.closed, new.player, new.target = self.closed, self.player, self.target
        new.winner, new.auto_draw = self.winner, self.auto_draw
        return new

    @property
    def over(self) -> bool:
        if self.winner is not None or self.closed == FULL:
            return True
        return self.auto_draw and not (self.can_win(0) or self.can_win(1))

    def can_win(self, player: int) -> bool:
        # Can this player still get three boards in a row?
        possible: int = self.won[player]
        for board in range(9):
            # open boards count if a line is unblocked
            if not self.closed >> board & 1 and WINS[FULL & ~self.marks[1 - player][board]]:
                possible |= 1 << board
        return WINS[possible]

    # May the player to move play here?
    def is_legal(self, board: int, cell: int) -> bool:
        # cheapest reasons first; most moves asked about are illegal
        if self.closed >> board & 1 or (self.target is not None and board != self.target):
            return False
        return not ((self.marks[0][board] | self.marks[1][board]) >> cell & 1 or self.over)

    # False, changing nothing, if illegal.
    def play(self, board: int, cell: int) -> bool:
        if not self.is_legal(board, cell):
            return False
        p: int = self.player
        # save what undo() needs
        self.history.append((board, self.marks[p][board], self.won[p], self.closed, self.target))
        self.marks[p][board] |= 1 << cell
        if WINS[self.marks[p][board]]:
            self.won[p] |= 1 << board
            self.closed |= 1 << board
            if WINS[self.won[p]]:
                self.winner = p
        elif self.marks[0][board] | self.marks[1][board] == FULL:
            self.closed |= 1 << board
        # cell picks the next board, unless closed
        self.target = None if self.closed >> cell & 1 else cell
        self.player = 1 - p
        return True

    # No-op at the start.
    def undo(self) -> None:
        if not self.history:
            return
        p: int
        self.player = p = 1 - self.player
        board: int
        board, self.marks[p][board], self.won[p], self.closed, self.target = self.history.pop()
        self.winner = None
