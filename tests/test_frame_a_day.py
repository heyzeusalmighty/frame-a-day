import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import frame_a_day as fad  # noqa: E402

FRAMES = 60


def brightness(path):
    """Mean grey level of an image."""
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        check=True, capture_output=True,
    ).stdout
    return sum(raw) / len(raw)


class FrameADayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shared = tempfile.TemporaryDirectory()
        # Frame N is a flat grey of level 20 + 3N, so every frame is identifiable.
        cls.movie = str(Path(cls.shared.name) / "a movie 100%.mkv")
        subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi",
             "-i", f"color=c=black:s=64x48:r=24000/1001:d={FRAMES * 1001 / 24000}",
             "-vf", "format=gray,geq=lum='20+3*N',format=yuv420p",
             "-c:v", "libx264", "-qp", "0", "-g", "25", "-color_range", "pc", cls.movie],
            check=True,
        )
        cls.levels = []
        for number in range(FRAMES):
            still = Path(cls.shared.name) / "ref.jpg"
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-i", cls.movie, "-vf", f"select=eq(n\\,{number})",
                 "-frames:v", "1", "-q:v", "2", str(still)], check=True)
            cls.levels.append(brightness(still))

    @classmethod
    def tearDownClass(cls):
        cls.shared.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name)

    def config(self, **changes):
        values = dict(movie=self.movie, interval=5, step=1, active_start=360,
                      active_end=1320, start_at=0.0, width=64, height=48)
        values.update(changes)
        return fad.Config(**values)

    def at(self, clock, day=1):
        hour, minute = map(int, clock.split(":"))
        return datetime(2027, 3, day, hour, minute, 1)

    def state(self):
        return json.loads((self.data / "state.json").read_text())

    def display(self):
        return json.loads((self.data / "www" / "display.json").read_text())

    def published_frame(self):
        level = brightness(self.data / "www" / "frame.jpg")
        return min(range(FRAMES), key=lambda n: abs(self.levels[n] - level))

    def test_extracts_the_exact_frame(self):
        fps, total = fad.probe(self.movie)
        self.assertEqual(total, FRAMES)
        for number in (0, 1, 24, 25, 26, FRAMES - 1):
            target = self.data / f"{number}.jpg"
            self.assertTrue(fad.extract(self.config(), fps, number, target))
            self.assertAlmostEqual(brightness(target), self.levels[number], delta=1)

    def test_advances_once_per_interval(self):
        config = self.config()
        fad.advance(config, self.data, self.at("06:00"))
        self.assertEqual(self.published_frame(), 0)
        fad.advance(config, self.data, self.at("06:04"))
        self.assertEqual(self.state()["current"], 0)
        fad.advance(config, self.data, self.at("06:05"))
        self.assertEqual(self.published_frame(), 1)

    def test_resumes_without_skipping_after_downtime(self):
        config = self.config()
        fad.advance(config, self.data, self.at("06:00"))
        fad.advance(config, self.data, self.at("12:00", day=3))
        self.assertEqual(self.state()["current"], 1)

    def test_holds_the_frame_overnight(self):
        config = self.config()
        fad.advance(config, self.data, self.at("21:55"))
        fad.advance(config, self.data, self.at("22:00"))
        self.assertEqual(self.state()["current"], 0)
        self.assertFalse(self.display()["active"])
        fad.advance(config, self.data, self.at("06:00", day=2))
        self.assertEqual(self.state()["current"], 1)
        self.assertTrue(self.display()["active"])

    def test_loops_back_to_start_at(self):
        config = self.config(step=25, start_at=10 * 1001 / 24000)
        for clock in ("06:00", "06:05", "06:10"):
            fad.advance(config, self.data, self.at(clock))
        self.assertEqual(self.state()["current"], 10)

    def test_generate_caches_a_day_and_prunes(self):
        config = self.config(active_start=360, active_end=380)  # four frames a day
        fad.advance(config, self.data, self.at("06:00"))
        fad.generate(config, self.data)
        folder = self.data / "frames" / self.state()["key"]
        self.assertEqual({f.name for f in folder.glob("*.jpg")},
                         {f"{n}.jpg" for n in range(5)})
        fad.advance(config, self.data, self.at("06:05"))
        fad.generate(config, self.data)
        self.assertEqual({f.name for f in folder.glob("*.jpg")},
                         {f"{n}.jpg" for n in range(1, 6)})

    def test_uses_cached_frames_when_the_share_is_offline(self):
        movie = self.data / "copy.mkv"
        movie.write_bytes(Path(self.movie).read_bytes())
        config = self.config(movie=str(movie))
        fad.advance(config, self.data, self.at("06:00"))
        fad.generate(config, self.data)
        movie.unlink()
        fad.advance(config, self.data, self.at("06:05"))
        self.assertEqual(self.published_frame(), 1)

    def test_published_files_are_readable_by_the_web_server(self):
        fad.advance(self.config(), self.data, self.at("06:00"))
        for name in ("frame.jpg", "display.json", "index.html"):
            self.assertEqual((self.data / "www" / name).stat().st_mode & 0o777, 0o644, name)

    def test_loads_the_example_config(self):
        config = fad.load_config(Path(fad.__file__).parent / "config.example.ini")
        self.assertEqual(config.frames_per_day(), 192)
        self.assertEqual(config.movie, "")


if __name__ == "__main__":
    unittest.main()
