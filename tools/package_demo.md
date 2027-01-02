# Cold Wallet screenshots and video

From a Poetry development environment with a graphical session, run

```sh
poetry run python -m pip install imageio-ffmpeg==0.8.2
poetry run python -m tools.package_demo source
```

On headless Linux, start a window manager on the virtual display as CI does.
For example, with Fluxbox installed, use

```sh
XVFB_RUN_DEMO=1 xvfb-run -a poetry run python -m tools.package_demo source
```

Keep the window unobscured while recording. The output in
`packaging_screenshots/source/` contains the dashboard, single-input PSBT diagram,
setup wizard, Plugins tab, addresses, send form and address validation as
`01.jpg` through `07.jpg`, plus a silent `demo.mp4`.

For a built application, replace `source` with `appimage`, `deb`, `mac` or `win`
followed by the executable path. Use `flatpak` alone for the installed Flatpak.
The application must include the capture code. The driver launches it with
`--network regtest --package-demo DIRECTORY`, where `DIRECTORY` is the temporary
demo directory. Package demo mode requires explicit regtest startup.

The driver uses local Bitcoin Core binaries when present and otherwise downloads
the verified test release. A temporary node mines the payments in
`prepare_chain`. Only the public receiving descriptor goes into the watch-only
wallet. The demo uses the mainnet mempool.space explorer for live fee estimates.
The tour stops at transaction preview. Screenshots and video include the native
window frame. Only the video includes a pointer highlight.

The tour requests a 1200 × 760 window on every platform, limited to the available
desktop. On macOS GitHub Actions it first requests a larger supported display
mode for the runner session; if unavailable, capture uses the existing desktop
size. The CBF GUI screenshot job makes the same request before running its tests.

CBF jobs record the source tour. PR package jobs also record their own tours
when the existing build conditions are met. For manual builds, enable
`capture_demo` and the startup tests. The package artifacts use names starting
with `wallet-tour-`. Capture failures are non-blocking.

The **CBF GUI screenshots** PR gallery only collects artifacts from the
triggering PR merge-gate run. It may reuse artifacts from an earlier attempt
of that run when the producing job has not been rerun. Package tours from
independent manual or other workflow runs are available in Actions, but are not
added to the PR gallery, even when they use the same commit. The publisher runs
from the default branch, so gallery changes take effect after merge.

## Product tour

The tour selects a deposit to highlight it on the balance chart, copies an
unused receiving address and opens its details to show Advanced and Validate.
It then shows categories, prepares a savings transfer and reviews signing
options and the payment diagram without signing or broadcasting. After the
wallet’s Plugins tab, a title card introduces the setup wizard. The wizard
shows the single-signature and two-of-three templates without creating a
second wallet. The seven numbered JPEGs stay free of overlays.

Edit the scene captions and interactions in `bitcoin_safe/gui/qt/package_demo.py`
and the card and caption artwork in `bitcoin_safe/gui/qt/demo_video.py`.
The recorder writes the expected frame count and rate to the temporary
`video.json` only after the closing card. The driver checks the encoded count
and rejects tours longer than the gallery's 60-second playback limit.
