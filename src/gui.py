# pygame window for playing Ultimate Tic-Tac-Toe, with solver hints.
#
# Rules live in game.py, solving in solve_game.py. This file only draws and handles input.
#
# Flow: main() waits for an event -> changes `game` or a setting -> draw().
# Solving: Solver runs solve() in a second process, one move at a time, and puts
# each answer in `solved`, which draw() and the side panels read.
#
# Numbering: boards and cells are 0-8, row by row (as in game.py). Players: 0 = X, 1 = O.
# A move is (board, cell). Screen positions are (x, y) pixels from the top left.
#
# Layout globals, all in window pixels and set by fit():
#   SCALE  zoom compared with the starting window size
#   CELL   width of one square      BOARD  width of one small board (3 squares)
#   GAP    space between boards     LEFT, TOP  top left corner of the big board

import sys
sys.dont_write_bytecode = True  # no __pycache__ folders
import copy
import multiprocessing
import os
import random
from functools import lru_cache

# each solver process imports this file again, so stop pygame greeting every time
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
import pygame
from config import auto_draw as AUTO_DRAW, stop_at_win as STOP_AT_WIN
from game import Game, WINS
from solve_game import MAX_EMPTIES, encode, playable_empties, position_key, solve

from multiprocessing.pool import AsyncResult, Pool
from game import Move
from solve_game import PositionKey

# How many moves the computer player looks ahead (I turns it on). Each player's turn
# counts as one. 10 takes a few seconds a move, and 12 can be 10 times slower.
AI_DEPTH: int = 10
# + and - change it while playing, between 1 and this.
MAX_AI_DEPTH: int = 20

Color = tuple[int, int, int]
Palette = tuple[Color, Color, Color]
# For each move: 1 = the player to move can force a win, 0 = draw, -1 = loss,
# None = unknown (too early or too slow). A move not in the dict is still being solved.
Results = dict[Move, int | None]
LABELS: dict[int | None, str] = {1: "Win", 0: "Draw", -1: "Loss", None: "Unknown"}
WARN: Color = (205, 40, 40)     # marks losing moves

# set by fit() to match the window
SCALE: float
CELL: int
GAP: int
BOARD: int
LEFT: int
TOP: int

SIDE: int = 220  # width of the result panel
# room for the panel on both sides keeps the board in the middle of the window
WIDTH: int
HEIGHT: int
WIDTH, HEIGHT = 634 + SIDE * 2, 704  # starting window size; everything scales from this
SMOOTH: int = 2  # the board is drawn this much larger, then shrunk, which smooths its edges
# (background, text, grid lines), by dark mode
THEMES: dict[bool, Palette] = {False: ((254, 253, 251), (55, 58, 72), (200, 194, 186)),
          True: ((30, 32, 40), (232, 230, 225), (84, 88, 102))}
PAPER: Color
INK: Color
FAINT: Color
PAPER, INK, FAINT = THEMES[False]
# (X colour, O colour, highlight), by (colour blind mode, dark mode).
# The colour blind sets are safe for common colour blindness.
COLORS: dict[tuple[bool, bool], Palette] = {(False, False): (WARN, (56, 142, 142), (222, 238, 226)),
          (True, False): ((213, 94, 0), (0, 90, 170), (255, 240, 170)),
          (False, True): (WARN, (84, 184, 184), (46, 70, 62)),
          (True, True): ((236, 126, 38), (86, 170, 240), (84, 72, 24))}


def fit(width: int, height: int) -> None:
    # Size the layout for a window, keeping it centred.
    global SCALE, CELL, GAP, BOARD, LEFT, TOP
    SCALE = min(width / WIDTH, height / HEIGHT)
    CELL, GAP = px(62), px(14)     # never 0, even in a tiny window
    BOARD = CELL * 3
    LEFT = (width - BOARD * 3 - GAP * 2) // 2
    TOP = (height - BOARD * 3 - GAP * 2 - px(55)) // 2 + px(55)  # 55 is the title


# Convert a size measured in the starting window to the current window.
def px(size: float) -> int:
    return max(1, round(size * SCALE))


