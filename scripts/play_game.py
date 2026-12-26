# Run without arguments to pick a level from the in-game selector.
# Use --level_index N to skip the selector and start at that level directly.

import sys
from argparse import ArgumentParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from game.level_select import select_level
from game.main import Game


def main():
    parser = ArgumentParser()
    parser.add_argument('--level_index', type=int, default=None, help='Index of the level to start the game from (skips the level selector)')
    args = parser.parse_args()
    level_index = args.level_index if args.level_index is not None else select_level()
    Game(level_index).run()


if __name__ == "__main__":
    main()
    