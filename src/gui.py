# pygame window for playing Ultimate Tic-Tac-Toe, with solver hints.
#
# Rules live in game.py, solving in solve_game.py. This file only draws and handles input.
#
# Flow: main() waits for an event -> changes `game` or a setting -> draw().
# Solving: Solver runs reaches() in other processes, one move per core, and puts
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
import time
sys.dont_write_bytecode = True  # no __pycache__ folders
import copy
import gzip
import multiprocessing
import os
import pickle
import random
from collections.abc import MutableMapping, MutableSequence
from functools import lru_cache

# each solver process imports this file again, so stop pygame greeting every time
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
import pygame
import cloud
from analyze import from_moves
from config import auto_draw as AUTO_DRAW, stop_at_win as STOP_AT_WIN, save_evaluations as SAVE_EVALUATIONS, github_evaluations as REPOSITORY
from game import Game, WINS
import solve_game
from solve_game import MAX_EMPTIES, encode, playable_empties, position_key, reaches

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
HISTORY: int = 120  # height of the move history under the board
# room for the panel on both sides keeps the board in the middle of the window
WIDTH: int
HEIGHT: int
WIDTH, HEIGHT = 634 + SIDE * 2, 704 + HISTORY  # starting window size; everything scales from this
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
    TOP = (height - BOARD * 3 - GAP * 2 - px(55 + HISTORY)) // 2 + px(55)  # 55 is the title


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
    if cursor is not None:      # the square chosen with the arrow keys
        pygame.draw.rect(screen, colors[game.player], cell_rect(*cursor).inflate(px(2), px(2)),
                         px(5), border_radius=px(9))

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
    draw_history(screen, game, colors, hints)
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
    # solve mode (main.py --solve) accepts.
    moves: list[Move] = []
    old: Game = copy.deepcopy(game)
    while old.history:
        old, move = last_move(old)
        moves.append(move)
    print("\nCurrent Position")
    print(encode(Game(), moves[::-1]) or "No moves yet", flush=True)


# Screen area of the "Rotate Board" button, between the result and the controls.
def turn_button() -> pygame.Rect:
    return pygame.Rect(LEFT + BOARD * 3 + GAP * 2 + px(24), TOP + px(128), px(SIDE - 44), px(38))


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
    filed: Stored = stored(game)

    def not_a_win(move: Move) -> bool:      # draw or loss, not yet known which
        return results.get(move) is None and (filed.key, filed.code(move)) in no_win

    # Win, then Draw, then Unknown and unsolved, then No Win, then Loss
    order: dict[int | None, int] = {1: 0, 0: 1, None: 2, -1: 4}
    moves.sort(key=lambda m: 3 if not_a_win(m) else order[results.get(m)])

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
        screen.blit(get_font(size).render("Board-Square", True, INK), (left, top))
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
        if not_a_win(move):
            label = "No Win"
        color: Color = WARN if value == -1 else colors[game.player] if value == 1 else INK
        if compact:
            name: str = f"{move[0] + 1}-{move[1] + 1}"
            label = "?" if label == "Unknown" else label
        else:
            name = f"Board {move[0] + 1}, Sq {move[1] + 1}"
        screen.blit(get_font(size).render(name, True, INK), (x, y))
        screen.blit(get_font(size).render(label, True, color), (x + (px(32) if compact else px(130)), y))


def move_history(game: Game) -> list[tuple[int, str, int | None]]:
    # (player, text, result for that player or None) for every move, first to last.
    # The text is the square, with the board in front if the player chose the board.
    moves: list[tuple[int, str, int | None]] = []
    here: Game = copy.deepcopy(game)
    while here.history:
        board: int = here.history[-1][0]
        marks: int = here.marks[1 - here.player][board]
        here.undo()
        cell: int = (marks ^ here.marks[here.player][board]).bit_length() - 1
        results: Results | None = stored(here)
        value: int | None = None
        if results:     # results are filed under the mirror image the solver uses
            value = results.get(min((s[board], s[cell]) for s in SYMMETRIES if mirrors(here, s)))
        text: str = f"{board + 1}-{cell + 1}" if here.target is None else f"{cell + 1}"
        moves.append((here.player, text, value))
    return moves[::-1]


