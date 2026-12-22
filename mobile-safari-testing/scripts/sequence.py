"""Run a plan against one attached Safari tab, optionally on the video clock."""
import asyncio
import copy
import uuid
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from pathlib import Path

from pymobiledevice3.remote.core_device.screen_capture_service import ScreenCaptureService
from pymobiledevice3.remote.userspace_tunnel import UserspaceRsdTunnel

from selector_tap import TapError, prepare_gesture, touch_services
from native_keys import FOCUS, hid, send_keys

TRACE = Path(__file__).with_name("trace.js").read_text(encoding="utf-8")
STATE = Path(__file__).with_name("state.js").read_text(encoding="utf-8")


async def inspect_controls(evaluate, url, selector, limit):
    report = await evaluate(STATE, url, selector, limit)
    if "error" in report:
        raise TapError(**report)
    return report


async def wait_for_target(step, url, evaluate):
    clock = asyncio.get_running_loop().time
    deadline = clock() + step.duration
    previous = since = None
    while True:
        state = await evaluate(STATE, url, step.selector)
        if "error" in state:
            raise TapError(**state)
        now = clock()
        if step.kind == "stable":
            if not state["visible"] or previous != state["rect"]:
                since = now
            previous = state["rect"]
            ok = state["visible"] and now - since >= .15
        elif step.kind == "hidden":
            ok = not state["visible"]
        else:
            ok = state[step.kind]
        if ok:
            return {"selector": step.selector, "state": state, "dispatched": False}
        if now >= deadline:
            raise TapError("assertion_failed" if not step.duration else "wait_timeout",
                           f"Expected {step.selector} to be {step.kind}.", state=state,
                           selector=step.selector, condition=step.kind)
        await asyncio.sleep(min(.05, deadline - now))


class Sequence:
    def __init__(self, args, measure, evaluate, clock, screenshot=None):
        self.args = args
        self.measure = measure
        self.evaluate = evaluate
        self.clock = clock
        self.screenshot = screenshot
        self.results = []
        self.index = 0
        self.attempt = self.start = self.end = None
        self.trace = {}

    @asynccontextmanager
    async def tracing(self):
        if not getattr(self.args, "events", False):
            yield
            return
        key = "__iphone_trace_" + uuid.uuid4().hex
        if not await self.evaluate(TRACE, self.args.url, key, "start"):
            raise TapError("tab_changed", "Expected a visible test tab before tracing.")
        try:
            yield
        finally:
            try:
                self.trace["trace"] = await asyncio.wait_for(self.evaluate(TRACE, self.args.url, key, "stop"), 2)
            except Exception:
                self.trace["trace"] = {"error": "trace_lost", "events": []}

    def begin(self):
        self.start = self.clock()

    def finish(self):
        self.end = self.clock()

    def failure(self, error):
        error.details.update(completedSteps=len(self.results))
        if getattr(self.args, "scenario_name", None):
            error.details["scenario"] = self.args.scenario_name
        if self.index:
            step = self.args.steps[self.index - 1]
            if step.name:
                error.details["name"] = step.name
            if step.point is not None:
                error.details["point"] = list(step.point)
            error.details.update(step=self.index, type=step.kind, selector=step.selector, direction=step.direction,
                                 attemptSeconds=self.attempt, startSeconds=self.start, endSeconds=self.end)
        return error

    async def execute(self, rsd):
        async with AsyncExitStack() as stack:
            services = None
            if any(s.touch for s in self.args.steps):
                services = await stack.enter_async_context(touch_services(rsd))
            self.screen = services[1] if services else None
            if self.screen is None and rsd is not None and getattr(self.args, "screenshots", None):
                self.screen = await stack.enter_async_context(ScreenCaptureService(rsd))
            if any(s.kind in ("type", "key") for s in self.args.steps):
                # The recorder already owns a running display stream.
                session = hid.UniversalHIDServiceService(rsd) if getattr(self.args, "out", None) else hid.touch_session(rsd)
                self.keyboard = await stack.enter_async_context(session)
                self.keyboard_id = await self.keyboard.create_keyboard_service()
            prepared = {}
            if getattr(self.args, "fast", False):
                for self.index, step in enumerate(self.args.steps, 1):
                    if not step.touch or step.kind == "tap-screen":
                        continue
                    self.attempt = self.clock()
                    try:
                        prepared[self.index] = await stack.enter_async_context(self.prepare(services, step))
                    except TapError as exc:
                        raise self.failure(exc)
            await self.play(services, prepared)

    def prepare(self, services, step):
        return prepare_gesture(
            services, self.args.url, step.selector, self.evaluate, step=step,
            direction=step.direction, duration=step.duration, factor=step.factor, axis=step.axis,
            allow_route_receipt=bool(getattr(self.args, "watch_appearance", False)),
            measure=self.measure, on_dispatch=self.begin, on_complete=self.finish,
        )

    async def play(self, services, prepared):
        for self.index, step in enumerate(self.args.steps, 1):
            self.attempt = self.clock()
            self.start = self.end = None
            try:
                if self.index in prepared:
                    result = await prepared[self.index]()
                else:
                    result = await self.perform(step, services)
            except TapError as exc:
                raise self.failure(exc)
            except (Exception, asyncio.CancelledError) as exc:
                sent = False if not step.native or self.start is None else (True if self.end is not None else None)
                raise self.failure(TapError("step_failed", str(exc) or "Interrupted", dispatched=sent)) from exc
            if step.name:
                result["name"] = step.name
            self.results.append({**result, "type": step.kind, "startSeconds": self.start, "endSeconds": self.end})

    async def perform(self, step, services):
        if step.kind == "tap-screen":
            # Recheck the exact tab immediately before input, including in --fast mode.
            if not (await self.measure())["visible"]:
                raise TapError("tab_changed", "Bring the exact test URL to the foreground.")
            point = list(step.point)
            self.begin()
            await services[2].tap(*point)
            self.finish()
            return {"input": "native-panel-tap", "point": point, "panelPaths": [point * 2], "dispatched": True}
        if step.kind == "inspect":
            self.begin()
            report = await inspect_controls(self.evaluate, self.args.url, step.selector, step.limit)
            self.finish()
            return {"selector": step.selector, **report, "dispatched": False}
        if step.kind in ("viewport", "screenshot"):
            self.begin()
            metrics = await self.measure()
            if not metrics["visible"]:
                raise TapError("tab_changed", "Bring the exact test URL to the foreground.")
            result = {"label": step.value, "viewport": metrics, "dispatched": False}
            if step.kind == "screenshot" and not self.args.out:
                path = self.args.screenshots / f"step-{self.index:03}.png"
                result["screenshot"] = await self.screenshot(path, metrics, self.screen)
            self.finish()
            return result
        if step.kind in ("type", "key"):
            token = "__iphone_keys_" + uuid.uuid4().hex

            async def phase(action):
                return await self.evaluate(FOCUS, self.args.url, step.selector, token, action)

            async def check():
                if not await phase("check"):
                    raise TapError("focus_lost", "Tab or keyboard focus changed during input.", dispatched=None)

            async def confirm(index):
                for _ in range(6):
                    if await phase("count") == index:
                        return True
                    await asyncio.sleep(.05)
                return False

            try:
                if not await phase("start"):
                    raise TapError("focus_failed", "Check the visible URL and editable field.")
                if step.kind == "type":
                    await asyncio.sleep(.3)
                self.begin()
                result = await send_keys(self.keyboard, self.keyboard_id, step, check, confirm)
                self.finish()
                return result
            finally:
                with suppress(Exception):
                    await asyncio.wait_for(phase("stop"), 2)
        if step.condition:
            self.begin()
            result = await wait_for_target(step, self.args.url, self.evaluate)
            self.finish()
            return result
        if step.kind == "wait":
            self.begin()
            await asyncio.sleep(step.duration)
            self.finish()
            return {"duration": step.duration, "dispatched": False}
        deadline = self.clock() + 3
        while True:
            try:
                async with self.prepare(services, step) as send:
                    return await send()
            except TapError as exc:
                details = exc.details
                pending = details["error"] in ("target_moved", "target_unavailable", "target_obscured") or (
                    details["error"] == "selector_count" and details.get("count") == 0)
                if self.index == 1 or details["dispatched"] is not False or not pending or self.clock() >= deadline:
                    raise
                await asyncio.sleep(.15)


