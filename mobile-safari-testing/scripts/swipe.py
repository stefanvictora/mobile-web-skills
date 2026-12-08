"""Send a one-finger drag in the coordinate system of the screen as held."""

import asyncio

from pymobiledevice3.remote.core_device.device_info import DeviceInfoService, select_display
from pymobiledevice3.remote.core_device.hid_service import IndigoHIDService
from pymobiledevice3.remote.userspace_tunnel import UserspaceRsdTunnel


PATHS = {
    "up": (.5, .75, .5, .25),
    "down": (.5, .25, .5, .75),
    "left": (.75, .5, .25, .5),
    "right": (.25, .5, .75, .5),
}


def panel_point(x, y, orientation):
    points = {"rot0": (x, y), "rot90": (y, 1 - x),
              "rot180": (1 - x, 1 - y), "rot270": (1 - y, x)}
    if orientation not in points:
        raise ValueError("Cannot determine the orientation of the device screen.")
    return points[orientation]


async def swipe(udid, points, duration, measure):
    async with UserspaceRsdTunnel(serial=udid, remotepairing_fallback=False) as rsd:
        async with DeviceInfoService(rsd) as info, IndigoHIDService(rsd) as hid:
            display = select_display(await info.get_display_info())
            orientation = display.get("currentOrientation")
            start = panel_point(*points[:2], orientation)
            end = panel_point(*points[2:], orientation)
            before = await measure()
            if not before["visible"]:
                raise ValueError("Bring the test tab to the foreground in Safari.")
            await hid.drag(*start, *end, duration=duration, target=display["displayId"])

    result = {"input": "native-panel-swipe", "dispatched": True, "from": points[:2],
              "to": points[2:], "duration": duration, "orientation": orientation, "before": before}
    return await observe_after(result, measure)


async def observe_after(result, measure):
    await asyncio.sleep(.3)
    try:
        result["after"] = await measure()
    except Exception as error:
        # A swipe can legitimately navigate away from the original document.
        result.update(after=None, observationError=str(error))
    return result
