import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("PYTHONUTF8", "1")

from slp.config import DB_PATH, MODEL_DIR

needs_data = pytest.mark.skipif(not (DB_PATH.exists() and (MODEL_DIR / "meta.json").exists()),
                                reason="slp-generate / slp-build / slp-train 먼저 실행")
