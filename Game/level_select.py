import sys

import pygame

from game.levels import get_levels


def _draw_menu(screen, levels, selected, fonts):
    title_font, item_font, hint_font = fonts
    screen.fill((240, 240, 240))

    title = title_font.render('Pico Park - Select Level', True, (40, 40, 40))
    screen.blit(title, title.get_rect(center=(screen.get_width() // 2, 100)))

    for index, level in enumerate(levels):
        name = level.get("name", "")
        label = f"Level {index} - {name}" if name else f"Level {index}"
        color = (30, 30, 30) if index == selected else (90, 90, 90)
        text = item_font.render(label, True, color)
        rect = text.get_rect(center=(screen.get_width() // 2, 210 + index * 52))
        if index == selected:
            pygame.draw.rect(screen, (255, 224, 178), rect.inflate(50, 14), border_radius=10)
        screen.blit(text, rect)

    hint = hint_font.render('Up/Down: select    Enter/Space: start    Esc: quit', True, (90, 90, 90))
    screen.blit(hint, hint.get_rect(center=(screen.get_width() // 2, screen.get_height() - 60)))


def select_level():
    pygame.init()
    pygame.display.set_caption('Pico Park')
    screen = pygame.display.set_mode((1200, 800))
    clock = pygame.time.Clock()

    levels = get_levels()
    selected = 0
    fonts = (
        pygame.font.SysFont(None, 52),
        pygame.font.SysFont(None, 34),
        pygame.font.SysFont(None, 24),
    )

    while True:
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                pygame.quit()
                sys.exit()
            if event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE:
                    pygame.quit()
                    sys.exit()
                if event.key in (pygame.K_UP, pygame.K_w):
                    selected = (selected - 1) % len(levels)
                elif event.key in (pygame.K_DOWN, pygame.K_s):
                    selected = (selected + 1) % len(levels)
                elif event.key in (pygame.K_RETURN, pygame.K_SPACE):
                    return selected

        _draw_menu(screen, levels, selected, fonts)
        pygame.display.flip()
        clock.tick(60)
