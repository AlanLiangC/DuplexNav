import io

import pytest
from PIL import Image

from memory.journal import Journal
from nav.lightnav import Frame
from runtime.reducer import Runtime


@pytest.fixture
def frame():
    def make(step, color=(25, 50, 80)):
        out = io.BytesIO()
        Image.new("RGB", (640, 480), color).save(out, "JPEG")
        return Frame(f"obs-{step}", step, step / 50, out.getvalue())

    return make


@pytest.fixture
def runtime(frame):
    r = Runtime(
        "Go to a bed. Then return to the place where you started, and stop there.", Journal("test", 1)
    )
    r.observe(frame(0), decision=True)
    return r
