"""Marker Board: whiteboard handwriting theme. Every component validates, renders finite frames, and overlays stay in their box."""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import numpy as np  # noqa: E402

from renderer import engine  # noqa: E402
from test_renderer import VALIDATOR, beat  # noqa: E402

DUR = 26.0
PRESENTER = {"name": "presenter", "x": 260, "y": 0, "width": 600, "height": 640}


def make_directive(src):
    return {
        "version": 1, "project": "marker-board-test", "theme": "marker-board",
        "source": {"path": str(src), "sha256": "0" * 64, "width": 1280, "height": 720, "fps": "30/1", "duration_s": DUR},
        "approval": {"status": "approved", "approved_scope": "test", "ambiguities": []},
        "protected_regions": [PRESENTER],
        "beats": [
            beat(1, 0.5, 4.5, "FULLSCREEN_MOTION", "hook", ["T"], component="board-title",
                 props={"title": "Speed is the\nunsexy advantage", "key": "it compounds", "cue": 0.7}),
            beat(2, 5.0, 9.5, "FULLSCREEN_MOTION", "process", ["T"], component="board-list",
                 props={"title": "Why speed wins", "rows": [{"text": "More reps", "cue": 5.8}, {"text": "Faster **truth**", "cue": 6.8},
                                                            {"text": "Better people stay", "cue": 7.8}]}),
            beat(3, 10.0, 13.5, "OVERLAY_CARD", "proof", ["T"], layout={"x": 900, "y": 160, "width": 360, "height": 260}, component="marker-words",
                 props={"rows": [{"text": "Slow = **expensive**", "cue": 10.4}, {"text": "Fast = cheap lessons", "cue": 11.6}]}),
            beat(4, 14.0, 17.0, "SELECTIVE_TEXT", "promise", ["T"], layout={"x": 900, "y": 220, "width": 360, "height": 220}, component="circle-word",
                 props={"lead": "the one thing", "word": "Speed", "cue": 14.5}),
            beat(5, 17.4, 20.4, "OVERLAY_CARD", "proof", ["T"], layout={"x": 880, "y": 480, "width": 380, "height": 160}, component="arrow-note",
                 props={"text": "this is you", "cue": 17.8, "direction": "left"}),
            beat(6, 21.0, 25.8, "PRESENTER_INSET", "recap", ["T"], presenter_layout={"x": 40, "y": 60, "width": 420, "height": 600}, component="board-inset",
                 props={"title": "Recap", "source_cx": 560, "rows": [{"text": "Decide fast", "cue": 22.2}, {"text": "Fix fast", "cue": 23.0}]}),
        ],
    }


class MarkerBoardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)
        cls.src = cls.dir / "source.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size=1280x720:rate=30:duration={DUR}", "-f", "lavfi", "-i",
                        f"sine=frequency=440:duration={DUR}", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(cls.src)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def validate(self, directive):
        p = self.dir / "d.json"
        p.write_text(json.dumps(directive))
        r = subprocess.run([sys.executable, str(VALIDATOR), str(p)], capture_output=True, text=True)
        return r.returncode, r.stderr

    def test_validator_and_registry(self):
        d = make_directive(self.src)
        code, err = self.validate(d)
        self.assertEqual(code, 0, err)
        ctx = engine.Context(d, str(self.dir))
        self.assertEqual(set(ctx.registry["components"]), set(ctx.components))
        bad = copy.deepcopy(d)
        bad["beats"][2]["props"]["rows"] = []
        self.assertEqual(self.validate(bad)[0], 1)
        bad = copy.deepcopy(d)
        bad["beats"][3]["props"]["colour"] = "red"
        self.assertEqual(self.validate(bad)[0], 1)

    def test_every_frame_renders_and_overlays_stay_in_their_box(self):
        S = np.full((720, 1280, 3), 90.0, np.float32)
        ctx = engine.Context(make_directive(self.src), str(self.dir))
        px, py, pw, ph = PRESENTER["x"], PRESENTER["y"], PRESENTER["width"], PRESENTER["height"]
        for b in ctx.beats:
            for n in range(int(b["start"] * 30) - 1, int(b["end"] * 30) + 2, 2):
                out, ref = engine.render_frame(ctx, n, S)
                self.assertTrue(np.isfinite(out).all(), (b["component"], n))
                if ref is not None:
                    self.assertLess(np.abs(out[py:py + ph, px:px + pw] - S[py:py + ph, px:px + pw]).max(), 1.0, (b["component"], n))
                    if "layout" in b:
                        L = b["layout"]
                        m = np.ones((720, 1280), bool)
                        m[L["y"]:L["y"] + L["height"], L["x"]:L["x"] + L["width"]] = False
                        self.assertLess(np.abs(out - S)[m].max(), 1.0, (b["component"], n))

    def test_handwriting_writes_on_over_time(self):
        S = np.full((720, 1280, 3), 90.0, np.float32)
        ctx = engine.Context(make_directive(self.src), str(self.dir))
        ink = []
        for t in (0.75, 0.95, 1.4, 3.0):  # board-title writes from cue 0.7
            out, _ = engine.render_frame(ctx, int(t * 30), S)
            ink.append(int((out.mean(axis=2) < 80).sum()))
        self.assertTrue(ink[0] < ink[1] < ink[2] <= ink[3], ink)

    def test_ground_is_not_mutated_between_frames(self):
        S = np.full((720, 1280, 3), 90.0, np.float32)
        ctx = engine.Context(make_directive(self.src), str(self.dir))
        before = ctx.ground().copy()
        engine.render_frame(ctx, 60, S)
        self.assertEqual(float(np.abs(ctx.ground() - before).max()), 0.0)


if __name__ == "__main__":
    unittest.main()
