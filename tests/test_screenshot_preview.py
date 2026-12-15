import base64
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mobile-safari-testing" / "scripts"))
import iphone


class ScreenshotPreviewTests(unittest.IsolatedAsyncioTestCase):
    async def test_direct_capture_uses_active_display_and_checks_foreground_before_publish(self):
        screen = AsyncMock()
        screen.active_display_unique_id.return_value = "active"
        buffer = io.BytesIO()
        Image.new("RGB", (120, 240), "blue").save(buffer, "PNG")
        screen.capture_screenshot.return_value = {"image": buffer.getvalue()}
        metrics = {"visible": True, "visual": {"height": 700}}
        with tempfile.TemporaryDirectory() as tmp, patch.object(iphone, "native") as native:
            out = Path(tmp) / "screen.png"
            args = (AsyncMock(), "device", "https://example.test/", metrics, out, "device")
            with patch.object(iphone, "evaluate", side_effect=[True, {"visible": False}]):
                with self.assertRaisesRegex(ValueError, "foreground"):
                    await iphone.capture(*args, screen=screen)
            self.assertEqual(list(out.parent.iterdir()), [])
            with patch.object(iphone, "evaluate", side_effect=[True, metrics]):
                result = await iphone.capture(*args, screen=screen)
            screen.capture_screenshot.assert_awaited_with("active")
            native.assert_not_called()
            self.assertEqual(out.read_bytes(), buffer.getvalue())
            self.assertTrue(Path(result["preview"]["path"]).is_file())

    async def test_device_and_page_return_preview_and_original_from_the_same_capture(self):
        metrics = {"visible": True, "visual": {"pageLeft": 0, "pageTop": 0, "width": 390, "height": 369},
                   "elements": [{"focused": True}]}
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "keyboard.before.png"
            for kind, size, expected in (("device", (1500, 750), (1280, 640)), ("page", (90, 180), (90, 180))):
                with self.subTest(kind=kind):
                    buffer = io.BytesIO()
                    picture = Image.new("RGBA", size, (0, 0, 0, 0))
                    picture.paste("red", (0, 0, size[0] // 2, size[1]))
                    picture.save(buffer, "PNG")
                    png = buffer.getvalue()
                    target = AsyncMock()
                    target.send_message_with_result.return_value = {"result": {
                        "dataURL": "data:image/png;base64," + base64.b64encode(png).decode()}}

                    async def native(_udid, _service, _action, path):
                        Path(path).write_bytes(png)

                    with patch.object(iphone, "native", native), patch.object(
                            iphone, "evaluate", new=AsyncMock(side_effect=[True, metrics])):
                        result = await iphone.capture(target, "device", "https://example.test/", metrics,
                                                      out, kind, "#email")
                    preview = out.with_suffix(".preview.jpg")
                    # Windows runners can supply an 8.3 alias for TEMP. capture returns resolved paths.
                    self.assertEqual(result["path"], str(out.resolve()))
                    self.assertEqual(result["preview"], {
                        "path": str(preview.resolve()), "width": expected[0],
                        "height": expected[1], "bytes": preview.stat().st_size,
                    })
                    self.assertEqual(out.read_bytes(), png)
                    with Image.open(preview) as jpeg:
                        self.assertEqual((jpeg.format, jpeg.size), ("JPEG", expected))
                        self.assertGreater(min(jpeg.getpixel((jpeg.width - 3, 5))), 245)
                        self.assertGreater(jpeg.getpixel((5, 5))[0], 245)
                        self.assertLess(jpeg.getpixel((5, 5))[1], 10)
            self.assertEqual(set(out.parent.iterdir()), {out, preview})

    def test_preview_respects_display_orientation_even_with_unreadable_color_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            png = Path(tmp) / "rotated.png"
            jpeg = png.with_suffix(".preview.jpg")
            exif = Image.Exif()
            exif[274] = 6  # Rotate 90 degrees clockwise for display.
            Image.new("RGB", (240, 120), "navy").save(png, exif=exif, icc_profile=b"invalid")
            iphone.write_screenshot_preview(png, jpeg)
            with Image.open(jpeg) as preview:
                self.assertEqual(preview.size, (120, 240))

    def test_failed_png_replace_restores_previous_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            out = work / "original.png"
            out.mkdir()  # A directory cannot be replaced with a PNG file.
            previous = work / "original.preview.jpg"
            previous.write_bytes(b"previous")
            jpeg, png = work / "new.jpg", work / "new.png"
            jpeg.write_bytes(b"new")
            png.write_bytes(b"new")
            with self.assertRaises(OSError):
                iphone.publish_screenshot(png, jpeg, out, previous)
            self.assertTrue(out.is_dir())
            self.assertEqual(previous.read_bytes(), b"previous")