COLUMNS: int = 4        # turns side by side in the history
ROWS: int = 4           # rows of turns shown at once; the mouse wheel shows the rest
history_back: int = 0   # rows scrolled up from the newest turns
history_seen: int = 0   # moves the history had when last drawn
# where each move was drawn, and how many moves clicking it keeps
history_spots: list[tuple[pygame.Rect, int]] = []


def draw_history(screen: pygame.Surface, game: Game, colors: Palette, hints: bool) -> None:
    # Under the board: one entry per turn (X's move then O's), like "1. 5-5-1",
    # followed by each move's result. The move being solved is underlined.
    global history_back, history_seen
    top: int = TOP + BOARD * 3 + GAP * 2 + px(10)
    width: int = (BOARD * 3 + GAP * 2) // COLUMNS
    moves: list[tuple[int, str, int | None]] = move_history(game)
    if len(moves) != history_seen:      # a move was made or taken back: show the newest
        history_back, history_seen = 0, len(moves)
    turns: int = (len(moves) + 1) // 2
    last_row: int = max(0, (turns + COLUMNS - 1) // COLUMNS - ROWS)     # first row when at the end
    history_back = min(max(history_back, 0), last_row)
    start: int = (last_row - history_back) * COLUMNS
    title: str = "Moves"
    if last_row:
        title += (f"  |  Turns {start + 1}-{min(start + ROWS * COLUMNS, turns)} of {turns}"
                  " (Mouse Wheel or Page Up/Down)")
    screen.blit(get_font(px(22)).render(title, True, INK), (LEFT, top))

    history_spots.clear()
    for turn_index in range(start, min(start + ROWS * COLUMNS, turns)):
        row, column = divmod(turn_index - start, COLUMNS)
        x: int = LEFT + column * width
        y: int = top + px(24 + row * 21)

        def write(text: str, color: Color, underline: bool = False) -> None:
            nonlocal x
            label: pygame.Surface = get_font(px(20)).render(text, True, color)
            screen.blit(label, (x, y))
            if underline:
                pygame.draw.line(screen, color, (x, y + px(15)), (x + label.get_width(), y + px(15)), px(2))
            x += label.get_width()

        write(f"{turn_index + 1}. ", INK)
        pair: list[tuple[int, str, int | None]] = moves[turn_index * 2:turn_index * 2 + 2]
        for i, (player, text, value) in enumerate(pair):
            if i:
                write("-", INK)
            left: int = x
            write(text, colors[player], turn_index * 2 + i == solving_move)
            # a little wider than the text, so single digits are easy to hit
            spot: pygame.Rect = pygame.Rect(left - px(4), y - px(2), x - left + px(8), px(21))
            history_spots.append((spot, turn_index * 2 + i + 1))
        if hints and any(value is not None for _, _, value in pair):
            x += px(6)
            for i, (_, _, value) in enumerate(pair):
                if i:
                    write("/", INK)
                write("?" if value is None else LABELS[value][0], WARN if value == -1 else INK)


# (key, what it does) rows shown in the panel. The keys are handled in main(),
# so change both together.
KEYS: tuple[tuple[str, str], ...] = (
        ("Arrows", "Choose Square"), ("Enter", "Play Square"),
        ("Ctrl+Z", "Undo"), ("R", "Restart"), ("Space", "Auto Move"),          # playing
        ("L", "Load Position"),     # Ctrl+V loads a copied one straight away
        ("I", "AI Plays"), ("+ / -", "AI Depth"),                                 # opponent
        ("H", "Hints"), ("T", "Top Left"), ("A", "Auto Draw"),                   # switches
        ("D", "Dark Mode"), ("C", "Color Blind"),                           # looks
        ("M", "Print Moves"), ("P", "Print Position"),                           # printing
        ("F11", "Fullscreen"), ("Esc", "Quit"))                                  # window


# the settings in the list that can also be clicked, and the key each one stands for
BUTTONS: dict[str, int] = {"I": pygame.K_i, "H": pygame.K_h, "T": pygame.K_t, "A": pygame.K_a,
                           "D": pygame.K_d, "C": pygame.K_c, "F11": pygame.K_F11}
# where each button was drawn, and its key
button_spots: list[tuple[pygame.Rect, int]] = []


def button_click(pos: tuple[int, int]) -> int | None:
    # The key of the setting button at `pos`, or None.
    return next((key for spot, key in button_spots if spot.collidepoint(pos)), None)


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
        caption: pygame.Surface = get_font(px(24)).render("Rotate Board (O)", True, INK)
        screen.blit(caption, caption.get_rect(center=button.center))

    # the keys, listed so the last one lines up with the bottom of the board
    top = TOP + BOARD * 3 + GAP * 2 - px(22 * (len(KEYS) + 1))
    screen.blit(get_font(px(30)).render("Controls", True, INK), (x, top))
    button_spots.clear()
    for i, (key, action) in enumerate(KEYS, 1):
        font: pygame.font.Font = get_font(px(22))
        label: pygame.Surface = font.render(key, True, INK)
        text_y: int = top + px(8 + i * 22)
        # boxes are centred on the text itself, whatever the font's height
        box_y: int = text_y + label.get_height() // 2 - px(10)
        spots: list[tuple[pygame.Rect, int]] = []
        if key in BUTTONS:          # the key and its name, not the on/off beside them
            spots.append((pygame.Rect(x - px(6), box_y, px(168), px(20)), BUTTONS[key]))
        elif key == "+ / -":        # one small button around each sign
            for sign, before, code in (("+", "", pygame.K_EQUALS), ("-", "+ / ", pygame.K_MINUS)):
                middle: int = x + font.size(before)[0] + font.size(sign)[0] // 2
                spots.append((pygame.Rect(middle - px(10), box_y, px(20), px(20)), code))
        for spot, code in spots:
            pygame.draw.rect(screen, FAINT, spot, px(1), border_radius=px(5))
            button_spots.append((spot, code))
        screen.blit(label, (x, text_y))
        screen.blit(font.render(action, True, INK), (x + px(70), text_y))
        states: dict[str, bool] = {"H": hints, "T": top_left, "A": game.auto_draw, "D": dark, "C": blind,
                                   "F11": bool(screen.get_flags() & pygame.FULLSCREEN)}
        if key in states:           # on/off in a column of their own
            state: str = "On" if states[key] else "Off"
            screen.blit(get_font(px(22)).render(state, True, INK), (x + px(168), top + px(8 + i * 22)))
        if key in ("I", "+ / -"):
            side: str = "Off" if ai_side is None else ("X", "O", "Both")[ai_side]
            if key == "+ / -":
                side = str(ai_depth)
            screen.blit(get_font(px(22)).render(side, True, INK), (x + px(168), top + px(8 + i * 22)))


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


SAVE_FILE: str = os.path.join(os.path.dirname(os.path.abspath(__file__)), "evaluations_new.bin.gz")
OLD_FILE: str = os.path.join(os.path.dirname(SAVE_FILE), "evaluations_top_left.pkl.gz")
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
            on_github.update(cloud.download(REPOSITORY))
            solved.update((key, bytearray(pairs)) for key, pairs in on_github.items())
        except Exception as error:      # offline, no token, a wrong name...
            print(f"Could not download the evaluations from GitHub: {error}")
    try:
        if os.path.exists(OLD_FILE):    # your own file from the earlier version
            with gzip.open(OLD_FILE, "rb") as file:
                cloud.merge(solved, cloud.pack(pickle.load(file)))
        if os.path.exists(SAVE_FILE):
            with open(SAVE_FILE, "rb") as file:
                cloud.merge(solved, file.read())
    except Exception as error:     # a damaged file can raise almost anything
        print(f"Could not read the saved evaluations, so nothing will be saved: {error}")
        return False
    return True


def save_evaluations() -> bool:
    # Write what GitHub doesn't have. A new file is swapped in, so a crash can't
    # leave half a file.
    try:
        with open(SAVE_FILE + ".tmp", "wb") as file:
            file.write(cloud.pack(cloud.new_results(solved, on_github)))
        os.replace(SAVE_FILE + ".tmp", SAVE_FILE)
        if os.path.exists(OLD_FILE):    # its results are in the new file now
            os.remove(OLD_FILE)
    except OSError as error:
        print(f"Could not save the evaluations: {error}")
        return False
    return True


def upload_evaluations() -> None:
    # Send the new results to GitHub, then free the space on this device. If
    # anything fails the local file stays, and the next run tries again.
    new: dict[int, bytearray] = cloud.new_results(solved, on_github)
    try:
        if new:
            cloud.upload(REPOSITORY, new)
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


def computer_move(game: Game, depth: int) -> Move:
    # Runs in the opponent's process.
    from lookahead import choose_move
    return choose_move(game, depth)


def ai_turn(game: Game, side: int | None) -> bool:
    # True if the computer should make the next move.
    return not game.over and side in (game.player, BOTH)


class Opponent:
    # The computer player. It thinks in its own process, so the window keeps responding.

    def __init__(self) -> None:
        self.pool: Pool = multiprocessing.Pool(1)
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
                self.pool, self.job = multiprocessing.Pool(1), None
            self.key = key
            if wanted:
                self.asked = time.monotonic()
                self.job = self.pool.apply_async(computer_move, (copy.deepcopy(game), depth))
        if self.job and self.job.ready() and (side != BOTH or time.monotonic() - self.asked >= AI_PAUSE):
            move: Move = self.job.get()
            self.job = None
            return move
        return None

    def close(self) -> None:
        self.pool.terminate()
        self.pool.join()


# Which solver processes should drop what they are doing, one flag each.
cancel_flags: MutableSequence[int] = []
cancel_slot: int = 0     # the flag of the job this process is doing


def start_solver(flags, table_size: int) -> None:
    # Runs once in each solver process.
    global cancel_flags
    cancel_flags = flags
    solve_game.MAX_TABLE = table_size
    plain_check_in = solve_game.check_in

    def check_in() -> None:     # the search calls this now and then
        if cancel_flags[cancel_slot]:
            raise solve_game.OutOfTime
        plain_check_in()

    solve_game.check_in = check_in
    # below normal priority, so the window stays smooth with every core busy
    if sys.platform == "win32":
        import ctypes
        kernel = ctypes.windll.kernel32
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel.SetPriorityClass(kernel.GetCurrentProcess(), 0x4000)
    else:
        os.nice(5)


def solve_job(slot: int, game: Game, goal: int, seconds: float) -> bool | None:
    global cancel_slot
    cancel_slot = slot
    return reaches(game, goal, seconds)


# a move still to solve: the move, the position after it, the try number and the
# question (see solve_game.reaches): 0 asks whether the reply can at least draw,
# and if so 1 asks whether it can win
Item = tuple[Move, Game, int, int]


class Task:
    # What is left to solve in one position of the game.
    def __init__(self, game: Game) -> None:
        self.game: Game = game
        self.key: PositionKey = position_key(game)
        self.todo: list[Item] = []
        self.running: int = 0


class Solver:
    # Solves moves in other processes, one for every core, so the window keeps
    # responding. The position on the board comes first. Cores it has no move for
    # work on the position one move earlier, then the one before that, and so on.
    # There is no time limit. Moves take turns, and each turn after the first two is
    # twice as long as the last, so quick moves are not held up by slow ones.
    # A move shows Unknown once its second try fails, but is still retried.
    # With stop_at_win set in config.py, a position is left once a win is found.

    def __init__(self, cores: int = os.cpu_count() or 1) -> None:
        self.cores: int = cores
        self.flags = multiprocessing.Array("b", cores, lock=False)
        # many processes share the memory the tables use
        self.pool: Pool = multiprocessing.Pool(cores, start_solver,
                                               (self.flags, min(3_000_000, 24_000_000 // cores)))
        self.newest: PositionKey | None = None  # the position on the board
        self.line: list[Task] = []              # that position, then earlier ones, as needed
        self.tasks: dict[PositionKey, Task] = {}
        # slot -> (job, its position or None if cancelled, its item)
        self.jobs: dict[int, tuple[AsyncResult, Task | None, Item]] = {}
        self.settled: bool = False              # a move was answered without searching

    @property
    def job(self) -> bool:
        # True while anything is being solved.
        return bool(self.jobs)

    def update(self, game: Game) -> bool:
        # Collect and start work. True if there is a new answer.
        global solving_move
        new: bool = False
        if position_key(game) != self.newest:       # the board has changed
            self.change(game)
        for slot, (job, task, item) in list(self.jobs.items()):
            if job.ready():
                del self.jobs[slot]
                answer: bool | None = job.get()
                if task:
                    task.running -= 1
                    new = self.record(task, item, answer) or new
        self.fill()
        new, self.settled = new or self.settled, False
        numbers: list[int] = [len(task.game.history) for _, task, _ in self.jobs.values() if task]
        number: int | None = max(numbers, default=None)    # the newest being solved
        if number != solving_move:
            solving_move, new = number, True
        return new

    def change(self, game: Game) -> None:
        # Keep what still belongs to the game. Everything except the new position's
        # own searches is stopped, so that its moves get the cores first.
        self.newest = position_key(game)
        here: Game = copy.deepcopy(game)
        keys: set[PositionKey] = {self.newest}
        while here.history:
            here.undo()
            keys.add(position_key(here))
        for slot, (job, task, item) in list(self.jobs.items()):
            if task and task.key != self.newest:
                self.cancel(slot)
                if task.key in keys:
                    task.todo.insert(0, item)
        self.tasks = {key: task for key, task in self.tasks.items() if key in keys}
        self.line = [self.task(copy.deepcopy(game))]

    def cancel(self, slot: int) -> None:
        job, task, item = self.jobs[slot]
        if task:
            task.running -= 1
            self.flags[slot] = 1
            self.jobs[slot] = job, None, item       # the process is free once it notices

    def record(self, task: Task, item: Item, answer: bool | None) -> bool:
        # File one answer. True if a result changed.
        results: Results = stored(task.game)
        move, after, tries, goal = item
        if answer is None:          # out of time: back of the queue
            task.todo.append((move, after, tries + 1, goal))
            if tries + 1 >= len(TRIES) and results.get(move) is None:
                results[move] = None
                return True
            return False
        if goal == 1:               # the reply wins, or else the best it has is a draw
            results[move] = -1 if answer else 0
        elif not answer:            # the reply cannot even draw
            results[move] = 1
        else:       # not a win: draw or loss is asked after the other moves' wins
            no_win.add((results.key, results.code(move)))
            task.todo.append((move, after, tries, 1))
        return True

    def task(self, game: Game) -> Task:
        # The work for a position, set up the first time it is needed.
        key: PositionKey = position_key(game)
        if key in self.tasks:
            return self.tasks[key]
        task: Task = Task(game)
        self.tasks[key] = task
        results: Results = stored(game)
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
                results[move], self.settled = value, True
            elif move not in results and playable_empties(after) <= MAX_EMPTIES:
                task.todo.append((move, after, 0, goal))
            else:       # very early or already slow: show Unknown, start with long tries
                results[move], self.settled = None, True
                task.todo.append((move, after, len(TRIES), goal))
        return task

    def fill(self) -> None:
        # Give every idle core a move, from the newest position that has one.
        free: list[int] = [slot for slot in range(self.cores) if slot not in self.jobs]
        depth: int = 0
        while free:
            if depth == len(self.line):         # go back one more move
                earlier: Game = copy.deepcopy(self.line[-1].game)
                if not earlier.history:
                    break
                earlier.undo()
                self.line.append(self.task(earlier))
            task: Task = self.line[depth]
            item: Item | None = self.take(task, self.line[depth - 1] if depth else None)
            if item is None:
                depth += 1
                continue
            slot: int = free.pop()
            tries: int = item[2]
            seconds: float = TRIES[tries] if tries < len(TRIES) else TRIES[-1] * 2 ** (tries - len(TRIES) + 1)
            self.flags[slot] = 0
            task.running += 1
            # 81: no limit on how early the position is
            self.jobs[slot] = self.pool.apply_async(solve_job, (slot, item[1], item[3], seconds)), task, item

    def take(self, task: Task, later: Task | None) -> Item | None:
        # The next move to solve in a position, removed from its queue.
        results: Results = stored(task.game)
        if STOP_AT_WIN and 1 in results.values():       # a win: stop checking
            task.todo = []
            for slot, (_, other, _) in list(self.jobs.items()):
                if other is task:
                    self.cancel(slot)
            return None
        task.todo = [item for item in task.todo if results.get(item[0]) is None]
        # The move that leads to the later position gets its answer from there,
        # so it waits until that position is done.
        skip: PositionKey | None = later.key if later and (later.todo or later.running) else None
        for i, item in enumerate(task.todo):
            if skip is None or position_key(item[1]) != skip:
                return task.todo.pop(i)
        return None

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


def go_back(game: Game, keep: int) -> None:
    # Take moves back until only the first `keep` are left.
    while len(game.history) > keep:
        game.undo()


# Open the window and run the event loop until Esc or the window is closed.
def main() -> None:
    global top_left, ai_side, ai_depth, entry, history_back, cursor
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
    saving: bool = bool(SAVE_EVALUATIONS or REPOSITORY) and load_evaluations()
    saved_count: int = known_count() if saving else 0
    unsaved: bool = False
    save_at: float = time.monotonic() + SAVE_SECONDS
    solver: Solver = Solver()
    changed: bool = True
    opponent: Opponent = Opponent()
    position: tuple[int, int | None] = (0, None)    # moves played and target, last drawn
    while True:
        reply: Move | None = opponent.update(game, ai_side, ai_depth)
        if reply:
            game.play(*reply)
            changed = True
            opponent.update(game, ai_side, ai_depth)    # it is no longer the computer's turn
        if position != (len(game.history), game.target):
            position = (len(game.history), game.target)
            # follow play to the board that must be used next
            if cursor is not None and game.target is not None and cursor[0] != game.target:
                cursor = game.target, 4
        if changed:             # show the move before any solving starts
            draw(screen, game, blind, dark, hints)
            pygame.display.flip()
        new: bool = solver.update(game)
        if new or changed:
            remember(game)
        unsaved = unsaved or new
        if saving and unsaved and time.monotonic() >= save_at:
            count: int = known_count()
            if count != saved_count and save_evaluations():
                saved_count = count
            unsaved, save_at = False, time.monotonic() + SAVE_SECONDS
        if new:
            draw(screen, game, blind, dark, hints)
            pygame.display.flip()
        # sleep until something happens, but keep checking on a running search
        busy: bool = bool(solver.job or opponent.job)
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
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1 and entry is None:
            pressed: int | None = button_click(event.pos)
            if pressed is not None:     # a button does what its key does
                event = pygame.event.Event(pygame.KEYDOWN, key=pressed, mod=0, unicode="")
        if event.type == pygame.QUIT:
            break
        if entry is not None:       # the box takes all the input while it is open
            if event.type == pygame.KEYDOWN:
                loaded = type_entry(event)
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            cursor = None
            keep: int | None = history_click(event.pos)
            if keep is not None:
                go_back(game, keep)
                if ai_turn(game, ai_side):      # so the computer does not move at once
                    ai_side = None
            elif can_turn(game) and turn_button().collidepoint(event.pos):
                game = turn(game)
            elif not computers_turn:
                click(game, event.pos)
        elif event.type == pygame.MOUSEWHEEL:     # scroll the move history
            history_back += event.y
        elif event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                break
            if event.key == pygame.K_z and event.mod & (pygame.KMOD_CTRL | pygame.KMOD_META):
                if ai_side == BOTH:     # or it would just play the move again
                    ai_side = None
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
                    game = turn(game)
                    cursor = None
            elif event.key in (pygame.K_PAGEUP, pygame.K_PAGEDOWN):
                history_back += 1 if event.key == pygame.K_PAGEUP else -1
            elif event.key == pygame.K_SPACE:
                if not game.over and not computers_turn:
                    game.play(*pick_move(game))
            elif event.key == pygame.K_r:
                auto: bool = game.auto_draw     # restarting keeps the setting
                game = Game()
                game.auto_draw = auto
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
                entry = ""
            elif event.key == pygame.K_v and event.mod & (pygame.KMOD_CTRL | pygame.KMOD_META):
                loaded = load_position(clipboard())
            elif event.key == pygame.K_F11:
                fullscreen = not fullscreen
                if fullscreen:  # (0, 0) means the screen's own resolution
                    screen = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
                else:
                    screen = pygame.display.set_mode((WIDTH, HEIGHT), pygame.RESIZABLE)
        if loaded:
            loaded.auto_draw = game.auto_draw
            game, ai_side = loaded, None    # so the computer does not move at once
    solver.close()
    opponent.close()
    if saving and save_evaluations() and REPOSITORY:
        upload_evaluations()
    pygame.quit()


if __name__ == "__main__":
    main()
