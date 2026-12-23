import sys
from pathlib import Path

# make the `gate` package importable when pytest runs from the repository root
sys.path.insert(0, str(Path(__file__).resolve().parent))
