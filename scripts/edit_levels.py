import json
import sys
from pathlib import Path

import pygame

LEVEL_DIR = Path(__file__).resolve().parents[1] / "game" / "level_data"

WINDOW_WIDTH, WINDOW_HEIGHT = 1200, 800
SIDEBAR_WIDTH = 240
CANVAS_RECT = pygame.Rect(SIDEBAR_WIDTH, 0, WINDOW_WIDTH - SIDEBAR_WIDTH, WINDOW_HEIGHT)
SCROLLBAR_RECT = pygame.Rect(SIDEBAR_WIDTH, WINDOW_HEIGHT - 20, WINDOW_WIDTH - SIDEBAR_WIDTH, 20)

DOOR_WIDTH, DOOR_HEIGHT = 130, 130
KEY_WIDTH, KEY_HEIGHT = 65, 80
BUTTON_WIDTH, BUTTON_HEIGHT = 50, 50
BUTTON_Y_OFFSET = 30
SNAP = 10
MAX_BUTTONS_PER_LEVEL = 4

LIST_KEYS = {
    "obstacle": "static_obstacles",
    "coin": "coins",
    "button": "buttons",
}

PALETTE = [
    ("obstacle", "Obstacle", (245, 141, 86)),
    ("coin", "Coin", (255, 223, 0)),
    ("key", "Key", (212, 175, 55)),
    ("door", "Door", (95, 160, 110)),
    ("button", "Button", (130, 130, 220)),
]

GHOST_SIZES = {
    "obstacle": (100, 50),
    "coin": (30, 30),
    "key": (KEY_WIDTH, KEY_HEIGHT),
    "door": (DOOR_WIDTH, DOOR_HEIGHT),
    "button": (BUTTON_WIDTH, BUTTON_HEIGHT),
}

SIDEBAR_BG = (36, 40, 48)
CANVAS_BG = (240, 240, 240)
GRID_COLOR = (225, 225, 225)
BUTTON_COLOR = (70, 78, 96)
ACTIVE_COLOR = (70, 130, 180)
SELECTED_COLOR = (0, 170, 255)
TEXT_COLOR = (245, 245, 245)
MUTED_TEXT = (170, 176, 190)
STATUS_COLOR = (255, 220, 120)


def load_levels():
    levels = []
    for path in sorted(LEVEL_DIR.glob("level_*.json")):
        with open(path, encoding="utf-8") as file:
            data = json.load(file)
        levels.append({"path": path, "data": data})
    levels.sort(key=lambda entry: entry["data"].get("level_idx", 0))
    return levels


def save_level(entry):
    entry["path"].write_text(json.dumps(entry["data"], indent=2) + "\n", encoding="utf-8")


def snap(value):
    return int(round(value / SNAP) * SNAP)


def item_rect(item):
    data = item["data"]
    kind = item["kind"]
    if kind in ("obstacle", "coin"):
        return pygame.Rect(
            int(data["x"]),
            int(data["y"]),
            max(1, int(data["width"])),
            max(1, int(data["height"])),
        )
    if kind == "door":
        return pygame.Rect(int(data["x"]), int(data["y"]) - DOOR_HEIGHT, DOOR_WIDTH, DOOR_HEIGHT)
    if kind == "key":
        return pygame.Rect(int(data["x"]), int(data["y"]), KEY_WIDTH, KEY_HEIGHT)
    if kind == "button":
        return pygame.Rect(
            int(data["x"]),
            int(data["y"]) - BUTTON_Y_OFFSET,
            BUTTON_WIDTH,
            BUTTON_HEIGHT,
        )
    return pygame.Rect(0, 0, 0, 0)


