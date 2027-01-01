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

"""Render a static gallery from untrusted CBF screenshot ZIPs."""

import hashlib
import html
import io
import re
import stat
import subprocess
import tempfile
from collections import defaultdict
from decimal import Decimal
from pathlib import Path, PurePosixPath
from typing import NotRequired, TypedDict
from zipfile import BadZipFile, ZipFile

from PIL import Image

from archive import check_archive
from limits import MAX_PAGES_FILE_BYTES, GalleryBudget, GalleryLimits
from video import VIDEO_ENCODING

MAX_IMAGE_PIXELS = 40_000_000
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
MAX_IMAGE_BYTES = 30_000_000


class Platform(TypedDict):
    name: str
    status: str
    archive: str
    artifact_attempt: NotRequired[int]


def clean_video(data: bytes, destination: Path, budget: GalleryBudget) -> str | None:
    """Decode only H.264 from a pipe and publish a fresh silent MP4 without input metadata."""
    import imageio_ffmpeg

    with tempfile.TemporaryDirectory() as temp:
        video = Path(temp) / "tour.mp4"
        try:
            subprocess.run(
                [
                    imageio_ffmpeg.get_ffmpeg_exe(),
                    "-v",
                    "error",
                    "-xerror",
                    "-nostdin",
                    "-protocol_whitelist",
                    "pipe",
                    "-f",
                    "mov",
                    "-codec_whitelist",
                    "h264",
                    "-max_pixels",
                    "9000000",
                    "-threads",
                    "2",
                    "-i",
                    "pipe:0",
                    "-map",
                    "0:v:0",
                    "-map_metadata",
                    "-1",
                    "-map_chapters",
                    "-1",
                    "-an",
                    "-vf",
                    "fps=12,scale=w='min(1280,iw)':h='min(900,ih)':force_original_aspect_ratio=decrease:"
                    "force_divisible_by=2:out_color_matrix=bt709:out_range=tv,setsar=1",
                    "-frames:v",
                    "720",
                    "-t",
                    "60",
                    *VIDEO_ENCODING,
                    "-fs",
                    str(MAX_PAGES_FILE_BYTES),
                    str(video),
                ],
                input=data,
                env={},
                timeout=60,
                check=True,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            print("Rejected invalid wallet tour")
            return None
        if not 0 < video.stat().st_size <= MAX_PAGES_FILE_BYTES:
            raise RuntimeError("Gallery video exceeds Cloudflare Pages limit")
        encoded = video.read_bytes()
    budget.add_output(len(encoded))
    name = hashlib.sha256(encoded).hexdigest() + ".mp4"
    destination.mkdir(exist_ok=True, parents=True)
    (destination / name).write_bytes(encoded)
    return "videos/" + name


def screenshots(
    archive: Path, output: Path, budget: GalleryBudget | None = None
) -> dict[str, list[tuple[str, str]]]:
    groups: dict[str, list[tuple[str, str]]] = defaultdict(list)
    budget = budget or GalleryBudget(GalleryLimits.from_environment())
    if not archive.exists():
        return groups
    check_archive(archive, budget)
    seen_video = False
    with ZipFile(archive) as zipped:
        for entry in sorted(zipped.infolist(), key=lambda item: item.filename):
            name = entry.filename
            path = PurePosixPath(name)
            mode = entry.external_attr >> 16
            # Wallet tours are uploaded alongside the direct Shutter images.
            tour = re.fullmatch(r"(source|appimage|deb|flatpak|mac|win)/(0[1-7]\.jpg|demo\.mp4)", name)
            if (
                "\\" in name
                or len(name) > 1024
                or len(path.parts) != 2
                or not (
                    tour or (path.parts[0].startswith("screenshots_") and path.name.lower().endswith(".png"))
                )
                or any(part in (".", "..") for part in name.split("/"))
                or entry.is_dir()
                or (stat.S_IFMT(mode) not in (0, stat.S_IFREG))
            ):
                continue
            if entry.file_size > MAX_IMAGE_BYTES:
                raise RuntimeError("Screenshot input size limit exceeded")
            budget.add_input(entry.file_size)
            try:
                data = zipped.read(entry)
                if tour and path.name == "demo.mp4":
                    if seen_video:
                        raise RuntimeError("Duplicate wallet tour")
                    seen_video = True
                    if url := clean_video(data, output.parent / "videos", budget):
                        groups["Cold Wallet"].append(("Wallet tour", url))
                    continue
                with Image.open(io.BytesIO(data), formats=["JPEG" if tour else "PNG"]) as image:
                    if image.width * image.height > MAX_IMAGE_PIXELS:
                        raise RuntimeError("Screenshot pixel limit exceeded")
                    budget.add_pixels(image.width * image.height)
                    image.load()
                    clean = io.BytesIO()
                    decoded = image.convert("RGBA")
                    decoded.save(clean, format="PNG")
                    decoded.thumbnail((480, 320))
                    thumbnail = io.BytesIO()
                    decoded.save(thumbnail, format="PNG")
                data = clean.getvalue()
            except Image.DecompressionBombError as error:
                raise RuntimeError("Screenshot pixel limit exceeded") from error
            except (ValueError, OSError, BadZipFile):
                print(f"Rejected invalid image: {name}")
                continue
            if len(data) > MAX_PAGES_FILE_BYTES or len(thumbnail.getvalue()) > MAX_PAGES_FILE_BYTES:
                raise RuntimeError("Gallery file exceeds Cloudflare Pages limit")
            budget.add_screenshot()
            budget.add_output(len(data) + len(thumbnail.getvalue()))
            digest = hashlib.sha256(data).hexdigest()
            output.mkdir(parents=True, exist_ok=True)
            (output / f"{digest}.png").write_bytes(data)
            thumbnails = output.parent / "thumbnails"
            thumbnails.mkdir(parents=True, exist_ok=True)
            (thumbnails / f"{digest}.png").write_bytes(thumbnail.getvalue())
            if tour:
                groups["Cold Wallet"].append((path.name, f"images/{digest}.png"))
                continue
            scenario = re.sub(r"^screenshots_(?:\d+(?:\.\d+)?_)?", "", path.parts[0])
            match = re.match(r"^\d+(?:\.\d+)?_(test_.*?)_screenshot_", path.name)
            test = match.group(1) if match else scenario
            groups[test].append((f"{scenario} / {path.name}", f"images/{digest}.png"))
    return groups


def screenshot_order(item: tuple[str, str]) -> tuple[bool, Decimal, tuple[tuple[int, int | str], ...], str]:
    name = item[0].split(" / ", 1)[-1]
    timestamp, separator, suffix = name.partition("_")
    has_timestamp = bool(separator and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", timestamp))
    # Shutter timestamps are decimal seconds: 2.10 precedes 2.9, even though 10 > 9.
    time = Decimal(timestamp) if has_timestamp else Decimal(0)
    remainder = suffix if has_timestamp else name
    natural = tuple(
        (0, int(part)) if index % 2 else (1, part.casefold())
        for index, part in enumerate(re.split(r"([0-9]+)", remainder))
    )
    return not has_timestamp, time, natural, item[0]


def render(
    destination: Path,
    pr: int,
    commit: str,
    run_url: str,
    attempt: int,
    platforms: list[Platform],
    limits: GalleryLimits | None = None,
) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    sections = []
    budget = GalleryBudget(limits or GalleryLimits.from_environment())
    for platform in platforms:
        groups = screenshots(Path(platform["archive"]), destination / "images", budget)
        count = sum(url.endswith(".png") for group in groups.values() for _, url in group)
        videos = sum(url.endswith(".mp4") for group in groups.values() for _, url in group)
        status = platform["status"]
        note = (
            ""
            if count or videos
            else ("No screenshots were produced." if status != "not run" else "Not run.")
        )
        video_count = f" · {videos} video{'s' if videos != 1 else ''}" if videos else ""
        artifact_attempt = platform.get("artifact_attempt", attempt)
        source = f" · media from attempt {artifact_attempt}" if artifact_attempt != attempt else ""
        tests = []
        for test, images in sorted(groups.items()):
            images.sort(key=screenshot_order)
            cards = "".join(
                f'<div class="card" data-search="video demo.mp4" style="grid-column:1/-1"><video controls aria-label="Cold Wallet tour" preload="metadata" style="display:block;width:100%;max-width:960px;margin:auto" src="{url}"></video><a href="{url}" download>Download wallet tour (MP4)</a></div>'
                if url.endswith(".mp4")
                else f'<a class="card" href="{html.escape(url, quote=True)}" target="_blank" rel="noopener">'
                f'<img src="{html.escape(url.replace("images/", "thumbnails/"), quote=True)}" loading="lazy" alt="{html.escape(test, quote=True)}">'
                f"<span>{html.escape(name)}</span></a>"
                for name, url in images
            )
            tests.append(
                f'<section class="test" data-test="{html.escape(test.lower(), quote=True)}"><h3>{html.escape(test)}</h3><div class="grid">{cards}</div></section>'
            )
        sections.append(
            f'<section class="platform" data-platform="{html.escape(platform["name"].lower(), quote=True)}"><h2>{html.escape(platform["name"])}</h2>'
            f'<p class="meta">Test status: <strong>{html.escape(status)}</strong> · {count} screenshots{video_count}{source} · '
            f"PR #{pr} · commit <code>{html.escape(commit[:12])}</code> · "
            f'<a href="{html.escape(run_url, quote=True)}">run, attempt {attempt}</a></p>'
            f"<p>{html.escape(note)}</p>{''.join(tests)}</section>"
        )
    page = f'''<!doctype html>
<!-- cbf-pr-screenshot-gallery -->
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PR #{pr} · CBF screenshots</title><style>
:root{{color-scheme:light dark;font-family:system-ui,sans-serif;background:#f4f6fa;color:#162033}}
@media(prefers-color-scheme:dark){{:root{{background:#101722;color:#e7ecf5}} .platform,.card{{background:#1e2939!important;border-color:#344258!important}} input{{background:#101722;color:#fff}}}}
body{{max-width:1400px;margin:auto;padding:clamp(1rem,3vw,2.5rem)}} a{{color:#3677cd}} h1{{margin-bottom:.3rem}} .intro,.meta{{opacity:.8}} input{{box-sizing:border-box;width:100%;max-width:32rem;padding:.8rem;border:1px solid #9ba9bb;border-radius:.6rem;font:inherit;margin:1rem 0}}
.platform{{background:white;border:1px solid #dbe2eb;border-radius:1rem;padding:clamp(1rem,2vw,1.6rem);margin:1rem 0}} .test{{margin:2rem 0}} h3{{overflow-wrap:anywhere}} .grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,220px),1fr));gap:1rem}} .card{{background:#f7f9fc;border:1px solid #dbe2eb;border-radius:.7rem;overflow:hidden;color:inherit;text-decoration:none}} .card:hover{{outline:2px solid #5998ee}} .card img{{width:100%;height:160px;object-fit:contain;background:#dce3ed;display:block}} .card span{{display:block;padding:.7rem;font-size:.75rem;overflow-wrap:anywhere}} code{{font-size:.9em}}
</style></head><body><header><h1>CBF screenshot gallery</h1><p class="intro">Pull request #{pr} · commit <code>{html.escape(commit)}</code> · <a href="{html.escape(run_url, quote=True)}">Actions run, attempt {attempt}</a></p><label for="search">Filter by platform, test or media name</label><br><input id="search" type="search" placeholder="Search platforms, tests and media…"></header>{"".join(sections)}
<script>
document.querySelector('#search').addEventListener('input', e => {{
  const query = e.target.value.toLowerCase();
  document.querySelectorAll('.test').forEach(test => {{
    const testMatches = test.dataset.test.includes(query) || test.closest('.platform').dataset.platform.includes(query);
    let visible = false;
    test.querySelectorAll('.card').forEach(card => {{
      const cardSearch = (card.dataset.search || '') + ' screenshots_' + card.textContent.toLowerCase();
      card.hidden = !testMatches && !cardSearch.includes(query);
      visible ||= !card.hidden;
    }});
    test.hidden = !visible;
  }});
}});
</script></body></html>'''
    if len(page.encode("utf-8")) > MAX_PAGES_FILE_BYTES:
        raise RuntimeError("Gallery index exceeds Cloudflare Pages limit")
    budget.add_output(len(page.encode("utf-8")))
    (destination / "index.html").write_text(page, encoding="utf-8")
