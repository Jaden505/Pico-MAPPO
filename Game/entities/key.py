from game.utils import load_sprite
from game.entities.headless_rect import Rect

class Key:
    def __init__(self, position):
        self.position = position
        width, height = 65, 80
        
        # Loaded lazily so headless training and level cloning never require pygame surfaces.
        self._sprite_size = (width, height)
        self.sprite = None
        
        self.rect = Rect(position[0], position[1], width, height)
        self.holder = None  # To track which player holds the key
        self.used = False

    def _ensure_sprite(self):
        if self.sprite is None:
            self.sprite = load_sprite('key.png', dimensions=self._sprite_size)

    def draw(self, screen, offset, dt):
        if self.used:
            return
        self._ensure_sprite()
        
        if self.holder:
            # If a player holds the key, slowly move it to their position above their head
            holder_x = self.holder.x + (self.holder.width - self.rect.width) // 2
            holder_y = self.holder.y - self.rect.height
            move_x = holder_x - self.rect.x
            move_y = holder_y - self.rect.y
            self.rect.x += move_x * dt  # Smoothly move towards the holder's position
            self.rect.y += move_y * dt
            screen.blit(self.sprite, (self.rect.x - offset[0], self.rect.y - offset[1]))
        else:
            screen.blit(self.sprite, (self.rect.x - offset[0], self.rect.y - offset[1]))

    def collect(self, player):
        self.holder = player
        player.has_key = True
        
    @property
    def positionxy(self):
        return [self.rect.x, self.rect.y]