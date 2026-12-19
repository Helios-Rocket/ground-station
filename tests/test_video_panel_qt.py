"""The Video panel must redraw every new frame, even if Python reuses the old frame's id."""

import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from helios_gs.ui.qt.panels import VideoPanel  # noqa: E402


class _FakeAPI:
    """Just enough StationAPI for VideoPanel: one camera whose frame keeps being replaced."""

    ui_settings = None

    def __init__(self) -> None:
        self.frame: np.ndarray | None = None

    def plugin_names(self, type_name: str | None = None) -> list[str]:
        return ["cam"]

    def label(self, name: str) -> str:
        return name

    def latest_frame(self, name: str) -> np.ndarray | None:
        return self.frame


def _shown_colour(panel: VideoPanel) -> tuple[int, int, int]:
    img = panel.labels["cam"].pixmap().toImage()
    c = img.pixelColor(img.width() // 2, img.height() // 2)
    return c.red(), c.green(), c.blue()


def test_redraws_after_frame_id_is_reused(qtbot):
    api = _FakeAPI()
    panel = VideoPanel(api)  # type: ignore[arg-type]
    qtbot.addWidget(panel)
    panel.resize(400, 300)
    # Dropping a frame before storing the next one really does let CPython reuse its id.
    ids = set()
    for i in range(10):
        api.frame = None
        api.frame = np.full((90, 160, 3), i, np.uint8)
        ids.add(id(api.frame))
    assert len(ids) < 10, "ids never reused here, so this test proves nothing"
    for i in range(40):
        # Like a camera thread: the old frame is dropped as the new one is stored, so
        # CPython is free to put the new array at the old one's address.
        api.frame = None
        api.frame = np.full((90, 160, 3), (i * 6) % 250, np.uint8)
        panel._last = 0.0  # ignore the display-rate limit
        panel.tick(True)
        v = (i * 6) % 250
        assert _shown_colour(panel) == (v, v, v), f"frame {i} not drawn"
