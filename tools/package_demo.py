#
# Bitcoin-Safe
# Copyright (C) 2026-2027 Andreas Griffin
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of version 3 of the GNU General Public License as
# published by the Free Software Foundation.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see https://www.gnu.org/licenses/gpl-3.0.html
#
# The above copyright notice and this permission notice shall be
# included in all copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
# EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
# MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
# NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS
# BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN
# ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN
# CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
#

"""Run a packaged Bitcoin Safe against a disposable, pre-funded regtest chain."""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import imageio_ffmpeg

from tests.setup_bitcoin_core import BITCOIN_BIN_DIR, download_bitcoin
from tools.pr_screenshots.video import CAPTURE_FILTER, VIDEO_ENCODING


def prepare_chain(cli: list[str], root: Path, port: int) -> None:
    def rpc(*args: str) -> str:
        return subprocess.check_output([*cli, *args], text=True, timeout=30).strip()

    # Each entry gives minutes before the tip, category and amount in satoshis and label.
    # A pair of same-day invoices and gaps between deposits break up the staircase.
    payments = [
        (28_934, "Default", 2_412_876, "Monthly savings"),
        (26_721, "Default", 8_432_500, "Cold storage transfer"),
        (21_182, "Default", 317_500, "Cashback"),
        (17_391, "Default", 6_266_764, "Savings deposit"),
        (13_923, "Business", 428_315, "Consulting invoice"),
        (13_847, "Business", 1_745_921, "Design invoice"),
        (9_044, "Business", 5_456_350, "Project milestone"),
        (6_821, "College Fund", 3_500_000, "Tuition savings"),
        (5_398, "College Fund", 184_099, "Birthday gift"),
        (372, "College Fund", 4_466_000, "Semester savings"),
    ]
    categories = list(dict.fromkeys(category for _, category, _, _ in payments))
    now = int(time.time())
    rpc("-rpcwait", "-rpcwaittimeout=20", "setmocktime", str(now - (payments[0][0] + 1440) * 60))
    rpc("createwallet", "miner")
    miner = rpc("getnewaddress", "", "bech32m")
    rpc("createwallet", "demo")
    descriptors = json.loads(rpc("-rpcwallet=demo", "listdescriptors"))["descriptors"]
    descriptor = next(d["desc"] for d in descriptors if d["desc"].startswith("wpkh(") and not d["internal"])
    rpc("unloadwallet", "demo")
    addresses = json.loads(rpc("deriveaddresses", descriptor, f"[0,{len(categories) - 1}]"))
    recipients = dict(zip(categories, addresses, strict=True))
    rpc("generatetoaddress", "101", miner)
    labels: dict[str, str] = {}
    for minutes, category, sats, label in payments:
        rpc("setmocktime", str(now - minutes * 60))
        txid = rpc("sendtoaddress", recipients[category], f"{sats / 1e8:.8f}")
        labels[txid] = label
        rpc("generatetoaddress", "1", miner)
    rpc("setmocktime", "0")
    rpc("generatetoaddress", "6", miner)
    (root / "scenario.json").write_text(
        json.dumps(
            dict(
                descriptor=descriptor,
                labels=labels,
                balance=sum(sats for _, _, sats, _ in payments),
                recipients=recipients,
                port=port,
            )
        )
    )


def local_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


@contextmanager
def window_manager(root: Path) -> Iterator[None]:
    """Give the otherwise bare CI Xvfb display a native title bar."""
    if sys.platform != "linux" or not (os.environ.get("GITHUB_ACTIONS") or os.environ.get("XVFB_RUN_DEMO")):
        yield
        return
    # On a fresh runner Fluxbox overwrites even a custom -rc file when ~/.fluxbox
    # is missing. Populate its normal profile in a private home before starting it.
    config = root / ".fluxbox" / "init"
    config.parent.mkdir()
    theme = Path(__file__).with_name("resources") / "fluxbox-demo.cfg"
    config.write_text(
        f"session.styleFile: {theme.resolve()}\n"
        "session.screen0.titlebar.left: MenuIcon\n"
        "session.screen0.titlebar.right: Minimize Maximize Close\n"
    )
    env = dict(os.environ, HOME=str(root.resolve()))
    env.setdefault("XAUTHORITY", str(Path.home() / ".Xauthority"))
    with subprocess.Popen(["fluxbox", "-no-slit", "-no-toolbar"], env=env) as manager:
        try:
            yield
        finally:
            manager.terminate()


