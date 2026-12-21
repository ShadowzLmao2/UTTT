"""Exact solver for Ultimate Tic-Tac-Toe, using the rules in game.py. Pure Python.

solve(game) returns (result, best_move) for the player to move:
result is 1 (win), 0 (draw) or -1 (loss), best_move is (board, cell).
It returns None if the game is over or has more than max_empties playable squares.

For speed, the search packs all 81 squares of one player into a single integer
(square = board * 9 + cell) and clears a board's squares once it is closed.
"""
from game import WINS, FULL

MAX_EMPTIES = 20            # limit for the automatic hint in the GUI
MAX_TABLE = 3_000_000       # remembered positions before the table is emptied
COMPLETES = tuple(sum(1 << c for c in range(9) if not m >> c & 1 and WINS[m | 1 << c])
                  for m in range(512))  # squares that would finish a line
BITS = tuple(tuple(c for c in range(9) if m >> c & 1) for m in range(512))

table = {}                  # position -> (lowest possible, highest possible, best move)
nodes = 0


def playable_empties(game):
    """Empty squares on boards that are still open."""
    return sum(9 - bin(game.marks[0][b] | game.marks[1][b]).count("1")
               for b in range(9) if not game.closed >> b & 1)


def pack(game):
    """Turn a Game into (mine, theirs, my_boards, their_boards, closed, target)."""
    p = game.player
    mine = theirs = 0
    for b in range(9):
        if not game.closed >> b & 1:
            mine |= game.marks[p][b] << 9 * b
            theirs |= game.marks[1 - p][b] << 9 * b
    return (mine, theirs, game.won[p], game.won[1 - p], game.closed,
            -1 if game.target is None else game.target)


def search(mine, theirs, my_won, their_won, closed, target, alpha, beta):
    """Negamax with alpha-beta pruning. Only for positions where nobody has won."""
    global nodes
    nodes += 1
    if closed == FULL:
        return 0

    # Can each side still get three boards in a row? This settles many positions early.
    i_can = WINS[FULL & ~(closed & ~my_won)]
    they_can = WINS[FULL & ~(closed & ~their_won)]
    if not i_can:
        if not they_can:
            return 0
        if alpha >= 0:
            return 0        # the best I can do is draw, which is not enough to matter
    elif not they_can and beta <= 0:
        return 0            # I can't lose, so this is at least a draw

    key = (mine | theirs << 81 | my_won << 162 | their_won << 171
           | closed << 180 | (target + 1) << 189)
    low, high, first = table.get(key, (-1, 1, -1))
    if low >= beta or low == high:
        return low
    if high <= alpha:
        return high

    boards = BITS[FULL & ~closed] if target < 0 else (target,)
    finishing = COMPLETES[my_won]
    moves = []
    for b in boards:
        shift = 9 * b
        m = mine >> shift & FULL
        used = m | theirs >> shift & FULL
        wins_board = COMPLETES[m] & ~used
        if wins_board and finishing >> b & 1:
            table[key] = 1, 1, shift + BITS[wins_board][0]
            return 1        # wins the whole game right now
        for c in BITS[FULL & ~used]:
            if shift + c == first:
                score = 100                       # best move found last time
            else:                                 # win boards; avoid giving a free choice
                score = (20 if wins_board >> c & 1 else 0) - (closed >> c & 1) * 10
            moves.append((score, shift + c))
    moves.sort(reverse=True)

    best, best_move, a = -2, -1, max(alpha, low)
    for _, move in moves:
        b, c = divmod(move, 9)
        shift = 9 * b
        new_mine = mine | 1 << move
        new_theirs, new_won, new_closed = theirs, my_won, closed
        m = new_mine >> shift & FULL
        if WINS[m]:
            new_won |= 1 << b
            new_closed |= 1 << b
        elif m | theirs >> shift & FULL == FULL:
            new_closed |= 1 << b
        if new_closed != closed:
            new_mine &= ~(FULL << shift)
            new_theirs &= ~(FULL << shift)
        value = -search(new_theirs, new_mine, their_won, new_won, new_closed,
                        -1 if new_closed >> c & 1 else c, -beta, -a)
        if value > best:
            best, best_move = value, move
            if value > a:
                a = value
                if a >= beta:
                    break

    if best >= beta:
        low = best
    elif best <= max(alpha, low):
        high = best
    else:
        low = high = best
    if len(table) >= MAX_TABLE:
        table.clear()
    table[key] = low, high, best_move
    return best


def solve(game, max_empties=MAX_EMPTIES):
    if game.over or playable_empties(game) > max_empties:
        return None
    state = pack(game)
    best, best_move = -2, None
    legal = [(b, c) for b in range(9) for c in range(9) if game.is_legal(b, c)]
    for b, c in legal:      # an immediate win needs no search
        if WINS[game.marks[game.player][b] | 1 << c] and WINS[game.won[game.player] | 1 << b]:
            return 1, (b, c)
    remembered = table.get(state[0] | state[1] << 81 | state[2] << 162 | state[3] << 171
                           | state[4] << 180 | (state[5] + 1) << 189, (0, 0, -1))[2]
    legal.sort(key=lambda m: m[0] * 9 + m[1] != remembered)
    for move in legal:
        game.play(*move)
        if game.over:
            value = 0 if game.winner is None else 1
        else:
            value = -search(*pack(game), -1, -max(best, -1))
        game.undo()
        if value > best:
            best, best_move = value, move
            if best == 1:
                break
    return best, best_move


def position_key(game):
    return pack(game) + (game.player, game.winner)


def notation(move):
    """(board, cell) -> the README's notation: big x, big y, small x, small y."""
    board, cell = move
    return f"{board % 3 + 1}{board // 3 + 1}{cell % 3 + 1}{cell // 3 + 1}"
