"""Generate matching JPEG previews for device PNGs and video checkpoints."""
import io

from PIL import Image, ImageCms, ImageOps


def write_screenshot_preview(png, jpeg):
    with Image.open(png) as image:
        rgba = ImageOps.exif_transpose(image).convert("RGBA")
        rgba.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
        rgb = Image.new("RGB", rgba.size, "white")
        rgb.paste(rgba, mask=rgba.getchannel("A"))
        if profile := image.info.get("icc_profile"):
            try:
                source = ImageCms.ImageCmsProfile(io.BytesIO(profile))
                pixels = rgb.convert("L") if source.profile.xcolor_space.strip() == "GRAY" else rgb
                rgb = ImageCms.profileToProfile(pixels, source, ImageCms.createProfile("sRGB"), outputMode="RGB")
            except (OSError, ImageCms.PyCMSError):
                pass  # An unreadable color profile can still accompany a valid screenshot.
        rgb.save(jpeg, "JPEG", quality=82, optimize=True)
        return {"width": rgb.width, "height": rgb.height, "bytes": jpeg.stat().st_size}
