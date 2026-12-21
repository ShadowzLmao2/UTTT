import sys
sys.dont_write_bytecode = True  # no __pycache__ folders
from functools import lru_cache

import pygame
from game import Game
from solve_game import HINT_SECONDS, MAX_EMPTIES, playable_empties, position_key, solve

SIDE = 220  # width of the suggested move panel
WIDTH, HEIGHT = 634 + SIDE, 704  # starting window size; everything scales from this
PAPER, INK, FAINT = (250, 247, 242), (55, 58, 72), (200, 194, 186)
# (X colour, O colour, highlight). The second set is safe for common colour blindness.
NORMAL = ((224, 108, 117), (56, 142, 142), (222, 238, 226))
COLOR_BLIND = ((213, 94, 0), (0, 90, 170), (255, 240, 170))


def fit(width, height):
    """Size the layout for a window, keeping it centred."""
    global SCALE, CELL, GAP, BOARD, LEFT, TOP
    SCALE = min(width / WIDTH, height / HEIGHT)
    CELL, GAP = int(62 * SCALE), int(14 * SCALE)
    BOARD = CELL * 3
    LEFT = (width - px(SIDE) - BOARD * 3 - GAP * 2) // 2
    TOP = (height - int(HEIGHT * SCALE)) // 2 + px(70)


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


def draw(screen, game, blind=False):
    fit(*screen.get_size())
    colors = COLOR_BLIND if blind else NORMAL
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

    if game.winner is not None:
        text, color = f"{'XO'[game.winner]} wins", colors[game.winner]
    elif game.over:
        text, color = "Draw", INK
    else:
        where = "any highlighted board" if game.target is None else "the highlighted board"
        text, color = f"{'XO'[game.player]} to play in {where}", colors[game.player]
    answer = solved.get(position_key(game))  # None until solved, or if it cannot be
    if answer:  # outline the best square and say how the game ends with perfect play
        result, move = answer
        pygame.draw.rect(screen, INK, cell_rect(*move).inflate(-px(8), -px(8)), px(3), border_radius=px(8))
        text += {1: " (winning)", 0: " (draw)", -1: " (losing)"}[result]
    middle = LEFT + (BOARD * 3 + GAP * 2) // 2  # centre of the big board
    label = get_font(px(34)).render(text, True, color)
    screen.blit(label, label.get_rect(center=(middle, TOP - px(39))))
    hint = get_font(px(24)).render("Ctrl+Z: Undo   R: Restart   C: Color Blind Mode   F: Fullscreen   Esc: Quit", True, INK)
    screen.blit(hint, hint.get_rect(center=(middle, TOP + BOARD * 3 + GAP * 2 + px(24))))
    draw_panel(screen, game)


def suggestion(game):
    """The lines of text for the side panel."""
    if game.over:
        return ["Game over"]
    key = position_key(game)
    if key not in solved:
        return ["Thinking..."]
    if solved[key] is None:
        empties = playable_empties(game)
        if empties > MAX_EMPTIES:
            return ["Too early to solve", f"{empties} squares open,", f"needs {MAX_EMPTIES} or fewer"]
        return [f"No answer in {HINT_SECONDS} s"]
    result, (board, cell) = solved[key]
    player = "XO"[game.player]
    outcome = {1: f"{player} can force a win", 0: "Leads to a draw", -1: f"{player} loses any move"}[result]
    return [f"Board: {PLACES[board]}", f"Square: {PLACES[cell]}", outcome]


def draw_panel(screen, game):
    x = LEFT + BOARD * 3 + GAP * 2 + px(24)
    screen.blit(get_font(px(30)).render("Suggested move", True, INK), (x, TOP))
    for i, line in enumerate(suggestion(game)):
        screen.blit(get_font(px(24)).render(line, True, INK), (x, TOP + px(40 + i * 28)))


solved = {}  # position -> solver answer, so redraws are instant
PLACES = ("top left", "top middle", "top right", "middle left", "center",
          "middle right", "bottom left", "bottom middle", "bottom right")


def best_move(game):
    key = position_key(game)
    if key not in solved:
        solved[key] = solve(game)
    return solved[key]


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
        ctypes.windll.user32.SetProcessDPIAware()
    pygame.init()
    screen = pygame.display.set_mode((WIDTH, HEIGHT), pygame.RESIZABLE)
    fullscreen = False
    pygame.display.set_caption("Ultimate Tic-Tac-Toe")
    game = Game()
    blind = False
    while True:
        draw(screen, game, blind)
        pygame.display.flip()
        if position_key(game) not in solved:  # the move is on screen before solving starts
            best_move(game)
            draw(screen, game, blind)
            pygame.display.flip()
        event = pygame.event.wait()  # sleep until something happens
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
            elif event.key == pygame.K_c:
                blind = not blind
            elif event.key in (pygame.K_f, pygame.K_F11):
                fullscreen = not fullscreen
                if fullscreen:  # (0, 0) means the screen's own resolution
                    screen = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
                else:
                    screen = pygame.display.set_mode((WIDTH, HEIGHT), pygame.RESIZABLE)
    pygame.quit()


if __name__ == "__main__":
    main()
