"""Exact solver for Ultimate Tic-Tac-Toe, using the rules in game.py. Pure Python.

solve(game) returns (result, best_move) for the player to move:
result is 1 (win), 0 (draw) or -1 (loss), best_move is (board, cell).
It returns None if the game is over or has more than max_empties playable squares.

For speed, the search packs all 81 squares of one player into a single integer
(square = board * 9 + cell) and clears a board's squares once it is closed.
It also tracks "dead" boards: ones a player can no longer win.
"""
from game import WINS, FULL

MAX_EMPTIES = 27            # limit for the automatic hint in the GUI
MAX_TABLE = 3_000_000       # remembered positions before the table is emptied
COMPLETES = tuple(sum(1 << c for c in range(9) if not m >> c & 1 and WINS[m | 1 << c])
                  for m in range(512))  # squares that would finish a line
BITS = tuple(tuple(c for c in range(9) if m >> c & 1) for m in range(512))
BOARD_OF = tuple(move // 9 for move in range(81))
CELL_OF = tuple(move % 9 for move in range(81))

table = {}                  # position -> (lowest possible, highest possible, best move)
nodes = 0


def playable_empties(game):
    """Empty squares on boards that are still open."""
    return sum(9 - bin(game.marks[0][b] | game.marks[1][b]).count("1")
               for b in range(9) if not game.closed >> b & 1)


def pack(game):
    """Turn a Game into the arguments of search():
    (mine, theirs, my_dead, their_dead, my_won, their_won, closed, target)."""
    p = game.player
    mine = theirs = 0
    for b in range(9):
        if not game.closed >> b & 1:
            mine |= game.marks[p][b] << 9 * b
            theirs |= game.marks[1 - p][b] << 9 * b
    dead = [0, 0]
    for player in (p, 1 - p):
        for b in range(9):
            if game.closed >> b & 1:
                lost = not game.won[player] >> b & 1
            else:       # every line on this board already has an opposing mark
                lost = not WINS[FULL & ~game.marks[1 - player][b]]
            dead[player] |= lost << b
    return (mine, theirs, dead[p], dead[1 - p], game.won[p], game.won[1 - p], game.closed,
            -1 if game.target is None else game.target)


def make_key(mine, theirs, my_dead, their_dead, my_won, their_won, closed, target):
    """The table key. On an open board nobody can win, only which squares
    are taken still matters, not who took them."""
    for b in BITS[my_dead & their_dead & ~closed]:
        taken = (mine | theirs) & FULL << 9 * b
        mine |= taken
        theirs |= taken
    return (mine | theirs << 81 | my_won << 162 | their_won << 171
            | closed << 180 | (target + 1) << 189)


def search(mine, theirs, my_dead, their_dead, my_won, their_won, closed, target, alpha, beta,
           # default arguments are local variables, which Python reads faster
           wins=WINS, full=FULL, bits=BITS, completes=COMPLETES,
           boards_of=BOARD_OF, cells_of=CELL_OF, get=table.get):
    """Negamax with alpha-beta pruning. Only for positions where nobody has won."""
    global nodes
    nodes += 1
    if closed == full:
        return 0

    # Can each side still get three boards in a row? This settles many positions early.
    if not wins[full & ~my_dead]:
        if alpha >= 0 or not wins[full & ~their_dead]:
            return 0
    elif beta <= 0 and not wins[full & ~their_dead]:
        return 0

    # same as make_key(), written out here because function calls are slow
    k_mine, k_theirs = mine, theirs
    useless = my_dead & their_dead & ~closed
    if useless:
        for b in bits[useless]:
            taken = (mine | theirs) & full << 9 * b
            k_mine |= taken
            k_theirs |= taken
    key = (k_mine | k_theirs << 81 | my_won << 162 | their_won << 171
           | closed << 180 | (target + 1) << 189)
    entry = get(key)
    if entry:
        low, high, first = entry
        if low >= beta or low == high:
            return low
        if high <= alpha:
            return high
    else:
        low, high, first = -1, 1, -1

    # Sort moves into three groups as they are found, which is cheaper than sorting.
    finishing = completes[my_won]
    good, fair, normal, poor = [], [], [], []
    for b in (bits[full & ~closed][::-1] if target < 0 else (target,)):
        shift = 9 * b
        m = mine >> shift & full
        used = m | theirs >> shift & full
        wins_board = completes[m] & ~used
        if wins_board and finishing >> b & 1:
            table[key] = 1, 1, shift + bits[wins_board][0]
            return 1        # wins the whole game right now
        for c in bits[full & ~used][::-1]:
            if closed >> c & 1:     # opponent may play anywhere
                (fair if wins_board >> c & 1 else poor).append(shift + c)
            elif wins_board >> c & 1:
                good.append(shift + c)
            else:
                normal.append(shift + c)
    if len(normal) > 1:             # fewest replies for the opponent first
        taken = mine | theirs
        normal.sort(key=lambda mv: 9 - len(bits[taken >> 9 * (mv % 9) & full]))
    moves = good + fair + normal + poor
    if first >= 0:                  # try the best move found last time first
        moves.remove(first)
        moves.insert(0, first)

    a = low if low > alpha else alpha
    best, best_move = -2, -1
    for move in moves:
        b = boards_of[move]
        c = cells_of[move]
        shift = 9 * b
        new_mine = mine | 1 << move
        new_theirs, new_won, new_closed = theirs, my_won, closed
        new_dead, new_their_dead = my_dead, their_dead
        m = new_mine >> shift & full
        if wins[m]:
            new_won |= 1 << b
            new_closed |= 1 << b
            new_their_dead |= 1 << b
            new_mine &= ~(full << shift)
            new_theirs &= ~(full << shift)
        elif m | theirs >> shift & full == full:
            new_closed |= 1 << b
            new_dead |= 1 << b
            new_their_dead |= 1 << b
            new_mine &= ~(full << shift)
            new_theirs &= ~(full << shift)
        elif not wins[full & ~m]:
            new_their_dead |= 1 << b    # they can't make a line here any more
        value = -search(new_theirs, new_mine, new_their_dead, new_dead, their_won, new_won, new_closed,
                        -1 if new_closed >> c & 1 else c, -beta, -a)
        if value > best:
            best, best_move = value, move
            if value > a:
                a = value
                if a >= beta:
                    break

    if best >= beta:
        low = best
    elif best <= alpha or best <= low:
        high = best
    else:
        low = high = best
    if len(table) >= MAX_TABLE:
        table.clear()
    table[key] = low, high, best_move
    return best


def solve(game, max_empties=MAX_EMPTIES):
    """Like solve_now, but returns None if the game is over or it is too early."""
    if game.over or playable_empties(game) > max_empties:
        return None
    return solve_now(game)


def solve_now(game) -> "tuple[int, tuple[int, int]]":
    """Solve any unfinished game, however long that takes."""
    if game.over:
        raise ValueError("the game is already over")
    state = pack(game)
    key = make_key(*state)
    # Two yes/no questions are quicker than one three-way search:
    # first "can I force a win?", and only if not, "can I force a draw?"
    for goal in (1, 0):
        if search(*state, goal - 1, goal) >= goal:
            move = table.get(key, (0, 0, -1))[2]    # the move search() settled on
            if move >= 0:
                return goal, divmod(move, 9)
            break       # no move stored: neither side can get three boards in a row
    else:
        goal = -1       # every move loses
    return goal, next((b, c) for b in range(9) for c in range(9) if game.is_legal(b, c))


def position_key(game):
    return pack(game) + (game.player, game.winner)


def notation(move):
    """(board, cell) -> the README's notation: big x, big y, small x, small y."""
    board, cell = move
    return f"{board % 3 + 1}{board // 3 + 1}{cell % 3 + 1}{cell // 3 + 1}"
