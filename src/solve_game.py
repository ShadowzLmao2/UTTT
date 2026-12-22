"""Exact solver for Ultimate Tic-Tac-Toe, using the rules in game.py. Pure Python.

solve(game) returns (result, best_move) for the player to move:
result is 1 (win), 0 (draw) or -1 (loss), best_move is (board, cell).
It returns None if the game is over or has more than max_empties playable squares.

For speed, the search packs all 81 squares of one player into a single integer
(square = board * 9 + cell). The search never reads the squares of a closed board,
so they record who closed it: all nine set for the winner and clear for the other
player, or all nine set for both players if it was drawn.
It also tracks "dead" boards: ones a player can no longer win.
"""
from time import perf_counter
from game import WINS, FULL

MAX_EMPTIES = 40            # limit for the automatic hint in the GUI
HINT_SECONDS = 10           # the GUI hint gives up after this long
MAX_TABLE = 3_000_000       # remembered positions before the table is emptied
COMPLETES = tuple(sum(1 << c for c in range(9) if not m >> c & 1 and WINS[m | 1 << c])
                  for m in range(512))  # squares that would finish a line
BITS = tuple(tuple(c for c in range(9) if m >> c & 1) for m in range(512))
CELL_OF = tuple(move % 9 for move in range(81))
BOARD_BIT = tuple(1 << move // 9 for move in range(81))
MOVE_BIT = tuple(1 << move for move in range(81))
MOBILITY = tuple(-10 * (9 - len(BITS[m])) for m in range(512))  # fewer replies score higher


def _build_twos():
    """TWOS[mine << 9 | used]: cells that would give `mine` two in a row
    with the third square free. `used` always includes `mine`."""
    twos = [0] * (512 * 512)
    for mine in range(512):
        pairs = [(1 << c, COMPLETES[mine | 1 << c]) for c in range(9)]
        rest = theirs = 511 & ~mine
        while True:         # every way the opponent can hold the other squares
            used = mine | theirs
            twos[mine << 9 | used] = sum(bit for bit, third in pairs
                                         if not used & bit and third & ~used)
            if not theirs:
                break
            theirs = (theirs - 1) & rest
    return twos


TWOS = _build_twos()
# one shared tuple for each possible table entry, so entries take no extra memory
ENTRIES = tuple(tuple(tuple((low, high, move) for move in (*range(81), -1))
                      for high in (0, 1, -1)) for low in (0, 1, -1))

table = {}                  # position -> (lowest possible, highest possible, best move)
nodes = 0
deadline = float("inf")     # search() gives up after this time


class OutOfTime(Exception):
    pass


SHIFT = tuple(move // 9 * 9 for move in range(81))
BOARD_MASK = tuple(FULL << s for s in SHIFT)
killers = [-1] * 10           # per target board: the last move that caused a cutoff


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
        my_marks, their_marks = game.marks[p][b], game.marks[1 - p][b]
        if game.closed >> b & 1:    # record who closed it (see the top of the file)
            i_won, they_won = game.won[p] >> b & 1, game.won[1 - p] >> b & 1
            my_marks = 0 if they_won else FULL
            their_marks = 0 if i_won else FULL
        mine |= my_marks << 9 * b
        theirs |= their_marks << 9 * b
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
    """The table key, at most 166 bits: 81 per player and 4 for the target.
    Who won which board is already in the squares. On an open board nobody can
    win, only which squares are taken still matters, not who took them."""
    for b in BITS[my_dead & their_dead & ~closed]:
        taken = (mine | theirs) & FULL << 9 * b
        mine |= taken
        theirs |= taken
    return mine | theirs << 81 | (target + 1) << 162


def search(mine, theirs, my_dead, their_dead, my_won, their_won, closed, target, alpha, beta,
           # default arguments are local variables, which Python reads faster
           wins=WINS, full=FULL, bits=BITS, completes=COMPLETES,
           cells_of=CELL_OF, get=table.get,
           board_bit=BOARD_BIT, move_bit=MOVE_BIT, mobility=MOBILITY,
           twos=TWOS, entries=ENTRIES,
           shift_of=SHIFT, board_mask=BOARD_MASK):
    """Negamax with alpha-beta pruning. Only for positions where nobody has won."""
    global nodes
    nodes += 1
    if not nodes & 1023 and perf_counter() > deadline:  # checked now and then
        raise OutOfTime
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
    key = k_mine | k_theirs << 81 | (target + 1) << 162
    entry = get(key)
    if entry:
        low, high, first = entry
        if low >= beta or low == high:
            return low
        if high <= alpha:
            return high
    else:
        low, high, first = -1, 1, -1

    # Where could the opponent win the whole game with their next move?
    taken = mine | theirs
    open_boards = bits[full & ~closed]
    their_finishing = completes[their_won]
    threats = 0             # the squares that would do it
    for b in bits[their_finishing & ~closed]:
        shift = 9 * b
        threats |= (completes[theirs >> shift & full] << shift) & ~taken

    # Score each move so the most promising are searched first. Moves that let
    # the opponent win at once are left out.
    finishing = completes[my_won]
    scored = []
    for b in (open_boards if target < 0 else (target,)):
        shift = 9 * b
        m = mine >> shift & full
        used = m | theirs >> shift & full
        wins_board = completes[m] & ~used
        if wins_board and finishing >> b & 1:
            table[key] = entries[1][1][shift + bits[wins_board][0]]
            return 1        # wins the whole game right now
        makes_two = twos[m << 9 | used]
        for c in bits[full & ~used]:
            move = shift + c
            score = 0
            shut = closed
            if wins_board >> c & 1:
                score = 200
                shut |= 1 << b
            elif used | 1 << c == full:
                shut |= 1 << b
            if shut >> c & 1:   # opponent may play anywhere
                left = threats & ~move_bit[move]
                if shut >> b & 1:
                    left &= ~(full << shift)
                if left:
                    continue
                score -= 200
            else:
                if threats >> 9 * c & full & ~(1 << c if b == c else 0):
                    continue
                # fewer replies for the opponent is better
                score += mobility[taken >> 9 * c & full] + (10 if b == c else 0)
            if makes_two >> c & 1:
                score += 40     # makes two in a row
            if move == killers[target + 1]:
                score += 10     # ended a search early in a similar spot
            # score and move in one number, which sorts faster than a pair
            scored.append(score << 7 | move)
    if not scored:              # every move loses
        table[key] = entries[-1][-1][-1]
        return -1
    scored.sort(reverse=True)
    if first >= 0:              # try the best move found last time first
        for i, packed in enumerate(scored):
            if packed & 127 == first:
                scored.insert(0, scored.pop(i))
                break

    a = low if low > alpha else alpha
    best, best_move = -2, -1
    for packed in scored:
        move = packed & 127
        c = cells_of[move]
        shift = shift_of[move]
        new_mine = mine | move_bit[move]
        new_theirs, new_won, new_closed = theirs, my_won, closed
        new_dead, new_their_dead = my_dead, their_dead
        m = new_mine >> shift & full
        if wins[m]:
            new_won |= board_bit[move]
            new_closed |= board_bit[move]
            new_their_dead |= board_bit[move]
            new_mine |= board_mask[move]         # all mine
            new_theirs &= ~board_mask[move]
        elif m | theirs >> shift & full == full:
            new_closed |= board_bit[move]
            new_dead |= board_bit[move]
            new_their_dead |= board_bit[move]
            new_mine |= board_mask[move]         # drawn: set for both
            new_theirs |= board_mask[move]
        elif not wins[full & ~m]:
            new_their_dead |= board_bit[move]    # they can't make a line here any more
        value = -search(new_theirs, new_mine, new_their_dead, new_dead, their_won, new_won, new_closed,
                        -1 if new_closed >> c & 1 else c, -beta, -a)
        if value > best:
            best, best_move = value, move
            if value > a:
                a = value
                if a >= beta:
                    killers[target + 1] = move
                    break

    if best >= beta:
        low = best
    elif best <= alpha or best <= low:
        high = best
    else:
        low = high = best
    if len(table) >= MAX_TABLE:
        table.clear()
    table[key] = entries[low][high][best_move]
    return best


def solve(game, max_empties=MAX_EMPTIES, seconds=HINT_SECONDS):
    """Like solve_now, but returns None if the game is over, it is too early,
    or no answer is found within `seconds`."""
    global deadline
    if game.over or playable_empties(game) > max_empties:
        return None
    deadline = perf_counter() + seconds
    try:
        return solve_now(game)
    except OutOfTime:
        return None
    finally:
        deadline = float("inf")


def solve_now(game) -> "tuple[int, tuple[int, int]]":
    """Solve any unfinished game, however long that takes."""
    if game.over:
        raise ValueError("the game is already over")
    killers[:] = [-1] * 10      # so earlier solves do not change the timing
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
    """(board, cell) -> two digits, each 1-9 in reading order."""
    board, cell = move
    return f"{board + 1}{cell + 1}"


def encode(game, moves):
    """Write (board, cell) moves, starting from `game`, in the compact notation:
    one digit per move, plus the board first when the player may move anywhere."""
    digits, played = "", 0
    for move in moves:
        digits += notation(move) if game.target is None else notation(move)[1]
        game.play(*move)
        played += 1
    for _ in range(played):
        game.undo()
    return digits
