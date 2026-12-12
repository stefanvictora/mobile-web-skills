"""Short, silent recordings of the built-in display over the paired USB connection."""

import asyncio
import sys
from fractions import Fraction

import av
from pymobiledevice3.remote.core_device.device_info import DeviceInfoService, display_rotation, select_display
from pymobiledevice3.remote.core_device.display_service import DisplayService
from pymobiledevice3.remote.core_device.rtp import rtp_payload
from pymobiledevice3.remote.core_device.screen_stream import depacketize_hevc, is_key_nal, open_media_receiver
from pymobiledevice3.remote.userspace_tunnel import UserspaceRsdTunnel

from selector_tap import TapError, selector_gesture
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


async def record(args, udid, ios, measure, evaluate_phase):
    dest = args.out.resolve()
    clock = asyncio.get_running_loop().time
    capture = VideoCapture()
    samples = []
    attempt_at = started_at = ended_at = None
    gestures = []
    current_step = 0

    def mark_dispatch():
        nonlocal started_at
        started_at = clock() - capture.first_received

    def mark_complete():
        nonlocal ended_at
        ended_at = clock() - capture.first_received

    async def sample():
        result = await measure()
        if not result["visible"]:
            raise ValueError("The test tab left the foreground during recording.")
        if capture.ready.is_set():
            samples.append({"seconds": round(clock() - capture.first_received, 4),
                            "visual": result["visual"], "elements": result["elements"]})

    async def monitor():
        while True:
            await sample()
            await asyncio.sleep(.075)

    async def scenario(rsd):
        nonlocal current_step, attempt_at, started_at, ended_at
        await asyncio.wait_for(capture.ready.wait(), 10)
        if args.steps:
            await asyncio.sleep(.25)
            for current_step, step in enumerate(args.steps, 1):
                attempt_at = clock() - capture.first_received
                started_at = ended_at = None
                deadline = clock() + 3
                while True:
                    try:
                        result = await selector_gesture(
                            udid, args.url, step.selector, evaluate_phase,
                            direction=step.direction, duration=step.duration, factor=step.factor, axis=step.axis,
                            measure=measure, rsd=rsd, on_dispatch=mark_dispatch, on_complete=mark_complete, step=step,
                        )
                        break
                    except TapError as exc:
                        details = exc.details
                        pending = details["error"] in ("target_moved", "target_unavailable", "target_obscured") or (
                            details["error"] == "selector_count" and details.get("count") == 0)
                        if current_step == 1 or details["dispatched"] is not False or not pending or clock() >= deadline:
                            raise
                        await asyncio.sleep(.15)
                gestures.append({**result, "type": step.kind, "startSeconds": started_at, "endSeconds": ended_at})
        else:
            print(f"Recording is ready. Perform the gesture now ({args.seconds:g} seconds).",
                  file=sys.stderr, flush=True)
        await asyncio.sleep(args.seconds)
        await sample()
        return clock() - capture.first_received

    rotation = stopped_at = None

    async def collect():
        nonlocal rotation, stopped_at
        async with UserspaceRsdTunnel(serial=udid, remotepairing_fallback=False) as rsd:
            async with DeviceInfoService(rsd) as info, DisplayService(rsd) as service:
                display = select_display(await info.get_display_info())
                rotation = display_rotation(display)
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
                final = select_display(await info.get_display_info())
                if final["displayId"] != display["displayId"] or display_rotation(final) != rotation:
                    raise ValueError("The display rotated or switched during recording.")
                return end

    def recording_error(exc):
        if isinstance(exc, TapError):
            error = exc
        else:
            code = "sequence_recording_failed" if len(args.steps) > 1 else "recording_failed"
            if len(args.steps) == 1 and started_at is not None:
                code = f"recording_failed_after_{args.steps[0].kind}"
            dispatched = False if started_at is None else (True if ended_at is not None else None)
            error = TapError(code, str(exc) or "Recording interrupted.", dispatched=dispatched)
        error.details.update(seconds=stopped_at, completedSteps=len(gestures))
        if current_step:
            step = args.steps[current_step - 1]
            error.details.update(step=current_step, type=step.kind, selector=step.selector, direction=step.direction,
                                 attemptSeconds=attempt_at, startSeconds=started_at, endSeconds=ended_at)
        return error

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
            windows = [(g["startSeconds"], g["endSeconds"]) for g in gestures]
            if failure:
                windows.append((attempt_at if current_step > len(gestures) else end, end))
            summary = await asyncio.to_thread(review_video, work / "video.mp4", work, gesture_windows=windows)
            single = gestures[0] if len(args.steps) == 1 and gestures else None
            tap = single if single and single["type"] == "tap" else None
            status = "partial" if failure else "complete"
            bundle = publish_report(work, dest, {"video": str(dest / "video.mp4"), "url": args.url,
                "status": status, "failure": failure.details if failure else None,
                "ios": ios, "summary": summary, "samples": samples,
                "gestures": gestures, "gesture": single,
                "tapSeconds": tap["startSeconds"] if tap else None,
                "tap": {k: v for k, v in tap.items() if k not in ("type", "startSeconds", "endSeconds")} if tap else None,
                "timeReference": "Video PTS from device. Samples and gesture times use host time since first received frame."})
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
    return bundle