def main() -> None:
    package, *command = sys.argv[1:]
    if package == "source":
        command = [sys.executable, "-m", "bitcoin_safe"]
    if sys.platform == "darwin" and os.environ.get("GITHUB_ACTIONS"):
        # A session-scoped mode change also applies to the subsequently launched app.
        result = subprocess.run(["swift", "tools/build_mac/demo_display.swift"], check=False, timeout=60)
        if result.returncode:
            print("Could not enlarge macOS display; using the current desktop", flush=True)
    if not shutil.which("bitcoind") or not shutil.which("bitcoin-cli"):
        download_bitcoin()
        os.environ["PATH"] = str(BITCOIN_BIN_DIR) + os.pathsep + os.environ["PATH"]
    workspace = Path("tests/output")
    workspace.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=workspace) as temp, window_manager(Path(temp)):
        root = Path(temp).resolve()
        port = local_port()
        options = ["-regtest", f"-datadir={root}", f"-rpcport={local_port()}"]
        cli = ["bitcoin-cli", *options]
        node = subprocess.Popen(
            [
                "bitcoind",
                *options,
                "-fallbackfee=0.0001",
                f"-port={port}",
                "-bind=127.0.0.1",
                "-listenonion=0",
                "-connect=0",
                "-listen=1",
                "-peerblockfilters",
                "-blockfilterindex",
                "-printtoconsole=0",
            ]
        )
        try:
            cookie = root / "regtest" / ".cookie"
            deadline = time.monotonic() + 60
            while not cookie.is_file() or not cookie.stat().st_size:
                if node.poll() is not None:
                    raise RuntimeError(f"Bitcoin Core exited during startup: {node.returncode}")
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Bitcoin Core RPC cookie not created: {cookie}")
                time.sleep(0.2)
            prepare_chain(cli, root, port)
            if package == "flatpak":
                command = [
                    "dbus-run-session",
                    "--",
                    "flatpak",
                    "run",
                    f"--filesystem={root}:rw",
                    "--socket=x11",
                    "--env=QT_QPA_PLATFORM=xcb",
                    "org.bitcoin_safe.BitcoinSafe",
                ]
            subprocess.run(
                [*command, "--network", "regtest", "--package-demo", str(root)],
                check=True,
                timeout=180,
            )
        finally:
            if node.poll() is None:
                try:
                    subprocess.run([*cli, "stop"], timeout=5)
                    node.wait(timeout=15)
                finally:
                    if node.poll() is None:
                        node.kill()
                        node.wait()
        output = Path("packaging_screenshots") / package
        output.mkdir(parents=True, exist_ok=True)
        for i in range(1, 8):
            subprocess.run(
                [
                    imageio_ffmpeg.get_ffmpeg_exe(),
                    "-loglevel",
                    "error",
                    "-y",
                    "-i",
                    str(root / "media" / f"{i:02}.ppm"),
                    "-frames:v",
                    "1",
                    "-q:v",
                    "2",
                    str(output / f"{i:02}.jpg"),
                ],
                check=True,
            )
        encode_video(root, output / "demo.mp4")


def encode_video(root: Path, destination: Path) -> None:
    manifest = json.loads((root / "video.json").read_text())
    frames, fps = manifest["frames"], manifest["fps"]
    if not 0 < frames <= fps * 60:
        raise ValueError("Wallet tour must fit the gallery's 60-second limit")
    # The image sequence reader treats a missing frame as a normal end of
    # stream. Check the encoder's final count before publishing the MP4.
    result = subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-loglevel",
            "error",
            "-xerror",
            "-y",
            "-progress",
            "pipe:1",
            "-framerate",
            str(fps),
            "-start_number",
            "0",
            "-i",
            str(root / "media" / "frame%04d.ppm"),
            "-vf",
            CAPTURE_FILTER,
            *VIDEO_ENCODING,
            str(root / "demo.mp4"),
        ],
        check=True,
        stdout=subprocess.PIPE,
        text=True,
    )
    progress = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    if progress.get("frame") != str(frames):
        raise RuntimeError(f"Expected {frames} wallet tour frames, encoded {progress.get('frame')}")
    (root / "demo.mp4").replace(destination)


if __name__ == "__main__":
    main()
