import sys
from pathlib import Path

# Lets the tests import track_ball, session and aircam from cw2/pi, wherever pytest is started.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
