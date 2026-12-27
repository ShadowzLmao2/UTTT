# pygame window for playing Ultimate Tic-Tac-Toe, with solver hints.
#
# Rules live in game.py, solving in solver.py. This file only draws and handles input.
#
# Flow: main() waits for an event -> changes `game` or a setting -> draw().
# Solving: Solver runs reaches() in a second process, one move at a time, and puts
# each answer in `solved`, which draw() and the side panels read.
#
# Numbering: boards and cells are 0-8, row by row (as in game.py). Players: 0 = X, 1 = O.
# A move is (board, cell). Screen positions are (x, y) pixels from the top left.
#
# Layout globals, all in window pixels and set by fit():
#   SCALE  zoom compared with the starting window size
#   CELL   width of one square      BOARD  width of one small board (3 squares)
#   GAP    space between boards     LEFT, TOP  top left corner of the big board

import os, sys
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core"))   # game and solver
import sys
import time
import urllib.error
import urllib.request
import base64
import copy
import gzip
import json
import math
import multiprocessing
import os
import pickle
import random
from collections.abc import MutableMapping, MutableSequence
from functools import lru_cache

# each solver process imports this file again, so stop pygame greeting every time
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
import pygame
import solver
from solver import DEFAULT_CORES
from solve_position import from_moves
from config import auto_draw as AUTO_DRAW, stop_at_win as STOP_AT_WIN, save_evaluations as SAVE_EVALUATIONS, github_evaluations as REPOSITORY
from config import ai_openings as OPENINGS
from game import Game, WINS
from rate_moves import SOLVE_SECONDS
from solver import MAX_EMPTIES, encode, playable_empties, position_key, reaches

from multiprocessing.pool import AsyncResult, Pool
from game import Move
from solver import PositionKey
from build_solver import DATA

# How many moves ahead the computer player (I turns it on) and the evaluations look.
# Each player's turn counts as one. 10 takes about half a second a move; each 2 more is about 10 times slower.
AI_DEPTH: int = 14
# + and - change it while playing, between 1 and this.
MAX_AI_DEPTH: int = 20

Color = tuple[int, int, int]
Palette = tuple[Color, Color, Color]
# For each move: 1 = the player to move can force a win, 0 = draw, -1 = loss,
# None = unknown (too early or too slow). A move not in the dict is still being solved.
Results = MutableMapping[Move, int | None]     # a dict, or a Stored entry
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
WIDTH, HEIGHT = 634 + SIDE * 2, 729  # starting window size; everything scales from this
# The compact layout puts both move lists under the buttons, so it needs less room.
# It is used when the window is too small for the wide one (a 720p screen, say).
COMPACT_WIDTH: int = 828
COMPACT_HEIGHT: int = 646
COMPACT_BELOW: float = 0.95    # the wide layout's scale at which to switch
compact: bool = False          # set by fit()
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
    global SCALE, CELL, GAP, BOARD, LEFT, TOP, compact
    SCALE = min(width / WIDTH, height / HEIGHT)
    compact = SCALE < COMPACT_BELOW
    if compact:
        SCALE = min(width / COMPACT_WIDTH, height / COMPACT_HEIGHT)
    CELL, GAP = px(62), px(14)     # never 0, even in a tiny window
    BOARD = CELL * 3
    title: int = px(52 if compact else 80)     # room for the title and AI progress
    side: int = px(226) if compact else 0      # the panel beside the board
    LEFT = (width - BOARD * 3 - GAP * 2 - side) // 2
    TOP = (height - BOARD * 3 - GAP * 2 - title) // 2 + title


def window_size(small: bool) -> tuple[int, int]:
    # The size to open the window at, shrunk if the screen can't hold all of it.
    screen_width: int
    screen_height: int
    screen_width, screen_height = pygame.display.get_desktop_sizes()[0]
    room: tuple[int, int] = (screen_width - 40, screen_height - 80)   # title bar, taskbar
    if not small and WIDTH <= room[0] and HEIGHT <= room[1]:
        return WIDTH, HEIGHT
    shrink: float = min(1.0, room[0] / COMPACT_WIDTH, room[1] / COMPACT_HEIGHT)
    return int(COMPACT_WIDTH * shrink), int(COMPACT_HEIGHT * shrink)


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


cursor: Move | None = None      # chosen with the arrow keys; None until one is pressed
ARROWS: dict[int, tuple[int, int]] = {pygame.K_UP: (-1, 0), pygame.K_DOWN: (1, 0),
                                      pygame.K_LEFT: (0, -1), pygame.K_RIGHT: (0, 1)}


def move_cursor(game: Game, at: Move | None, key: int) -> Move:
    # One square in the arrow's direction, crossing boards and wrapping at the
    # edges. The first press only shows the cursor.
    if at is None:
        return (4 if game.target is None else game.target), 4
    row: int = at[0] // 3 * 3 + at[1] // 3     # 0-8 down the whole big board
    col: int = at[0] % 3 * 3 + at[1] % 3
    row, col = (row + ARROWS[key][0]) % 9, (col + ARROWS[key][1]) % 9
    return row // 3 * 3 + col // 3, row % 3 * 3 + col % 3


board_picture: tuple[tuple, pygame.Surface] | None = None    # what it shows, and the picture


def tinted(color: Color, strength: float) -> Color:
    # Text colour between the usual one and `color`: closer to `color` the stronger.
    share: float = 0.35 + 0.65 * math.sqrt(min(1.0, strength))
    red, green, blue = (round(ink + (end - ink) * share) for ink, end in zip(INK, color))
    return red, green, blue


def draw(screen: pygame.Surface, game: Game, blind: bool = False, dark: bool = True, hints: bool = True) -> None:
    global PAPER, INK, FAINT, SCALE, CELL, GAP, BOARD, LEFT, TOP
    PAPER, INK, FAINT = THEMES[dark]
    colors: Palette = COLORS[blind, dark]
    results: Results = view_results(game)
    moves: list[Move] = view_moves(game)
    value: int | None = position_value(game)
    # outline every winning move, or every drawing one once a draw is the best there is
    best: list[Move] = []
    if value is not None and value >= 0:
        best = [m for m in moves if results.get(m) == value]

    # the boards go on a larger canvas with the same layout, then are shrunk to fit
    width: int
    height: int
    width, height = screen.get_size()
    fit(width, height)
    # Smoothing the boards is the slow part of a redraw, so keep the last picture of
    # them: scrolling a list, for one, does not change it.
    global board_picture
    shown: list[Move] = best if hints else []
    looks: tuple = (width, height, colors, PAPER, blind, tuple(shown), tuple(view_moves(game)),
                    tuple(game.marks[0]), tuple(game.marks[1]), tuple(game.won), game.closed,
                    game.target, game.over)
    if board_picture is None or board_picture[0] != looks:
        canvas: pygame.Surface = pygame.Surface((width * SMOOTH, height * SMOOTH), 0, 32)
        SCALE *= SMOOTH
        CELL *= SMOOTH
        GAP *= SMOOTH
        BOARD *= SMOOTH
        LEFT *= SMOOTH
        TOP *= SMOOTH
        draw_boards(canvas, game, colors, blind, shown)
        board_picture = looks, pygame.transform.smoothscale(canvas, (width, height))
    screen.blit(board_picture[1], (0, 0))
    fit(width, height)      # back to window sizes, for the text and for clicks
    if cursor is not None:      # the square chosen with the arrow keys
        pygame.draw.rect(screen, colors[game.player], cell_rect(*cursor).inflate(px(2), px(2)),
                         px(5), border_radius=px(9))

    if hints:   # a warning on losing squares; W, D or an evaluation on the others
        for move in shown_moves(results, moves):
            square: pygame.Rect = cell_rect(*move)
            known: int | None = results.get(move)
            mark: str
            guess: float | None = None
            if known is None:
                guess = estimate_of(game, move)
                if guess is None:
                    continue
                mark = number(for_x(guess, game.player))
            else:
                mark = "Loss" if known == -1 else LABELS[known][0]
            if known == -1 and value != -1:     # there is something better to play
                pygame.draw.rect(screen, WARN, square.inflate(-px(6), -px(6)), px(2), border_radius=px(8))
            # In the colour of the player it favours (+ is X, - is O), stronger the
            # further from 0. A proven win or loss is the strongest.
            lead: float = for_x(float(known) if known is not None else guess or 0.0, game.player)
            color: Color = INK if round(lead, 2) == 0 else tinted(colors[0 if lead > 0 else 1], abs(lead))
            letter: pygame.Surface = get_font(px(20 if known is not None else 18)).render(mark, True, color)
            screen.blit(letter, square.move(px(7), px(5)).topleft)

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
    label: pygame.Surface = get_font(px(26 if compact else 34)).render(text, True, color)
    screen.blit(label, label.get_rect(center=(middle, TOP - px(30 if compact else 60))))
    sync_record(game)
    page_spots.clear()
    list_areas.clear()
    history_spots.clear()
    draw_panel(screen, game, colors, hints)
    if compact:     # one list at a time, chosen by the two tabs
        for i, (tab, title) in enumerate((("moves", "Moves"), ("history", "History"))):
            spot: pygame.Rect = pygame.Rect(panel_left() + i * px(109), side_top() + px(210), px(105), px(28))
            draw_button(screen, spot, title, selected=list_tab == tab)
            page_spots.append((spot, tab, 0))
        area: pygame.Rect = pygame.Rect(panel_left(), side_top() + px(246), px(214), 0)
        area.h = max(1, height - px(8) - area.y)
        if list_tab == "moves":
            draw_moves(screen, game, colors, hints, area)
        else:
            draw_history(screen, game, colors, hints, area)
    else:
        draw_moves(screen, game, colors, hints,
                   pygame.Rect(px(12), side_top(), LEFT - px(24), height - px(8) - side_top()))
        draw_history(screen, game, colors, hints,
                     pygame.Rect(panel_left(), side_top() + px(232), px(214), height - px(240) - side_top()))
    if settings_open:
        draw_settings(screen, game, blind, dark, hints)
    if entry is not None:
        draw_entry(screen)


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
    print("\nMove History")
    print(" ".join(f"{board + 1}-{cell + 1}" for board, cell in reversed(moves)) or "No moves yet",
          flush=True)


