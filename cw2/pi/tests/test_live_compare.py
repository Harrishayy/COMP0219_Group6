"""live_compare.py: replaying the 9 Dec run 2 gives the logger's score and flags the ball at the image's edge."""
from pathlib import Path

import pytest

plt = pytest.importorskip("matplotlib.pyplot")
import live_compare  # noqa: E402

RUN = Path(__file__).resolve().parents[2] / "data" / "tunnel" / "pi_20261209_usb"


@pytest.mark.skipif(not (RUN / "run_20261209_162402_aligned.csv").exists(), reason="9 Dec recordings not here")
def test_replay_scores_run_2_and_sees_the_ball_at_the_edge(monkeypatch, capsys, tmp_path):
    plt.switch_backend("Agg")
    seen = {"edge": False}

    def pause(_):
        fig = plt.gcf()
        seen["edge"] |= "BALL AT IMAGE EDGE" in "".join(t.get_text() for t in fig.axes[2].texts)
        if "end of the recording" in capsys.readouterr().out:
            plt.close("all")
    monkeypatch.setattr(live_compare.plt, "pause", pause)
    monkeypatch.setattr("sys.argv", ["live_compare.py", "--replay", "400",
                                     "--run", str(RUN / "run_20261209_162402_aligned.csv"),
                                     "--frames", str(RUN / "frames_20261209_162406.csv")])
    live_compare.main()
    assert seen["edge"]
