"""Text shaping. Devanagari needs HarfBuzz to join conjuncts and place matras correctly."""
import re
from functools import lru_cache
from pathlib import Path

import skia
import uharfbuzz as hb

ASSETS = Path(__file__).resolve().parent.parent / "assets"
DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_RUNS = re.compile(r"[\u0900-\u097F\u200c\u200d]+|[^\u0900-\u097F\u200c\u200d]+")


@lru_cache(maxsize=None)
def _face(name):
    path = str(ASSETS / name)
    return skia.Typeface.MakeFromFile(path), hb.Font(hb.Face(hb.Blob.from_file_path(path)))


class Line:
    """A shaped line of text at a given size."""

    def __init__(self, text, size, mono=False):
        self.size, self.width, self.runs = size, 0.0, []
        for run in _RUNS.findall(text):
            deva = bool(DEVANAGARI.match(run))
            face, shaper = _face("Baloo2-Devanagari-800.ttf" if deva else "JetBrainsMono-700.ttf" if mono else "Montserrat-800.ttf")
            px = size * 1.12 if deva else size
            buf = hb.Buffer()
            buf.add_str(run)
            buf.guess_segment_properties()
            hb.shape(shaper, buf)
            k, pts, x = px / shaper.face.upem, [], self.width
            for p in buf.glyph_positions:
                pts.append(skia.Point(x + p.x_offset * k, -p.y_offset * k))
                x += p.x_advance * k
            f = skia.Font(face, px)
            f.setSubpixel(True)
            f.setEdging(skia.Font.Edging.kAntiAlias)
            b = skia.TextBlobBuilder()
            b.allocRunPos(f, [g.codepoint for g in buf.glyph_infos], pts)
            self.runs.append(b.make())
            self.width = x
        self.cap = size * 0.7

    def draw(self, c, x, y, paint):
        for blob in self.runs:
            c.drawTextBlob(blob, x, y, paint)


@lru_cache(maxsize=2048)
def shape(text, size, mono=False):
    return Line(text, size, mono)


def fit(text, size, width):
    line = shape(text, size)
    return line if line.width <= width else shape(text, size * width / line.width)
