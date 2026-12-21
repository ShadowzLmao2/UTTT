import pygame
from game import Game

CELL, GAP, MARGIN, TOP = 62, 14, 24, 70
BOARD = CELL * 3
SIZE = BOARD * 3 + GAP * 2 + MARGIN * 2
PAPER, INK, FAINT = (250, 247, 242), (55, 58, 72), (200, 194, 186)
# (X colour, O colour, highlight). The second set is safe for common colour blindness.
NORMAL = ((224, 108, 117), (56, 142, 142), (222, 238, 226))
COLOR_BLIND = ((213, 94, 0), (0, 90, 170), (255, 240, 170))


def board_rect(board):
    row, col = divmod(board, 3)
    return pygame.Rect(MARGIN + col * (BOARD + GAP), TOP + row * (BOARD + GAP), BOARD, BOARD)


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
        pygame.draw.circle(screen, colors[1], r.center, r.w // 2 + 2, width)


def draw(screen, font, game, blind=False):
    colors = COLOR_BLIND if blind else NORMAL
    screen.fill(PAPER)
    for board in range(9):
        area = board_rect(board)
        closed = game.closed >> board & 1
        if not game.over and not closed and game.target in (None, board):
            pygame.draw.rect(screen, colors[2], area.inflate(8, 8), border_radius=10)
            if blind:  # an outline, so the highlight does not rely on colour
                pygame.draw.rect(screen, INK, area.inflate(8, 8), 3, border_radius=10)
        for i in (1, 2):
            pygame.draw.line(screen, FAINT, (area.x + i * CELL, area.y + 6), (area.x + i * CELL, area.bottom - 6), 2)
            pygame.draw.line(screen, FAINT, (area.x + 6, area.y + i * CELL), (area.right - 6, area.y + i * CELL), 2)
        for cell in range(9):
            for p in (0, 1):
                if game.marks[p][board] >> cell & 1:
                    draw_mark(screen, colors, p, cell_rect(board, cell), 5)
        for p in (0, 1):
            if game.won[p] >> board & 1:
                veil = pygame.Surface(area.size, pygame.SRCALPHA)
                veil.fill((*PAPER, 205))
                screen.blit(veil, area)
                draw_mark(screen, colors, p, area, 12)

    if game.winner is not None:
        text, color = f"{'XO'[game.winner]} wins", colors[game.winner]
    elif game.over:
        text, color = "Draw", INK
    else:
        where = "any highlighted board" if game.target is None else "the highlighted board"
        text, color = f"{'XO'[game.player]} to play in {where}", colors[game.player]
    label = font.render(text, True, color)
    screen.blit(label, label.get_rect(center=(SIZE // 2, TOP // 2 - 4)))
    hint = pygame.font.Font(None, 26).render("U: undo   R: restart   C: color blind   Esc: quit", True, INK)
    screen.blit(hint, hint.get_rect(center=(SIZE // 2, SIZE + TOP - MARGIN - 4)))


def click(game, pos):
    for board in range(9):
        if board_rect(board).collidepoint(pos):
            for cell in range(9):
                if cell_rect(board, cell).collidepoint(pos):
                    game.play(board, cell)


def main():
    pygame.init()
    screen = pygame.display.set_mode((SIZE, SIZE + TOP))
    pygame.display.set_caption("Ultimate Tic-Tac-Toe")
    font = pygame.font.Font(None, 34)
    clock = pygame.time.Clock()
    game = Game()
    running = True
    blind = False
    while running:
        for event in pygame.event.get():
            if event.type == pygame.QUIT or (event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE):
                running = False
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                click(game, event.pos)
            elif event.type == pygame.KEYDOWN and event.key == pygame.K_u:
                game.undo()
            elif event.type == pygame.KEYDOWN and event.key == pygame.K_r:
                game = Game()
            elif event.type == pygame.KEYDOWN and event.key == pygame.K_c:
                blind = not blind
        draw(screen, font, game, blind)
        pygame.display.flip()
        clock.tick(30)
    pygame.quit()


if __name__ == "__main__":
    main()
