import io
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mobile-safari-testing" / "scripts"))
from selector_tap import COLORS, TapError, locate_marker, panel_point, pinch_paths, prepare_gesture


class SelectorMappingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.marker = Image.new("RGB", (15, 15))
        draw = ImageDraw.Draw(self.marker)
        for i, color in enumerate(COLORS):
            x, y = (i % 3) * 5, (i // 3) * 5
            draw.rectangle((x, y, x + 4, y + 4), fill=color)

    def test_native_panel_is_independent_of_screenshot_rotation(self):
        native_point = (35.5 / 100, 79.5 / 200)
        endpoint = self.marker.copy()
        ImageDraw.Draw(endpoint).rectangle((5, 5, 9, 9), fill="#00ff00")
        for angle in (0, 90, 180, 270):
            display = {"currentOrientation": f"rot{angle}", "nativeSize": [100, 200], "primary": True}
            panel = Image.new("RGB", (100, 200), "white")
            panel.paste(self.marker.rotate(angle), (28, 72))
            panel.paste(endpoint.rotate(angle), (58, 112))
            for screenshot_angle in (0, 90, 180, 270):
                with self.subTest(angle=angle, screenshot_angle=screenshot_angle):
                    image = panel.rotate(screenshot_angle, expand=True)
                    for actual, expected in zip(panel_point(image, display), native_point):
                        self.assertAlmostEqual(actual, expected)
                    for actual, expected in zip(panel_point(image, display, endpoint=True), (.655, .5975)):
                        self.assertAlmostEqual(actual, expected)

    def test_refuses_absent_and_ambiguous_marker(self):
        image = Image.new("RGB", (101, 201), "#ff00ff")
        for count in (0, 2):
            if count:
                image.paste(self.marker, (9, 20))
                image.paste(self.marker, (69, 150))
            with self.assertRaises(TapError) as failure:
                locate_marker(image)
            self.assertEqual(failure.exception.details["markers"], count)

    def test_fractional_zoom_can_shift_one_scanline_of_a_single_marker(self):
        # A blended corner shortens one run, shifting its rounded center by one pixel.
        self.marker.putpixel((9, 5), (150, 0, 150))
        for angle in (0, 90, 180, 270):
            x, y, _ = locate_marker(self.marker.rotate(angle))
            self.assertLessEqual(max(abs(x - 7), abs(y - 7)), .5)

    async def test_recaptures_missing_marker_before_dispatch_but_never_ambiguous_markers(self):
        def frame(count):
            image = Image.new("RGB", (100, 200), "white")
            for i in range(count):
                image.paste(self.marker, (9 + i * 50, 20))
            buf = io.BytesIO()
            image.save(buf, "PNG")
            return {"image": buf.getvalue()}

        display = {"currentOrientation": "rot0", "nativeSize": [100, 200], "primary": True}
        info, capture, hid = AsyncMock(), AsyncMock(), AsyncMock()
        evaluate = AsyncMock(return_value={"hitTarget": True})

        async def tap():
            with patch("pymobiledevice3.remote.core_device.device_info.select_display", return_value=display):
                async with prepare_gesture((info, capture, hid), "https://example.test/", "#button", evaluate) as send:
                    return await send()

        capture.capture_screenshot.side_effect = [frame(2), frame(1)]
        with self.assertRaises(TapError):
            await tap()
        self.assertEqual(capture.capture_screenshot.await_count, 1)
        hid.tap.assert_not_awaited()
        capture.capture_screenshot.side_effect = [frame(0), frame(1)]
        result = await tap()
        self.assertTrue(result["dispatched"])
        hid.tap.assert_awaited_once()

    def test_pinch_interpolates_both_fingers_after_panel_rotation(self):
        first, last = (.75, .125), (.25, .875)
        narrow_first, narrow_last = (.5625, .40625), (.4375, .59375)
        self.assertEqual(pinch_paths(first, last, "out", 4),
                         ((*narrow_first, *first), (*narrow_last, *last)))
        self.assertEqual(pinch_paths(first, last, "in", 4),
                         ((*first, *narrow_first), (*last, *narrow_last)))


if __name__ == "__main__":
    unittest.main()
