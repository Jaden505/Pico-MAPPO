import copy
import json
from pathlib import Path

from game.entities import Button, Door, Key
from game.entities.headless_rect import Rect

LEVEL_DATA_DIR = Path(__file__).resolve().parent / "level_data"
MAX_BUTTONS_PER_LEVEL = 4
SOLO_MAX_LEVEL_IDX = 6
VALID_LEVEL_MODES = ("solo", "coop")


def _resolve_level_mode(data, level_idx):
    mode = data.get("mode")
    if mode is None:
        mode = "solo" if level_idx <= SOLO_MAX_LEVEL_IDX else "coop"
    if mode not in VALID_LEVEL_MODES:
        raise ValueError(f"Invalid level mode {mode!r}; expected one of {VALID_LEVEL_MODES}")
    return mode


def _build_rect(data):
    return Rect(data["x"], data["y"], data["width"], data["height"])


def _build_level(data, path):
    obstacles = [_build_rect(o) for o in data.get("static_obstacles", [])]
    coins = [_build_rect(c) for c in data.get("coins", [])]

    door_data = data.get("door")
    if door_data is None:
        raise ValueError(f"{path}: level needs a door")
    door = Door((door_data["x"], door_data["y"]), is_open=door_data.get("is_open", False))

    key_data = data.get("key")
    key = Key((key_data["x"], key_data["y"])) if key_data else None

    buttons_data = data.get("buttons", [])
    if len(buttons_data) > MAX_BUTTONS_PER_LEVEL:
        raise ValueError(f"{path}: max {MAX_BUTTONS_PER_LEVEL} buttons per level")
    buttons = []
    for button_data in buttons_data:
        target = button_data.get("target")
        if not isinstance(target, int) or not 0 <= target < len(obstacles):
            raise ValueError(f"{path}: button target {target!r} must be an obstacle index")
        buttons.append(Button(
            (button_data["x"], button_data["y"]),
            obstacles[target],
            mode=button_data.get("mode", "appear"),
            appear_height=button_data.get("appear_height", 100),
        ))

    level_idx = data.get("level_idx", 0)
    return {
        "level_idx": level_idx,
        "name": data.get("name", ""),
        "mode": _resolve_level_mode(data, level_idx),
        "static_obstacles": obstacles,
        "coins": coins,
        "door": door,
        "key": key,
        "buttons": buttons,
        # Keep the source blueprint so each environment can build isolated live objects.
        "raw_data": copy.deepcopy(data),
        "source_path": str(path),
    }


def clone_level(level):
    """Return a fresh level with independent mutable entities.

    Level dicts contain live Rect/Door/Key/Button objects. Sharing those between
    environments or episodes corrupts state when buttons/door/key mutate. Rebuilding
    from the stored raw JSON blueprint guarantees isolation without pickling pygame
    surfaces.
    """
    raw_data = level.get("raw_data")
    if raw_data is None:
        raise ValueError("Level is missing raw_data blueprint; cannot clone safely")
    return _build_level(copy.deepcopy(raw_data), level.get("source_path", "<clone>"))


def get_levels():
    levels = []
    for path in sorted(LEVEL_DATA_DIR.glob("level_*.json")):
        with open(path, encoding="utf-8") as file:
            data = json.load(file)
        levels.append(_build_level(data, path))
    levels.sort(key=lambda level: level["level_idx"])
    return levels
