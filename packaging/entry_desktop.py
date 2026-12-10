"""PyInstaller 入口：桌面版（GUI，无控制台）。"""

import multiprocessing
import sys


def run() -> int:
    from backend.app.desktop import main

    return main(sys.argv[1:])


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(run())
