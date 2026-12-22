import sys
sys.dont_write_bytecode = True  # no __pycache__ folders
import copy
import multiprocessing
from functools import lru_cache

import pygame
from game import Game
from solve_game import HINT_SECONDS, MAX_EMPTIES, playable_empties, position_key, solve

SIDE = 220  # width of the result panel
# room for the panel on both sides keeps the board in the middle of the window
WIDTH, HEIGHT = 634 + SIDE * 2, 704  # starting window size; everything scales from this
SMOOTH = 2  # the board is drawn this much larger, then shrunk, which smooths its edges
# (background, text, grid lines), by dark mode
THEMES = {False: ((254, 253, 251), (55, 58, 72), (200, 194, 186)),
          True: ((30, 32, 40), (232, 230, 225), (84, 88, 102))}
PAPER, INK, FAINT = THEMES[False]
# (X colour, O colour, highlight), by (colour blind mode, dark mode).
# The colour blind sets are safe for common colour blindness.
COLORS = {(False, False): ((224, 108, 117), (56, 142, 142), (222, 238, 226)),
          (True, False): ((213, 94, 0), (0, 90, 170), (255, 240, 170)),
          (False, True): ((236, 120, 128), (84, 184, 184), (46, 70, 62)),
          (True, True): ((236, 126, 38), (86, 170, 240), (84, 72, 24))}


def fit(width, height):
    """Size the layout for a window, keeping it centred."""
    global SCALE, CELL, GAP, BOARD, LEFT, TOP
    SCALE = min(width / WIDTH, height / HEIGHT)
    CELL, GAP = px(62), px(14)     # never 0, even in a tiny window
    BOARD = CELL * 3
    LEFT = (width - BOARD * 3 - GAP * 2) // 2
    TOP = (height - BOARD * 3 - GAP * 2 - px(55)) // 2 + px(55)  # 55 is the title


def px(size):
    return max(1, round(size * SCALE))


@lru_cache(maxsize=32)
def get_font(size):
    # pygame's built-in font spaces letters unevenly, so use one from the computer.
    # These run larger than the built-in font at the same size, hence the 0.75.
    return pygame.font.SysFont("segoeui,helveticaneue,arial,dejavusans", round(size * 0.75))


def board_rect(board):
    row, col = divmod(board, 3)
    return pygame.Rect(LEFT + col * (BOARD + GAP), TOP + row * (BOARD + GAP), BOARD, BOARD)


def cell_rect(board, cell):
    row, col = divmod(cell, 3)
    b = board_rect(board)
    return pygame.Rect(b.x + col * CELL, b.y + row * CELL, CELL, CELL)