class LevelEditor:
    def __init__(self, level_index=0):
        pygame.init()
        pygame.display.set_caption("Pico Park - Level Editor")
        self.screen = pygame.display.set_mode((WINDOW_WIDTH, WINDOW_HEIGHT))
        self.clock = pygame.time.Clock()
        self.fonts = {
            "big": pygame.font.SysFont(None, 28),
            "normal": pygame.font.SysFont(None, 19),
            "small": pygame.font.SysFont(None, 15),
        }

        self.entries = load_levels()
        if not self.entries:
            raise SystemExit("No level JSON files found in game/level_data.")
        self.level_pos = max(0, min(level_index, len(self.entries) - 1))
        self.palette_rects = self._build_palette_rects()

        self.camera_x = 0.0
        self.selected = None
        self.awaiting_target = None
        self.drag = None
        self.palette_drag = None
        self.scrollbar_dragging = False
        self.pan_drag = None
        self.clickables = []
        self.scrollbar_track = pygame.Rect(
            CANVAS_RECT.left + 8,
            WINDOW_HEIGHT - 16,
            CANVAS_RECT.width - 16,
            8,
        )
        self.status = "Drag objects from the palette into the level."
        self.running = True

    @property
    def entry(self):
        return self.entries[self.level_pos]

    @property
    def data(self):
        return self.entry["data"]

    def _build_palette_rects(self):
        rects = {}
        y = 140
        for kind, _, _ in PALETTE:
            rects[kind] = pygame.Rect(14, y, SIDEBAR_WIDTH - 28, 42)
            y += 48
        return rects

    def save_current(self):
        if any(button.get("target") is None for button in self.data.get("buttons", [])):
            return False
        save_level(self.entry)
        return True

    def set_status(self, text):
        self.status = text

    def selected_item(self):
        if self.selected is None:
            return None
        kind, index = self.selected
        if kind in LIST_KEYS:
            items = self.data.setdefault(LIST_KEYS[kind], [])
            if index is None or not 0 <= index < len(items):
                return None
            return {"kind": kind, "index": index, "data": items[index]}
        if kind == "key":
            key = self.data.get("key")
            return {"kind": "key", "index": None, "data": key} if key else None
        if kind == "door":
            door = self.data.get("door")
            return {"kind": "door", "index": None, "data": door} if door else None
        return None

    def get_items(self):
        items = []
        for index, obstacle in enumerate(self.data.get("static_obstacles", [])):
            items.append({"kind": "obstacle", "index": index, "data": obstacle})
        for index, coin in enumerate(self.data.get("coins", [])):
            items.append({"kind": "coin", "index": index, "data": coin})
        if self.data.get("door"):
            items.append({"kind": "door", "index": None, "data": self.data["door"]})
        if self.data.get("key"):
            items.append({"kind": "key", "index": None, "data": self.data["key"]})
        for index, button in enumerate(self.data.get("buttons", [])):
            items.append({"kind": "button", "index": index, "data": button})
        return items

    def world_pos(self, screen_pos):
        return screen_pos[0] - SIDEBAR_WIDTH + self.camera_x, screen_pos[1]

    def to_screen_rect(self, world_rect):
        return pygame.Rect(
            int(world_rect.x - self.camera_x + SIDEBAR_WIDTH),
            int(world_rect.y),
            world_rect.width,
            world_rect.height,
        )

    def max_camera_x(self):
        right = max([item_rect(item).right for item in self.get_items()] + [1600])
        return max(0, right + 300 - CANVAS_RECT.width)

    def clamp_camera(self):
        self.camera_x = max(0.0, min(self.camera_x, self.max_camera_x()))

    def handle_rect(self, item):
        rect = self.to_screen_rect(item_rect(item))
        return pygame.Rect(rect.right - 6, rect.bottom - 6, 12, 12)

    def hit_item(self, screen_pos):
        if not CANVAS_RECT.collidepoint(screen_pos) or SCROLLBAR_RECT.collidepoint(screen_pos):
            return None
        world_x, world_y = self.world_pos(screen_pos)
        for item in reversed(self.get_items()):
            if item_rect(item).collidepoint(world_x, world_y):
                return item
        return None

    def hit_obstacle(self, screen_pos):
        world_x, world_y = self.world_pos(screen_pos)
        for item in reversed(self.get_items()):
            if item["kind"] == "obstacle" and item_rect(item).collidepoint(world_x, world_y):
                return item
        return None

    def start_drag(self, item, mode, pos):
        world_x, world_y = self.world_pos(pos)
        self.drag = {
            "item": item,
            "mode": mode,
            "start_wx": world_x,
            "start_wy": world_y,
            "start_x": item["data"]["x"],
            "start_y": item["data"]["y"],
            "start_w": item["data"].get("width"),
            "start_h": item["data"].get("height"),
        }

    def cancel_drag(self):
        if self.drag is None:
            return
        data = self.drag["item"]["data"]
        data["x"] = self.drag["start_x"]
        data["y"] = self.drag["start_y"]
        if self.drag["mode"] == "resize":
            data["width"] = self.drag["start_w"]
            data["height"] = self.drag["start_h"]
        self.drag = None
        self.set_status("Drag cancelled.")

    def start_target_selection(self, button_index):
        buttons = self.data.get("buttons", [])
        if not 0 <= button_index < len(buttons):
            return
        self.selected = ("button", button_index)
        self.awaiting_target = button_index
        self.set_status("Click an obstacle to choose the button target (Esc to cancel).")

    def cancel_target_selection(self):
        if self.awaiting_target is None:
            return
        index = self.awaiting_target
        buttons = self.data.get("buttons", [])
        if 0 <= index < len(buttons) and buttons[index].get("target") is None:
            buttons.pop(index)
            self.selected = None
            self.set_status("Button placement cancelled.")
        else:
            self.set_status("Target selection cancelled.")
        self.awaiting_target = None

    def finish_target_selection(self, pos):
        obstacle = self.hit_obstacle(pos)
        if obstacle is None:
            self.set_status("Click directly on an obstacle (Esc to cancel).")
            return
        index = self.awaiting_target
        buttons = self.data.get("buttons", [])
        if index is not None and 0 <= index < len(buttons):
            buttons[index]["target"] = obstacle["index"]
            self.selected = ("button", index)
        self.awaiting_target = None
        self.save_current()
        self.set_status(f"Button target set to obstacle {obstacle['index']}.")

    def drop_palette(self, kind, world_x, world_y):
        world_x, world_y = snap(world_x), snap(world_y)
        if kind == "obstacle":
            obstacles = self.data.setdefault("static_obstacles", [])
            obstacles.append({"x": world_x, "y": world_y, "width": 100, "height": 50})
            self.selected = ("obstacle", len(obstacles) - 1)
            self.save_current()
            self.set_status("Obstacle added.")
        elif kind == "coin":
            coins = self.data.setdefault("coins", [])
            coins.append({"x": world_x, "y": world_y, "width": 30, "height": 30})
            self.selected = ("coin", len(coins) - 1)
            self.save_current()
            self.set_status("Coin added.")
        elif kind == "door":
            door = self.data.get("door")
            is_open = door.get("is_open", False) if door else False
            self.data["door"] = {"x": world_x, "y": world_y + DOOR_HEIGHT, "is_open": is_open}
            self.selected = ("door", None)
            self.save_current()
            self.set_status("Door placed.")
        elif kind == "key":
            self.data["key"] = {"x": world_x, "y": world_y}
            self.selected = ("key", None)
            self.save_current()
            self.set_status("Key placed.")
        elif kind == "button":
            obstacles = self.data.get("static_obstacles", [])
            if not obstacles:
                self.set_status("Add an obstacle first - buttons must control an obstacle.")
                return
            buttons = self.data.setdefault("buttons", [])
            if len(buttons) >= MAX_BUTTONS_PER_LEVEL:
                self.set_status(f"Maximum {MAX_BUTTONS_PER_LEVEL} buttons per level.")
                return
            buttons.append({
                "x": world_x,
                "y": world_y + BUTTON_Y_OFFSET,
                "target": None,
                "mode": "appear",
                "appear_height": 50,
            })
            index = len(buttons) - 1
            self.selected = ("button", index)
            self.awaiting_target = index
            self.set_status("Button added - click an obstacle to link it (Esc to cancel).")

    def delete_selected(self):
        item = self.selected_item()
        if item is None:
            return
        kind, index = item["kind"], item["index"]
        if kind == "door":
            self.set_status("Each level needs a door; move it instead.")
            return

        if kind == "key":
            self.data["key"] = None
            self.selected = None
            self.save_current()
            self.set_status("Key removed.")
            return

        items = self.data.setdefault(LIST_KEYS[kind], [])
        if kind == "obstacle":
            buttons = self.data.get("buttons", [])
            kept = []
            removed_buttons = 0
            for button in buttons:
                target = button.get("target")
                if target == index:
                    removed_buttons += 1
                    continue
                if isinstance(target, int) and target > index:
                    button["target"] = target - 1
                kept.append(button)
            self.data["buttons"] = kept
            message = "Obstacle removed"
            if removed_buttons:
                message += f" (+ {removed_buttons} linked button(s))"
        else:
            message = f"{kind.capitalize()} removed"
        items.pop(index)
        self.selected = None
        self.awaiting_target = None
        self.save_current()
        self.set_status(message + ".")

    def adjust_size(self, item_data, delta_width, delta_height):
        item_data["width"] = max(SNAP, item_data["width"] + delta_width)
        item_data["height"] = max(SNAP, item_data["height"] + delta_height)
        self.save_current()
        self.set_status(f"Size: {item_data['width']} x {item_data['height']}")

    def toggle_button_mode(self, button_data):
        mode = button_data.get("mode", "appear")
        button_data["mode"] = "disappear" if mode == "appear" else "appear"
        self.save_current()
        self.set_status(f"Button mode: {button_data['mode']}")

    def set_button_mode(self, button_data, mode):
        button_data["mode"] = mode
        self.save_current()
        self.set_status(f"Button mode: {mode}")

    def adjust_button_height(self, button_data, delta):
        button_data["appear_height"] = max(0, button_data.get("appear_height", 50) + delta)
        self.save_current()
        self.set_status(f"Appear height: {button_data['appear_height']}")

    def toggle_door(self, door_data):
        door_data["is_open"] = not door_data.get("is_open", False)
        self.save_current()
        self.set_status(f"Door open: {door_data['is_open']}")

    def switch_level(self, delta):
        self.cancel_target_selection()
        self.save_current()
        self.level_pos = (self.level_pos + delta) % len(self.entries)
        self.selected = None
        self.drag = None
        self.palette_drag = None
        self.camera_x = 0.0
        self.set_status(f"Editing level {self.data.get('level_idx')} - {self.data.get('name', '')}")

    def new_level(self):
        self.cancel_target_selection()
        self.save_current()
        next_idx = max((entry["data"].get("level_idx", 0) for entry in self.entries), default=-1) + 1
        data = {
            "level_idx": next_idx,
            "name": f"Level {next_idx}",
            "static_obstacles": [{"x": 0, "y": 700, "width": 2000, "height": 100}],
            "coins": [],
            "door": {"x": 1800, "y": 700, "is_open": False},
            "key": None,
            "buttons": [],
        }
        entry = {"path": LEVEL_DIR / f"level_{next_idx}.json", "data": data}
        save_level(entry)
        self.entries.append(entry)
        self.level_pos = len(self.entries) - 1
        self.selected = None
        self.camera_x = 0.0
        self.set_status(f"Created level {next_idx}.")

    def quit_editor(self):
        self.cancel_target_selection()
        self.save_current()
        self.running = False

    def update_scrollbar(self, mouse_x):
        max_camera = self.max_camera_x()
        if max_camera <= 0:
            self.camera_x = 0.0
            return
        track = self.scrollbar_track
        thumb = self.scrollbar_thumb_rect()
        usable = max(1, track.width - thumb.width)
        ratio = (mouse_x - track.x - thumb.width / 2) / usable
        self.camera_x = max(0.0, min(1.0, ratio)) * max_camera

    def scrollbar_thumb_rect(self):
        track = self.scrollbar_track
        max_camera = self.max_camera_x()
        if max_camera <= 0:
            return track.copy()
        total_world = CANVAS_RECT.width + max_camera
        thumb_width = max(40, int(track.width * CANVAS_RECT.width / total_world))
        thumb_x = track.x + int((track.width - thumb_width) * (self.camera_x / max_camera))
        return pygame.Rect(thumb_x, track.y, thumb_width, track.height)

    def on_mouse_down(self, pos, button):
        if button in (2, 3):
            self.pan_drag = {"start_x": pos[0], "camera": self.camera_x}
            return
        if button != 1:
            return

        if self.awaiting_target is not None:
            if CANVAS_RECT.collidepoint(pos) and not SCROLLBAR_RECT.collidepoint(pos):
                self.finish_target_selection(pos)
            return

        if SCROLLBAR_RECT.collidepoint(pos):
            self.scrollbar_dragging = True
            self.update_scrollbar(pos[0])
            return

        if pos[0] < SIDEBAR_WIDTH:
            for kind, rect in self.palette_rects.items():
                if rect.collidepoint(pos):
                    self.palette_drag = kind
                    return
            for clickable in reversed(self.clickables):
                if clickable["rect"].collidepoint(pos):
                    clickable["action"]()
                    return
            return

        selected = self.selected_item()
        if selected and selected["kind"] in ("obstacle", "coin"):
            if self.handle_rect(selected).collidepoint(pos):
                self.start_drag(selected, "resize", pos)
                return

        item = self.hit_item(pos)
        if item is not None:
            self.selected = (item["kind"], item["index"])
            self.start_drag(item, "move", pos)
            self.set_status(f"Selected {item['kind']} - drag to move, Backspace to delete.")
        else:
            self.selected = None
            self.set_status("Selection cleared.")

    def on_mouse_motion(self, pos, buttons):
        if self.pan_drag is not None:
            dx = pos[0] - self.pan_drag["start_x"]
            self.camera_x = self.pan_drag["camera"] - dx
            self.clamp_camera()
            return
        if self.scrollbar_dragging:
            self.update_scrollbar(pos[0])
            return
        if self.drag is None:
            return

        world_x, world_y = self.world_pos(pos)
        dx = snap(world_x - self.drag["start_wx"])
        dy = snap(world_y - self.drag["start_wy"])
        data = self.drag["item"]["data"]
        if self.drag["mode"] == "move":
            data["x"] = self.drag["start_x"] + dx
            data["y"] = self.drag["start_y"] + dy
        else:
            data["width"] = max(SNAP, self.drag["start_w"] + dx)
            data["height"] = max(SNAP, self.drag["start_h"] + dy)

    def on_mouse_up(self, pos, button):
        if button == 1 and self.palette_drag is not None:
            kind = self.palette_drag
            self.palette_drag = None
            if CANVAS_RECT.collidepoint(pos) and not SCROLLBAR_RECT.collidepoint(pos):
                world_x, world_y = self.world_pos(pos)
                self.drop_palette(kind, world_x, world_y)
            else:
                self.set_status("Drop cancelled.")
            return

        if button == 1 and self.drag is not None:
            self.drag = None
            self.save_current()
            self.set_status(f"Saved {self.entry['path'].name}")
            return

        if button == 1 and self.scrollbar_dragging:
            self.scrollbar_dragging = False
            return

        if button in (2, 3):
            self.pan_drag = None

    def on_mouse_wheel(self, event):
        amount = event.x if event.x else event.y
        self.camera_x -= amount * 80
        self.clamp_camera()

    def on_key_down(self, key):
        if key == pygame.K_ESCAPE:
            if self.palette_drag is not None:
                self.palette_drag = None
                self.set_status("Cancelled.")
            elif self.awaiting_target is not None:
                self.cancel_target_selection()
            elif self.drag is not None:
                self.cancel_drag()
            elif self.selected is not None:
                self.selected = None
                self.set_status("Selection cleared.")
            else:
                self.quit_editor()
        elif key in (pygame.K_BACKSPACE, pygame.K_DELETE):
            if self.awaiting_target is not None:
                self.cancel_target_selection()
            else:
                self.delete_selected()
        elif key == pygame.K_m:
            item = self.selected_item()
            if item and item["kind"] == "button":
                self.toggle_button_mode(item["data"])
            else:
                self.set_status("Select a button first.")
        elif key == pygame.K_t:
            item = self.selected_item()
            if item and item["kind"] == "button":
                self.start_target_selection(item["index"])
            else:
                self.set_status("Select a button first.")
        elif key in (pygame.K_PAGEUP, pygame.K_LEFTBRACKET):
            self.switch_level(-1)
        elif key in (pygame.K_PAGEDOWN, pygame.K_RIGHTBRACKET):
            self.switch_level(1)

    def update(self, dt):
        keys = pygame.key.get_pressed()
        speed = 700 * dt
        if keys[pygame.K_LEFT] or keys[pygame.K_a]:
            self.camera_x -= speed
        if keys[pygame.K_RIGHT] or keys[pygame.K_d]:
            self.camera_x += speed
        self.clamp_camera()

    def draw_text(self, text, font_name, color, pos):
        surface = self.fonts[font_name].render(text, True, color)
        self.screen.blit(surface, pos)

    def draw_wrapped_text(self, text, font_name, color, x, y, max_width, line_height=None):
        font = self.fonts[font_name]
        line_height = line_height or font.get_linesize()
        for paragraph in text.split("\n"):
            words = paragraph.split(" ")
            line = ""
            for word in words:
                candidate = f"{line} {word}".strip()
                if font.size(candidate)[0] <= max_width:
                    line = candidate
                else:
                    if line:
                        self.screen.blit(font.render(line, True, color), (x, y))
                        y += line_height
                    line = word
            if line:
                self.screen.blit(font.render(line, True, color), (x, y))
                y += line_height
        return y

    def click_button(self, rect, label, action, active=False):
        color = ACTIVE_COLOR if active else BUTTON_COLOR
        pygame.draw.rect(self.screen, color, rect, border_radius=5)
        pygame.draw.rect(self.screen, (18, 20, 24), rect, 1, border_radius=5)
        text = self.fonts["small"].render(label, True, TEXT_COLOR)
        self.screen.blit(text, text.get_rect(center=rect.center))
        self.clickables.append({"rect": rect.copy(), "action": action})

    def draw_canvas(self):
        self.screen.set_clip(CANVAS_RECT)
        self.screen.fill(CANVAS_BG)

        grid_start = int(self.camera_x // 100) * 100
        for world_x in range(grid_start, grid_start + CANVAS_RECT.width + 200, 100):
            sx = int(world_x - self.camera_x + SIDEBAR_WIDTH)
            pygame.draw.line(self.screen, GRID_COLOR, (sx, 0), (sx, WINDOW_HEIGHT))
        for sy in range(0, WINDOW_HEIGHT + 1, 100):
            pygame.draw.line(self.screen, GRID_COLOR, (SIDEBAR_WIDTH, sy), (WINDOW_WIDTH, sy))

        items = self.get_items()
        obstacle_rects = {
            item["index"]: item_rect(item) for item in items if item["kind"] == "obstacle"
        }

        for button in self.data.get("buttons", []):
            target = button.get("target")
            if isinstance(target, int) and target in obstacle_rects:
                button_rect = self.to_screen_rect(item_rect({"kind": "button", "data": button}))
                target_rect = self.to_screen_rect(obstacle_rects[target])
                pygame.draw.line(
                    self.screen,
                    (90, 130, 200),
                    button_rect.center,
                    target_rect.center,
                    2,
                )

        for item in items:
            rect = self.to_screen_rect(item_rect(item))
            kind = item["kind"]
            if kind == "obstacle":
                pygame.draw.rect(self.screen, (245, 141, 86), rect)
                pygame.draw.rect(self.screen, (160, 80, 40), rect, 2)
            elif kind == "coin":
                pygame.draw.ellipse(self.screen, (255, 223, 0), rect)
                pygame.draw.ellipse(self.screen, (180, 150, 0), rect, 2)
            elif kind == "door":
                is_open = item["data"].get("is_open", False)
                fill = (150, 205, 165) if is_open else (170, 110, 80)
                pygame.draw.rect(self.screen, fill, rect)
                pygame.draw.rect(self.screen, (60, 50, 40), rect, 2)
                label = "DOOR open" if is_open else "DOOR"
                text = self.fonts["small"].render(label, True, (25, 25, 25))
                self.screen.blit(text, text.get_rect(center=rect.center))
            elif kind == "key":
                pygame.draw.rect(self.screen, (212, 175, 55), rect)
                pygame.draw.rect(self.screen, (110, 85, 10), rect, 2)
                text = self.fonts["small"].render("KEY", True, (35, 30, 10))
                self.screen.blit(text, text.get_rect(center=rect.center))
            elif kind == "button":
                pygame.draw.rect(self.screen, (130, 130, 220), rect)
                pygame.draw.rect(self.screen, (50, 50, 120), rect, 2)
                text = self.fonts["small"].render("BTN", True, (15, 15, 30))
                self.screen.blit(text, text.get_rect(center=rect.center))

        selected = self.selected_item()
        if selected is not None:
            rect = self.to_screen_rect(item_rect(selected))
            pygame.draw.rect(self.screen, SELECTED_COLOR, rect.inflate(6, 6), 3)
            if selected["kind"] in ("obstacle", "coin"):
                handle = self.handle_rect(selected)
                pygame.draw.rect(self.screen, SELECTED_COLOR, handle, border_radius=2)

        if self.awaiting_target is not None:
            mouse_world = self.world_pos(pygame.mouse.get_pos())
            for item in items:
                if item["kind"] != "obstacle":
                    continue
                rect = self.to_screen_rect(item_rect(item))
                hovered = item_rect(item).collidepoint(mouse_world)
                color = (40, 190, 90) if hovered else (230, 170, 20)
                pygame.draw.rect(self.screen, color, rect, 3)

            banner = pygame.Rect(SIDEBAR_WIDTH + 12, 12, CANVAS_RECT.width - 24, 32)
            pygame.draw.rect(self.screen, (30, 34, 42), banner, border_radius=6)
            message = "Click an obstacle to link the button   (Esc to cancel)"
            text = self.fonts["normal"].render(message, True, (255, 245, 200))
            self.screen.blit(text, text.get_rect(center=banner.center))

        self.screen.set_clip(None)

        if self.palette_drag is not None:
            self.draw_palette_ghost(self.palette_drag)

    def draw_palette_ghost(self, kind):
        pos = pygame.mouse.get_pos()
        if not CANVAS_RECT.collidepoint(pos) or SCROLLBAR_RECT.collidepoint(pos):
            return
        width, height = GHOST_SIZES[kind]
        color = next(color for palette_kind, _, color in PALETTE if palette_kind == kind)
        ghost = pygame.Surface((width, height), pygame.SRCALPHA)
        ghost.fill((*color, 140))
        pygame.draw.rect(ghost, (20, 20, 20), ghost.get_rect(), 2)
        self.screen.blit(ghost, (pos[0], pos[1]))
        label = self.fonts["small"].render(kind.capitalize(), True, (20, 20, 20))
        self.screen.blit(label, (pos[0] + 4, pos[1] + 2))

    def draw_scrollbar(self):
        pygame.draw.rect(self.screen, (50, 54, 62), SCROLLBAR_RECT)
        pygame.draw.rect(self.screen, (80, 86, 98), self.scrollbar_track, border_radius=4)
        thumb = self.scrollbar_thumb_rect()
        color = (150, 170, 210) if not self.scrollbar_dragging else (200, 220, 255)
        pygame.draw.rect(self.screen, color, thumb, border_radius=4)

    def draw_sidebar(self):
        self.clickables = []
        pygame.draw.rect(self.screen, SIDEBAR_BG, pygame.Rect(0, 0, SIDEBAR_WIDTH, WINDOW_HEIGHT))

        self.draw_text("Level Editor", "big", TEXT_COLOR, (14, 12))
        name = f"Level {self.data.get('level_idx')}: {self.data.get('name', '')}"
        self.draw_text(name[:28], "normal", MUTED_TEXT, (14, 44))

        self.click_button(pygame.Rect(14, 72, 64, 30), "Prev", lambda: self.switch_level(-1))
        self.click_button(pygame.Rect(84, 72, 64, 30), "Next", lambda: self.switch_level(1))
        self.click_button(pygame.Rect(154, 72, 72, 30), "New", self.new_level)

        self.draw_text("Drag into level:", "normal", TEXT_COLOR, (14, 114))
        for kind, label, color in PALETTE:
            rect = self.palette_rects[kind]
            active = self.palette_drag == kind
            fill = tuple(min(255, channel + 35) for channel in color) if active else color
            pygame.draw.rect(self.screen, fill, rect, border_radius=6)
            pygame.draw.rect(self.screen, (15, 15, 15), rect, 2 if active else 1, border_radius=6)
            text_color = (25, 25, 25) if sum(color) > 400 else TEXT_COLOR
            text = self.fonts["normal"].render(label, True, text_color)
            self.screen.blit(text, (rect.x + 14, rect.centery - text.get_height() // 2))

        self.draw_text("Selected object", "normal", TEXT_COLOR, (14, 392))
        self.draw_inspector(pygame.Rect(14, 420, SIDEBAR_WIDTH - 28, 210))

        self.draw_wrapped_text(
            self.status,
            "small",
            STATUS_COLOR,
            14,
            620,
            SIDEBAR_WIDTH - 28,
            18,
        )
        help_lines = [
            "Wheel / A-D: scroll level",
            "Right-drag: pan level",
            "Drag object: move",
            "Corner handle: resize",
            "Backspace: delete selected",
            "T / M: button target / mode",
            "Esc: cancel   [ ]: prev/next level",
        ]
        y = 686
        for line in help_lines:
            self.draw_text(line, "small", MUTED_TEXT, (14, y))
            y += 16

    def draw_inspector(self, area):
        item = self.selected_item()
        if item is None:
            self.draw_wrapped_text(
                "Click an object to select it.\nDrag objects from the palette to add them.",
                "small",
                MUTED_TEXT,
                area.x,
                area.y,
                area.width,
                18,
            )
            return

        kind = item["kind"]
        data = item["data"]
        y = area.y

        if kind in ("obstacle", "coin"):
            self.draw_text(f"{kind.capitalize()} [{item['index']}]", "normal", TEXT_COLOR, (area.x, y))
            y += 26
            self.draw_text(f"x={data['x']}  y={data['y']}", "small", MUTED_TEXT, (area.x, y))
            y += 20
            self.draw_text(f"w={data['width']}  h={data['height']}", "small", MUTED_TEXT, (area.x, y))
            y += 28
            self.click_button(
                pygame.Rect(area.x, y, 102, 28),
                "Width -10",
                lambda d=data: self.adjust_size(d, -10, 0),
            )
            self.click_button(
                pygame.Rect(area.x + 110, y, 102, 28),
                "Width +10",
                lambda d=data: self.adjust_size(d, 10, 0),
            )
            y += 34
            self.click_button(
                pygame.Rect(area.x, y, 102, 28),
                "Height -10",
                lambda d=data: self.adjust_size(d, 0, -10),
            )
            self.click_button(
                pygame.Rect(area.x + 110, y, 102, 28),
                "Height +10",
                lambda d=data: self.adjust_size(d, 0, 10),
            )
            y += 34
            self.draw_wrapped_text(
                "Tip: drag the corner handle to resize.",
                "small",
                MUTED_TEXT,
                area.x,
                y,
                area.width,
                16,
            )
        elif kind == "door":
            self.draw_text("Door", "normal", TEXT_COLOR, (area.x, y))
            y += 26
            self.draw_text(f"x={data['x']}  bottom={data['y']}", "small", MUTED_TEXT, (area.x, y))
            y += 22
            state = "open" if data.get("is_open", False) else "closed"
            self.draw_text(f"State: {state}", "small", MUTED_TEXT, (area.x, y))
            y += 30
            self.click_button(
                pygame.Rect(area.x, y, area.width, 28),
                "Toggle Open / Closed",
                lambda d=data: self.toggle_door(d),
            )
            y += 36
            self.draw_wrapped_text("Drag door to move it.", "small", MUTED_TEXT, area.x, y, area.width, 16)
        elif kind == "key":
            self.draw_text("Key", "normal", TEXT_COLOR, (area.x, y))
            y += 26
            self.draw_text(f"x={data['x']}  y={data['y']}", "small", MUTED_TEXT, (area.x, y))
            y += 24
            self.draw_wrapped_text(
                "Drag key to move it.\nBackspace removes the key.",
                "small",
                MUTED_TEXT,
                area.x,
                y,
                area.width,
                16,
            )
        elif kind == "button":
            self.draw_text(f"Button [{item['index']}]", "normal", TEXT_COLOR, (area.x, y))
            y += 26
            target = data.get("target")
            target_label = f"Target: obstacle {target}" if isinstance(target, int) else "Target: not set"
            self.draw_text(target_label, "small", MUTED_TEXT, (area.x, y))
            y += 28
            self.click_button(
                pygame.Rect(area.x, y, area.width, 28),
                "Change Target (T)",
                lambda index=item["index"]: self.start_target_selection(index),
            )
            y += 34
            self.draw_text("Mode:", "small", MUTED_TEXT, (area.x, y))
            y += 20
            mode = data.get("mode", "appear")
            self.click_button(
                pygame.Rect(area.x, y, 102, 28),
                "Appear",
                lambda d=data: self.set_button_mode(d, "appear"),
                active=mode == "appear",
            )
            self.click_button(
                pygame.Rect(area.x + 110, y, 102, 28),
                "Disappear",
                lambda d=data: self.set_button_mode(d, "disappear"),
                active=mode == "disappear",
            )
            y += 34
            height = data.get("appear_height", 50)
            self.draw_text(f"Appear height: {height}", "small", MUTED_TEXT, (area.x, y))
            y += 20
            self.click_button(
                pygame.Rect(area.x, y, 102, 28),
                "Height -10",
                lambda d=data: self.adjust_button_height(d, -10),
            )
            self.click_button(
                pygame.Rect(area.x + 110, y, 102, 28),
                "Height +10",
                lambda d=data: self.adjust_button_height(d, 10),
            )

    def draw(self):
        self.screen.fill(SIDEBAR_BG)
        self.draw_canvas()
        self.draw_scrollbar()
        self.draw_sidebar()
        pygame.display.flip()

    def run(self):
        while self.running:
            dt = self.clock.tick(60) / 1000
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    self.quit_editor()
                elif event.type == pygame.KEYDOWN:
                    self.on_key_down(event.key)
                elif event.type == pygame.MOUSEBUTTONDOWN:
                    self.on_mouse_down(event.pos, event.button)
                elif event.type == pygame.MOUSEBUTTONUP:
                    self.on_mouse_up(event.pos, event.button)
                elif event.type == pygame.MOUSEMOTION:
                    self.on_mouse_motion(event.pos, event.buttons)
                elif event.type == pygame.MOUSEWHEEL:
                    self.on_mouse_wheel(event)
            self.update(dt)
            self.draw()
        pygame.quit()


def main():
    level_index = 0
    for index, arg in enumerate(sys.argv):
        if arg == "--level_index" and index + 1 < len(sys.argv):
            level_index = int(sys.argv[index + 1])
    LevelEditor(level_index).run()


if __name__ == "__main__":
    main()
