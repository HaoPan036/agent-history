"""Use the installed private module copy or run from the source tree."""

import sys
from pathlib import Path

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here if (here / "agent_history").is_dir() else here.parents[2]))

from agent_history.skill import main

if __name__ == "__main__":
    main()