@lru_cache(maxsize=32)
def get_font(size: int) -> pygame.font.Font:
    # pygame's built-in font spaces letters unevenly, so use one from the computer.
    # These run larger than the built-in font at the same size, hence the 0.75.
    return pygame.font.SysFont("segoeui,helveticaneue,arial,dejavusans", round(size * 0.75))


# Screen area of small board 0-8.
def board_rect(board: int) -> pygame.Rect:
    row: int
    col: int
    row, col = divmod(board, 3)
    return pygame.Rect(LEFT + col * (BOARD + GAP), TOP + row * (BOARD + GAP), BOARD, BOARD)


# Screen area of one square in a small board.
def cell_rect(board: int, cell: int) -> pygame.Rect:
    row: int
    col: int
    row, col = divmod(cell, 3)
    b: pygame.Rect = board_rect(board)
    return pygame.Rect(b.x + col * CELL, b.y + row * CELL, CELL, CELL)


# Draw an X (player 0) or O (player 1) inside `rect`. Used for squares and won boards.
def draw_mark(screen: pygame.Surface, colors: Palette, player: int, rect: pygame.Rect, width: int) -> None:
    r: pygame.Rect = rect.inflate(-rect.w * 0.4, -rect.h * 0.4)
    if player == 0:
        pygame.draw.line(screen, colors[0], r.topleft, r.bottomright, width)
        pygame.draw.line(screen, colors[0], r.topright, r.bottomleft, width)
    else:
        pygame.draw.circle(screen, colors[1], r.center, r.w // 2 + px(2), width)


def draw_boards(screen: pygame.Surface, game: Game, colors: Palette, blind: bool, best: list[Move]) -> None:
    # Draw the nine boards, and outline the moves in `best`.
    screen.fill(PAPER)
    moves: list[Move] = view_moves(game)
    symmetric: bool = len(moves) < len(legal_moves(game))   # then highlight squares, not boards
    # Each board, back to front: highlight, grid lines, marks, then the winner's big mark.
    for board in range(9):
        area: pygame.Rect = board_rect(board)
        closed: int = game.closed >> board & 1
        if not symmetric and not game.over and not closed and game.target in (None, board):
            pygame.draw.rect(screen, colors[2], area.inflate(px(8), px(8)), border_radius=px(10))
            if blind:  # an outline, so the highlight does not rely on colour
                pygame.draw.rect(screen, INK, area.inflate(px(8), px(8)), px(3), border_radius=px(10))
        if symmetric:
            for b, cell in moves:
                if b == board:
                    spot: pygame.Rect = cell_rect(b, cell).inflate(-px(6), -px(6))
                    pygame.draw.rect(screen, colors[2], spot, border_radius=px(8))
                    if blind:
                        pygame.draw.rect(screen, INK, spot, px(2), border_radius=px(8))
        for i in (1, 2):
            pygame.draw.line(screen, FAINT, (area.x + i * CELL, area.y + px(6)), (area.x + i * CELL, area.bottom - px(6)), px(2))
            pygame.draw.line(screen, FAINT, (area.x + px(6), area.y + i * CELL), (area.right - px(6), area.y + i * CELL), px(2))
        for cell in range(9):
            for p in (0, 1):
                if game.marks[p][board] >> cell & 1:
                    draw_mark(screen, colors, p, cell_rect(board, cell), px(5))
        for p in (0, 1):
            if game.won[p] >> board & 1:
                # Fade the small marks so the big mark over them stands out.
                veil: pygame.Surface = pygame.Surface(area.size, pygame.SRCALPHA)
                veil.fill((*PAPER, 205))
                screen.blit(veil, area)
                draw_mark(screen, colors, p, area, px(12))

    # The hint: outline the solver's best moves.
    for move in best:
        square: pygame.Rect = cell_rect(*move).inflate(-px(8), -px(8))
        pygame.draw.rect(screen, INK, square, px(3), border_radius=px(8))


def draw(screen: pygame.Surface, game: Game, blind: bool = False, dark: bool = True, hints: bool = True) -> None:
    global PAPER, INK, FAINT, SCALE, CELL, GAP, BOARD, LEFT, TOP
    PAPER, INK, FAINT = THEMES[dark]
    colors: Palette = COLORS[blind, dark]
    results: Results = view_results(game)
    moves: list[Move] = view_moves(game)
    value: int | None = verdict(results, moves)
    # outline every winning move, or every drawing one once a draw is the best there is
    best: list[Move] = []
    if value is not None and value >= 0:
        best = [m for m in moves if results.get(m) == value]

    # the boards go on a larger canvas with the same layout, then are shrunk to fit
    width: int
    height: int
    width, height = screen.get_size()
    fit(width, height)
    canvas: pygame.Surface = pygame.Surface((width * SMOOTH, height * SMOOTH), 0, 32)
    SCALE *= SMOOTH
    CELL *= SMOOTH
    GAP *= SMOOTH
    BOARD *= SMOOTH
    LEFT *= SMOOTH
    TOP *= SMOOTH
    draw_boards(canvas, game, colors, blind, best if hints else [])
    screen.blit(pygame.transform.smoothscale(canvas, (width, height)), (0, 0))
    fit(width, height)      # back to window sizes, for the text and for clicks

    if hints:   # a warning on losing squares, W, D or ? on the others
        for move in shown_moves(results, moves):
            if move not in results:
                continue
            square: pygame.Rect = cell_rect(*move)
            mark: str = "?" if results[move] is None else LABELS[results[move]][0]
            if results[move] == -1:
                mark = "Loss"
            if results[move] == -1 and value != -1:     # there is something better to play
                pygame.draw.rect(screen, WARN, square.inflate(-px(6), -px(6)), px(2), border_radius=px(8))
            letter: pygame.Surface = get_font(px(20)).render(mark, True, WARN if mark == "Loss" else INK)
            screen.blit(letter, letter.get_rect(topleft=square.move(px(7), px(5)).topleft))

    # Title above the board: who won, or whose turn it is and where.
    if game.winner is not None:
        text: str
        color: Color
        text, color = f"{'XO'[game.winner]} wins", colors[game.winner]
    elif game.over:
        text, color = "Draw", INK
    else:
        where: str = "any highlighted board" if game.target is None else "the highlighted board"
        if len(moves) < len(legal_moves(game)):
            where = "a highlighted square"
        text, color = f"{'XO'[game.player]} to play {'on' if where.endswith('square') else 'in'} {where}", colors[game.player]
    if value is not None and not game.over:  # how the game ends with perfect play
        text += {1: " (winning)", 0: " (draw)", -1: " (losing)"}[value]
    middle: int = LEFT + (BOARD * 3 + GAP * 2) // 2  # centre of the big board
    label: pygame.Surface = get_font(px(34)).render(text, True, color)
    screen.blit(label, label.get_rect(center=(middle, TOP - px(39))))
    draw_moves(screen, game, colors)
    draw_panel(screen, game, colors, hints, blind, dark)


def legal_moves(game: Game) -> list[Move]:
    return [(b, c) for b in range(9) for c in range(9) if game.is_legal(b, c)]


top_left: bool = True    # True: show one of each set of mirrored moves (T switches)


def mirrors(game: Game, squares: list[int]) -> bool:
    # True if this rotation or flip leaves the position exactly as it is.
    def turned(mask: int) -> int:
        return sum(1 << squares[i] for i in range(9) if mask >> i & 1)

    if game.target is not None and squares[game.target] != game.target:
        return False
    return all(turned(game.won[p]) == game.won[p]
               and all(turned(game.marks[p][b]) == game.marks[p][squares[b]] for b in range(9))
               for p in (0, 1))


def unique_moves(game: Game) -> list[Move]:
    # The legal moves, keeping only the top left one of any that are rotations or
    # mirror images of each other. Early positions are the ones with symmetry.
    same: list[list[int]] = [squares for squares in SYMMETRIES if mirrors(game, squares)]
    return [(b, c) for b, c in legal_moves(game)
            if (b, c) == min((squares[b], squares[c]) for squares in same)]


def last_move(game: Game) -> tuple[Game, Move]:
    # The position before the latest move, and that move. Needs a move to have been played.
    before: Game = copy.deepcopy(game)
    before.undo()
    board: int = game.history[-1][0]
    added: int = game.marks[before.player][board] ^ before.marks[before.player][board]
    return before, (board, added.bit_length() - 1)


def can_turn(game: Game) -> bool:
    # True if the latest move mirrors a highlighted square instead of being on one.
    if not top_left or not game.history:
        return False
    before, move = last_move(game)
    return move in legal_moves(before) and move not in unique_moves(before)


def turn(game: Game) -> Game:
    # A copy of the game, rotated or flipped so the latest move is on the highlighted
    # square. Every move is turned, so undo still works.
    before, (board, cell) = last_move(game)
    squares: list[int] = min((s for s in SYMMETRIES if mirrors(before, s)),
                             key=lambda s: (s[board], s[cell]))
    moves: list[Move] = []
    old: Game = copy.deepcopy(game)
    while old.history:
        old, move = last_move(old)
        moves.append(move)
    turned: Game = Game()
    for b, c in reversed(moves):
        turned.play(squares[b], squares[c])
    # set afterwards, or auto draw would refuse moves made while it was off
    turned.auto_draw = game.auto_draw
    return turned


def print_history(game: Game) -> None:
    # Print every move on one line as board-square, numbered 1-9 as in the side panel.
    # Playing them in order from a new game rebuilds the position.
    moves: list[Move] = []
    old: Game = copy.deepcopy(game)
    while old.history:
        old, move = last_move(old)
        moves.append(move)
    print("\nMove history")
    print(" ".join(f"{board + 1}-{cell + 1}" for board, cell in reversed(moves)) or "No moves yet",
          flush=True)


def print_position(game: Game) -> None:
    # Print the position in the notation from the README: one digit per move, which
    # solve mode (main.py --solve) accepts.
    moves: list[Move] = []
    old: Game = copy.deepcopy(game)
    while old.history:
        old, move = last_move(old)
        moves.append(move)
    print("\nCurrent position")
    print(encode(Game(), moves[::-1]) or "No moves yet", flush=True)


# Screen area of the "Rotate board" button, between the result and the controls.
def turn_button() -> pygame.Rect:
    return pygame.Rect(LEFT + BOARD * 3 + GAP * 2 + px(24), TOP + px(128), px(SIDE - 44), px(38))


def view_moves(game: Game) -> list[Move]:
    # The moves to show: one of each mirrored set, or all of them (the T key).
    return unique_moves(game) if top_left else legal_moves(game)


def view_results(game: Game) -> Results:
    # Solved results for the shown moves. The solver only does the unique moves,
    # and their mirror images have the same results, so copy them across.
    results: Results = solved.get(position_key(game), {})
    if top_left:
        return results
    same: list[list[int]] = [squares for squares in SYMMETRIES if mirrors(game, squares)]
    return {(squares[b], squares[c]): value
            for (b, c), value in results.items() for squares in same}


def verdict(results: Results, moves: list[Move]) -> int | None:
    # The result for the player to move, or None if it is not known (yet).
    if 1 in results.values():       # one winning move is enough
        return 1
    if not moves or any(m not in results for m in moves) or None in results.values():
        return None
    return max(value for value in results.values() if value is not None)


def remember(game: Game) -> None:
    # Pass what is known here back along the moves that led here, so that after an
    # undo the move you made shows its result: if every reply loses, it was a win.
    # This runs after every change, so it steps back through one copy of the game
    # and only works out mirrored moves where there is a result to pass on.
    here: Game = copy.deepcopy(game)
    while here.history:
        results: Results | None = solved.get(position_key(here))
        value: int | None = None
        if results:
            known = results.values()
            if 1 in known:          # one winning move is enough
                value = 1
            elif None not in known:     # otherwise every move has to be known
                value = verdict(results, unique_moves(here))
        board: int = here.history[-1][0]
        marks: int = here.marks[1 - here.player][board]
        here.undo()
        if value is not None:       # filed under the mirror image the solver uses
            cell: int = (marks ^ here.marks[here.player][board]).bit_length() - 1
            move: Move = min((s[board], s[cell]) for s in SYMMETRIES if mirrors(here, s))
            solved.setdefault(position_key(here), {})[move] = -value


def pick_move(game: Game) -> Move:
    # The move for the space bar: a winning one if found, or a drawing one if a draw
    # is the best there is. Otherwise one not known to lose, or any move if all do.
    results: Results = view_results(game)
    moves: list[Move] = view_moves(game)
    value: int | None = verdict(results, moves)
    if value is not None and value >= 0:
        moves = [m for m in moves if results.get(m) == value]
    else:       # unknown and unsolved moves beat known losses
        moves = [m for m in moves if results.get(m) != -1] or moves
    return random.choice(moves)


def shown_moves(results: Results, moves: list[Move]) -> list[Move]:
    # If a win stops the search, only show the moves it calculated.
    if STOP_AT_WIN and 1 in results.values():
        return [move for move in moves if results.get(move) is not None]
    return list(moves)


def outcome(game: Game) -> tuple[int | None, list[str]]:
    # Return (winner, lines) for the side panel. winner is 0 for X, 1 for O,
    # -1 for a draw, or None if not known, in which case lines say why.
    if game.over:
        return (-1 if game.winner is None else game.winner), []
    results: Results = view_results(game)
    moves: list[Move] = view_moves(game)
    result: int | None = verdict(results, moves)
    if result is None:
        return None, ["Thinking..."]
    if result == 0:
        return -1, []
    return (game.player if result == 1 else 1 - game.player), []


def draw_moves(screen: pygame.Surface, game: Game, colors: Palette) -> None:
    # Left-hand panel: the moves, best outcome first, as many as fit in the window.
    moves: list[Move] = view_moves(game)
    if not moves:
        return
    results: Results = view_results(game)
    moves = shown_moves(results, moves)
    # Win, then Draw, then Unknown and unsolved, then Loss
    order: dict[int | None, int] = {1: 0, 0: 1, None: 2, -1: 3}
    moves.sort(key=lambda m: order[results.get(m)])

    left: int = px(12)
    width: int = LEFT - px(24)          # all the space beside the board
    top: int = TOP + px(40)
    screen.blit(get_font(px(30)).render(f"Moves for {'XO'[game.player]}", True, INK), (left, TOP))

    # One column of full names if they all fit, otherwise short names in 3 columns.
    bottom: int = screen.get_height() - px(8)
    compact: bool = len(moves) > (bottom - top) // px(28)
    columns: int = 3 if compact else 1
    row_height: int = px(20) if compact else px(28)
    size: int = px(20) if compact else px(22)
    if compact:
        screen.blit(get_font(size).render("board-square", True, INK), (left, top))
        top += row_height
    rows: int = max(1, (bottom - top) // row_height)
    room: int = rows * columns
    if len(moves) > room:       # tiny window: keep the last row for a count of the rest
        room = max(0, room - columns)
        more = get_font(size).render(f"+{len(moves) - room} more", True, INK)
        screen.blit(more, (left, top + (rows - 1) * row_height))

    for i, move in enumerate(moves[:room]):
        column, row = divmod(i, rows)       # fill each column top to bottom
        x: int = left + column * (width // columns)
        y: int = top + row * row_height
        value: int | None = results.get(move)
        label: str = LABELS[value] if move in results else "..."
        color: Color = WARN if value == -1 else colors[game.player] if value == 1 else INK
        if compact:
            name: str = f"{move[0] + 1}-{move[1] + 1}"
            label = "?" if label == "Unknown" else label
        else:
            name = f"Board {move[0] + 1}, sq {move[1] + 1}"
        screen.blit(get_font(size).render(name, True, INK), (x, y))
        screen.blit(get_font(size).render(label, True, color), (x + (px(32) if compact else px(130)), y))


# (key, what it does) rows shown in the panel. The keys are handled in main(),
# so change both together.
KEYS: tuple[tuple[str, str], ...] = (
        ("Ctrl+Z", "Undo"), ("R", "Restart"), ("Space", "Auto move"),          # playing
        ("I", "AI plays"), ("+ / -", "AI depth"),                                 # opponent
        ("H", "Hints"), ("T", "Top left"), ("A", "Auto draw"),                   # switches
        ("D", "Dark mode"), ("C", "Color blind"),                           # looks
        ("M", "Print moves"), ("P", "Print position"),                           # printing
        ("F11", "Fullscreen"), ("Esc", "Quit"))                                  # window


# Right-hand panel: the result with perfect play, and the list of controls.
def draw_panel(screen: pygame.Surface, game: Game, colors: Palette, hints: bool, blind: bool, dark: bool) -> None:
    x: int = LEFT + BOARD * 3 + GAP * 2 + px(24)
    screen.blit(get_font(px(30)).render("Result", True, INK), (x, TOP))
    winner: int | None
    lines: list[str]
    winner, lines = outcome(game)
    if winner is not None:      # a box in the winner's colour, or dark for a draw
        box: pygame.Rect = pygame.Rect(x, TOP + px(40), px(SIDE - 44), px(64))
        pygame.draw.rect(screen, INK if winner == -1 else colors[winner], box, border_radius=px(10))
        text: str = "Draw" if winner == -1 else f"{'XO'[winner]} wins"
        label: pygame.Surface = get_font(px(36)).render(text, True, PAPER)
        screen.blit(label, label.get_rect(center=box.center))
        lines = []
    top: int = TOP + px(116 if winner is not None else 40)
    for i, line in enumerate(lines):
        screen.blit(get_font(px(24)).render(line, True, INK), (x, top + px(i * 28)))

    if can_turn(game):
        button: pygame.Rect = turn_button()
        pygame.draw.rect(screen, INK, button, px(2), border_radius=px(10))
        caption: pygame.Surface = get_font(px(24)).render("Rotate board", True, INK)
        screen.blit(caption, caption.get_rect(center=button.center))

    # the keys, listed so the last one lines up with the bottom of the board
    top = TOP + BOARD * 3 + GAP * 2 - px(26 * (len(KEYS) + 1))
    screen.blit(get_font(px(30)).render("Controls", True, INK), (x, top))
    for i, (key, action) in enumerate(KEYS, 1):
        screen.blit(get_font(px(22)).render(key, True, INK), (x, top + px(8 + i * 26)))
        screen.blit(get_font(px(22)).render(action, True, INK), (x + px(70), top + px(8 + i * 26)))
        states: dict[str, bool] = {"H": hints, "T": top_left, "A": game.auto_draw, "D": dark, "C": blind,
                                   "F11": bool(screen.get_flags() & pygame.FULLSCREEN)}
        if key in states:           # on/off in a column of their own
            state: str = "on" if states[key] else "off"
            screen.blit(get_font(px(22)).render(state, True, INK), (x + px(168), top + px(8 + i * 26)))
        if key in ("I", "+ / -"):
            side: str = "off" if ai_side is None else "XO"[ai_side]
            if key == "+ / -":
                side = str(ai_depth)
            screen.blit(get_font(px(22)).render(side, True, INK), (x + px(168), top + px(8 + i * 26)))


ai_side: int | None = None      # the player the computer controls: 0 is X, 1 is O
ai_depth: int = AI_DEPTH
solved: dict[PositionKey, Results] = {}  # position -> move results, so redraws are instant
TRIES: tuple[float, float] = (0.25, 3.0)  # seconds for a move's first and second try
FULL_SPEED_MOVES: int = 36  # the solver is throttled until this many moves are played


def quick_result(game: Game, move: Move) -> tuple[bool, int | None]:
    # Return (settled, result) for moves that need no search. `game` is after `move`.
    if game.over:
        return True, 0 if game.winner is None else 1
    me: int = game.player       # the opponent of whoever just moved
    for board, cell in legal_moves(game):
        if WINS[game.marks[me][board] | 1 << cell] and WINS[game.won[me] | 1 << board]:
            return True, -1     # they can win the whole game at once
    return False, None


def computer_move(game: Game, depth: int) -> Move:
    # Runs in the opponent's process.
    from lookahead import choose_move
    return choose_move(game, depth)


class Opponent:
    # The computer player. It thinks in its own process, so the window keeps responding.

    def __init__(self) -> None:
        self.pool: Pool = multiprocessing.Pool(1)
        self.key: tuple[PositionKey, int, int] | None = None    # what it was asked about
        self.job: AsyncResult | None = None

    def update(self, game: Game, side: int | None, depth: int) -> Move | None:
        # The computer's move, once it is its turn and it has decided.
        wanted: bool = side == game.player and not game.over
        key: tuple[PositionKey, int, int] | None = (position_key(game), len(game.history), depth) if wanted else None
        if key != self.key:
            if self.job:        # the position or depth changed while it was thinking
                self.close()
                self.pool, self.job = multiprocessing.Pool(1), None
            self.key = key
            if wanted:
                self.job = self.pool.apply_async(computer_move, (copy.deepcopy(game), depth))
        if self.job and self.job.ready():
            move: Move = self.job.get()
            self.job = None
            return move
        return None

    def close(self) -> None:
        self.pool.terminate()
        self.pool.join()


class Solver:
    # Solves in a second process, so the window keeps responding.
    # There is no time limit. Moves take turns, and each turn after the first two is
    # twice as long as the last, so quick moves are not held up by slow ones.
    # A move shows Unknown once its second try fails, but is still retried.
    # With stop_at_win set in config.py, everything stops once a winning move is found.

    def __init__(self) -> None:
        self.pool: Pool = multiprocessing.Pool(1)
        self.key: PositionKey | None = None
        self.job: AsyncResult | None = None     # the move being solved
        self.current: tuple[Move, Game, int]    # its move, position and try number
        self.todo: list[tuple[Move, Game, int]] = []
        self.throttle: bool = False

    def update(self, game: Game) -> bool:
        # Collect and start work for this position. True if there is a new answer.
        key: PositionKey = position_key(game)
        new: bool = False
        if key != self.key:         # the position has changed
            new = self.start(game, key)

        results: Results = solved[key]
        if self.job and self.job.ready():
            answer: tuple[int, Move] | None = self.job.get()
            move, after, tries = self.current
            self.job = None
            if answer:      # the answer is for the opponent, so flip it
                results[move], new = -answer[0], True
            else:
                if tries + 1 >= len(TRIES):
                    results[move], new = None, True
                self.todo.append((move, after, tries + 1))  # back of the queue

        if STOP_AT_WIN and 1 in results.values():       # a win: stop checking
            self.todo = []
            if self.job:
                self.stop()

        if not self.job and self.todo:
            self.current = self.todo.pop(0)
            tries = self.current[2]
            seconds: float = TRIES[tries] if tries < len(TRIES) else TRIES[-1] * 2 ** (tries - len(TRIES) + 1)
            # 81: no limit on how early the position is
            self.job = self.pool.apply_async(solve, (self.current[1], 81, seconds, self.throttle))
        return new

    def start(self, game: Game, key: PositionKey) -> bool:
        # Set up the queue for a new position. True if a move was settled at once.
        if self.job:                # stop the old search
            self.stop()
        self.key, self.todo = key, []
        self.throttle = len(game.history) < FULL_SPEED_MOVES
        results: Results = solved.setdefault(key, {})
        new: bool = False
        for move in unique_moves(game):
            if results.get(move) is not None:
                continue
            after: Game = copy.deepcopy(game)
            after.play(*move)
            settled: bool
            value: int | None
            settled, value = quick_result(after, move)
            if settled:
                results[move], new = value, True
            elif move not in results and playable_empties(after) <= MAX_EMPTIES:
                self.todo.append((move, after, 0))
            else:       # very early or already slow: show Unknown, start with long tries
                results[move], new = None, True
                self.todo.append((move, after, len(TRIES)))
        return new

    def stop(self) -> None:
        # Abandon the running search. The only way is to replace the process.
        self.close()
        self.pool, self.job = multiprocessing.Pool(1), None

    def close(self) -> None:
        self.pool.terminate()
        self.pool.join()


def symmetries() -> list[list[int]]:
    # The 8 ways to rotate and flip a 3x3 grid. Each lists where squares 0-8 go.
    maps: list[list[int]] = []
    for transpose in (False, True):
        for flip_rows in (False, True):
            for flip_cols in (False, True):
                squares: list[int] = []
                for square in range(9):
                    row: int
                    col: int
                    row, col = divmod(square, 3)
                    if transpose:
                        row, col = col, row
                    squares.append((2 - row if flip_rows else row) * 3 + (2 - col if flip_cols else col))
                maps.append(squares)
    return maps


SYMMETRIES: list[list[int]] = symmetries()


def square_at(pos: tuple[int, int]) -> Move | None:
    # Return (board, cell) under the mouse, or None if it is not on a square.
    col: int
    x: int
    # Split into which board (col, row) and the pixel offset inside it (x, y).
    # An offset of BOARD or more means the click landed in the gap between boards.
    col, x = divmod(pos[0] - LEFT, BOARD + GAP)
    row: int
    y: int
    row, y = divmod(pos[1] - TOP, BOARD + GAP)
    if not (0 <= col < 3 and 0 <= row < 3 and x < BOARD and y < BOARD):
        return None
    return row * 3 + col, y // CELL * 3 + x // CELL


# Play where the user clicked. game.play() ignores illegal moves.
def click(game: Game, pos: tuple[int, int]) -> None:
    square: Move | None = square_at(pos)
    if square:
        game.play(*square)


# Open the window and run the event loop until Esc or the window is closed.
def main() -> None:
    global top_left, ai_side, ai_depth
    if sys.platform == "win32":  # stop Windows display scaling from blurring the window
        import ctypes
        try:    # handles screens with different scaling (Windows 8.1 and later)
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            ctypes.windll.user32.SetProcessDPIAware()
    pygame.init()
    # Settings toggled by the keyboard, and the game itself.
    screen: pygame.Surface = pygame.display.set_mode((WIDTH, HEIGHT), pygame.RESIZABLE)
    fullscreen: bool = False
    pygame.display.set_caption("Ultimate Tic-Tac-Toe")
    game: Game = Game()
    blind: bool = False
    dark: bool = True
    hints: bool = True
    game.auto_draw = AUTO_DRAW
    solver: Solver = Solver()
    changed: bool = True
    opponent: Opponent = Opponent()
    while True:
        reply: Move | None = opponent.update(game, ai_side, ai_depth)
        if reply:
            game.play(*reply)
            changed = True
            opponent.update(game, ai_side, ai_depth)    # it is no longer the computer's turn
        if changed:             # show the move before any solving starts
            draw(screen, game, blind, dark, hints)
            pygame.display.flip()
        new: bool = solver.update(game)
        if new or changed:
            remember(game)
        if new:
            draw(screen, game, blind, dark, hints)
            pygame.display.flip()
        # sleep until something happens, but keep checking on a running search
        busy: bool = bool(solver.job or opponent.job)
        event: pygame.event.Event = pygame.event.wait(50) if busy else pygame.event.wait()
        computers_turn: bool = ai_side == game.player and not game.over
        changed = event.type != pygame.NOEVENT
        # Input: left click plays a move, keys are listed in KEYS.
        if event.type == pygame.QUIT:
            break
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            if can_turn(game) and turn_button().collidepoint(event.pos):
                game = turn(game)
            elif not computers_turn:
                click(game, event.pos)
        elif event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                break
            if event.key == pygame.K_z and event.mod & (pygame.KMOD_CTRL | pygame.KMOD_META):
                game.undo()
                # against the computer, go back to your own turn
                while game.history and game.player == ai_side:
                    game.undo()
            elif event.key == pygame.K_SPACE:
                if not game.over and not computers_turn:
                    game.play(*pick_move(game))
            elif event.key == pygame.K_r:
                auto: bool = game.auto_draw     # restarting keeps the setting
                game = Game()
                game.auto_draw = auto
            elif event.key == pygame.K_i:      # off, then O, then X
                ai_side = 1 if ai_side is None else 0 if ai_side == 1 else None
            elif event.key in (pygame.K_EQUALS, pygame.K_PLUS, pygame.K_KP_PLUS):
                ai_depth = min(ai_depth + 1, MAX_AI_DEPTH)
            elif event.key in (pygame.K_MINUS, pygame.K_KP_MINUS):
                ai_depth = max(ai_depth - 1, 1)
            elif event.key == pygame.K_t:
                top_left = not top_left
            elif event.key == pygame.K_c:
                blind = not blind
            elif event.key == pygame.K_d:
                dark = not dark
            elif event.key == pygame.K_a:
                game.auto_draw = not game.auto_draw
            elif event.key == pygame.K_m:
                print_history(game)
            elif event.key == pygame.K_p:
                print_position(game)
            elif event.key == pygame.K_h:
                hints = not hints
            elif event.key == pygame.K_F11:
                fullscreen = not fullscreen
                if fullscreen:  # (0, 0) means the screen's own resolution
                    screen = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
                else:
                    screen = pygame.display.set_mode((WIDTH, HEIGHT), pygame.RESIZABLE)
    solver.close()
    opponent.close()
    pygame.quit()


if __name__ == "__main__":
    main()