def print_position(game: Game) -> None:
    # Print the position in the notation from the README: one digit per move, which
    # solve mode (play_terminal.py --solve) accepts.
    moves: list[Move] = []
    old: Game = copy.deepcopy(game)
    while old.history:
        old, move = last_move(old)
        moves.append(move)
    print("\nCurrent Position")
    print(encode(Game(), moves[::-1]) or "No moves yet", flush=True)


def panel_left() -> int:     # where the right-hand panel starts
    return LEFT + BOARD * 3 + GAP * 2 + px(16)


def side_top() -> int:     # where the columns beside the board start, level with the title
    return TOP - px(46 if compact else 68)


def panel_button(row: int, column: int) -> pygame.Rect:
    # Screen area of one of the buttons on the right, two to a row.
    return pygame.Rect(panel_left() + column * px(109), side_top() + px((92 if compact else 110) + row * 38), px(105), px(32))


def turn_button() -> pygame.Rect:
    return panel_button(1, 1)


def view_moves(game: Game) -> list[Move]:
    # The moves to show: one of each mirrored set, or all of them (the T key).
    return unique_moves(game) if top_left else legal_moves(game)


def view_results(game: Game) -> Results:
    # Solved results for the shown moves. The solver only does the unique moves,
    # and their mirror images have the same results, so copy them across.
    results: Results = stored(game)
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
        results: Results | None = stored(here)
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
            stored(here)[move] = -value


def carry(game: Game) -> None:
    # Pass what is known forward along the moves played, so that solved lines stay
    # solved: after a winning move every reply loses, and after a drawing one no
    # reply wins. The opposite of remember().
    line: list[tuple[Game, Move]] = []
    here: Game = copy.deepcopy(game)
    while here.history:
        here, move = last_move(here)
        line.append((here, move))
    positions: list[Game] = [before for before, _ in line[::-1]] + [game]
    for (before, move), after in zip(line[::-1], positions[1:]):
        value: int | None = stored(before).get(move)
        if value is None or value == -1 or after.over:
            continue        # after a losing move, which reply wins is still to be found
        results: Stored = stored(after)
        for reply in unique_moves(after):
            if value == 1:
                results[reply] = -1
            elif results.get(reply) is None:
                no_win.add((results.key, results.code(reply)))


def position_value(game: Game) -> int | None:
    # As verdict(), also using the result of the move that led here: if it lost,
    # there is a win here even before the solver has found which move it is.
    value: int | None = verdict(view_results(game), view_moves(game))
    if value is None and game.history and not game.over:
        before, move = last_move(game)
        made: int | None = stored(before).get(move)
        value = None if made is None else -made
    return value


def pick_move(game: Game) -> Move:
    # The move for the space bar: the one with the best evaluation. A proven draw is
    # only taken if no move that could still win is rated as high, or higher. Moves
    # with no evaluation yet come after it. Ties are random.
    results: Results = view_results(game)
    filed: Stored = stored(game)

    def rank(move: Move) -> tuple[float, int]:
        score: float | None = move_score(game, move)
        known: int | None = results.get(move)
        if score is None:
            return 0.0, 0
        if known is not None:
            return score, 2 if known == 1 else 1
        return round(score, 2), 0 if (filed.key, filed.code(move)) in no_win else 2

    moves: list[Move] = view_moves(game)
    if position_value(game) == 1:   # there is a win here, so skip moves known not to be it
        moves = [m for m in moves if results.get(m) not in (0, -1)
                 and (filed.key, filed.code(m)) not in no_win] or moves
    best: tuple[float, int] = max(map(rank, moves))
    return random.choice([m for m in moves if rank(m) == best])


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


