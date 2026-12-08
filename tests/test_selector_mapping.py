import sys
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mobile-safari-testing" / "scripts"))
from selector_tap import COLORS, TapError, locate_marker, panel_point


class SelectorMappingTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