async def run_steps(args, udid, measure, evaluate, screenshot=None, rsd=None):
    clock = asyncio.get_running_loop().time
    origin = clock()
    sequence = Sequence(args, measure, evaluate, lambda: clock() - origin, screenshot)
    async with AsyncExitStack() as stack:
        if rsd is None and any(s.native for s in args.steps):
            rsd = await stack.enter_async_context(UserspaceRsdTunnel(serial=udid, remotepairing_fallback=False))
        try:
            async with sequence.tracing():
                await sequence.execute(rsd)
                if getattr(args, "events", False):
                    await asyncio.sleep(args.seconds)
        except TapError as exc:
            exc.details.update(steps=sequence.results, **sequence.trace)
            raise
    result = {**sequence.trace, "steps": sequence.results, "completedSteps": len(sequence.results)}
    if getattr(args, "scenario_name", None):
        result["scenario"] = args.scenario_name
    try:
        result["after"] = await measure()
    except Exception as exc:
        result["observationError"] = str(exc)
    return result


async def run_plan(args, udid, ios, measure, evaluate, reset, screenshot=None, rsd=None):
    async def once(plan):
        if plan.out:
            from screen_record import record
            return await record(plan, udid, ios, measure, evaluate, rsd)
        if plan.screenshots:
            plan.screenshots.mkdir(parents=True, exist_ok=False)
        return await run_steps(plan, udid, measure, evaluate, screenshot, rsd)

    if args.repeat == 1:
        return await once(args)
    root = args.out or args.screenshots
    if root:
        root.mkdir(parents=True, exist_ok=False)
    runs = []
    failed = 0
    for number in range(1, args.repeat + 1):
        plan = copy.copy(args)
        if args.out:
            plan.out = args.out / f"run-{number:03}"
        elif args.screenshots:
            plan.screenshots = args.screenshots / f"run-{number:03}"
        try:
            if number > 1 and not args.keep_state:
                await reset()
            report = await once(plan)
            runs.append({"run": number, "passed": True, **report})
        except TapError as exc:
            failed += 1
            runs.append({"run": number, "passed": False, **exc.details})
            if args.stop_on_failure or exc.details["dispatched"] is None:
                break
        except Exception as exc:
            failed += 1
            runs.append({"run": number, "passed": False, "error": type(exc).__name__, "message": str(exc)})
            break
    summary = {"requested": args.repeat, "passed": len(runs) - failed, "failed": failed, "runs": runs}
    if failed:
        raise TapError("scenario_failed", f"{failed} of {len(runs)} runs failed.", dispatched=None, **summary)
    return summary
