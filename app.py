"""What PyInstaller packs: the same as `python3 -m modshuttle`."""
import sys

from modshuttle.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
