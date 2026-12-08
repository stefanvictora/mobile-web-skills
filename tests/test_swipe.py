import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mobile-safari-testing" / "scripts"))
from swipe import panel_point


class SwipeCoordinatesTests(unittest.TestCase):
    def test_asymmetric_screen_point_maps_to_native_panel_in_each_orientation(self):
        for orientation, expected in {
            "rot0": (.25, .625), "rot90": (.625, .75),
            "rot180": (.75, .375), "rot270": (.375, .25),
        }.items():
            with self.subTest(orientation=orientation):
                self.assertEqual(panel_point(.25, .625, orientation), expected)

    def test_unknown_orientation_aborts_before_input(self):
        with self.assertRaises(ValueError):
            panel_point(.25, .625, None)
