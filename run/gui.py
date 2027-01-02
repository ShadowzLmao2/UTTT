# pygame window with solver hints. Draws and handles input only.
#
# main() waits for an event, changes `game` or a setting, then draw()s.
# Solver runs reaches() in other processes and fills `solved`.
#
# Boards and cells are 0-8, row by row. Players: 0 = X, 1 = O. A move is (board, cell).
# Layout globals, in pixels, set by fit(): SCALE (zoom), CELL, BOARD (3 cells), GAP, LEFT, TOP.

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

# solver processes import this too
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
import pygame
import solver
import learn
import online
from solver import DEFAULT_CORES
from solve_position import from_moves
from config import auto_draw as AUTO_DRAW, stop_at_win as STOP_AT_WIN, save_evaluations as SAVE_EVALUATIONS, github_evaluations as REPOSITORY
from config import ai_openings as OPENINGS, main_menu as MAIN_MENU
from game import Game, WINS
from rate_moves import SOLVE_SECONDS
from solver import MAX_EMPTIES, encode, playable_empties, position_key, reaches

from multiprocessing.pool import AsyncResult, Pool
from game import Move
from solver import PositionKey
from build_solver import DATA

# Computer and evaluation depth, in turns. 10 takes ~0.5s; +2 is ~10x slower.
AI_DEPTH: int = 15
# +/- change it, from 1 to this.
MAX_AI_DEPTH: int = 20

Color = tuple[int, int, int]
Palette = tuple[Color, Color, Color]
# Per move: 1 win, 0 draw, -1 loss, None unknown. Missing = still solving.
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
# side panels keep the board centred
WIDTH: int
HEIGHT: int
EVAL_STRIP: int = 44  # the eval bar and its gap, left of the board
EVAL_LIGHT: tuple[int, int, int] = (240, 239, 234)    # X's part of the eval bar
EVAL_DARK: tuple[int, int, int] = (64, 61, 57)        # O's part
WIDTH, HEIGHT = 634 + (SIDE + EVAL_STRIP) * 2, 729  # starting size, scales everything
# Compact layout, for small windows: move lists under the buttons.
COMPACT_WIDTH: int = 872
COMPACT_HEIGHT: int = 646
COMPACT_BELOW: float = 0.95    # switch point
compact: bool = False          # set by fit()
SMOOTH: int = 2  # supersampling to smooth edges
# (background, text, grid), by dark mode
THEMES: dict[bool, Palette] = {False: ((254, 253, 251), (55, 58, 72), (200, 194, 186)),
          True: ((30, 32, 40), (232, 230, 225), (84, 88, 102))}
PAPER: Color
INK: Color
FAINT: Color
PAPER, INK, FAINT = THEMES[False]
# (X, O, highlight), by (colour blind, dark). Blind sets are safe for common types.
COLORS: dict[tuple[bool, bool], Palette] = {(False, False): (WARN, (56, 142, 142), (222, 238, 226)),
          (True, False): ((213, 94, 0), (0, 90, 170), (255, 240, 170)),
          (False, True): (WARN, (84, 184, 184), (46, 70, 62)),
          (True, True): ((236, 126, 38), (86, 170, 240), (84, 72, 24))}


def fit(width: int, height: int) -> None:
    # Centre the layout in a window.
    global SCALE, CELL, GAP, BOARD, LEFT, TOP, compact
    SCALE = min(width / WIDTH, height / HEIGHT)
    compact = SCALE < COMPACT_BELOW
    if compact:
        SCALE = min(width / COMPACT_WIDTH, height / COMPACT_HEIGHT)
    CELL, GAP = px(62), px(14)     # never 0, even in a tiny window
    BOARD = CELL * 3
    title: int = px(52 if compact else 80)     # room for title and AI bar
    side: int = px(226) if compact else 0      # the panel beside the board
    strip: int = px(EVAL_STRIP) if compact else 0      # otherwise the margin has room
    LEFT = (width - BOARD * 3 - GAP * 2 - side - strip) // 2 + strip
    TOP = (height - BOARD * 3 - GAP * 2 - title) // 2 + title


def window_size(small: bool) -> tuple[int, int]:
    # Starting size, shrunk to fit the screen.
    screen_width: int
    screen_height: int
    screen_width, screen_height = pygame.display.get_desktop_sizes()[0]
    room: tuple[int, int] = (screen_width - 40, screen_height - 80)   # title bar, taskbar
    if not small and WIDTH <= room[0] and HEIGHT <= room[1]:
        return WIDTH, HEIGHT
    shrink: float = min(1.0, room[0] / COMPACT_WIDTH, room[1] / COMPACT_HEIGHT)
    return int(COMPACT_WIDTH * shrink), int(COMPACT_HEIGHT * shrink)


# Starting-window pixels -> current.
def px(size: float) -> int:
    return max(1, round(size * SCALE))

@lru_cache(maxsize=32)
def get_font(size: int) -> pygame.font.Font:
    # Verdana's capital I has bars, so it isn't read as an l. It is a wide font
    # that runs large, hence 0.66.
    return pygame.font.SysFont("verdana,dejavusansmono", round(size * 0.66))


# Screen area of small board 0-8.
def board_rect(board: int) -> pygame.Rect:
    row: int
    col: int
    row, col = divmod(board, 3)
    return pygame.Rect(LEFT + col * (BOARD + GAP), TOP + row * (BOARD + GAP), BOARD, BOARD)


# A cell's screen area.
def cell_rect(board: int, cell: int) -> pygame.Rect:
    row: int
    col: int
    row, col = divmod(cell, 3)
    b: pygame.Rect = board_rect(board)
    return pygame.Rect(b.x + col * CELL, b.y + row * CELL, CELL, CELL)


