"""Short, silent recordings of the built-in display over the paired USB connection."""

import asyncio
import sys
from contextlib import nullcontext
from fractions import Fraction

import av
from pymobiledevice3.remote.core_device.device_info import DeviceInfoService, display_rotation, select_display
from pymobiledevice3.remote.core_device.display_service import DisplayService
from pymobiledevice3.remote.core_device.rtp import rtp_payload
from pymobiledevice3.remote.core_device.screen_stream import depacketize_hevc, is_key_nal, open_media_receiver
from pymobiledevice3.remote.userspace_tunnel import UserspaceRsdTunnel

from selector_tap import TapError
from sequence import Sequence
from video_review import output_bundle, publish_report, review_video


# The Apple DisplayService uses a 24 kHz RTP media clock (pymobiledevice3 screen_stream).
CLOCK = Fraction(1, 24000)
START_CODE = b"\x00\x00\x00\x01"


class VideoCapture:
    def __init__(self):
        self.frames = []
        self.ready = asyncio.Event()
        self.first_received = None
        self.start_stamp = None
        self.sequence = None
        self.fragment = bytearray()
        self.nals = []
        self.parameters = {}

    def receive(self, packet, received_at):
        payload = rtp_payload(packet)
        if not payload:
            return
        seq = int.from_bytes(packet[2:4], "big")
        if self.sequence is not None and seq != (self.sequence + 1) % 65536:
            raise ValueError("Video packets were lost or reordered. This clip cannot establish animation timing.")
        self.sequence = seq
        depacketize_hevc(payload, self.fragment, self.nals)
        if not packet[1] & 0x80:
            return
        nals, self.nals = self.nals, []
        types = [(nal[0] >> 1) & 63 for nal in nals if nal]
        for nal in nals:
            kind = (nal[0] >> 1) & 63
            if kind in (32, 33, 34):
                self.parameters[kind] = nal
        if not any(t < 32 for t in types):
            return
        stamp = int.from_bytes(packet[4:8], "big")
        if not self.frames:
            if not any(is_key_nal(t) for t in types) or len(self.parameters) != 3:
                return
            nals = [self.parameters[k] for k in (32, 33, 34)] + nals
            self.start_stamp, self.first_received = stamp, received_at
            self.ready.set()
        pts = (stamp - self.start_stamp) % (1 << 32)
        if self.frames and pts <= self.frames[-1][0]:
            raise ValueError("Video timestamps changed order during the recording.")
        self.frames.append((pts, b"".join(START_CODE + nal for nal in nals)))

    async def read_stream(self, transport):
        clock = asyncio.get_running_loop().time
        while True:
            packet = await transport.recv(65535)
            self.receive(packet, clock())


def write_mp4(path, capture, rotation, end_seconds):
    decoder = av.CodecContext.create("hevc", "r")
    with av.open(str(path), "w") as movie:
        stream = movie.add_stream("libx264", rate=60)
        stream.codec_context.time_base = CLOCK
        stream.codec_context.max_b_frames = 0
        stream.options = {"preset": "veryfast", "crf": "18", "tune": "zerolatency"}
        stream.set_display_rotation(-rotation)
        previous = None

        def mux(packets):
            nonlocal previous
            for packet in packets:
                if previous is not None:
                    previous.duration = packet.pts - previous.pts
                    movie.mux(previous)
                previous = packet

        def encode(frame):
            if not stream.codec_context.is_open:
                stream.width, stream.height = frame.width, frame.height
                stream.pix_fmt = "yuv420p"
            frame.pict_type = av.video.frame.PictureType.NONE
            mux(stream.encode(frame))

        for pts, data in capture.frames:
            packet = av.Packet(data)
            packet.pts = packet.dts = pts
            packet.time_base = CLOCK
            for frame in decoder.decode(packet):
                encode(frame)
        for frame in decoder.decode(None):
            encode(frame)
        mux(stream.encode(None))
        if previous is None:
            raise ValueError("The device stream contained no decodable picture.")
        previous.duration = max(1, round(end_seconds / previous.time_base) - previous.pts)
        movie.mux(previous)


