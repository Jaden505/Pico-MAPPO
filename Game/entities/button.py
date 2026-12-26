from game.utils import load_sprite
from game.entities.headless_rect import Rect

class Button:
    def __init__(self, position, static_obstacle, mode='appear', appear_height=100):
        self.is_pressed = False
        self.static_obstacle = static_obstacle
        self.mode = mode
        self.appear_height = appear_height
        
        left, bottom = position
        width, height = 50, 50
        
        bottom += 20 # Adjust button position slightly in the ground
        
        # Loaded lazily so headless training and level cloning never require pygame surfaces.
        self._sprite_size = (width, height)
        self.button = None
        self.button_pressed = None
        self.rect = Rect(left, bottom - height, width, height)

    def _ensure_sprites(self):
        if self.button is None:
            self.button = load_sprite('button.png', self._sprite_size)
            self.button_pressed = load_sprite('button_pressed.png', self._sprite_size)

    def draw(self, screen, offset):
        self._ensure_sprites()
        if self.is_pressed:
            screen.blit(self.button_pressed, (self.rect.x - offset[0], self.rect.y - offset[1]))
        else:
            screen.blit(self.button, (self.rect.x - offset[0], self.rect.y - offset[1]))

    def toggle(self):
        self.is_pressed = True
        if self.mode == 'disappear':
            self.static_obstacle.height = 0
        elif self.mode == 'appear':
            self.static_obstacle.height = self.appear_height
            
    @property
    def positionxy(self):
        return [self.rect.x, self.rect.y]