# X (0) or O (1) in `rect`.
def draw_mark(screen: pygame.Surface, colors: Palette, player: int, rect: pygame.Rect, width: int) -> None:
    r: pygame.Rect = rect.inflate(-rect.w * 0.4, -rect.h * 0.4)
    if player == 0:
        pygame.draw.line(screen, colors[0], r.topleft, r.bottomright, width)
        pygame.draw.line(screen, colors[0], r.topright, r.bottomleft, width)
    else:
        pygame.draw.circle(screen, colors[1], r.center, r.w // 2 + px(2), width)


def draw_boards(screen: pygame.Surface, game: Game, colors: Palette, blind: bool, best: list[Move]) -> None:
    # Draw the boards, outlining `best`.
    screen.fill(PAPER)
    moves: list[Move] = view_moves(game)
    symmetric: bool = len(moves) < len(legal_moves(game))   # highlight squares, not boards
    # Per board: highlight, grid, marks, big mark.
    for board in range(9):
        area: pygame.Rect = board_rect(board)
        closed: int = game.closed >> board & 1
        if not symmetric and not game.over and not closed and game.target in (None, board):
            pygame.draw.rect(screen, colors[2], area.inflate(px(8), px(8)), border_radius=px(10))
            if blind:  # outline: not colour alone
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
                # fade marks under the big one
                veil: pygame.Surface = pygame.Surface(area.size, pygame.SRCALPHA)
                veil.fill((*PAPER, 205))
                screen.blit(veil, area)
                draw_mark(screen, colors, p, area, px(12))

    # outline best moves
    for move in best:
        square: pygame.Rect = cell_rect(*move).inflate(-px(8), -px(8))
        pygame.draw.rect(screen, INK, square, px(3), border_radius=px(8))


cursor: Move | None = None      # keyboard cursor, None until used
ARROWS: dict[int, tuple[int, int]] = {pygame.K_UP: (-1, 0), pygame.K_DOWN: (1, 0),
                                      pygame.K_LEFT: (0, -1), pygame.K_RIGHT: (0, 1)}


def move_cursor(game: Game, at: Move | None, key: int) -> Move:
    # Move one square, wrapping. The first press only shows the cursor.
    if at is None:
        return (4 if game.target is None else game.target), 4
    row: int = at[0] // 3 * 3 + at[1] // 3     # 0-8 down the whole big board
    col: int = at[0] % 3 * 3 + at[1] % 3
    row, col = (row + ARROWS[key][0]) % 9, (col + ARROWS[key][1]) % 9
    return row // 3 * 3 + col // 3, row % 3 * 3 + col % 3


board_picture: tuple[tuple, pygame.Surface] | None = None    # what it shows, and the picture


def tinted(color: Color, strength: float) -> Color:
    # Blend text colour towards `color` by strength.
    share: float = 0.35 + 0.65 * math.sqrt(min(1.0, strength))
    red, green, blue = (round(ink + (end - ink) * share) for ink, end in zip(INK, color))
    return red, green, blue


def draw(screen: pygame.Surface, game: Game, blind: bool = False, dark: bool = True, hints: bool = True) -> None:
    global PAPER, INK, FAINT, SCALE, CELL, GAP, BOARD, LEFT, TOP
    PAPER, INK, FAINT = THEMES[dark]
    colors: Palette = COLORS[blind, dark]
    hints = hints and not people
    results: Results = view_results(game)
    moves: list[Move] = view_moves(game)
    value: int | None = position_value(game)
    # outline all wins, or all draws if best
    best: list[Move] = []
    if value is not None and value >= 0:
        best = [m for m in moves if results.get(m) == value]

    # draw large, then shrink
    width: int
    height: int
    width, height = screen.get_size()
    fit(width, height)
    # Smoothing is slow, so cache the board picture.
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
    fit(width, height)      # window sizes again
    if cursor is not None:      # keyboard cursor
        pygame.draw.rect(screen, colors[game.player], cell_rect(*cursor).inflate(px(2), px(2)),
                         px(5), border_radius=px(9))

    if hints:   # warn on losses; else W, D or eval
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
            # Player's colour (+ X, - O), stronger when further from 0.
            lead: float = for_x(float(known) if known is not None else guess or 0.0, game.player)
            color: Color = INK if round(lead, 2) == 0 else tinted(colors[0 if lead > 0 else 1], abs(lead))
            letter: pygame.Surface = get_font(px(20 if known is not None else 18)).render(mark, True, color)
            screen.blit(letter, square.move(px(7), px(5)).topleft)

    # Title: winner, or turn and board.
    if game.winner is not None:
        text: str
        color: Color
        text, color = f"{'XO'[game.winner]} wins", colors[game.winner]
    elif game.over or (net_game is not None and net_game.drawn):
        text, color = "Draw", INK
    else:
        where: str = "any highlighted board" if game.target is None else "the highlighted board"
        if len(moves) < len(legal_moves(game)):
            where = "a highlighted square"
        text, color = f"{'XO'[game.player]} to play {'on' if where.endswith('square') else 'in'} {where}", colors[game.player]
    if net_game is not None and not game.over and not net_game.drawn:
        if not net_game.connected:
            text, color = "Online Game", INK
        elif game.player == net_game.side:
            text = f"Your turn: {'XO'[game.player]}"
        else:
            text = f"Waiting for {'XO'[game.player]}"
    if value is not None and not game.over:  # perfect-play result
        text += {1: " (winning)", 0: " (draw)", -1: " (losing)"}[value]
    middle: int = LEFT + (BOARD * 3 + GAP * 2) // 2  # centre of the big board
    label: pygame.Surface = get_font(px(26 if compact else 34)).render(text, True, color)
    screen.blit(label, label.get_rect(center=(middle, TOP - px(30 if compact else 60))))
    sync_record(game)
    page_spots.clear()
    list_areas.clear()
    history_spots.clear()
    if people:
        draw_people_panel(screen, game, colors)
    else:
        draw_eval_bar(screen, game, colors, hints)
        draw_panel(screen, game, colors, hints)
    if people:      # only the moves played
        top: int = side_top() + px(248 if compact else 270)
        if compact:
            screen.blit(get_font(px(26)).render("Moves", True, INK), (panel_left(), top))
            top += px(36)
        draw_history(screen, game, colors, False,
                     pygame.Rect(panel_left(), top, px(214), max(1, height - px(8) - top)))
    elif compact:     # one list, picked by tabs
        for i, (tab, title) in enumerate((("moves", "Moves"), ("history", "History"))):
            spot: pygame.Rect = pygame.Rect(panel_left() + i * px(109), side_top() + px(248), px(105), px(28))
            draw_button(screen, spot, title, selected=list_tab == tab)
            page_spots.append((spot, tab, 0))
        area: pygame.Rect = pygame.Rect(panel_left(), side_top() + px(284), px(214), 0)
        area.h = max(1, height - px(8) - area.y)
        if list_tab == "moves":
            draw_moves(screen, game, colors, hints, area)
        else:
            draw_history(screen, game, colors, hints, area)
    else:
        draw_moves(screen, game, colors, hints,
                   pygame.Rect(px(12), side_top(), LEFT - px(24 + EVAL_STRIP), height - px(8) - side_top()))
        draw_history(screen, game, colors, hints,
                     pygame.Rect(panel_left(), side_top() + px(270), px(214), height - px(278) - side_top()))
    if settings_open:
        draw_settings(screen, game, blind, dark, hints)
    if entry is not None:
        draw_entry(screen)


def legal_moves(game: Game) -> list[Move]:
    return [(b, c) for b in range(9) for c in range(9) if game.is_legal(b, c)]


top_left: bool = True    # T: one of each mirrored move


def mirrors(game: Game, squares: list[int]) -> bool:
    # Does this symmetry keep the position?
    def turned(mask: int) -> int:
        return sum(1 << squares[i] for i in range(9) if mask >> i & 1)

    if game.target is not None and squares[game.target] != game.target:
        return False
    return all(turned(game.won[p]) == game.won[p]
               and all(turned(game.marks[p][b]) == game.marks[p][squares[b]] for b in range(9))
               for p in (0, 1))


def unique_moves(game: Game) -> list[Move]:
    # Legal moves, one per mirrored set.
    same: list[list[int]] = [squares for squares in SYMMETRIES if mirrors(game, squares)]
    return [(b, c) for b, c in legal_moves(game)
            if (b, c) == min((squares[b], squares[c]) for squares in same)]


def last_move(game: Game) -> tuple[Game, Move]:
    # Position before the latest move, and that move.
    before: Game = copy.deepcopy(game)
    before.undo()
    board: int = game.history[-1][0]
    added: int = game.marks[before.player][board] ^ before.marks[before.player][board]
    return before, (board, added.bit_length() - 1)


def can_turn(game: Game) -> bool:
    # Is the latest move only mirrored by a highlight?
    if not top_left or not game.history:
        return False
    before, move = last_move(game)
    return move in legal_moves(before) and move not in unique_moves(before)


def turn(game: Game) -> Game:
    # Copy turned so the latest move is highlighted. Undo still works.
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
    # set last, or past moves get refused
    turned.auto_draw = game.auto_draw
    return turned


def print_history(game: Game) -> None:
    # Print moves as board-square; replaying them rebuilds the position.
    moves: list[Move] = []
    old: Game = copy.deepcopy(game)
    while old.history:
        old, move = last_move(old)
        moves.append(move)
    print("\nMove History")
    print(" ".join(f"{board + 1}-{cell + 1}" for board, cell in reversed(moves)) or "No moves yet",
          flush=True)


def print_position(game: Game) -> None:
    # Print the position's digit code (for --solve), plus board code if set up.
    moves: list[Move] = []
    old: Game = copy.deepcopy(game)
    while old.history:
        old, move = last_move(old)
        moves.append(move)
    print("\nCurrent Position")
    print(encode(Game(), moves[::-1]) or "No moves yet", flush=True)


def panel_left() -> int:     # where the right-hand panel starts
    return LEFT + BOARD * 3 + GAP * 2 + px(16)


def side_top() -> int:     # top of side columns
    return TOP - px(46 if compact else 68)


def panel_button(row: int, column: int) -> pygame.Rect:
    # A right-hand button's area.
    return pygame.Rect(panel_left() + column * px(109), side_top() + px((92 if compact else 110) + row * 38), px(105), px(32))


def turn_button() -> pygame.Rect:
    return panel_button(1, 1)


people: bool = False    # two people are playing: no evaluation, no searching
net_game: "online.Online | None" = None     # the online game, if one is on


def view_moves(game: Game) -> list[Move]:
    # One per mirrored set, or all (T).
    return unique_moves(game) if top_left and not people else legal_moves(game)


def view_results(game: Game) -> Results:
    # Copy unique moves' results to their mirrors.
    if people:      # even ones solved before stay hidden
        return {}
    results: Results = stored(game)
    if top_left:
        return results
    same: list[list[int]] = [squares for squares in SYMMETRIES if mirrors(game, squares)]
    return {(squares[b], squares[c]): value
            for (b, c), value in results.items() for squares in same}


def verdict(results: Results, moves: list[Move]) -> int | None:
    # Result for the mover, or None.
    if 1 in results.values():       # one winning move is enough
        return 1
    if not moves or any(m not in results for m in moves) or None in results.values():
        return None
    return max(value for value in results.values() if value is not None)


def remember(game: Game) -> None:
    # Pass results back up the history: if all replies lose, it was a win.
    here: Game = copy.deepcopy(game)
    while here.history:
        results: Results | None = stored(here)
        value: int | None = None
        if results:
            known = results.values()
            if 1 in known:          # one winning move is enough
                value = 1
            elif None not in known:     # else all must be known
                value = verdict(results, unique_moves(here))
        board: int = here.history[-1][0]
        marks: int = here.marks[1 - here.player][board]
        here.undo()
        if value is not None:       # filed under solver's mirror
            cell: int = (marks ^ here.marks[here.player][board]).bit_length() - 1
            move: Move = min((s[board], s[cell]) for s in SYMMETRIES if mirrors(here, s))
            stored(here)[move] = -value


def carry(game: Game) -> None:
    # Opposite of remember(): after a win all replies lose; after a draw none win.
    line: list[tuple[Game, Move]] = []
    here: Game = copy.deepcopy(game)
    while here.history:
        here, move = last_move(here)
        line.append((here, move))
    positions: list[Game] = [before for before, _ in line[::-1]] + [game]
    for (before, move), after in zip(line[::-1], positions[1:]):
        value: int | None = stored(before).get(move)
        if value is None or value == -1 or after.over:
            continue        # winning reply still unknown
        results: Stored = stored(after)
        for reply in unique_moves(after):
            if value == 1:
                results[reply] = -1
            elif results.get(reply) is None:
                no_win.add((results.key, results.code(reply)))


def position_value(game: Game) -> int | None:
    # verdict(), plus: a losing last move means there's a win here.
    value: int | None = verdict(view_results(game), view_moves(game))
    if value is None and game.history and not game.over:
        before, move = last_move(game)
        made: int | None = stored(before).get(move)
        value = None if made is None else -made
    return value


def pick_move(game: Game) -> Move:
    # Space: best eval; a proven draw only if no possible win rates as high.
    # Unevaluated last; ties random.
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
    if position_value(game) == 1:   # skip known non-wins
        moves = [m for m in moves if results.get(m) not in (0, -1)
                 and (filed.key, filed.code(m)) not in no_win] or moves
    best: tuple[float, int] = max(map(rank, moves))
    return random.choice([m for m in moves if rank(m) == best])


def shown_moves(results: Results, moves: list[Move]) -> list[Move]:
    # after a win stop, show only computed moves
    if STOP_AT_WIN and 1 in results.values():
        return [move for move in moves if results.get(move) is not None]
    return list(moves)


def outcome(game: Game) -> tuple[int | None, list[str]]:
    # (winner, lines): winner 0 X, 1 O, -1 draw, None unknown (lines say why).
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
    # Page buttons for a long list.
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
    # Moves, best first, paged.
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

    # Win, Draw, unknown, No Win, Loss; then eval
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
    if position_key(game) != moves_seen:    # reset scroll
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
    # (player, square, result, eval) per move; board shown if it was chosen.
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
        if results:     # solver's mirror
            value = results.get(filed)
        text: str = f"{board + 1}-{cell + 1}" if here.target is None else f"{cell + 1}"
        moves.append((here.player, text, value, estimate_of(here, filed)))
    return moves[::-1]


history_back: int = 0   # scrolled up from newest
history_seen: tuple[int, int] = (0, 0)    # lengths at last draw
history_rows: int = 1    # turns on one page
moves_scroll: int = 0    # moves list scroll
moves_seen: object = None    # position it was drawn for
list_tab: str = "moves"    # the list the compact layout shows
# list areas and buttons: (area, list, rows)
list_areas: dict[str, pygame.Rect] = {}
page_spots: list[tuple[pygame.Rect, str, int]] = []


def scroll_list(name: str, rows: int) -> None:
    # Scroll by `rows`.
    global moves_scroll, history_back
    if name == "moves":
        moves_scroll += rows
    else:       # counted from newest
        history_back -= rows
# history clicks: area, moves to keep
history_spots: list[tuple[pygame.Rect, int]] = []


record: list[Move] = []     # whole line, incl. later moves


def moves_of_game(game: Game) -> list[Move]:
    # Read off the undo entries, without copying the game: every redraw needs this.
    marks: list[list[int]] = [game.marks[0][:], game.marks[1][:]]
    player: int = game.player
    moves: list[Move] = []
    for board, before, *_ in reversed(game.history):
        player = 1 - player
        moves.append((board, (marks[player][board] ^ before).bit_length() - 1))
        marks[player][board] = before
    return moves[::-1]


def sync_record(game: Game) -> None:
    # Keep later moves when stepping back; a different move starts a new line.
    moves: list[Move] = moves_of_game(game)
    if moves != record[:len(moves)]:
        record[:] = moves


def go_to(game: Game, keep: int) -> None:
    # Show record position `keep`.
    while len(game.history) > keep:
        game.undo()
    auto: bool = game.auto_draw
    game.auto_draw = False      # or earlier moves are refused
    for move in record[len(game.history):keep]:
        game.play(*move)
    game.auto_draw = auto


def turned_later(old: list[Move], new: list[Move], later: list[Move]) -> list[Move]:
    # Later moves, turned like the board.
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
    # Config openings as moves; bad lines are reported.
    openings: list[list[Move]] = []
    for line in lines:
        try:
            openings.append(moves_of_game(from_moves(line)))
        except ValueError as error:
            print(f"config.py: skipped the opening {line!r}: {error}", file=sys.stderr)
    return openings


def opening_move(game: Game, openings: list[list[Move]]) -> Move | None:
    # Next move of a matching opening.
    moves: list[Move] = moves_of_game(game)
    for line in openings:
        if len(line) > len(moves) and line[:len(moves)] == moves and game.is_legal(*line[len(moves)]):
            return line[len(moves)]
    return None


def draw_history(screen: pygame.Surface, game: Game, colors: Palette, hints: bool, area: pygame.Rect) -> None:
    # One row per turn: X and O buttons with result/eval.
    global history_back, history_seen, history_rows
    full: Game = copy.deepcopy(game)
    go_to(full, len(record))
    moves: list[tuple[int, str, int | None, float | None]] = move_history(full)
    current: int = len(game.history)
    left: int = area.x
    top: int = area.y
    title: int = 0 if compact else px(30)     # compact uses a tab
    row_height: int = px(30)
    rows: int = max(1, (area.h - title - px(32)) // row_height)     # 32: the pager
    history_rows = rows
    list_areas["history"] = area
    turns: int = (len(moves) + 1) // 2
    last: int = max(0, turns - rows)        # first row when at end
    if (len(moves), current) != history_seen:   # history changed
        # scroll only enough to show the latest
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


settings_open: bool = False     # settings (Esc)
QUIT_BUTTON: int = -1           # Quit button's key
AI_HERE_BUTTON: int = -2        # "AI Plays X" key
DRAW_BUTTON: int = -4           # "Offer Draw" and "Accept Draw"
DECLINE_BUTTON: int = -5
COPY_BUTTON: int = -3           # "Copy Code" key
settings_box: pygame.Rect = pygame.Rect(0, 0, 0, 0)     # settings screen area
# buttons: area, key, modifiers
button_spots: list[tuple[pygame.Rect, int, int]] = []


def button_click(pos: tuple[int, int]) -> tuple[int, int] | None:
    # (key, modifiers) at `pos`, or None.
    return next(((key, mod) for spot, key, mod in button_spots if spot.collidepoint(pos)), None)


def draw_button(screen: pygame.Surface, spot: pygame.Rect, text: str = "", selected: bool = False,
                enabled: bool = True) -> None:
    # Raised box, optionally outlined.
    r, g, b = ((3 * p + f) // 4 for p, f in zip(PAPER, FAINT))
    face: Color = (r, g, b)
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
    # -1..1 for the mover: proven, else estimate.
    known: int | None = view_results(game).get(move)
    if known is not None:
        return float(known)
    guess: float | None = estimate_of(game, move)
    filed: Stored = stored(game)
    if guess is not None and (filed.key, filed.code(move)) in no_win:
        return min(guess, 0.0)
    return guess


def evaluation(game: Game) -> float | None:
    # Best legal move's value, -1..1, or None.
    proven: int | None = position_value(game)
    if proven is not None:
        return float(proven)
    # earlier search's view of the last move
    earlier: float | None = None
    deeper: bool = False
    if game.history:
        before, played = last_move(game)
        guess: float | None = estimate_of(before, played)
        if guess is not None:
            earlier = -guess
            # use until searched as deep
            deeper = estimated.get(position_key(game), 0) < estimated.get(position_key(before), 0)
    if deeper:
        return earlier
    values: list[float | None] = [move_score(game, move) for move in view_moves(game)]
    if not values or None in values:    # need all moves
        return earlier
    return max(value for value in values if value is not None)


def draw_gear(screen: pygame.Surface, centre: tuple[int, int], radius: int, color: Color) -> None:
    # Gear icon, supersampled.
    big: int = radius * 8
    icon: pygame.Surface = pygame.Surface((big, big), pygame.SRCALPHA)
    points: list[tuple[float, float]] = []
    for tooth in range(8):      # one tooth and gap
        for turn, out in ((-0.30, 0.72), (-0.17, 1.0), (0.17, 1.0), (0.30, 0.72)):
            angle: float = (tooth + turn) * math.tau / 8
            points.append((big / 2 * (1 + out * math.cos(angle)), big / 2 * (1 + out * math.sin(angle))))
    pygame.draw.polygon(icon, color, points)
    pygame.draw.circle(icon, (0, 0, 0, 0), (big // 2, big // 2), big // 7)
    small: pygame.Surface = pygame.transform.smoothscale(icon, (radius * 2, radius * 2))
    screen.blit(small, small.get_rect(center=centre))


ai_learned: bool = False    # the AI: learned net, else search


@lru_cache(maxsize=1)
def net() -> "learn.Net | None":
    try:
        return learn.Net()
    except (OSError, ValueError, KeyError):
        return None


def x_lead(game: Game, hints: bool) -> float | None:
    # The evaluation from X's side, -1 (O wins) to 1 (X wins). None: unknown or hidden.
    winner: int | None
    winner, _ = outcome(game)
    if winner is not None:
        return 0.0 if winner == -1 else for_x(1.0, winner)
    best: float | None = evaluation(game) if hints else None
    return None if best is None else for_x(best, game.player)


def draw_eval_bar(screen: pygame.Surface, game: Game, colors: Palette, hints: bool) -> None:
    # Left of the board, like Stockfish's: X is the light side and fills from the bottom.
    if not hints and not game.over:
        return
    lead: float | None = x_lead(game, hints)
    decided: bool = game.over or position_value(game) is not None
    share: float = 0.5
    if lead is not None:    # square root, so small leads show; both show until decided
        drawn: float = round(lead, 2)       # a lead shown as 0.00 sits on the line
        share += math.copysign(math.sqrt(abs(drawn)), drawn) * (0.5 if decided else 0.47)
    height: int = BOARD * 3 + GAP * 2
    bar: pygame.Rect = pygame.Rect(LEFT - px(EVAL_STRIP), TOP + px(22), px(32), height - px(44))
    light: int = round(bar.h * share)
    pygame.draw.rect(screen, EVAL_DARK, bar)
    pygame.draw.rect(screen, EVAL_LIGHT, (bar.x, bar.bottom - light, bar.w, light))
    pygame.draw.line(screen, FAINT, (bar.x, bar.centery), (bar.right - px(1), bar.centery), px(2))
    pygame.draw.rect(screen, FAINT, bar, px(1))
    for player, across in ((1, TOP + px(9)), (0, TOP + height - px(9))):
        mark: pygame.Surface = get_font(px(24)).render("XO"[player], True, colors[player])
        screen.blit(mark, mark.get_rect(center=(bar.centerx, across)))
    # The number sits at the leader's end, without a sign.
    text: str = ("..." if lead is None else f"{abs(lead):.2f}" if not decided
                 else "½-½" if lead == 0 else "1-0" if lead > 0 else "0-1")
    size: int = px(18)
    while size > 8 and get_font(size).size(text)[0] > bar.w - px(2):
        size -= 1
    below: bool = share >= 0.5
    label: pygame.Surface = get_font(size).render(text, True, EVAL_DARK if below else EVAL_LIGHT)
    screen.blit(label, label.get_rect(center=(bar.centerx, bar.bottom - px(13) if below else bar.y + px(13))))


# Right panel: eval and buttons.
def draw_panel(screen: pygame.Surface, game: Game, colors: Palette, hints: bool) -> None:
    x: int = panel_left()
    top: int = side_top()
    winner: int | None
    winner, _ = outcome(game)
    if winner is not None:      # winner colour, dark = draw
        screen.blit(get_font(px(30)).render("Result", True, INK), (x, top))
        box: pygame.Rect = pygame.Rect(x, top + px(38), px(214), px(46 if compact else 58))   # ends above the buttons
        pygame.draw.rect(screen, INK if winner == -1 else colors[winner], box, border_radius=px(10))
        text: str = "Draw" if winner == -1 else f"{'XO'[winner]} wins"
        label: pygame.Surface = get_font(px(36)).render(text, True, PAPER)
        screen.blit(label, label.get_rect(center=box.center))
    else:
        screen.blit(get_font(px(30)).render("Evaluation", True, INK), (x, top))
        lead: float | None = x_lead(game, hints)
        ahead: Color = INK if lead is None or round(lead, 2) == 0 else colors[0 if lead > 0 else 1]
        text = "Off" if not hints else "..." if lead is None else number(lead)
        label = get_font(px(46)).render(text, True, ahead)
        screen.blit(label, label.get_rect(midleft=(x, top + px(56))))
        depth: int = estimated.get(position_key(game), 0)
        note: str = ("" if not hints else "proven" if position_value(game) is not None
                     else f"depth {depth}" if depth else "")
        small: pygame.Surface = get_font(px(20)).render(note, True, INK)
        screen.blit(small, small.get_rect(midright=(x + px(214), top + px(56))))
    draw_buttons(screen, game)


def draw_buttons(screen: pygame.Surface, game: Game) -> None:
    # Buttons under the evaluation.
    button_spots.clear()
    buttons: tuple[tuple[int, int, str, int, int, bool], ...] = (     # row, col, text, key, mods, usable
        (0, 0, "New Game (R)", pygame.K_r, 0, True),
        (1, 0, "Auto (Space)", pygame.K_SPACE, 0, not game.over and not people),
        (1, 1, "Rotate (O)", pygame.K_o, 0, can_turn(game)),
        (2, 0, "Load (L)", pygame.K_l, 0, True),
        (2, 1, "", pygame.K_ESCAPE, 0, True))       # settings: drawn below
    for row, column, text, key, mod, usable in buttons:
        spot: pygame.Rect = panel_button(row, column)
        draw_button(screen, spot, text, enabled=usable)
        if usable:
            button_spots.append((spot, key, mod))

    # Undo/Redo share a slot
    spot = panel_button(0, 1)
    half: int = (spot.w - px(5)) // 2
    for text, left, mod, usable in (("Undo", spot.x, pygame.KMOD_CTRL, bool(game.history)),
                                    ("Redo", spot.right - half, pygame.KMOD_CTRL | pygame.KMOD_SHIFT,
                                     len(record) > len(game.history))):
        part: pygame.Rect = pygame.Rect(left, spot.y, half, spot.h)
        draw_button(screen, part, text, enabled=usable)
        if usable:
            button_spots.append((part, pygame.K_z, mod))

    spot = panel_button(3, 0)
    spot.w = px(214)
    draw_button(screen, spot, "Main Menu (N)")
    button_spots.append((spot, pygame.K_n, 0))

    spot = panel_button(2, 1)       # settings button
    name: pygame.Surface = get_font(px(21)).render("Settings", True, INK)
    start: int = spot.centerx - (px(24) + name.get_width()) // 2     # 18 for the gear, 6 between
    draw_gear(screen, (start + px(9), spot.centery - px(1)), px(9), INK)
    screen.blit(name, name.get_rect(midleft=(start + px(24), spot.centery - px(1))))


def wrapped(text: str, font: pygame.font.Font, width: int) -> list[str]:
    lines: list[str] = [""]
    for word in text.split():
        longer: str = f"{lines[-1]} {word}".strip()
        if lines[-1] and font.size(longer)[0] > width:
            lines.append(word)
        else:
            lines[-1] = longer
    return lines


def draw_people_panel(screen: pygame.Surface, game: Game, colors: Palette) -> None:
    # In place of the evaluation while two people play.
    x: int = panel_left()
    top: int = side_top()
    name: str = "Two Players" if net_game is None else "Online"
    screen.blit(get_font(px(30)).render(name, True, INK), (x, top))
    text: str = net_game.status() if net_game is not None else \
        "No evaluation or solving while two people play."
    if game.over:
        winner: int | None = game.winner
        text = ("Draw. " if winner is None else f"{'XO'[winner]} wins. ") + (text if net_game is not None else "")
    font: pygame.font.Font = get_font(px(19))
    for i, line in enumerate(wrapped(text, font, px(214))[:3 if compact else 4]):
        screen.blit(font.render(line, True, INK), (x, top + px(28 + i * 18)))
    if net_game is None:
        draw_buttons(screen, game)
        return
    button_spots.clear()
    waiting: bool = net_game.role == "host" and not net_game.connected
    done: bool = game.over or net_game.drawn
    playing: bool = net_game.connected and not done
    offer: str = ("Accept Draw" if net_game.draw_theirs else
                  "Draw Offered" if net_game.draw_mine else "Offer Draw")
    buttons: tuple[tuple[int, int, str, int, bool], ...] = (
        (2, 0, offer, DRAW_BUTTON, playing and not net_game.draw_mine),
        (2, 1, "Decline", DECLINE_BUTTON, playing and net_game.draw_theirs),
        (0, 0, "Rematch (R)", pygame.K_r, done and net_game.connected),
        (0, 1, "Copy Code", COPY_BUTTON, waiting),
        (1, 0, "Menu (N)", pygame.K_n, True),
        (1, 1, "Settings", pygame.K_ESCAPE, True))
    for row, column, label, key, usable in buttons:
        spot: pygame.Rect = panel_button(row, column)
        draw_button(screen, spot, label, enabled=usable)
        if usable:
            button_spots.append((spot, key, 0))


# ---- Main menu ----

menu_spots: list[tuple[pygame.Rect, str]] = []


def menu_items(page: str, resume: bool) -> list[tuple[str, str]]:
    # (choice, button text)
    if page == "online":
        return [("host", "Create a Game"), ("join", "Join With Code"), ("back", "Back")]
    if page == "play":      # X always moves first
        return [("x", "X: You Go First"), ("o", "O: Computer Goes First"), ("back", "Back")]
    items: list[tuple[str, str]] = [("resume", "Continue")] if resume else []
    return items + [("play", "Play"), ("two", "Two Players"), ("online", "Play Online"),
                    ("analysis", "Analysis Board"), ("watch", "Computer vs Computer"), ("quit", "Quit")]


def draw_menu(screen: pygame.Surface, page: str, resume: bool, picked: int, code: str, note: str,
              blind: bool, dark: bool) -> None:
    global PAPER, INK, FAINT
    PAPER, INK, FAINT = THEMES[dark]
    colors: Palette = COLORS[blind, dark]
    width: int
    height: int
    width, height = screen.get_size()
    fit(width, height)
    screen.fill(PAPER)
    menu_spots.clear()
    button_spots.clear()
    items: list[tuple[str, str]] = menu_items(page, resume)
    extra: int = {"online": px(120), "play": px(36)}.get(page, 0)
    top: int = max(px(8), (height - px(80 + 48 * len(items)) - extra) // 2)

    def line(text: str, size: int, y: int, color: Color) -> None:
        label: pygame.Surface = get_font(px(size)).render(text, True, color)
        screen.blit(label, label.get_rect(midtop=(width // 2, y)))

    titles: dict[str, str] = {"main": "Ultimate Tic-Tac-Toe", "play": "Pick Your Side", "online": "Play Online"}
    line(titles[page], 46, top, colors[0])
    y: int = top + px(80)
    if page == "online":
        line("Type or paste a friend's code to join them:", 22, y, INK)
        box: pygame.Rect = pygame.Rect(width // 2 - px(150), y + px(30), px(300), px(44))
        pygame.draw.rect(screen, FAINT, box, px(2), border_radius=px(7))
        text: pygame.Surface = get_font(px(36)).render(online.show_code(code) + "_" * (len(code) < online.CODE_LENGTH), True, INK)
        screen.blit(text, text.get_rect(center=box.center))
        if note:
            line(note, 20, y + px(84), WARN)
    elif page == "play":
        line("X always goes first.", 22, y, INK)
    y += extra
    for i, (choice, name) in enumerate(items):
        spot: pygame.Rect = pygame.Rect(width // 2 - px(150), y + i * px(48), px(300), px(40))
        draw_button(screen, spot, name, selected=i == picked)
        menu_spots.append((spot, choice))
    if page == "online":
        bottom: int = y + len(items) * px(48) + px(8)
        line("Works against the web version too.", 19, bottom, INK)
        line("Encrypted: only people with the code can read or send moves.", 19, bottom + px(20), INK)


def copy_text(text: str) -> None:
    import tkinter
    try:
        window = tkinter.Tk()
        window.withdraw()
        try:
            window.clipboard_clear()
            window.clipboard_append(text)
            window.update()     # keeps it after the window goes
        finally:
            window.destroy()
    except tkinter.TclError:
        print(f"Game code: {text}", flush=True)


def draw_settings(screen: pygame.Surface, game: Game, blind: bool, dark: bool, hints: bool) -> None:
    # Settings screen; keys work when closed too.
    global settings_box
    button_spots.clear()
    size: int = BOARD * 3 + GAP * 2
    tall: int = 638 - (168 if people else 0) - (56 if net_game is not None else 0)
    box: pygame.Rect = pygame.Rect(0, 0, px(440), px(tall))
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
        pygame.draw.line(screen, FAINT, (left, y + px(22)), (box.right - px(24), y + px(22)), px(1))
        y += px(28)

    def add(text: str, key: int, spot: pygame.Rect, selected: bool = False) -> None:
        draw_button(screen, spot, text, selected)
        button_spots.append((spot, key, 0))

    def label(name: str, shortcut: str) -> None:
        # name, then key column
        text: pygame.Surface = get_font(px(22)).render(name, True, INK)
        screen.blit(text, text.get_rect(midleft=(left, y + px(12))))
        if shortcut:    # one box per key
            parts: list[str] = shortcut.split()
            wide: int = (px(58) - px(4) * (len(parts) - 1)) // len(parts)
            for i, part in enumerate(parts):
                cap: pygame.Rect = pygame.Rect(box.x + px(212) + i * (wide + px(4)), y + px(2), wide, px(21))
                pygame.draw.rect(screen, FAINT, cap, px(1), border_radius=px(5))
                keys: pygame.Surface = get_font(px(20)).render(part, True, INK)
                screen.blit(keys, keys.get_rect(center=cap.center))

    def row(name: str, shortcut: str, key: int, state: str, on: bool = False) -> None:
        nonlocal y
        label(name, shortcut)
        add(state, key, pygame.Rect(box.right - px(134), y, px(110), px(25)), on)
        y += px(28)

    def switch(name: str, shortcut: str, key: int, on: bool) -> None:
        row(name, shortcut, key, "On" if on else "Off", on)

    if not people:
        heading("AI")
        row("AI Style", "S", pygame.K_s, "Learned" if ai_learned else "Search", ai_learned)
        row("AI Plays", "I", pygame.K_i, "Off" if ai_side is None else ("X", "O", "Both")[ai_side],
            ai_side is not None)
        label("Depth", "- +")
        add("-", pygame.K_MINUS, pygame.Rect(box.right - px(134), y, px(32), px(25)))
        add("+", pygame.K_EQUALS, pygame.Rect(box.right - px(56), y, px(32), px(25)))
        depth: pygame.Surface = get_font(px(22)).render(str(ai_depth), True, INK)
        screen.blit(depth, depth.get_rect(center=(box.right - px(79), y + px(12))))
        y += px(28)

    if net_game is None:    # both sides of an online game use the same rules
        heading("Game")
        switch("Auto Draw", "A", pygame.K_a, game.auto_draw)
    if not people:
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
    row("Main Menu", "N", pygame.K_n, "Open")
    row("Close Program", "", QUIT_BUTTON, "Quit")
    help_text: pygame.Surface = get_font(px(19)).render(
        "Use Arrow Keys and Enter to Navigate", True, INK)
    screen.blit(help_text, help_text.get_rect(midbottom=(box.centerx, box.bottom - px(8))))


entry: str | None = None    # load box text, None = closed
entry_error: str = ""


def clipboard() -> str:
    # Clipboard text or "".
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
    # Load a code; on error keep the box open.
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
    # Returns a game once loaded.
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
    # Load box.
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
    button_spots.clear()    # only these can be clicked while the box is open
    wide: int = (box.w - px(48)) // 3
    for i, (text, key, mod) in enumerate((("Paste (Ctrl+V)", pygame.K_v, pygame.KMOD_CTRL),
                                          ("Load (Enter)", pygame.K_RETURN, 0),
                                          ("Cancel (Esc)", pygame.K_ESCAPE, 0))):
        spot: pygame.Rect = pygame.Rect(box.x + px(12) + i * (wide + px(12)), box.bottom - px(48), wide, px(34))
        draw_button(screen, spot, text)
        button_spots.append((spot, key, mod))


BOTH: int = 2
AI_PAUSE: float = 0.5       # min seconds per move, AI vs AI
ai_side: int | None = None      # AI: 0 X, 1 O, or BOTH
ai_depth: int = AI_DEPTH
solving_move: int | None = None     # moves at solve time
# Results, shared by mirrors: key -> (move, result) byte pairs. Use stored().
solved: dict[int, bytearray] = {}
# Known non-wins, as (position, move). Not saved.
no_win: set[tuple[int, int]] = set()
VALUES: tuple[int | None, ...] = (-1, 0, 1, None)


@lru_cache(maxsize=None)
def images() -> tuple[tuple[int, ...], ...]:
    # Each symmetry's image of every 9-bit set.
    return tuple(tuple(sum(1 << squares[i] for i in range(9) if mask >> i & 1) for mask in range(512))
                 for squares in SYMMETRIES)


@lru_cache(maxsize=4096)
def top_left_form(boards: tuple[int, ...], target: int, rest: int) -> tuple[int, list[list[int]]]:
    # Smallest key over symmetries, and which give it. Board: X | O << 9, or 1 << 18+ if closed.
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
    # A position's entry, with moves turned to match.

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
            board, cell = divmod(code, 9)   # turn back
            yield min((squares.index(board), squares.index(cell)) for squares in self.same)

    def __len__(self) -> int:
        return len(solved.get(self.key, b"")) // 2


def stored(game: Game) -> Stored:
    return Stored(game)
TRIES: tuple[float, float] = (0.25, 3.0)  # seconds for tries 1 and 2
FULL_SPEED_MOVES: int = 36  # throttle until this many moves


# ---- GitHub results ----
# Uploads only add files to the repo's "evaluations" folder. Set github_evaluations in
# config.py, and put a read/write token in GITHUB_TOKEN. Never commit the token.
CLOUD_FOLDER: str = "evaluations"
UNKNOWN_RESULT: int = 3        # couldn't be solved
Entries = dict[int, bytearray]      # position -> (move, result) bytes


def pack_results(entries: Entries) -> bytes:
    # Per position: 23-byte key, count, pairs. Safe to load.
    data = bytearray()
    for key, pairs in entries.items():
        data += key.to_bytes(23, "big") + bytes((len(pairs) // 2,)) + pairs
    return gzip.compress(bytes(data))


def merge_results(into: Entries, packed: bytes) -> None:
    # Merge; unknown never replaces solved.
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
    # Solved results not in `already`.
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
    # All saved files, in memory.
    try:
        listing: list = json.loads(github_request(repository, f"/contents/{CLOUD_FOLDER}"))
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
        github_request(repository, "")     # or repo not visible
        return {}                   # nothing has been uploaded yet
    entries: Entries = {}
    for item in listing:
        if item["name"].endswith(".bin.gz"):
            merge_results(entries, github_request(repository, f"/contents/{CLOUD_FOLDER}/{item['name']}", raw=True))
    return entries


def upload_results(repository: str, entries: Entries) -> None:
    # Add a new file; GitHub won't overwrite this way.
    name: str = f"{time.strftime('%Y%m%d-%H%M%S')}-{os.urandom(3).hex()}.bin.gz"
    github_request(repository, f"/contents/{CLOUD_FOLDER}/{name}",
            {"message": "Add evaluations", "content": base64.b64encode(pack_results(entries)).decode()})


SAVE_FILE: str = os.path.join(DATA, "evaluations_new.bin.gz")
OLD_FILE: str = os.path.join(os.path.dirname(SAVE_FILE), "evaluations_top_left.pkl.gz")
ESTIMATES_FILE: str = os.path.join(os.path.dirname(SAVE_FILE), "estimates.pkl.gz")
ESTIMATES_VERSION: int = 1      # bump if estimating changes
SAVE_SECONDS: float = 60    # autosave interval
on_github: dict[int, bytearray] = {}    # already saved


def known_count() -> int:
    # Solved count.
    return sum(len(data) // 2 - data[1::2].count(VALUES.index(None)) for data in solved.values())


def load_evaluations() -> bool:
    # Load GitHub and local results. False if the local file is bad, so it isn't overwritten.
    if REPOSITORY:
        try:
            on_github.update(download_results(REPOSITORY))
            solved.update((key, bytearray(pairs)) for key, pairs in on_github.items())
        except Exception as error:      # offline, bad token or name
            print(f"Could not download the evaluations from GitHub: {error}")
    try:
        if os.path.exists(OLD_FILE):    # old version's file
            with gzip.open(OLD_FILE, "rb") as file:
                merge_results(solved, pack_results(pickle.load(file)))
        if os.path.exists(SAVE_FILE):
            with open(SAVE_FILE, "rb") as file:
                merge_results(solved, file.read())
    except Exception as error:     # damage can raise anything
        print(f"Could not read the saved evaluations, so nothing will be saved: {error}")
        return False
    return True


def save_evaluations() -> bool:
    # Save what GitHub lacks, via a temp file.
    try:
        with open(SAVE_FILE + ".tmp", "wb") as file:
            file.write(pack_results(new_results(solved, on_github)))
        os.replace(SAVE_FILE + ".tmp", SAVE_FILE)
        if os.path.exists(OLD_FILE):    # now in new file
            os.remove(OLD_FILE)
    except OSError as error:
        print(f"Could not save the evaluations: {error}")
        return False
    return True


def load_estimates() -> None:
    # Load old evals; bad files are ignored.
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
    except Exception as error:      # damage can raise anything
        print(f"Could not read the saved estimates: {error}")


def save_estimates() -> None:
    try:
        with gzip.open(ESTIMATES_FILE + ".tmp", "wb") as file:
            # no C: deep ones weren't done
            pickle.dump((ESTIMATES_VERSION, estimates, estimated if solver.fast_lookahead else {}, backed), file)
        os.replace(ESTIMATES_FILE + ".tmp", ESTIMATES_FILE)
    except OSError as error:
        print(f"Could not save the estimates: {error}")


def upload_evaluations() -> None:
    # Upload, then delete locally; keep the file on failure.
    new: dict[int, bytearray] = new_results(solved, on_github)
    try:
        if new:
            upload_results(REPOSITORY, new)
        os.remove(SAVE_FILE)
    except Exception as error:
        print(f"Could not upload to GitHub, so the results stay on this device: {error}")


def quick_result(game: Game, move: Move) -> tuple[bool, int | None]:
    # (settled, result) without search. `game` is after `move`.
    if game.over:
        return True, 0 if game.winner is None else 1
    me: int = game.player       # player who just moved
    for board, cell in legal_moves(game):
        if WINS[game.marks[me][board] | 1 << cell] and WINS[game.won[me] | 1 << board]:
            return True, -1     # they win at once
    return False, None


# [solving, fraction], shared with window
progress: MutableSequence[float] = [0.0, 0.0]


def share_progress(array) -> None:
    global progress
    progress = array


def report(solving: bool, fraction: float) -> None:
    progress[0], progress[1] = float(solving), fraction


def computer_move(game: Game, depth: int, learned: bool = False) -> Move:
    # Runs in the opponent's process.
    from rate_moves import SOLVE_EMPTIES, choose_move
    trained: "learn.Net | None" = net() if learned else None
    if trained is not None and solver.playable_empties(game) > SOLVE_EMPTIES:       # later: exact
        return learn.choose(trained, game)
    return choose_move(game, depth, report)


THINKING_DELAY: float = 0.3     # no bar if quicker


def draw_thinking(screen: pygame.Surface, colors: Palette, player: int, solving: bool,
                  fraction: float, seconds: float) -> None:
    # AI thinking bar.
    width: int = BOARD * 3 + GAP * 2
    bar: pygame.Rect = pygame.Rect(LEFT, TOP - px(39), width, px(31))
    pygame.draw.rect(screen, PAPER, bar)
    if fraction >= 1:       # waiting to play
        text: str = f"AI checking its move, {seconds:.0f} s"
    elif solving:   # no progress: show time limit
        fraction = seconds / SOLVE_SECONDS
        text = f"AI solving... {seconds:.0f} s"
    elif ai_learned:
        text = f"AI thinking... {seconds:.0f} s"
    else:
        text = f"AI thinking, {round(fraction * ai_depth)} of {ai_depth} moves ahead, {seconds:.0f} s"
    filled: pygame.Rect = pygame.Rect(bar.x, bar.y, round(width * min(1.0, fraction)), bar.h)
    pygame.draw.rect(screen, colors[2], filled, border_radius=px(9))
    pygame.draw.rect(screen, colors[player], bar, px(2), border_radius=px(9))
    label: pygame.Surface = get_font(px(26)).render(text, True, INK)
    screen.blit(label, label.get_rect(center=bar.center))


# wait for solver to check AI's move
AI_CHECK_SECONDS: float = 10


def checked_move(game: Game, move: Move, waited: float) -> tuple[Move, bool]:
    # Check the AI move against the solver: (move, play now?).
    results: Results = view_results(game)
    wins: list[Move] = [m for m, value in results.items() if value == 1]
    if wins:        # always take a proven win
        return (move if move in wins else random.choice(wins)), True
    if results.get(move) == -1 and verdict(results, view_moves(game)) != -1:
        move = pick_move(game)      # another doesn't lose
    return move, move in results or waited >= AI_CHECK_SECONDS


def ai_turn(game: Game, side: int | None) -> bool:
    # Computer's turn?
    return not game.over and side in (game.player, BOTH)


class Opponent:
    # AI in its own process.

    def __init__(self) -> None:
        self.progress = multiprocessing.Array("d", 2, lock=False)
        self.pool: Pool = self.new_pool()
        self.key: tuple[PositionKey, int, int, bool] | None = None    # what it was asked about
        self.job: AsyncResult | None = None
        self.asked: float = 0.0     # when requested

    def update(self, game: Game, side: int | None, depth: int, learned: bool = False) -> Move | None:
        # The decided move, on its turn.
        wanted: bool = ai_turn(game, side)
        key: tuple[PositionKey, int, int, bool] | None = ((position_key(game), len(game.history), depth, learned)
                                                    if wanted else None)
        if key != self.key:
            if self.job:        # position or depth changed
                self.close()
                self.pool, self.job = self.new_pool(), None
            self.key = key
            if wanted:
                self.asked = time.monotonic()
                self.progress[:] = [0.0, 0.0]
                self.job = self.pool.apply_async(computer_move, (copy.deepcopy(game), depth, learned))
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


# Moves solved at once: about the physical cores.
SOLVER_CORES: int = DEFAULT_CORES


def small_table(size: int) -> None:
    # Split memory between solver processes.
    solver.MAX_TABLE = size


class Solver:
    # Solves in other processes: newest position first, then back through history.
    # No time limit; after two tries each gets double time. Unknown after try two, still retried.
    # stop_at_win stops everything at a win.

    def __init__(self) -> None:
        self.pool: Pool = self.new_pool()
        self.key: PositionKey | None = None     # the position being solved
        self.newest: PositionKey | None = None  # the position on the board
        self.back: Game                         # steps back through the game
        # Moves being solved: move, position, try, question (0 reply draws?, 1 reply wins?).
        self.jobs: list[tuple[AsyncResult, tuple[Move, Game, int, int]]] = []
        self.todo: list[tuple[Move, Game, int, int]] = []
        self.throttle: bool = False

    def update(self, game: Game) -> bool:
        # True if new answer.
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
            elif goal == 1:             # reply wins, or only draws
                results[move], new = -1 if answer else 0, True
            elif not answer:            # the reply cannot even draw
                results[move], new = 1, True
            else:       # draw/loss: ask after other wins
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
            self.back.undo()        # done: go back one
            self.start(self.back, position_key(self.back))
            new = True

        while len(self.jobs) < SOLVER_CORES and self.todo:
            task: tuple[Move, Game, int, int] = self.todo.pop(0)
            tries, goal = task[2:]
            seconds: float = TRIES[tries] if tries < len(TRIES) else TRIES[-1] * 2 ** (tries - len(TRIES) + 1)
            # 81: any position
            self.jobs.append((self.pool.apply_async(reaches, (task[1], goal, seconds, self.throttle)), task))
        number: int | None = len(self.back.history) if self.jobs else None
        if number != solving_move:
            solving_move, new = number, True
        return new

    def pause(self) -> None:
        # Stop all searching until the next update().
        global solving_move
        if self.jobs:
            self.stop()
        self.todo, self.newest, solving_move = [], None, None

    def start(self, game: Game, key: PositionKey) -> bool:
        # Queue a new position; True if settled at once.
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
            else:       # early or slow: Unknown, long tries
                results[move], new = None, True
                self.todo.append((move, after, len(TRIES), goal))
        return new

    def stop(self) -> None:
        # Abort by replacing processes.
        self.close()
        self.pool, self.jobs = self.new_pool(), []

    def new_pool(self) -> Pool:
        return multiprocessing.Pool(SOLVER_CORES, small_table, (solver.MAX_TABLE // SOLVER_CORES,))

    def close(self) -> None:
        self.pool.terminate()
        self.pool.join()


# Evaluations of unsolved moves, -1..1 for the mover (±1 certain).
# (Stored.key, Stored.code(move)) -> value.
estimates: dict[tuple[int, int], float] = {}
estimated: dict[PositionKey, int] = {}     # searched depth
ESTIMATE_SCALE: float = 200     # shows as 0.76


# Deeper later findings: (value, depth), keyed like `estimates`.
backed: dict[tuple[int, int], tuple[float, int]] = {}


def estimate_of(game: Game, move: Move) -> float | None:
    filed: Stored = stored(game)
    later: tuple[float, int] | None = backed.get((filed.key, filed.code(move)))
    if later is not None and later[1] > estimated.get(position_key(game), 0):
        return later[0]
    return estimates.get((filed.key, filed.code(move)))


def back_up(game: Game) -> None:
    # remember() for evals: a move is worth minus the best reply.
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
    # Flip to positive = good for X.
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
            if kind == 1:       # non-losing: never bad
                value = max(value, 0.0)
            elif kind == -1:    # proven not to win
                value = min(value, 0.0)
        values.append((move, value))
    return values


# Eval processes, up to 128 MB each.
EVALUATORS: int = max(1, min(4, (os.cpu_count() or 1) // 2))
GRACE: float = 0.5      # grace for stale searches


class Evaluator:
    # Fills `estimates`: current position first, then earlier ones, shallow first.

    def __init__(self) -> None:
        self.pool: Pool = multiprocessing.Pool(EVALUATORS)
        self.jobs: list[AsyncResult] = []   # one per move
        self.asked: tuple[PositionKey, int]     # that position and the depth
        self.filed: Stored
        self.board: tuple[PositionKey, int] | None = None   # the board and depth setting
        self.stale: float = 0.0     # when it went stale

    def update(self, game: Game, wanted: bool) -> bool:
        # True if new numbers.
        new: bool = False
        board: tuple[PositionKey, int] = (position_key(game), ai_depth)
        if board != self.board:
            self.board = board
            if self.jobs:
                self.stale = time.monotonic()
        if self.jobs and all(job.ready() for job in self.jobs):
            # all at once: same depth
            key, reached = self.asked
            for job in self.jobs:
                for move, value in job.get():
                    estimates[self.filed.key, self.filed.code(move)] = value
                    new = True
            estimated[key] = reached
            self.jobs, self.stale = [], 0.0
        if self.stale and time.monotonic() - self.stale > GRACE:
            # restarting loses tables
            self.close()
            self.pool, self.jobs, self.stale = multiprocessing.Pool(EVALUATORS), [], 0.0
        if not self.jobs and wanted:
            # Depths 4, 6, 8... to setting, even: odd ones round down, as +2 is ~10x slower.
            top: int = max(4, ai_depth - ai_depth % 2)
            here: Game = copy.deepcopy(game)
            while True:
                key = position_key(here)
                had: int = estimated.get(key, 0)
                if had < top and not here.over:
                    target: int = min(top, max(4, had + 2))
                    self.filed, self.asked = stored(here), (key, target)
                    # end on the same player, or evals swing
                    depth: int = target - len(here.history) % 2
                    self.jobs = [self.pool.apply_async(evaluate_moves, (here, [move], depth))
                                 for move in unique_moves(here)]
                    break
                if not here.history:
                    break
                here.undo()
        return new

    def pause(self) -> None:
        if self.jobs:
            self.close()
            self.pool, self.jobs, self.stale = multiprocessing.Pool(EVALUATORS), [], 0.0
        self.board = None

    def close(self) -> None:
        self.pool.terminate()
        self.pool.join()


def symmetries() -> list[list[int]]:
    # Where each square goes in the 8 symmetries.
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
    # (board, cell) under mouse, or None.
    col: int
    x: int
    # (board col, row, x, y). Offset >= BOARD is a gap.
    col, x = divmod(pos[0] - LEFT, BOARD + GAP)
    row: int
    y: int
    row, y = divmod(pos[1] - TOP, BOARD + GAP)
    if not (0 <= col < 3 and 0 <= row < 3 and x < BOARD and y < BOARD):
        return None
    return row * 3 + col, y // CELL * 3 + x // CELL


# game.play() ignores illegal moves.
def click(game: Game, pos: tuple[int, int]) -> None:
    square: Move | None = square_at(pos)
    if square:
        game.play(*square)


def save_played(moves: tuple[Move, ...]) -> None:
    # A finished game, for learn.py.
    try:
        with open(learn.PLAYED, "a") as file:
            file.write(" ".join(f"{b} {c}" for b, c in moves) + "\n")
    except OSError:
        pass


def history_click(pos: tuple[int, int]) -> int | None:
    # Moves to keep if history clicked.
    return next((keep for spot, keep in history_spots if spot.collidepoint(pos)), None)


FRAME_SECONDS: float = 1 / 30   # the window is redrawn at most this often
flipped_at: float = 0.0


def flip() -> None:
    # Show what was drawn, waiting first if the last frame was too recent.
    global flipped_at
    wait: float = flipped_at + FRAME_SECONDS - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    flipped_at = time.monotonic()
    pygame.display.flip()


# Run the window.
def main() -> None:
    global top_left, ai_side, ai_depth, entry, history_back, cursor, settings_open, list_tab, ai_learned
    global people, net_game
    if sys.platform == "win32":  # no Windows blur
        import ctypes
        try:    # per-screen DPI (8.1+)
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            ctypes.windll.user32.SetProcessDPIAware()
    pygame.init()
    # Toggles and game.
    screen: pygame.Surface = pygame.display.set_mode(window_size(False), pygame.RESIZABLE)
    fullscreen: bool = False
    pygame.event.set_blocked(pygame.MOUSEMOTION)    # avoid redrawing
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
    position: tuple[int, int | None] = (0, None)    # last drawn
    bar_at: float = 0.0     # last bar draw
    openings: list[list[Move]] = read_openings(OPENINGS)
    held: Move | None = None    # awaiting solver check
    held_for: tuple[PositionKey, int] | None = None     # the position it is for
    held_since: float = 0.0
    saved_games: set[tuple[Move, ...]] = set()      # already filed for training
    menu: str | None = "main" if MAIN_MENU else None    # the menu page showing
    resume: bool = not MAIN_MENU    # there is a game to go back to
    picked: int = 0     # menu button under the arrow keys
    code: str = ""      # online code being typed
    note: str = ""      # what is wrong with it
    two_players: bool = False
    net_seen: int = -1      # online changes already shown
    auto_setting: bool = game.auto_draw     # put back after an online game

    def show() -> None:
        # Draw window and AI bar.
        nonlocal bar_at
        draw(screen, game, blind, dark, hints)
        bar_at = 0.0
        show_bar()

    def show_bar() -> None:
        # only the bar changes
        nonlocal bar_at
        if (opponent.job or held) and not settings_open and entry is None:
            bar_at = time.monotonic()
            seconds: float = bar_at - opponent.asked
            if seconds >= THINKING_DELAY:
                draw_thinking(screen, COLORS[blind, dark], game.player, bool(opponent.progress[0]),
                              1.0 if held else opponent.progress[1], seconds)
        flip()

    while True:
        if menu is not None:    # nothing is searched behind the menu
            solver.pause()
            evaluator.pause()
            opponent.update(game, None, ai_depth, ai_learned)
            held = None
            items: list[tuple[str, str]] = menu_items(menu, resume)
            picked %= len(items)
            draw_menu(screen, menu, resume, picked, code, note, blind, dark)
            flip()
            event = pygame.event.wait()
            choice: str = ""
            if event.type == pygame.QUIT:
                break
            if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                choice = next((name for spot, name in menu_spots if spot.collidepoint(event.pos)), "")
            elif event.type == pygame.KEYDOWN:
                paste: bool = event.key == pygame.K_v and bool(event.mod & (pygame.KMOD_CTRL | pygame.KMOD_META))
                if event.key in (pygame.K_UP, pygame.K_DOWN):
                    picked += 1 if event.key == pygame.K_DOWN else -1
                elif event.key == pygame.K_ESCAPE:
                    choice = "back" if menu != "main" else "resume" if resume else ""
                elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                    # with a code typed, Enter on the first button joins it
                    choice = "join" if menu == "online" and code and picked == 0 else items[picked][0]
                elif menu == "online" and paste:
                    code, note = online.clean_code(clipboard())[:online.CODE_LENGTH], ""
                elif menu == "online" and event.key == pygame.K_BACKSPACE:
                    code, note = code[:-1], ""
                elif menu == "online" and online.clean_code(event.unicode):
                    code, note = (code + online.clean_code(event.unicode))[:online.CODE_LENGTH], ""
            if choice == "quit":
                break
            if choice in ("play", "online", "back"):
                menu, picked, note = "main" if choice == "back" else choice, 0, ""
            elif choice == "join" and len(code) != online.CODE_LENGTH:
                note = f"A code has {online.CODE_LENGTH} letters and numbers."
            elif choice == "resume":
                menu, changed, net_seen = None, True, -1
            elif choice:        # a new game
                if net_game is not None:
                    net_game.close()
                    net_game = None
                    game.auto_draw = auto_setting
                auto_setting = game.auto_draw
                game = Game()
                game.auto_draw = auto_setting
                record.clear()
                two_players = choice == "two"
                ai_side = {"x": 1, "o": 0, "watch": BOTH}.get(choice)
                if choice in ("host", "join"):
                    net_game = online.Online.host() if choice == "host" else online.Online.join(code)
                    game.auto_draw = False
                people = two_players or net_game is not None
                menu, resume, changed, net_seen = None, True, True, -1
                cursor, entry, settings_open, history_back = None, None, False, 0
            continue
        if net_game is not None:    # follow the other player
            version, played_online = net_game.snapshot()
            if version != net_seen:
                net_seen, changed = version, True
                followed: Game | None = online.replay(played_online)
                if followed is not None and [b * 9 + c for b, c in moves_of_game(game)] != played_online:
                    game = followed
                    record.clear()
                    cursor = None
        # openings play unchecked
        # the book is the search AI's
        booked: Move | None = (opening_move(game, openings)
                               if ai_turn(game, ai_side) and not ai_learned else None)
        if booked:
            game.play(*booked)
            held, changed = None, True
        reply: Move | None = opponent.update(game, ai_side, ai_depth, ai_learned)
        if reply:
            held, held_for, held_since = reply, (position_key(game), len(game.history)), time.monotonic()
        if held and (not ai_turn(game, ai_side) or held_for != (position_key(game), len(game.history))):
            held = None     # changed while waiting
        if held and solver.newest == position_key(game):    # the solver is on this position
            held, ready = checked_move(game, held, time.monotonic() - held_since)
            if ready:
                game.play(*held)
                held, changed = None, True
                opponent.update(game, ai_side, ai_depth, ai_learned)    # not its turn now
        if position != (len(game.history), game.target):
            position = (len(game.history), game.target)
            # follow play
            if cursor is not None and game.target is not None and cursor[0] != game.target:
                cursor = game.target, 4
        if game.over and ai_side in (0, 1):     # you against the AI: learn from it later
            played: tuple[Move, ...] = tuple(moves_of_game(game))
            if played and played not in saved_games:
                saved_games.add(played)
                save_played(played)
        if changed:             # show move first
            if not people:
                carry(game)     # so solver skips known
            show()
        if people:      # no searching while two people play
            solver.pause()
        new: bool = False if people else solver.update(game)
        if (new or changed) and not people:
            remember(game)
        unsaved = unsaved or new
        if saving and unsaved and time.monotonic() >= save_at:
            count: int = known_count()
            if count != saved_count and save_evaluations():
                saved_count = count
            if SAVE_EVALUATIONS:
                save_estimates()
            unsaved, save_at = False, time.monotonic() + SAVE_SECONDS
        if people:
            evaluator.pause()
        evaluated: bool = False if people else evaluator.update(game, hints and not game.over)
        if (evaluated or new or changed) and not people:
            back_up(game)
        if evaluated:
            unsaved = True
        # redraw for results or bar
        thinking: bool = bool(opponent.job or held)
        if evaluated or new or (not thinking and bar_at):
            show()
        elif thinking and time.monotonic() - bar_at >= 0.1:
            show_bar()
        # sleep, but poll searches
        busy: bool = bool(solver.jobs or opponent.job or held or evaluator.jobs)
        if busy:
            event: pygame.event.Event = pygame.event.wait(50)
        elif net_game is not None:      # look for the other player's moves
            event = pygame.event.wait(100)
        elif saving and unsaved:        # wake up in time for the next save
            event = pygame.event.wait(max(1, int((save_at - time.monotonic()) * 1000)))
        else:
            event = pygame.event.wait()
        computers_turn: bool = ai_turn(game, ai_side)
        changed = event.type != pygame.NOEVENT
        loaded: Game | None = None
        # Left click plays; keys in KEYS.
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
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            pressed: tuple[int, int] | None = button_click(event.pos)
            if pressed is not None:     # a button does what its key does
                key, mod = pressed
                event = pygame.event.Event(pygame.QUIT) if key == QUIT_BUTTON else \
                    pygame.event.Event(pygame.KEYDOWN, key=key, mod=mod, unicode="")
        if event.type == pygame.QUIT:
            break
        # keys that would evaluate, move for someone, or change an online game
        if people and entry is None and event.type == pygame.KEYDOWN:
            ctrl: bool = bool(event.mod & (pygame.KMOD_CTRL | pygame.KMOD_META))
            barred: tuple[int, ...] = (pygame.K_SPACE, pygame.K_i, AI_HERE_BUTTON, pygame.K_h,
                                       pygame.K_s, pygame.K_t)
            if net_game is not None:
                barred += (pygame.K_o, pygame.K_l, pygame.K_a)
                if ctrl and event.key in (pygame.K_z, pygame.K_v):
                    continue
                if event.key == pygame.K_r and not settings_open:
                    net_game.rematch()
                if event.key == pygame.K_r:
                    continue
            if event.key in barred:
                continue
        if entry is not None:       # box takes all input
            if event.type == pygame.KEYDOWN:
                loaded = type_entry(event)
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            if settings_open:       # outside click closes
                settings_open = settings_box.collidepoint(event.pos)
                continue
            cursor = None
            keep: int | None = None if net_game is not None else history_click(event.pos)
            if keep is not None:
                go_to(game, keep)
                if ai_turn(game, ai_side):      # delay the AI
                    ai_side = None
            elif net_game is not None:
                square: Move | None = square_at(event.pos)
                if square:
                    net_game.play(square[0] * 9 + square[1])
            elif can_turn(game) and turn_button().collidepoint(event.pos):
                game = rotate(game)
            elif not computers_turn:
                click(game, event.pos)
        elif event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                settings_open = not settings_open
            elif settings_open and event.key in (*ARROWS, pygame.K_RETURN, pygame.K_KP_ENTER,
                                                 pygame.K_SPACE):
                pass        # settings block play
            elif event.key == pygame.K_z and event.mod & (pygame.KMOD_CTRL | pygame.KMOD_META):
                if ai_side == BOTH:     # else it replays
                    ai_side = None
                if event.mod & pygame.KMOD_SHIFT:       # redo
                    go_to(game, len(game.history) + 1)
                    # redo to your turn
                    while len(game.history) < len(record) and game.player == ai_side:
                        go_to(game, len(game.history) + 1)
                else:
                    game.undo()
                    # undo to your turn
                    while game.history and game.player == ai_side:
                        game.undo()
            elif event.key in ARROWS:
                cursor = move_cursor(game, cursor, event.key)
            elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                if cursor is not None and net_game is not None:
                    net_game.play(cursor[0] * 9 + cursor[1])
                elif cursor is not None and not computers_turn and game.is_legal(*cursor):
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
            elif event.key == pygame.K_n:
                menu, picked, settings_open = "main", 0, False
            elif event.key in (DRAW_BUTTON, DECLINE_BUTTON):
                if net_game is not None:
                    net_game.offer_draw() if event.key == DRAW_BUTTON else net_game.decline_draw()
            elif event.key == COPY_BUTTON:
                if net_game is not None:
                    copy_text(online.show_code(net_game.code))
            elif event.key == AI_HERE_BUTTON:   # toggle AI side
                ai_side = None if ai_side in (game.player, BOTH) else game.player
            elif event.key == pygame.K_i:      # off, then O, then X, then both
                ai_side = {None: 1, 1: 0, 0: BOTH, BOTH: None}[ai_side]
            elif event.key in (pygame.K_EQUALS, pygame.K_PLUS, pygame.K_KP_PLUS):
                ai_depth = min(ai_depth + 1, MAX_AI_DEPTH)
            elif event.key in (pygame.K_MINUS, pygame.K_KP_MINUS):
                ai_depth = max(ai_depth - 1, 1)
            elif event.key == pygame.K_s:
                ai_learned = not ai_learned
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
            elif event.key == pygame.K_w:      # toggle size
                fullscreen = False
                screen = pygame.display.set_mode(window_size(not compact), pygame.RESIZABLE)
            elif event.key == pygame.K_F11:
                fullscreen = not fullscreen
                if fullscreen:  # screen size
                    screen = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
                else:
                    screen = pygame.display.set_mode(window_size(False), pygame.RESIZABLE)
        if loaded:
            loaded.auto_draw = game.auto_draw
            game, ai_side = loaded, None    # delay the AI
            record.clear()
    if net_game is not None:
        net_game.close()
        net_game = None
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