def draw_mark(screen, colors, player, rect, width):
    r = rect.inflate(-rect.w * 0.4, -rect.h * 0.4)
    if player == 0:
        pygame.draw.line(screen, colors[0], r.topleft, r.bottomright, width)
        pygame.draw.line(screen, colors[0], r.topright, r.bottomleft, width)
    else:
        pygame.draw.circle(screen, colors[1], r.center, r.w // 2 + px(2), width)


def draw_boards(screen, game, colors, blind, move):
    """Draw the nine boards, and outline `move` if there is one."""
    screen.fill(PAPER)
    for board in range(9):
        area = board_rect(board)
        closed = game.closed >> board & 1
        if not game.over and not closed and game.target in (None, board):
            pygame.draw.rect(screen, colors[2], area.inflate(px(8), px(8)), border_radius=px(10))
            if blind:  # an outline, so the highlight does not rely on colour
                pygame.draw.rect(screen, INK, area.inflate(px(8), px(8)), px(3), border_radius=px(10))
        for i in (1, 2):
            pygame.draw.line(screen, FAINT, (area.x + i * CELL, area.y + px(6)), (area.x + i * CELL, area.bottom - px(6)), px(2))
            pygame.draw.line(screen, FAINT, (area.x + px(6), area.y + i * CELL), (area.right - px(6), area.y + i * CELL), px(2))
        for cell in range(9):
            for p in (0, 1):
                if game.marks[p][board] >> cell & 1:
                    draw_mark(screen, colors, p, cell_rect(board, cell), px(5))
        for p in (0, 1):
            if game.won[p] >> board & 1:
                veil = pygame.Surface(area.size, pygame.SRCALPHA)
                veil.fill((*PAPER, 205))
                screen.blit(veil, area)
                draw_mark(screen, colors, p, area, px(12))

    if move:
        square = cell_rect(*move).inflate(-px(8), -px(8))
        pygame.draw.rect(screen, INK, square, px(3), border_radius=px(8))


def draw(screen, game, blind=False, dark=False, hints=True):
    global PAPER, INK, FAINT, SCALE, CELL, GAP, BOARD, LEFT, TOP
    PAPER, INK, FAINT = THEMES[dark]
    colors = COLORS[blind, dark]
    answer = solved.get(position_key(game))  # None until solved, or if it cannot be

    # the boards go on a larger canvas with the same layout, then are shrunk to fit
    width, height = screen.get_size()
    fit(width, height)
    canvas = pygame.Surface((width * SMOOTH, height * SMOOTH), 0, 32)
    SCALE, CELL, GAP, BOARD, LEFT, TOP = (v * SMOOTH for v in (SCALE, CELL, GAP, BOARD, LEFT, TOP))
    draw_boards(canvas, game, colors, blind, answer[1] if hints and answer else None)
    screen.blit(pygame.transform.smoothscale(canvas, (width, height)), (0, 0))
    fit(width, height)      # back to window sizes, for the text and for clicks

    if game.winner is not None:
        text, color = f"{'XO'[game.winner]} wins", colors[game.winner]
    elif game.over:
        text, color = "Draw", INK
    else:
        where = "any highlighted board" if game.target is None else "the highlighted board"
        text, color = f"{'XO'[game.player]} to play in {where}", colors[game.player]
    if answer:  # say how the game ends with perfect play
        text += {1: " (winning)", 0: " (draw)", -1: " (losing)"}[answer[0]]
    middle = LEFT + (BOARD * 3 + GAP * 2) // 2  # centre of the big board
    label = get_font(px(34)).render(text, True, color)
    screen.blit(label, label.get_rect(center=(middle, TOP - px(39))))
    draw_panel(screen, game, colors, hints)


def outcome(game):
    """Return (winner, lines) for the side panel. winner is 0 for X, 1 for O,
    -1 for a draw, or None if not known, in which case lines say why."""
    if game.over:
        return (-1 if game.winner is None else game.winner), []
    key = position_key(game)
    if key not in solved:
        return None, ["Thinking..."]
    if solved[key] is None:
        empties = playable_empties(game)
        if empties > MAX_EMPTIES:
            return None, ["Too early to solve", f"{empties} squares open,", f"needs {MAX_EMPTIES} or fewer"]
        return None, [f"No answer in {HINT_SECONDS} s"]
    result = solved[key][0]     # 1, 0 or -1 for the player to move
    if result == 0:
        return -1, []
    return (game.player if result == 1 else 1 - game.player), []


KEYS = (("Ctrl+Z", "Undo"), ("R", "Restart"), ("T", "Top left"),
        ("C", "Color blind mode"), ("D", "Dark mode"), ("H", "Hints"),
        ("F", "Fullscreen"), ("Esc", "Quit"))


def draw_panel(screen, game, colors, hints):
    x = LEFT + BOARD * 3 + GAP * 2 + px(24)
    screen.blit(get_font(px(30)).render("Result", True, INK), (x, TOP))
    winner, lines = outcome(game)
    if winner is not None:      # a box in the winner's colour, or dark for a draw
        box = pygame.Rect(x, TOP + px(40), px(SIDE - 44), px(64))
        pygame.draw.rect(screen, INK if winner == -1 else colors[winner], box, border_radius=px(10))
        text = "Draw" if winner == -1 else f"{'XO'[winner]} wins"
        label = get_font(px(36)).render(text, True, PAPER)
        screen.blit(label, label.get_rect(center=box.center))
        lines = [] if game.over else ["with perfect play"]
    top = TOP + px(116 if winner is not None else 40)
    for i, line in enumerate(lines):
        screen.blit(get_font(px(24)).render(line, True, INK), (x, top + px(i * 28)))

    # the keys, listed so the last one lines up with the bottom of the board
    top = TOP + BOARD * 3 + GAP * 2 - px(28 * (len(KEYS) + 1))
    screen.blit(get_font(px(30)).render("Controls", True, INK), (x, top))
    for i, (key, action) in enumerate(KEYS, 1):
        if key == "H":
            action += ": on" if hints else ": off"
        screen.blit(get_font(px(22)).render(key, True, INK), (x, top + px(8 + i * 28)))
        screen.blit(get_font(px(22)).render(action, True, INK), (x + px(70), top + px(8 + i * 28)))


solved = {}  # position -> solver answer, so redraws are instant


class Solver:
    """Solves in a second process, so the window keeps responding."""

    def __init__(self):
        self.pool = multiprocessing.Pool(1)
        self.key = self.job = None  # the position being solved, and its pending answer

    def update(self, game):
        """Collect or start work for this position. True if there is a new answer."""
        key, new = position_key(game), False
        if self.job and self.key != key and not self.job.ready():
            self.close()            # the position has changed, so stop the old search
            self.pool, self.job = multiprocessing.Pool(1), None
        if self.job and self.job.ready():
            solved[self.key], self.job, new = self.job.get(), None, True
        if not self.job and key not in solved:
            if game.over or playable_empties(game) > MAX_EMPTIES:
                solved[key], new = None, True
            else:                   # send a copy, as the real game can change meanwhile
                self.key = key
                self.job = self.pool.apply_async(solve, (copy.deepcopy(game),))
                self.job.wait(0.05)  # most positions are done by now
                new = self.update(game) if self.job.ready() else new
        return new

    def close(self):
        self.pool.terminate()
        self.pool.join()


def symmetries():
    """The 8 ways to rotate and flip a 3x3 grid. Each lists where squares 0-8 go."""
    maps = []
    for transpose in (False, True):
        for flip_rows in (False, True):
            for flip_cols in (False, True):
                squares = []
                for square in range(9):
                    row, col = divmod(square, 3)
                    if transpose:
                        row, col = col, row
                    squares.append((2 - row if flip_rows else row) * 3 + (2 - col if flip_cols else col))
                maps.append(squares)
    return maps


SYMMETRIES = symmetries()


def unify(game):
    """Return this game turned and flipped so its marks sit as far top left as possible.
    Positions that are rotations or mirror images of each other all come out the same.
    X's marks are placed first, then O's, and the move history is turned to match."""
    moves, old = [], copy.deepcopy(game)
    while old.history:      # undo every move to find out what was played
        board, player = old.history[-1][0], 1 - old.player
        after = old.marks[player][board]
        old.undo()
        moves.append((board, (after ^ old.marks[player][board]).bit_length() - 1))
    moves.reverse()

    def replay(squares):
        new = Game()
        for board, cell in moves:
            new.play(squares[board], squares[cell])
        return new

    def rank(new):          # lower means further top left, in reading order
        marks = [[(board, cell) for board in range(9) for cell in range(9)
                  if new.marks[player][board] >> cell & 1] for player in (0, 1)]
        return marks, -1 if new.target is None else new.target

    return min(map(replay, SYMMETRIES), key=rank)


def square_at(pos):
    """Return (board, cell) under the mouse, or None if it is not on a square."""
    col, x = divmod(pos[0] - LEFT, BOARD + GAP)
    row, y = divmod(pos[1] - TOP, BOARD + GAP)
    if not (0 <= col < 3 and 0 <= row < 3 and x < BOARD and y < BOARD):
        return None
    return row * 3 + col, y // CELL * 3 + x // CELL


def click(game, pos):
    square = square_at(pos)
    if square:
        game.play(*square)


def main():
    if sys.platform == "win32":  # stop Windows display scaling from blurring the window
        import ctypes
        try:    # handles screens with different scaling (Windows 8.1 and later)
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            ctypes.windll.user32.SetProcessDPIAware()
    pygame.init()
    screen = pygame.display.set_mode((WIDTH, HEIGHT), pygame.RESIZABLE)
    fullscreen = False
    pygame.display.set_caption("Ultimate Tic-Tac-Toe")
    game = Game()
    blind = dark = False
    hints = True
    solver = Solver()
    changed = True
    while True:
        if changed:             # show the move before any solving starts
            draw(screen, game, blind, dark, hints)
            pygame.display.flip()
        if solver.update(game):
            draw(screen, game, blind, dark, hints)
            pygame.display.flip()
        # sleep until something happens, but keep checking on a running search
        event = pygame.event.wait(50) if solver.job else pygame.event.wait()
        changed = event.type != pygame.NOEVENT
        if event.type == pygame.QUIT:
            break
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            click(game, event.pos)
        elif event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                break
            if event.key == pygame.K_z and event.mod & (pygame.KMOD_CTRL | pygame.KMOD_META):
                game.undo()
            elif event.key == pygame.K_r:
                game = Game()
            elif event.key == pygame.K_t:
                game = unify(game)
            elif event.key == pygame.K_c:
                blind = not blind
            elif event.key == pygame.K_d:
                dark = not dark
            elif event.key == pygame.K_h:
                hints = not hints
            elif event.key in (pygame.K_f, pygame.K_F11):
                fullscreen = not fullscreen
                if fullscreen:  # (0, 0) means the screen's own resolution
                    screen = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
                else:
                    screen = pygame.display.set_mode((WIDTH, HEIGHT), pygame.RESIZABLE)
    solver.close()
    pygame.quit()


if __name__ == "__main__":
    main()
