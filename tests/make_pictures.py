"""Makes the pictures in docs from the made-up meter. usage, from the repository's folder: python tests/make_pictures.py"""
import io
from pathlib import Path
import sys

from PIL import Image

sys.path[:0] = [str(Path(__file__).parents[1]), str(Path(__file__).parent)]
from fake_meter import FakeMeter  # noqa: E402

from custom_components.water_meter_camera.reader import learn, picture  # noqa: E402

meter = FakeMeter(clock=False, noise=1.5, quality=90)
model, _ = learn([jpeg for _, _, jpeg in meter.run(7, 40)])
out = Path(__file__).parents[1] / "docs" / "found.jpg"
Image.open(io.BytesIO(picture(model, meter.jpeg(3.8)))).save(out, quality=88)
print(out)
