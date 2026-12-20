"""Record the same 330 px movement twice in a single attached Safari session."""
import asyncio
import json
import sys
import tempfile
from pathlib import Path

from device_selector_tap import CLI, cli, inspect

URL = "https://www.selenium.dev/selenium/web/web-form.html?iphone-visibility=1"
FIXTURE = """() => {
    document.body.innerHTML = '<header style="position:absolute;top:14px;left:20px;font:700 24px system-ui">Task sheet</header>' +
        '<div id="actions" style="position:absolute;top:15px;right:24px">' +
        '<button id="plus" style="border:none;border-radius:20px;background:#215fc0;color:white;width:36px;height:36px;font:26px system-ui">+</button></div>' +
        '<main style="margin:90px 20px;font:18px system-ui">' +
        '<input id="title" placeholder="Title" style="display:block;padding:10px;font-size:18px">' +
        '<input id="note" placeholder="Notes" style="margin-top:16px;padding:10px;font-size:18px">' +
        '<p id="panel" tabindex="-1" style="margin-top:20px">Keyboard test</p></main>';
    const actions = document.querySelector('#actions');
    let runs = 0;
    document.querySelector('#title').addEventListener('focus', () => {
        runs++;
        setTimeout(() => document.querySelector('#note').focus({preventScroll:true}), 450);
        setTimeout(() => document.querySelector('#panel').focus({preventScroll:true}), 900);
        if (runs === 2) setTimeout(() => actions.style.opacity = '0', 1050);
        setTimeout(() => actions.style.transform = 'translateY(330px)', 1500);
        setTimeout(() => actions.style.transform = 'none', 3200);
    });
    return true;
}"""


async def main(root):
    await cli("open", URL)
    try:
        await inspect(FIXTURE, URL)
        commands = [["viewport", "--watch", "#plus"]]
        for name in ("before", "after"):
            if name == "after":
                commands.append(["run", "--wait", "1.1"])
            commands.append(["record", "--tap", "#title", "--watch", "#plus", "--diagnostics",
                             "--seconds", "2.4", "--out", str(root / name)])
        proc = await asyncio.create_subprocess_exec(sys.executable, "-B", str(CLI), "session", URL,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        stdin = "".join(json.dumps(command) + "\n" for command in commands)
        stdout, stderr = await asyncio.wait_for(proc.communicate(stdin.encode()), 160)
        if proc.returncode:
            raise AssertionError(stderr.decode(errors="replace")[-2000:])
        results = [json.loads(line) for line in stdout.splitlines()]
        assert results[-1]["completedCommands"] == len(commands)
        assert results[1]["result"]["viewport"]["elements"][0]["effectiveVisible"]
        report = await cli("compare", str(root / "before"), str(root / "after"), "--out", str(root / "comparison"))
        print(json.dumps(report["comparison"]), flush=True)
        for label, movement in (("before", 330), ("after", 0)):
            stats = report[label]["metrics"]["DOM y #plus"]
            assert stats["movementPx"] == 330 and stats["visibleMovementPx"] == movement, stats
            assert report[label]["focusTransfers"] == 1
        assert (root / "comparison" / "focus-transfer-001.png").exists()
    finally:
        await cli("reload", URL)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        asyncio.run(main(Path(sys.argv[1])))
    else:
        with tempfile.TemporaryDirectory() as work:
            asyncio.run(main(Path(work)))
