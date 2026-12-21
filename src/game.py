"""Ultimate Tic-Tac-Toe rules. Boards and cells are numbered 0-8, row by row.
Each small board is stored as a 9-bit number per player, which is fast to check."""

LINES = (0o007, 0o070, 0o700, 0o111, 0o222, 0o444, 0o421, 0o124)
WINS = tuple(any(m & line == line for line in LINES) for m in range(512))
FULL = 0o777


class Game:
    def __init__(self):
        self.marks = [[0] * 9, [0] * 9]  # marks[player][board]
        self.won = [0, 0]                # boards each player has won
        self.closed = 0                  # boards that are won or full
        self.player = 0                  # 0 is X, 1 is O
        self.target = None               # board to play in, None means any
        self.winner = None
        self.history = []

    @property
    def over(self):
        return self.winner is not None or self.closed == FULL

    def is_legal(self, board, cell):
        if self.over or self.closed >> board & 1:
            return False
        if self.target is not None and board != self.target:
            return False
        return not (self.marks[0][board] | self.marks[1][board]) >> cell & 1

    def play(self, board, cell):
        if not self.is_legal(board, cell):
            return False
        p = self.player
        self.history.append((board, self.marks[p][board], self.won[p], self.closed, self.target))
        self.marks[p][board] |= 1 << cell
        if WINS[self.marks[p][board]]:
            self.won[p] |= 1 << board
            self.closed |= 1 << board
            if WINS[self.won[p]]:
                self.winner = p
        elif self.marks[0][board] | self.marks[1][board] == FULL:
            self.closed |= 1 << board
        self.target = None if self.closed >> cell & 1 else cell
        self.player = 1 - p
        return True

    def undo(self):
        if not self.history:
            return
        self.player = p = 1 - self.player
        board, self.marks[p][board], self.won[p], self.closed, self.target = self.history.pop()
        self.winner = None