async def record(args, udid, ios, measure, evaluate_phase, shared_rsd=None):
    dest = args.out.resolve()
    clock = asyncio.get_running_loop().time
    capture = VideoCapture()
    samples = []
    sequence = Sequence(args, measure, evaluate_phase, lambda: clock() - capture.first_received)
    gestures = sequence.results
    diagnostics = data = None
    calibration = {}
    if getattr(args, "diagnostics", False):
        from diagnostics import Diagnostics
        diagnostics = Diagnostics(args, evaluate_phase)

    async def sample():
        result = await measure()
        if not result["visible"]:
            raise ValueError("The test tab left the foreground during recording.")
        if capture.ready.is_set():
            samples.append({"seconds": round(clock() - capture.first_received, 4),
                            "visual": result["visual"], "elements": result["elements"]})

    async def check_tab():
        if not diagnostics:
            return await sample()
        if args.watch_appearance and diagnostics.offset is not None:
            # A router may change the URL. The probe belongs to this document only.
            visible = await evaluate_phase(
                "key => !!window[key]?.stop && document.visibilityState === 'visible'", diagnostics.key)
        else:
            visible = await evaluate_phase("url => location.href === url && document.visibilityState === 'visible'", args.url)
        if not visible:
            raise ValueError("The test tab left the foreground during recording.")

    async def monitor():
        while True:
            await check_tab()
            await asyncio.sleep(.25 if diagnostics else .075)

    async def scenario(rsd):
        await asyncio.wait_for(capture.ready.wait(), 10)
        if diagnostics:
            await diagnostics.start(capture.first_received)
        async with sequence.tracing():
            if args.steps:
                await asyncio.sleep(.25)
                await sequence.execute(rsd)
            else:
                print(f"Recording is ready. Perform the gesture now ({args.seconds:g} seconds).",
                      file=sys.stderr, flush=True)
            await asyncio.sleep(args.seconds)
        await check_tab()
        return clock() - capture.first_received

    rotation = stopped_at = None

    async def collect():
        nonlocal rotation, stopped_at, calibration, data
        connection = (nullcontext(shared_rsd) if shared_rsd is not None
                      else UserspaceRsdTunnel(serial=udid, remotepairing_fallback=False))
        async with connection as rsd:
            async with DeviceInfoService(rsd) as info, DisplayService(rsd) as service:
                display = select_display(await info.get_display_info())
                rotation = display_rotation(display)
                if diagnostics and (args.track_visual or args.watch_appearance):
                    from visual_tracking import calibrate
                    selectors = list(dict.fromkeys([*args.track_visual, *args.watch_appearance]))
                    calibration = await calibrate(rsd, display, args.url, selectors, evaluate_phase)
                transport, address = open_media_receiver(service, (8 * 1024 * 1024, 1024 * 1024))
                tasks = []
                try:
                    await service.start_video_stream(address, transport.port, rsd.service.address[0],
                                                     display_id=display["displayId"], fec_enabled=False)
                    action = asyncio.create_task(scenario(rsd))
                    tasks = [action, asyncio.create_task(capture.read_stream(transport)), asyncio.create_task(monitor())]
                    done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                    end = action.result()
                finally:
                    if capture.first_received is not None:
                        stopped_at = clock() - capture.first_received
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                    transport.close()
                    if diagnostics:
                        data = await diagnostics.finish()
                final = select_display(await info.get_display_info())
                if final["displayId"] != display["displayId"] or display_rotation(final) != rotation:
                    raise ValueError("The display rotated or switched during recording.")
                return end

    def recording_error(exc):
        if isinstance(exc, TapError):
            error = exc
        else:
            code = "sequence_recording_failed" if len(args.steps) > 1 else "recording_failed"
            if len(args.steps) == 1 and sequence.start is not None:
                code = f"recording_failed_after_{args.steps[0].kind}"
            dispatched = False if sequence.start is None else (True if sequence.end is not None else None)
            error = TapError(code, str(exc) or "Recording interrupted.", dispatched=dispatched)
        error.details.update(seconds=stopped_at)
        return sequence.failure(error)

    failure = None
    try:
        with output_bundle(dest) as work:
            try:
                end = await collect()
            except (Exception, asyncio.CancelledError) as exc:
                if not capture.frames:
                    if isinstance(exc, TimeoutError):
                        raise ValueError("No complete video keyframe arrived from the iPhone in time.") from exc
                    raise
                failure = recording_error(exc)
                end = stopped_at
            await asyncio.to_thread(write_mp4, work / "video.mp4", capture, rotation, end)
            summary = await asyncio.to_thread(review_video, work / "video.mp4", work, steps=gestures, destination=dest,
                                              failure=failure.details if failure else None)
            if data is not None:
                from diagnostics import analyze
                tracking = {css: calibration[css] for css in args.track_visual}
                appearance = {css: calibration[css] for css in args.watch_appearance}
                summary.update(await asyncio.to_thread(analyze, data, work, dest, tracking, appearance))
            if getattr(args, "watch", None):
                from visual_tracking import motion, watched_series
                frames = data.get("frames", []) if data is not None else samples
                end_ms = data.get("durationMs", 0) if data is not None else end * 1000
                summary["watched"] = {css: motion(points, 0, end_ms) for css, points in watched_series(frames).items()}
            if getattr(args, "scenario_name", None):
                summary["scenario"] = args.scenario_name
            shots = [g["screenshot"] | {"name": g["name"]} for g in gestures if "screenshot" in g]
            if shots:
                summary["screenshots"] = shots
            if getattr(args, "show_touches", False) and any(g.get("panelPaths") for g in gestures):
                from touch_video import render_touches
                try:
                    await asyncio.to_thread(render_touches, work / "video.mp4", work / "touches.mp4", gestures)
                    summary["touches"] = str(dest / "touches.mp4")
                except Exception as exc:
                    summary["touchesError"] = str(exc)
                    (work / "touches.mp4").unlink(missing_ok=True)
            single = gestures[0] if len(args.steps) == 1 and gestures else None
            tap = single if single and single["type"] == "tap" else None
            status = "partial" if failure else "complete"
            bundle = publish_report(work, dest, {"video": str(dest / "video.mp4"), "url": args.url,
                **({"diagnostics": data} if data is not None else {"samples": samples}),
                "status": status, "failure": failure.details if failure else None,
                **sequence.trace, "ios": ios, "summary": summary,
                "gestures": gestures, "gesture": single,
                "tapSeconds": tap["startSeconds"] if tap else None,
                "tap": {k: v for k, v in tap.items() if k not in ("type", "startSeconds", "endSeconds")} if tap else None,
                "timeReference": "Video PTS from device. Host seconds since first received frame. "
                                 "Diagnostics ms relative to estimated startSeconds."})
    except (Exception, asyncio.CancelledError) as exc:
        if failure is not None:
            failure.details["saveError"] = str(exc) or "Saving the partial recording was interrupted."
            raise failure from exc
        if capture.frames:
            raise recording_error(exc) from exc
        raise
    if failure:
        failure.details.update(status=status, video=bundle["video"], sheet=bundle["sheet"], timeline=bundle["timeline"])
        raise failure
    if "touchesError" in bundle:
        raise TapError("touch_render_failed", "Recording saved. Retry with review --show-touches.",
                       dispatched=True, **bundle)
    return {**bundle, **sequence.trace}
