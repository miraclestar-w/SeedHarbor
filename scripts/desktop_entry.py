"""PyInstaller entry point; keep application imports inside the package."""
from qbclean.desktop import main

if __name__ == '__main__':
    raise SystemExit(main())