def draw_pager(screen: pygame.Surface, name: str, area: pygame.Rect, first: int, rows: int, total: int) -> None:
    # The buttons and position under a list that does not fit in `area`.
    if total <= rows:
        return
    for text, x, step in (("<", area.x, -rows), (">", area.x + min(area.w, px(214)) - px(40), rows)):
        spot: pygame.Rect = pygame.Rect(x, area.bottom - px(28), px(40), px(27))
        usable: bool = first > 0 if step < 0 else first + rows < total
        draw_button(screen, spot, text, enabled=usable)
        if usable:
            page_spots.append((spot, name, step))
    label: pygame.Surface = get_font(px(20)).render(
        f"{first + 1}-{min(first + rows, total)} of {total}", True, INK)
    screen.blit(label, label.get_rect(center=(area.x + min(area.w, px(214)) // 2, area.bottom - px(15))))


def draw_moves(screen: pygame.Surface, game: Game, colors: Palette, hints: bool, area: pygame.Rect) -> None:
    # The moves, best first, a page at a time.
    global moves_scroll, moves_seen
    moves: list[Move] = view_moves(game)
    if not moves or game.over:
        return
    results: Results = view_results(game)
    moves = shown_moves(results, moves)
    filed: Stored = stored(game)
    guesses: dict[Move, float | None] = {m: estimate_of(game, m) if hints else None for m in moves}

    def not_a_win(move: Move) -> bool:      # draw or loss, not yet known which
        return results.get(move) is None and (filed.key, filed.code(move)) in no_win

    # Win, then Draw, then not known yet, then No Win, then Loss; best evaluation first
    def rank(move: Move) -> tuple[int, float]:
        place: int = 3 if not_a_win(move) else {1: 0, 0: 1, None: 2, -1: 4}[results.get(move)]
        guess: float | None = guesses[move]
        return place, 0.0 if guess is None else -guess

    moves.sort(key=rank)

    def answer(move: Move) -> str:
        if not_a_win(move):
            return "No Win"
        value: int | None = results.get(move)
        if value is not None:
            return LABELS[value]
        guess: float | None = guesses[move]
        return "..." if guess is None else number(for_x(guess, game.player))

    spot: pygame.Rect = pygame.Rect(area.x, area.y, min(area.w, px(214)), px(30))
    draw_button(screen, spot, f"AI Plays {'XO'[game.player]}", selected=ai_side in (game.player, BOTH))
    button_spots.append((spot, AI_HERE_BUTTON, 0))
    top: int = area.y + px(38)
    row_height: int = px(26)
    rows: int = max(1, (area.bottom - top - px(32)) // row_height)     # 32: the pager
    if position_key(game) != moves_seen:    # a new position starts at its best moves
        moves_seen, moves_scroll = position_key(game), 0
    moves_scroll = min(max(moves_scroll, 0), max(0, len(moves) - rows))
    list_areas["moves"] = area
    font: pygame.font.Font = get_font(px(22))
    for i, move in enumerate(moves[moves_scroll:moves_scroll + rows]):
        value: int | None = results.get(move)
        color: Color = WARN if value == -1 else colors[game.player] if value == 1 else INK
        y: int = top + i * row_height
        screen.blit(font.render(f"Board {move[0] + 1}, Sq {move[1] + 1}", True, INK), (area.x, y))
        screen.blit(font.render(answer(move), True, color), (area.x + px(130), y))
    draw_pager(screen, "moves", area, moves_scroll, rows, len(moves))


def move_history(game: Game) -> list[tuple[int, str, int | None, float | None]]:
    # (player, text, result, evaluation) for every move, first to last, both for
    # the player who made it. The text is the square, with the board in front if
    # the player chose the board.
    moves: list[tuple[int, str, int | None, float | None]] = []
    here: Game = copy.deepcopy(game)
    while here.history:
        board: int = here.history[-1][0]
        marks: int = here.marks[1 - here.player][board]
        here.undo()
        cell: int = (marks ^ here.marks[here.player][board]).bit_length() - 1
        results: Results | None = stored(here)
        value: int | None = None
        filed: Move = min((s[board], s[cell]) for s in SYMMETRIES if mirrors(here, s))
        if results:     # results are filed under the mirror image the solver uses
            value = results.get(filed)
        text: str = f"{board + 1}-{cell + 1}" if here.target is None else f"{cell + 1}"
        moves.append((here.player, text, value, estimate_of(here, filed)))
    return moves[::-1]


history_back: int = 0   # rows scrolled up from the newest turns
history_seen: tuple[int, int] = (0, 0)    # moves in the record and on the board when last drawn
history_rows: int = 1    # turns on one page
moves_scroll: int = 0    # moves scrolled past in the list of moves
moves_seen: object = None    # the position that list was last drawn for
list_tab: str = "moves"    # the list the compact layout shows
# each list's screen area, for the scroll wheel, and its buttons: (area, list, rows to move)
list_areas: dict[str, pygame.Rect] = {}
page_spots: list[tuple[pygame.Rect, str, int]] = []


def scroll_list(name: str, rows: int) -> None:
    # Move down a list by `rows`, or up if negative.
    global moves_scroll, history_back
    if name == "moves":
        moves_scroll += rows
    else:       # this one is counted back from the newest turn
        history_back -= rows
# where each move was drawn, and how many moves clicking it keeps
history_spots: list[tuple[pygame.Rect, int]] = []


record: list[Move] = []     # every move of the line being looked at, including later ones


def moves_of_game(game: Game) -> list[Move]:
    moves: list[Move] = []
    old: Game = copy.deepcopy(game)
    while old.history:
        old, move = last_move(old)
        moves.append(move)
    return moves[::-1]


def sync_record(game: Game) -> None:
    # Keep the later moves while the game is an earlier point of the record.
    # Playing something different starts a new line from there.
    moves: list[Move] = moves_of_game(game)
    if moves != record[:len(moves)]:
        record[:] = moves


def go_to(game: Game, keep: int) -> None:
    # Show the position after `keep` moves of the record, back or forward.
    while len(game.history) > keep:
        game.undo()
    auto: bool = game.auto_draw
    game.auto_draw = False      # or a move played before it was turned on is refused
    for move in record[len(game.history):keep]:
        game.play(*move)
    game.auto_draw = auto


def turned_later(old: list[Move], new: list[Move], later: list[Move]) -> list[Move]:
    # The moves after the current one, turned the same way Rotate Board turned the rest.
    for squares in SYMMETRIES:
        if all((squares[b], squares[c]) == move for (b, c), move in zip(old, new)):
            return [(squares[b], squares[c]) for b, c in later]
    return []


def rotate(game: Game) -> Game:
    old: list[Move] = moves_of_game(game)
    later: list[Move] = record[len(old):]
    turned: Game = turn(game)
    new: list[Move] = moves_of_game(turned)
    record[:] = new + turned_later(old, new, later)
    return turned


def read_openings(lines: list[str]) -> list[list[Move]]:
    # The config's openings as moves. A line that can't be read is reported and left out.
    openings: list[list[Move]] = []
    for line in lines:
        try:
            openings.append(moves_of_game(from_moves(line)))
        except ValueError as error:
            print(f"config.py: skipped the opening {line!r}: {error}", file=sys.stderr)
    return openings


def opening_move(game: Game, openings: list[list[Move]]) -> Move | None:
    # The next move of the first opening that the game has followed so far.
    moves: list[Move] = moves_of_game(game)
    for line in openings:
        if len(line) > len(moves) and line[:len(moves)] == moves and game.is_legal(*line[len(moves)]):
            return line[len(moves)]
    return None


def draw_history(screen: pygame.Surface, game: Game, colors: Palette, hints: bool, area: pygame.Rect) -> None:
    # One row per turn with a button for X's
    # move and one for O's, each with its result or evaluation.
    global history_back, history_seen, history_rows
    full: Game = copy.deepcopy(game)
    go_to(full, len(record))
    moves: list[tuple[int, str, int | None, float | None]] = move_history(full)
    current: int = len(game.history)
    left: int = area.x
    top: int = area.y
    title: int = 0 if compact else px(30)     # the compact layout has a tab instead
    row_height: int = px(30)
    rows: int = max(1, (area.h - title - px(32)) // row_height)     # 32: the pager
    history_rows = rows
    list_areas["history"] = area
    turns: int = (len(moves) + 1) // 2
    last: int = max(0, turns - rows)        # the first row shown when at the end
    if (len(moves), current) != history_seen:   # a move was made, taken back or clicked
        # stay where the list was, moving only as far as needed to show the latest move
        shown: int = max(0, (history_seen[0] + 1) // 2 - rows) - history_back
        history_seen = len(moves), current
        row: int = max(0, (current - 1) // 2)
        history_back = last - min(last, max(row - rows + 1, min(shown, row)))
    history_back = min(max(history_back, 0), last)
    start = last - history_back

    if not compact:
        screen.blit(get_font(px(30)).render("Moves", True, INK), (left, top))
    draw_pager(screen, "history", area, start, rows, turns)

    for turn_index in range(start, min(start + rows, turns)):
        y: int = top + title + (turn_index - start) * row_height
        label: pygame.Surface = get_font(px(20)).render(f"{turn_index + 1}.", True, INK)
        screen.blit(label, label.get_rect(midright=(left + px(24), y + px(13))))
        for i in range(2):
            index: int = turn_index * 2 + i
            if index >= len(moves):
                break
            player, text, value, guess = moves[index]
            spot: pygame.Rect = pygame.Rect(left + px(30 + i * 94), y, px(90), px(27))
            history_spots.append((spot, index + 1))
            draw_button(screen, spot, selected=index + 1 == current)
            later: bool = index >= current      # taken back: faded
            name: pygame.Surface = get_font(px(21)).render(text, True, FAINT if later else colors[player])
            screen.blit(name, name.get_rect(midleft=(spot.x + px(7), spot.centery)))
            if index == solving_move and not later:     # being solved now
                pygame.draw.line(screen, colors[player], (spot.x + px(7), spot.bottom - px(6)),
                                 (spot.x + px(7) + name.get_width(), spot.bottom - px(6)), px(2))
            if not hints or (value is None and guess is None):
                continue
            answer: str = LABELS[value][0] if value is not None else number(for_x(guess or 0.0, player))
            color: Color = FAINT if later else WARN if value == -1 else INK
            note: pygame.Surface = get_font(px(18)).render(answer, True, color)
            screen.blit(note, note.get_rect(midright=(spot.right - px(6), spot.centery)))


settings_open: bool = False     # the settings screen, opened and closed with Esc
QUIT_BUTTON: int = -1           # the "key" of the button that closes the program
AI_HERE_BUTTON: int = -2        # the "key" of "AI Plays X" above the list of moves
settings_box: pygame.Rect = pygame.Rect(0, 0, 0, 0)     # where the settings screen was drawn
# where each button was drawn, its key, and the modifier keys it stands for
button_spots: list[tuple[pygame.Rect, int, int]] = []


def button_click(pos: tuple[int, int]) -> tuple[int, int] | None:
    # The key and modifiers of the button at `pos`, or None.
    return next(((key, mod) for spot, key, mod in button_spots if spot.collidepoint(pos)), None)


def draw_button(screen: pygame.Surface, spot: pygame.Rect, text: str = "", selected: bool = False,
                enabled: bool = True) -> None:
    # A raised box: a lighter face on a darker edge. `selected` outlines it.
    face: Color = tuple((3 * p + f) // 4 for p, f in zip(PAPER, FAINT))     # type: ignore[assignment]
    pygame.draw.rect(screen, FAINT, spot, border_radius=px(7))
    pygame.draw.rect(screen, face, (spot.x + px(1), spot.y + px(1), spot.w - px(2), spot.h - px(4)),
                     border_radius=px(6))
    if selected:
        pygame.draw.rect(screen, INK, spot, px(2), border_radius=px(7))
    if text:
        size: int = px(21)
        while size > 8 and get_font(size).size(text)[0] > spot.w - px(8):     # keep it inside
            size -= 1
        label: pygame.Surface = get_font(size).render(text, True, INK if enabled else FAINT)
        screen.blit(label, label.get_rect(center=(spot.centerx, spot.centery - px(1))))


def move_score(game: Game, move: Move) -> float | None:
    # How good a move is for the player making it, from -1 to 1: the proven result
    # if there is one, else the estimate.
    known: int | None = view_results(game).get(move)
    if known is not None:
        return float(known)
    guess: float | None = estimate_of(game, move)
    filed: Stored = stored(game)
    if guess is not None and (filed.key, filed.code(move)) in no_win:
        return min(guess, 0.0)
    return guess


def evaluation(game: Game) -> float | None:
    # The best of the legal moves for the player to move, from -1 to 1, using what
    # the solver has proved where it has. None if there is nothing to go on yet.
    proven: int | None = position_value(game)
    if proven is not None:
        return float(proven)
    # what the search of the position before said about the move that was played
    earlier: float | None = None
    deeper: bool = False
    if game.history:
        before, played = last_move(game)
        guess: float | None = estimate_of(before, played)
        if guess is not None:
            earlier = -guess
            # keep showing it until this position has been searched as far
            deeper = estimated.get(position_key(game), 0) < estimated.get(position_key(before), 0)
    if deeper:
        return earlier
    values: list[float | None] = [move_score(game, move) for move in view_moves(game)]
    if not values or None in values:    # a few proven losses don't make the position lost
        return earlier
    return max(value for value in values if value is not None)


def draw_gear(screen: pygame.Surface, centre: tuple[int, int], radius: int, color: Color) -> None:
    # A cog with 8 teeth and a hole, drawn larger and shrunk to smooth its edges.
    big: int = radius * 8
    icon: pygame.Surface = pygame.Surface((big, big), pygame.SRCALPHA)
    points: list[tuple[float, float]] = []
    for tooth in range(8):      # up one side of the tooth, across it, down, along the gap
        for turn, out in ((-0.30, 0.72), (-0.17, 1.0), (0.17, 1.0), (0.30, 0.72)):
            angle: float = (tooth + turn) * math.tau / 8
            points.append((big / 2 * (1 + out * math.cos(angle)), big / 2 * (1 + out * math.sin(angle))))
    pygame.draw.polygon(icon, color, points)
    pygame.draw.circle(icon, (0, 0, 0, 0), (big // 2, big // 2), big // 7)
    small: pygame.Surface = pygame.transform.smoothscale(icon, (radius * 2, radius * 2))
    screen.blit(small, small.get_rect(center=centre))


# Right-hand panel: the result or evaluation, and the buttons for playing.
def draw_panel(screen: pygame.Surface, game: Game, colors: Palette, hints: bool) -> None:
    x: int = panel_left()
    top: int = side_top()
    winner: int | None
    winner, _ = outcome(game)
    if winner is not None:      # a box in the winner's colour, or dark for a draw
        screen.blit(get_font(px(30)).render("Result", True, INK), (x, top))
        box: pygame.Rect = pygame.Rect(x, top + px(38), px(214), px(46 if compact else 58))   # ends above the buttons
        pygame.draw.rect(screen, INK if winner == -1 else colors[winner], box, border_radius=px(10))
        text: str = "Draw" if winner == -1 else f"{'XO'[winner]} wins"
        label: pygame.Surface = get_font(px(36)).render(text, True, PAPER)
        screen.blit(label, label.get_rect(center=box.center))
    else:
        screen.blit(get_font(px(30)).render("Evaluation", True, INK), (x, top))
        best: float | None = evaluation(game) if hints else None
        # O on the left, X on the right: the bar fills from the middle towards the
        # player who is ahead, by the number above it
        lead: float = 0.0       # from -1 (O is winning) to 1 (X is winning)
        if best is not None:
            lead = best if game.player == 0 else -best
        ahead: Color = INK if round(lead, 2) == 0 else colors[0 if lead > 0 else 1]
        text = "Off" if not hints else "..." if best is None else number(lead)
        label = get_font(px(30)).render(text, True, ahead)
        screen.blit(label, label.get_rect(center=(x + px(107), top + px(48))))
        depth: int = estimated.get(position_key(game), 0)
        note: str = ("" if not hints else "proven" if position_value(game) is not None
                     else f"depth {depth}" if depth else "")
        small: pygame.Surface = get_font(px(18)).render(note, True, INK)
        screen.blit(small, small.get_rect(midright=(x + px(214), top + px(48))))
        bar: pygame.Rect = pygame.Rect(x + px(24), top + px(72), px(166), px(12))
        for player, across in ((1, x + px(8)), (0, x + px(206))):
            mark: pygame.Surface = get_font(px(30)).render("XO"[player], True, colors[player])
            screen.blit(mark, mark.get_rect(center=(across, bar.centery)))
        pygame.draw.rect(screen, FAINT, bar, px(1), border_radius=px(5))
        # a square root, as most leads are small and would hardly show otherwise
        end: int = bar.centerx + round(math.copysign(math.sqrt(abs(lead)), lead) * bar.w / 2)
        if end != bar.centerx:
            pygame.draw.rect(screen, ahead, (min(bar.centerx, end), bar.y + px(2),
                                             abs(end - bar.centerx), bar.h - px(4)))
        pygame.draw.line(screen, INK, (bar.centerx, bar.y - px(2)), (bar.centerx, bar.bottom + px(1)), px(2))

    button_spots.clear()
    buttons: tuple[tuple[int, int, str, int, int, bool], ...] = (     # row, column, text, key, modifiers, usable
        (0, 0, "New Game (R)", pygame.K_r, 0, True),
        (1, 0, "Auto (Space)", pygame.K_SPACE, 0, not game.over),
        (1, 1, "Rotate (O)", pygame.K_o, 0, can_turn(game)),
        (2, 0, "Load (L)", pygame.K_l, 0, True),
        (2, 1, "", pygame.K_ESCAPE, 0, True))       # settings: drawn below
    for row, column, text, key, mod, usable in buttons:
        spot: pygame.Rect = panel_button(row, column)
        draw_button(screen, spot, text, enabled=usable)
        if usable:
            button_spots.append((spot, key, mod))

    # Undo and Redo share one button's space
    spot = panel_button(0, 1)
    half: int = (spot.w - px(5)) // 2
    for text, left, mod, usable in (("Undo", spot.x, pygame.KMOD_CTRL, bool(game.history)),
                                    ("Redo", spot.right - half, pygame.KMOD_CTRL | pygame.KMOD_SHIFT,
                                     len(record) > len(game.history))):
        part: pygame.Rect = pygame.Rect(left, spot.y, half, spot.h)
        draw_button(screen, part, text, enabled=usable)
        if usable:
            button_spots.append((part, pygame.K_z, mod))

    spot = panel_button(2, 1)       # the settings button: a gear and its name
    name: pygame.Surface = get_font(px(21)).render("Settings", True, INK)
    start: int = spot.centerx - (px(24) + name.get_width()) // 2     # 18 for the gear, 6 between
    draw_gear(screen, (start + px(9), spot.centery - px(1)), px(9), INK)
    screen.blit(name, name.get_rect(midleft=(start + px(24), spot.centery - px(1))))


def draw_settings(screen: pygame.Surface, game: Game, blind: bool, dark: bool, hints: bool) -> None:
    # The settings screen, over the board. Every key shown also works when it is closed.
    global settings_box
    button_spots.clear()
    size: int = BOARD * 3 + GAP * 2
    box: pygame.Rect = pygame.Rect(0, 0, px(440), px(615))
    box.center = (LEFT + size // 2, TOP + size // 2)
    box.clamp_ip(screen.get_rect())
    settings_box = box
    pygame.draw.rect(screen, PAPER, box, border_radius=px(14))
    pygame.draw.rect(screen, INK, box, px(3), border_radius=px(14))
    title: pygame.Surface = get_font(px(34)).render("Settings", True, INK)
    screen.blit(title, title.get_rect(midtop=(box.centerx, box.y + px(10))))

    left: int = box.x + px(24)
    y: int = box.y + px(54)

    def heading(text: str) -> None:
        nonlocal y
        screen.blit(get_font(px(26)).render(text, True, INK), (left, y))
        pygame.draw.line(screen, FAINT, (left, y + px(24)), (box.right - px(24), y + px(24)), px(1))
        y += px(30)

    def add(text: str, key: int, spot: pygame.Rect, selected: bool = False) -> None:
        draw_button(screen, spot, text, selected)
        button_spots.append((spot, key, 0))

    def label(name: str, shortcut: str) -> None:
        # The name on the left, and its key in a column shared by every row.
        text: pygame.Surface = get_font(px(22)).render(name, True, INK)
        screen.blit(text, text.get_rect(midleft=(left, y + px(13))))
        if shortcut:    # keys separated by a space each get a box of their own
            parts: list[str] = shortcut.split()
            wide: int = (px(58) - px(4) * (len(parts) - 1)) // len(parts)
            for i, part in enumerate(parts):
                cap: pygame.Rect = pygame.Rect(box.x + px(212) + i * (wide + px(4)), y + px(2), wide, px(23))
                pygame.draw.rect(screen, FAINT, cap, px(1), border_radius=px(5))
                font: pygame.font.Font = get_font(px(20))
                if part == "I":     # one with bars top and bottom, so it isn't read as an l
                    font = pygame.font.SysFont("consolas,couriernew,dejavusansmono", round(px(20) * 0.75))
                keys: pygame.Surface = font.render(part, True, INK)
                screen.blit(keys, keys.get_rect(center=cap.center))

    def row(name: str, shortcut: str, key: int, state: str, on: bool = False) -> None:
        nonlocal y
        label(name, shortcut)
        add(state, key, pygame.Rect(box.right - px(134), y, px(110), px(27)), on)
        y += px(31)

    def switch(name: str, shortcut: str, key: int, on: bool) -> None:
        row(name, shortcut, key, "On" if on else "Off", on)

    heading("AI")
    row("AI Plays", "I", pygame.K_i, "Off" if ai_side is None else ("X", "O", "Both")[ai_side],
        ai_side is not None)
    label("Depth", "- +")
    add("-", pygame.K_MINUS, pygame.Rect(box.right - px(134), y, px(32), px(27)))
    add("+", pygame.K_EQUALS, pygame.Rect(box.right - px(56), y, px(32), px(27)))
    depth: pygame.Surface = get_font(px(22)).render(str(ai_depth), True, INK)
    screen.blit(depth, depth.get_rect(center=(box.right - px(79), y + px(13))))
    y += px(31)

    heading("Game")
    switch("Auto Draw", "A", pygame.K_a, game.auto_draw)
    switch("Hints", "H", pygame.K_h, hints)
    switch("Top Left Only", "T", pygame.K_t, top_left)

    heading("Display")
    switch("Dark Mode", "D", pygame.K_d, dark)
    switch("Color Blind", "C", pygame.K_c, blind)
    switch("Small Window", "W", pygame.K_w, compact)
    switch("Fullscreen", "F11", pygame.K_F11, bool(screen.get_flags() & pygame.FULLSCREEN))

    heading("Print to Terminal")
    row("Moves", "M", pygame.K_m, "Print")
    row("Position", "P", pygame.K_p, "Print")

    pygame.draw.line(screen, FAINT, (left, y + px(2)), (box.right - px(24), y + px(2)), px(1))
    y += px(8)
    row("Close Settings", "Esc", pygame.K_ESCAPE, "Back")
    row("Close Program", "", QUIT_BUTTON, "Quit")
    help_text: pygame.Surface = get_font(px(19)).render(
        "Use Arrow Keys and Enter to Navigate", True, INK)
    screen.blit(help_text, help_text.get_rect(midbottom=(box.centerx, box.bottom - px(8))))


entry: str | None = None    # what is typed in the "load position" box, None if it is closed
entry_error: str = ""


def clipboard() -> str:
    # The copied text, or "" if there is none.
    import tkinter
    try:
        window = tkinter.Tk()
        window.withdraw()
        try:
            return window.clipboard_get()
        finally:
            window.destroy()
    except tkinter.TclError:
        return ""


def load_position(code: str) -> Game | None:
    # The game for a position code. If the code is wrong, leaves the box open
    # with the reason and returns None.
    global entry, entry_error
    code = "".join(code.split())
    try:
        if not code:
            raise ValueError("type or paste a code first")
        loaded: Game = from_moves(code)
    except ValueError as error:
        entry, entry_error = code, str(error)
        return None
    entry, entry_error = None, ""
    return loaded


def type_entry(event: pygame.event.Event) -> Game | None:
    # A key pressed while the box is open. Returns a game once one is loaded.
    global entry, entry_error
    paste: bool = event.key == pygame.K_v and bool(event.mod & (pygame.KMOD_CTRL | pygame.KMOD_META))
    if event.key == pygame.K_ESCAPE:
        entry, entry_error = None, ""
    elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
        return load_position(entry or "")
    elif paste:
        entry, entry_error = "".join(clipboard().split()), ""
    elif event.key == pygame.K_BACKSPACE:
        entry, entry_error = (entry or "")[:-1], ""
    elif event.unicode and event.unicode in "123456789":
        entry, entry_error = (entry or "") + event.unicode, ""
    return None


def draw_entry(screen: pygame.Surface) -> None:
    # The "load position" box, over the middle of the board.
    size: int = BOARD * 3 + GAP * 2
    box: pygame.Rect = pygame.Rect(0, 0, size - px(40), px(250))
    box.center = (LEFT + size // 2, TOP + size // 2)
    pygame.draw.rect(screen, PAPER, box, border_radius=px(12))
    pygame.draw.rect(screen, INK, box, px(3), border_radius=px(12))
    code: str = (entry or "") + "_"
    lines: list[tuple[str, int, Color]] = [("Load Position", 32, INK)]
    lines += [(code[i:i + 40], 24, INK) for i in range(0, len(code), 40)]
    if entry_error:
        lines.append((entry_error[0].upper() + entry_error[1:], 22, WARN))
    for i, (text, height, color) in enumerate(lines):
        label: pygame.Surface = get_font(px(height)).render(text, True, color)
        screen.blit(label, label.get_rect(midtop=(box.centerx, box.y + px(16 + i * 30))))
    hint: pygame.Surface = get_font(px(20)).render("Ctrl+V: Paste    Enter: Load    Esc: Cancel", True, INK)
    screen.blit(hint, hint.get_rect(midbottom=(box.centerx, box.bottom - px(14))))


BOTH: int = 2
AI_PAUSE: float = 0.5       # least seconds per move when the computer plays both sides
ai_side: int | None = None      # who the computer controls: 0 is X, 1 is O, or BOTH
ai_depth: int = AI_DEPTH
solving_move: int | None = None     # how many moves had been played in the position being solved
# Results, so redraws are instant. A position and its rotations and mirrors share
# one entry, filed as the top left version: key -> pairs of bytes (move, result).
# Read and write it through stored().
solved: dict[int, bytearray] = {}
# Moves known not to win, though not yet whether they draw or lose. They are filed
# like `solved`, as (position, move), and are never saved: only results are.
no_win: set[tuple[int, int]] = set()
VALUES: tuple[int | None, ...] = (-1, 0, 1, None)


@lru_cache(maxsize=None)
def images() -> tuple[tuple[int, ...], ...]:
    # For each symmetry, what every 9-bit set of squares turns into.
    return tuple(tuple(sum(1 << squares[i] for i in range(9) if mask >> i & 1) for mask in range(512))
                 for squares in SYMMETRIES)


@lru_cache(maxsize=4096)
def top_left_form(boards: tuple[int, ...], target: int, rest: int) -> tuple[int, list[list[int]]]:
    # The smallest number any symmetry gives this position, and the symmetries
    # that give it. A board is its marks (X | O << 9), or 1 << 18 and up if closed.
    forms: list[int] = []
    for squares, image in zip(SYMMETRIES, images()):
        turned: list[int] = [0] * 9
        for b, board in enumerate(boards):
            turned[squares[b]] = board if board >> 18 else image[board & 511] | image[board >> 9] << 9
        key: int = 0 if target < 0 else squares[target] + 1
        for board in turned:
            key = key << 19 | board
        forms.append(key << 4 | rest)
    best: int = min(forms)
    return best, [squares for squares, form in zip(SYMMETRIES, forms) if form == best]


class Stored(MutableMapping):
    # The entry for one position, with moves turned to match how it lies on the board.

    def __init__(self, game: Game) -> None:
        boards: tuple[int, ...] = tuple(
            1 << 18 | (game.won[0] >> b & 1) | (game.won[1] >> b & 1) << 1 if game.closed >> b & 1
            else game.marks[0][b] | game.marks[1][b] << 9 for b in range(9))
        winner: int = 0 if game.winner is None else game.winner + 1
        self.key, self.same = top_left_form(boards, -1 if game.target is None else game.target,
                                            game.player | game.over << 1 | winner << 2)

    def code(self, move: Move) -> int:      # the move as filed
        return min(squares[move[0]] * 9 + squares[move[1]] for squares in self.same)

    def find(self, move: Move) -> int:      # where its pair starts, or -1
        at: int = solved.get(self.key, bytearray())[0::2].find(self.code(move))
        return at * 2 if at >= 0 else -1

    def __getitem__(self, move: Move) -> int | None:
        at: int = self.find(move)
        if at < 0:
            raise KeyError(move)
        return VALUES[solved[self.key][at + 1]]

    def __setitem__(self, move: Move, value: int | None) -> None:
        at: int = self.find(move)
        data: bytearray = solved.setdefault(self.key, bytearray())
        if at < 0:
            data += bytes((self.code(move), VALUES.index(value)))
        else:
            data[at + 1] = VALUES.index(value)

    def __delitem__(self, move: Move) -> None:
        at: int = self.find(move)
        if at < 0:
            raise KeyError(move)
        del solved[self.key][at:at + 2]

    def __iter__(self):
        for code in solved.get(self.key, b"")[0::2]:
            board, cell = divmod(code, 9)   # turn it back to how the board lies
            yield min((squares.index(board), squares.index(cell)) for squares in self.same)

    def __len__(self) -> int:
        return len(solved.get(self.key, b"")) // 2


def stored(game: Game) -> Stored:
    return Stored(game)
TRIES: tuple[float, float] = (0.25, 3.0)  # seconds for a move's first and second try
FULL_SPEED_MOVES: int = 36  # the solver is throttled until this many moves are played


# ---- Keeping results on GitHub ----
# Every upload adds a new file to the repository's "evaluations" folder, and nothing
# there is ever changed or deleted. Set github_evaluations in config.py to
# "yourname/repository", and put a token that can read and write that repository's
# contents in the GITHUB_TOKEN environment variable. Never write the token into a
# file in the repository.
CLOUD_FOLDER: str = "evaluations"
UNKNOWN_RESULT: int = 3        # a move's result when it could not be solved
Entries = dict[int, bytearray]      # position -> pairs of bytes (move, result)


def pack_results(entries: Entries) -> bytes:
    # For each position: 23 bytes of key, how many moves, then the pairs.
    # A plain format, so reading a downloaded file can never run code.
    data = bytearray()
    for key, pairs in entries.items():
        data += key.to_bytes(23, "big") + bytes((len(pairs) // 2,)) + pairs
    return gzip.compress(bytes(data))


def merge_results(into: Entries, packed: bytes) -> None:
    # Add a packed file's results. A solved result is never replaced by unknown.
    data: bytes = gzip.decompress(packed)
    at: int = 0
    while at < len(data):
        key: int = int.from_bytes(data[at:at + 23], "big")
        end: int = at + 24 + 2 * data[at + 23]
        if end > len(data):
            raise ValueError("the file is cut short")
        pairs: bytearray = into.setdefault(key, bytearray())
        for move, value in zip(data[at + 24:end:2], data[at + 25:end:2]):
            i: int = pairs[0::2].find(move)
            if i < 0:
                pairs += bytes((move, value))
            elif value != UNKNOWN_RESULT:
                pairs[2 * i + 1] = value
        at = end


def new_results(entries: Entries, already: Entries) -> Entries:
    # The solved results in `entries` that `already` doesn't have.
    found: Entries = {}
    for key, pairs in entries.items():
        old: bytearray = already.get(key, bytearray())
        have: set = set(zip(old[0::2], old[1::2]))
        extra = bytearray()
        for move, value in zip(pairs[0::2], pairs[1::2]):
            if value != UNKNOWN_RESULT and (move, value) not in have:
                extra += bytes((move, value))
        if extra:
            found[key] = extra
    return found


def github_request(repository: str, path: str, body: dict | None = None, raw: bool = False) -> bytes:
    token: str = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        raise OSError("the GITHUB_TOKEN environment variable is not set")
    message = urllib.request.Request(
        f"https://api.github.com/repos/{repository}{path}",
        data=None if body is None else json.dumps(body).encode(),
        method="GET" if body is None else "PUT",
        headers={"Authorization": f"Bearer {token}",
                 "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json"})
    with urllib.request.urlopen(message, timeout=30) as reply:
        return reply.read()


def download_results(repository: str) -> Entries:
    # Everything saved in the repository. It is kept in memory, not on disk.
    try:
        listing: list = json.loads(github_request(repository, f"/contents/{CLOUD_FOLDER}"))
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
        github_request(repository, "")     # fails too if the repository itself can't be seen
        return {}                   # nothing has been uploaded yet
    entries: Entries = {}
    for item in listing:
        if item["name"].endswith(".bin.gz"):
            merge_results(entries, github_request(repository, f"/contents/{CLOUD_FOLDER}/{item['name']}", raw=True))
    return entries


def upload_results(repository: str, entries: Entries) -> None:
    # Add the entries as a new file. GitHub refuses to overwrite an existing one
    # this way, so what is already there stays as it is.
    name: str = f"{time.strftime('%Y%m%d-%H%M%S')}-{os.urandom(3).hex()}.bin.gz"
    github_request(repository, f"/contents/{CLOUD_FOLDER}/{name}",
            {"message": "Add evaluations", "content": base64.b64encode(pack_results(entries)).decode()})


SAVE_FILE: str = os.path.join(DATA, "evaluations_new.bin.gz")
OLD_FILE: str = os.path.join(os.path.dirname(SAVE_FILE), "evaluations_top_left.pkl.gz")
ESTIMATES_FILE: str = os.path.join(os.path.dirname(SAVE_FILE), "estimates.pkl.gz")
ESTIMATES_VERSION: int = 1      # raise it when the way of estimating changes
SAVE_SECONDS: float = 60    # how often new results are written while the window is open
on_github: dict[int, bytearray] = {}    # what was downloaded, so it isn't saved again


def known_count() -> int:
    # How many moves have an answer. It only grows as the solver learns more.
    return sum(len(data) // 2 - data[1::2].count(VALUES.index(None)) for data in solved.values())


def load_evaluations() -> bool:
    # Add the results on GitHub and on this device to `solved`. False if a local
    # file can't be read, so that it is left alone instead of being saved over.
    if REPOSITORY:
        try:
            on_github.update(download_results(REPOSITORY))
            solved.update((key, bytearray(pairs)) for key, pairs in on_github.items())
        except Exception as error:      # offline, no token, a wrong name...
            print(f"Could not download the evaluations from GitHub: {error}")
    try:
        if os.path.exists(OLD_FILE):    # your own file from the earlier version
            with gzip.open(OLD_FILE, "rb") as file:
                merge_results(solved, pack_results(pickle.load(file)))
        if os.path.exists(SAVE_FILE):
            with open(SAVE_FILE, "rb") as file:
                merge_results(solved, file.read())
    except Exception as error:     # a damaged file can raise almost anything
        print(f"Could not read the saved evaluations, so nothing will be saved: {error}")
        return False
    return True


def save_evaluations() -> bool:
    # Write what GitHub doesn't have. A new file is swapped in, so a crash can't
    # leave half a file.
    try:
        with open(SAVE_FILE + ".tmp", "wb") as file:
            file.write(pack_results(new_results(solved, on_github)))
        os.replace(SAVE_FILE + ".tmp", SAVE_FILE)
        if os.path.exists(OLD_FILE):    # its results are in the new file now
            os.remove(OLD_FILE)
    except OSError as error:
        print(f"Could not save the evaluations: {error}")
        return False
    return True


def load_estimates() -> None:
    # The evaluations of earlier runs. A file that can't be used is ignored: they
    # are only guesses, and get worked out again.
    try:
        with gzip.open(ESTIMATES_FILE, "rb") as file:
            version, values, done, *later = pickle.load(file)     # older files have no `backed`
        if version == ESTIMATES_VERSION:
            estimates.update(values)
            estimated.update(done)
            if later:
                backed.update(later[0])
    except FileNotFoundError:
        pass
    except Exception as error:      # a damaged file can raise almost anything
        print(f"Could not read the saved estimates: {error}")


def save_estimates() -> None:
    try:
        with gzip.open(ESTIMATES_FILE + ".tmp", "wb") as file:
            # without the C library the deeper searches are skipped, so don't file them as done
            pickle.dump((ESTIMATES_VERSION, estimates, estimated if solver.fast_lookahead else {}, backed), file)
        os.replace(ESTIMATES_FILE + ".tmp", ESTIMATES_FILE)
    except OSError as error:
        print(f"Could not save the estimates: {error}")


def upload_evaluations() -> None:
    # Send the new results to GitHub, then free the space on this device. If
    # anything fails the local file stays, and the next run tries again.
    new: dict[int, bytearray] = new_results(solved, on_github)
    try:
        if new:
            upload_results(REPOSITORY, new)
        os.remove(SAVE_FILE)
    except Exception as error:
        print(f"Could not upload to GitHub, so the results stay on this device: {error}")


def quick_result(game: Game, move: Move) -> tuple[bool, int | None]:
    # Return (settled, result) for moves that need no search. `game` is after `move`.
    if game.over:
        return True, 0 if game.winner is None else 1
    me: int = game.player       # the opponent of whoever just moved
    for board, cell in legal_moves(game):
        if WINS[game.marks[me][board] | 1 << cell] and WINS[game.won[me] | 1 << board]:
            return True, -1     # they can win the whole game at once
    return False, None


# [solving, fraction done]; in the opponent's process, the array shared with the window
progress: MutableSequence[float] = [0.0, 0.0]


def share_progress(array) -> None:
    global progress
    progress = array


def report(solving: bool, fraction: float) -> None:
    progress[0], progress[1] = float(solving), fraction


def computer_move(game: Game, depth: int) -> Move:
    # Runs in the opponent's process.
    from rate_moves import choose_move
    return choose_move(game, depth, report)


THINKING_DELAY: float = 0.3     # quicker moves than this show no bar


def draw_thinking(screen: pygame.Surface, colors: Palette, player: int, solving: bool,
                  fraction: float, seconds: float) -> None:
    # A bar between the title and the board while the computer thinks.
    width: int = BOARD * 3 + GAP * 2
    bar: pygame.Rect = pygame.Rect(LEFT, TOP - px(39), width, px(31))
    pygame.draw.rect(screen, PAPER, bar)
    if fraction >= 1:       # it has a move, and is waiting to play it
        text: str = f"AI checking its move, {seconds:.0f} s"
    elif solving:   # the solver can't say how far it is, so show its time limit
        fraction = seconds / SOLVE_SECONDS
        text = f"AI solving... {seconds:.0f} s"
    else:
        text = f"AI thinking, {round(fraction * ai_depth)} of {ai_depth} moves ahead, {seconds:.0f} s"
    filled: pygame.Rect = pygame.Rect(bar.x, bar.y, round(width * min(1.0, fraction)), bar.h)
    pygame.draw.rect(screen, colors[2], filled, border_radius=px(9))
    pygame.draw.rect(screen, colors[player], bar, px(2), border_radius=px(9))
    label: pygame.Surface = get_font(px(26)).render(text, True, INK)
    screen.blit(label, label.get_rect(center=bar.center))


# how long the computer waits for the solver to judge the move it wants to play
AI_CHECK_SECONDS: float = 10


def checked_move(game: Game, move: Move, waited: float) -> tuple[Move, bool]:
    # Holds the computer to what the solver knows. Returns the move it should
    # play, and whether to play it now or wait for the solver's answer on it.
    results: Results = view_results(game)
    wins: list[Move] = [m for m, value in results.items() if value == 1]
    if wins:        # always take a proven win
        return (move if move in wins else random.choice(wins)), True
    if results.get(move) == -1 and verdict(results, view_moves(game)) != -1:
        move = pick_move(game)      # something else does not lose, as far as is known
    return move, move in results or waited >= AI_CHECK_SECONDS


def ai_turn(game: Game, side: int | None) -> bool:
    # True if the computer should make the next move.
    return not game.over and side in (game.player, BOTH)


class Opponent:
    # The computer player. It thinks in its own process, so the window keeps responding.

    def __init__(self) -> None:
        self.progress = multiprocessing.Array("d", 2, lock=False)
        self.pool: Pool = self.new_pool()
        self.key: tuple[PositionKey, int, int] | None = None    # what it was asked about
        self.job: AsyncResult | None = None
        self.asked: float = 0.0     # when the current move was asked for

    def update(self, game: Game, side: int | None, depth: int) -> Move | None:
        # The computer's move, once it is its turn and it has decided.
        wanted: bool = ai_turn(game, side)
        key: tuple[PositionKey, int, int] | None = (position_key(game), len(game.history), depth) if wanted else None
        if key != self.key:
            if self.job:        # the position or depth changed while it was thinking
                self.close()
                self.pool, self.job = self.new_pool(), None
            self.key = key
            if wanted:
                self.asked = time.monotonic()
                self.progress[:] = [0.0, 0.0]
                self.job = self.pool.apply_async(computer_move, (copy.deepcopy(game), depth))
        if self.job and self.job.ready() and (side != BOTH or time.monotonic() - self.asked >= AI_PAUSE):
            move: Move = self.job.get()
            self.job = None
            return move
        return None

    def new_pool(self) -> Pool:
        return multiprocessing.Pool(1, share_progress, (self.progress,))

    def close(self) -> None:
        self.pool.terminate()
        self.pool.join()


# How many moves the solver works on at once, one to a core. solver.py's default
# is about the number of physical cores.
SOLVER_CORES: int = DEFAULT_CORES


def small_table(size: int) -> None:
    # Runs as each solver process starts: they share the memory limit between them.
    solver.MAX_TABLE = size


class Solver:
    # Solves in other processes, so the window keeps responding.
    # It starts with the newest position. Once every move there is known, it goes
    # back one move and solves that position, and so on to the start of the game.
    # Making or taking back a move sends it to the newest position again.
    # There is no time limit. Moves take turns, and each turn after the first two is
    # twice as long as the last, so quick moves are not held up by slow ones.
    # A move shows Unknown once its second try fails, but is still retried.
    # With stop_at_win set in config.py, everything stops once a winning move is found.

    def __init__(self) -> None:
        self.pool: Pool = self.new_pool()
        self.key: PositionKey | None = None     # the position being solved
        self.newest: PositionKey | None = None  # the position on the board
        self.back: Game                         # a copy that steps back through the game
        # The moves being solved. Each has its move, position, try number and question
        # (see solver.reaches): 0 asks whether the reply can at least draw, and if
        # so 1 asks whether it can win.
        self.jobs: list[tuple[AsyncResult, tuple[Move, Game, int, int]]] = []
        self.todo: list[tuple[Move, Game, int, int]] = []
        self.throttle: bool = False

    def update(self, game: Game) -> bool:
        # Collect and start work. True if there is a new answer.
        global solving_move
        newest: PositionKey = position_key(game)
        new: bool = False
        if newest != self.newest:       # the board has changed
            self.newest, self.back = newest, copy.deepcopy(game)
            new = self.start(self.back, newest)

        results: Results = stored(self.back)
        for job in [job for job in self.jobs if job[0].ready()]:
            self.jobs.remove(job)
            answer: bool | None = job[0].get()
            move, after, tries, goal = job[1]
            if answer is None:          # out of time
                if tries + 1 >= len(TRIES):
                    results[move], new = None, True
                self.todo.append((move, after, tries + 1, goal))    # back of the queue
            elif goal == 1:             # the reply wins, or else the best it has is a draw
                results[move], new = -1 if answer else 0, True
            elif not answer:            # the reply cannot even draw
                results[move], new = 1, True
            else:       # not a win: draw or loss is asked after the other moves' wins
                no_win.add((results.key, results.code(move)))
                new = True
                self.todo.append((move, after, tries, 1))

        while True:
            if STOP_AT_WIN and 1 in stored(self.back).values():       # a win: stop checking
                self.todo = []
                if self.jobs:
                    self.stop()
            if self.jobs or self.todo or not self.back.history:
                break
            self.back.undo()        # this position is done: solve the one before
            self.start(self.back, position_key(self.back))
            new = True

        while len(self.jobs) < SOLVER_CORES and self.todo:
            task: tuple[Move, Game, int, int] = self.todo.pop(0)
            tries, goal = task[2:]
            seconds: float = TRIES[tries] if tries < len(TRIES) else TRIES[-1] * 2 ** (tries - len(TRIES) + 1)
            # 81: no limit on how early the position is
            self.jobs.append((self.pool.apply_async(reaches, (task[1], goal, seconds, self.throttle)), task))
        number: int | None = len(self.back.history) if self.jobs else None
        if number != solving_move:
            solving_move, new = number, True
        return new

    def start(self, game: Game, key: PositionKey) -> bool:
        # Set up the queue for a new position. True if a move was settled at once.
        if self.jobs:               # stop the old searches
            self.stop()
        self.key, self.todo = key, []
        self.throttle = len(game.history) < FULL_SPEED_MOVES
        results: Results = stored(game)
        new: bool = False
        for move in unique_moves(game):
            if results.get(move) is not None:
                continue
            after: Game = copy.deepcopy(game)
            after.play(*move)
            settled: bool
            value: int | None
            settled, value = quick_result(after, move)
            goal: int = 1 if (results.key, results.code(move)) in no_win else 0
            if settled:
                results[move], new = value, True
            elif move not in results and playable_empties(after) <= MAX_EMPTIES:
                self.todo.append((move, after, 0, goal))
            else:       # very early or already slow: show Unknown, start with long tries
                results[move], new = None, True
                self.todo.append((move, after, len(TRIES), goal))
        return new

    def stop(self) -> None:
        # Abandon the running searches. The only way is to replace the processes.
        self.close()
        self.pool, self.jobs = self.new_pool(), []

    def new_pool(self) -> Pool:
        return multiprocessing.Pool(SOLVER_CORES, small_table, (solver.MAX_TABLE // SOLVER_CORES,))

    def close(self) -> None:
        self.pool.terminate()
        self.pool.join()


# Evaluations: quick looks ahead for the moves the solver has no answer for yet.
# From -1 to 1 for the player making the move: 1 is a certain win, -1 a certain
# loss, and anything between is a guess. (Stored.key, Stored.code(move)) -> value.
estimates: dict[tuple[int, int], float] = {}
estimated: dict[PositionKey, int] = {}     # how deep each position has been searched
ESTIMATE_SCALE: float = 200     # the lookahead score that shows as 0.76


# What searches of later positions said about a move, and how many moves ahead that
# saw, filed like `estimates`. Used when it saw further than this position's search.
backed: dict[tuple[int, int], tuple[float, int]] = {}


def estimate_of(game: Game, move: Move) -> float | None:
    filed: Stored = stored(game)
    later: tuple[float, int] | None = backed.get((filed.key, filed.code(move)))
    if later is not None and later[1] > estimated.get(position_key(game), 0):
        return later[0]
    return estimates.get((filed.key, filed.code(move)))


def back_up(game: Game) -> None:
    # remember() for evaluations: the move that led to a position is worth the
    # opposite of the best reply there. Goes back from the latest position, so that
    # what is found many moves later reaches the start.
    here: Game = copy.deepcopy(game)
    while here.history:
        depth: int = estimated.get(position_key(here), 0)
        values: list[float] = []
        if depth and not here.over:
            results: Stored = stored(here)
            for move in unique_moves(here):
                value: float | None = results.get(move)
                if value is None:
                    value = estimate_of(here, move)
                    if value is not None and (results.key, results.code(move)) in no_win:
                        value = min(value, 0.0)
                if value is None:       # the best reply needs every reply
                    values = []
                    break
                values.append(value)
        board: int = here.history[-1][0]
        marks: int = here.marks[1 - here.player][board]
        here.undo()
        if values:
            cell: int = (marks ^ here.marks[here.player][board]).bit_length() - 1
            filed: Stored = stored(here)
            backed[filed.key, filed.code((board, cell))] = -max(values), depth + 1


def for_x(value: float, player: int) -> float:
    # Turn a value for `player` into one that is positive when it is good for X.
    return value if player == 0 else -value


def number(guess: float) -> str:
    return f"{guess:+.2f}" if round(guess, 2) else "0.00"


def evaluate_moves(game: Game, moves: list[Move], depth: int) -> list[tuple[Move, float]]:
    # Runs in the evaluator's process.
    import rate_moves
    import solver
    if depth > 4 and not solver.fast_lookahead:     # too slow without the C library
        return []
    tables: list = [{}, {}, {}]
    values: list[tuple[Move, float]] = []
    for move in moves:
        (kind, score), _ = rate_moves.rate(game, move, depth, tables)
        if abs(kind) == 3:          # certain within this depth
            value = math.copysign(1.0, kind)
        elif kind == 0 and score == 0:
            value = 0.0
        else:
            value = max(-0.99, min(0.99, math.tanh(score / ESTIMATE_SCALE)))
            if kind == 1:       # proven not to lose, so never shown as bad
                value = max(value, 0.0)
            elif kind == -1:    # proven not to win
                value = min(value, 0.0)
        values.append((move, value))
    return values


# Processes that search moves for the evaluations, one move each at a time. Each
# can use up to 128 MB for its table.
EVALUATORS: int = max(1, min(4, (os.cpu_count() or 1) // 2))
GRACE: float = 0.5      # seconds an out of date search gets to finish before it is stopped


class Evaluator:
    # Fills in `estimates` in other processes: first for the position on the board,
    # then for the earlier ones, shallow first. Deep searches can take a long time.

    def __init__(self) -> None:
        self.pool: Pool = multiprocessing.Pool(EVALUATORS)
        self.jobs: list[AsyncResult] = []   # one for each move of the position asked about
        self.asked: tuple[PositionKey, int]     # that position and the depth
        self.filed: Stored
        self.board: tuple[PositionKey, int] | None = None   # the board and depth setting
        self.stale: float = 0.0     # when the running search went out of date

    def update(self, game: Game, wanted: bool) -> bool:
        # Collect and start work. True if there are new numbers.
        new: bool = False
        board: tuple[PositionKey, int] = (position_key(game), ai_depth)
        if board != self.board:
            self.board = board
            if self.jobs:
                self.stale = time.monotonic()
        if self.jobs and all(job.ready() for job in self.jobs):
            # all moves at once, so the bar never compares different depths
            key, reached = self.asked
            for job in self.jobs:
                for move, value in job.get():
                    estimates[self.filed.key, self.filed.code(move)] = value
                    new = True
            estimated[key] = reached
            self.jobs, self.stale = [], 0.0
        if self.stale and time.monotonic() - self.stale > GRACE:
            # restarting is slow and loses the tables, so only for a long search
            self.close()
            self.pool, self.jobs, self.stale = multiprocessing.Pool(EVALUATORS), [], 0.0
        if not self.jobs and wanted:
            # Shallow first: 4, 6, 8... up to the depth setting, rounded up to even.
            top: int = ai_depth + ai_depth % 2
            here: Game = copy.deepcopy(game)
            while True:
                key = position_key(here)
                had: int = estimated.get(key, 0)
                if had < top and not here.over:
                    target: int = min(top, max(4, had + 2))
                    self.filed, self.asked = stored(here), (key, target)
                    # one less after an odd number of moves, so that every search stops
                    # with the same player to move. Otherwise the numbers swing.
                    depth: int = target - len(here.history) % 2
                    self.jobs = [self.pool.apply_async(evaluate_moves, (here, [move], depth))
                                 for move in unique_moves(here)]
                    break
                if not here.history:
                    break
                here.undo()
        return new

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


def history_click(pos: tuple[int, int]) -> int | None:
    # How many moves to keep if a move in the history was clicked, else None.
    return next((keep for spot, keep in history_spots if spot.collidepoint(pos)), None)


# Open the window and run the event loop until Quit or the window is closed.
def main() -> None:
    global top_left, ai_side, ai_depth, entry, history_back, cursor, settings_open, list_tab
    if sys.platform == "win32":  # stop Windows display scaling from blurring the window
        import ctypes
        try:    # handles screens with different scaling (Windows 8.1 and later)
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            ctypes.windll.user32.SetProcessDPIAware()
    pygame.init()
    # Settings toggled by the keyboard, and the game itself.
    screen: pygame.Surface = pygame.display.set_mode(window_size(False), pygame.RESIZABLE)
    fullscreen: bool = False
    pygame.event.set_blocked(pygame.MOUSEMOTION)    # or every movement redraws everything
    pygame.display.set_caption("Ultimate Tic-Tac-Toe")
    game: Game = Game()
    blind: bool = False
    dark: bool = True
    hints: bool = True
    game.auto_draw = AUTO_DRAW
    saving: bool = bool(SAVE_EVALUATIONS or REPOSITORY) and load_evaluations()
    saved_count: int = known_count() if saving else 0
    if SAVE_EVALUATIONS:
        load_estimates()
    unsaved: bool = False
    save_at: float = time.monotonic() + SAVE_SECONDS
    solver: Solver = Solver()
    changed: bool = True
    opponent: Opponent = Opponent()
    evaluator: Evaluator = Evaluator()
    position: tuple[int, int | None] = (0, None)    # moves played and target, last drawn
    bar_at: float = 0.0     # when the progress bar was last drawn
    openings: list[list[Move]] = read_openings(OPENINGS)
    held: Move | None = None    # the computer's move while the solver checks it
    held_for: tuple[PositionKey, int] | None = None     # the position it is for
    held_since: float = 0.0

    def show() -> None:
        # Draw the window and, while the computer is busy, its progress bar, then
        # put both on screen at once.
        nonlocal bar_at
        draw(screen, game, blind, dark, hints)
        bar_at = 0.0
        show_bar()

    def show_bar() -> None:
        # Only the bar changes while it waits, so the rest is not drawn again.
        nonlocal bar_at
        if (opponent.job or held) and not settings_open and entry is None:
            bar_at = time.monotonic()
            seconds: float = bar_at - opponent.asked
            if seconds >= THINKING_DELAY:
                draw_thinking(screen, COLORS[blind, dark], game.player, bool(opponent.progress[0]),
                              1.0 if held else opponent.progress[1], seconds)
        pygame.display.flip()

    while True:
        # an opening from the config is played as written, without searching or checking
        booked: Move | None = opening_move(game, openings) if ai_turn(game, ai_side) else None
        if booked:
            game.play(*booked)
            held, changed = None, True
        reply: Move | None = opponent.update(game, ai_side, ai_depth)
        if reply:
            held, held_for, held_since = reply, (position_key(game), len(game.history)), time.monotonic()
        if held and (not ai_turn(game, ai_side) or held_for != (position_key(game), len(game.history))):
            held = None     # the board or the setting changed while waiting
        if held and solver.newest == position_key(game):    # the solver is on this position
            held, ready = checked_move(game, held, time.monotonic() - held_since)
            if ready:
                game.play(*held)
                held, changed = None, True
                opponent.update(game, ai_side, ai_depth)    # it is no longer the computer's turn
        if position != (len(game.history), game.target):
            position = (len(game.history), game.target)
            # follow play to the board that must be used next
            if cursor is not None and game.target is not None and cursor[0] != game.target:
                cursor = game.target, 4
        if changed:             # show the move before any solving starts
            carry(game)         # first, so the solver skips what is already known
            show()
        new: bool = solver.update(game)
        if new or changed:
            remember(game)
        unsaved = unsaved or new
        if saving and unsaved and time.monotonic() >= save_at:
            count: int = known_count()
            if count != saved_count and save_evaluations():
                saved_count = count
            if SAVE_EVALUATIONS:
                save_estimates()
            unsaved, save_at = False, time.monotonic() + SAVE_SECONDS
        evaluated: bool = evaluator.update(game, hints and not game.over)
        if evaluated or new or changed:
            back_up(game)
        if evaluated:
            unsaved = True
        # redraw for new results, to move the bar along, or to take it away
        thinking: bool = bool(opponent.job or held)
        if evaluated or new or (not thinking and bar_at):
            show()
        elif thinking and time.monotonic() - bar_at >= 0.1:
            show_bar()
        # sleep until something happens, but keep checking on a running search
        busy: bool = bool(solver.jobs or opponent.job or held or evaluator.jobs)
        if busy:
            event: pygame.event.Event = pygame.event.wait(50)
        elif saving and unsaved:        # wake up in time for the next save
            event = pygame.event.wait(max(1, int((save_at - time.monotonic()) * 1000)))
        else:
            event = pygame.event.wait()
        computers_turn: bool = ai_turn(game, ai_side)
        changed = event.type != pygame.NOEVENT
        loaded: Game | None = None
        # Input: left click plays a move, keys are listed in KEYS.
        if event.type == pygame.MOUSEWHEEL and entry is None and not settings_open:
            for name, area in list_areas.items():
                if area.collidepoint(pygame.mouse.get_pos()):
                    turned: int = event.y + sum(e.y for e in pygame.event.get(pygame.MOUSEWHEEL))
                    scroll_list(name, -turned)
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1 and entry is None \
                and not settings_open:
            paged = next(((name, rows) for spot, name, rows in page_spots if spot.collidepoint(event.pos)), None)
            if paged is not None:
                if paged[1]:
                    scroll_list(*paged)
                else:
                    list_tab = paged[0]
                continue
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1 and entry is None:
            pressed: tuple[int, int] | None = button_click(event.pos)
            if pressed is not None:     # a button does what its key does
                key, mod = pressed
                event = pygame.event.Event(pygame.QUIT) if key == QUIT_BUTTON else \
                    pygame.event.Event(pygame.KEYDOWN, key=key, mod=mod, unicode="")
        if event.type == pygame.QUIT:
            break
        if entry is not None:       # the box takes all the input while it is open
            if event.type == pygame.KEYDOWN:
                loaded = type_entry(event)
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            if settings_open:       # its buttons are handled above; a click outside closes it
                settings_open = settings_box.collidepoint(event.pos)
                continue
            cursor = None
            keep: int | None = history_click(event.pos)
            if keep is not None:
                go_to(game, keep)
                if ai_turn(game, ai_side):      # so the computer does not move at once
                    ai_side = None
            elif can_turn(game) and turn_button().collidepoint(event.pos):
                game = rotate(game)
            elif not computers_turn:
                click(game, event.pos)
        elif event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                settings_open = not settings_open
            elif settings_open and event.key in (*ARROWS, pygame.K_RETURN, pygame.K_KP_ENTER,
                                                 pygame.K_SPACE):
                pass        # no playing behind the settings screen
            elif event.key == pygame.K_z and event.mod & (pygame.KMOD_CTRL | pygame.KMOD_META):
                if ai_side == BOTH:     # or it would just play the move again
                    ai_side = None
                if event.mod & pygame.KMOD_SHIFT:       # redo
                    go_to(game, len(game.history) + 1)
                    # against the computer, go forward to your own turn
                    while len(game.history) < len(record) and game.player == ai_side:
                        go_to(game, len(game.history) + 1)
                else:
                    game.undo()
                    # against the computer, go back to your own turn
                    while game.history and game.player == ai_side:
                        game.undo()
            elif event.key in ARROWS:
                cursor = move_cursor(game, cursor, event.key)
            elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                if cursor is not None and not computers_turn and game.is_legal(*cursor):
                    game.play(*cursor)
            elif event.key == pygame.K_o:
                if can_turn(game):
                    game = rotate(game)
                    cursor = None
            elif event.key in (pygame.K_PAGEUP, pygame.K_PAGEDOWN):
                history_back += history_rows if event.key == pygame.K_PAGEUP else -history_rows
            elif event.key == pygame.K_SPACE:
                if not game.over and not computers_turn:
                    game.play(*pick_move(game))
            elif event.key == pygame.K_r:
                auto: bool = game.auto_draw     # restarting keeps the setting
                game = Game()
                game.auto_draw = auto
                record.clear()
            elif event.key == AI_HERE_BUTTON:   # the computer takes this side, or stops
                ai_side = None if ai_side in (game.player, BOTH) else game.player
            elif event.key == pygame.K_i:      # off, then O, then X, then both
                ai_side = {None: 1, 1: 0, 0: BOTH, BOTH: None}[ai_side]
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
            elif event.key == pygame.K_l:
                entry, settings_open = "", False
            elif event.key == pygame.K_v and event.mod & (pygame.KMOD_CTRL | pygame.KMOD_META):
                loaded = load_position(clipboard())
            elif event.key == pygame.K_w:      # switch between the two window sizes
                fullscreen = False
                screen = pygame.display.set_mode(window_size(not compact), pygame.RESIZABLE)
            elif event.key == pygame.K_F11:
                fullscreen = not fullscreen
                if fullscreen:  # (0, 0) means the screen's own resolution
                    screen = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
                else:
                    screen = pygame.display.set_mode(window_size(False), pygame.RESIZABLE)
        if loaded:
            loaded.auto_draw = game.auto_draw
            game, ai_side = loaded, None    # so the computer does not move at once
            record.clear()
    solver.close()
    opponent.close()
    evaluator.close()
    if SAVE_EVALUATIONS:
        save_estimates()
    if saving and save_evaluations() and REPOSITORY:
        upload_evaluations()
    pygame.quit()


if __name__ == "__main__":
    main()
