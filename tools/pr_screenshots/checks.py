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

"""Local regression tests for screenshot collection and publication decisions."""

import io
import json
import shutil
import subprocess
import sys
import urllib.request
from dataclasses import replace
from email.message import Message
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from zipfile import ZipFile, ZipInfo

from PIL import Image

from archive import check_archive
from bundle import validate_bundle, validate_workspace
from collect import collect
from gallery import render, screenshots
from limits import GalleryBudget, GalleryLimits
from video import CAPTURE_FILTER, VIDEO_ENCODING

with patch.dict(os.environ, {"GITHUB_REPOSITORY": "owner/repo", "GITHUB_TOKEN": "test"}):
    from publish import (
        MARKER,
        SafeRedirect,
        cloudflare_project,
        current_run,
        eligible,
        latest_artifact,
        main,
        platform_status,
        prepare,
        request,
        update_comment,
        verify_alias,
    )


def png(color: str, size: tuple[int, int] = (5, 5)) -> bytes:
    data = io.BytesIO()
    Image.new("RGB", size, color).save(data, format="PNG")
    return data.getvalue()


class GalleryTests(unittest.TestCase):
    def test_workflow_passes_wrangler_deployment_url_to_comment(self) -> None:
        workflow = (
            Path(__file__).resolve().parents[2] / ".github/workflows/pr-screenshot-gallery.yml"
        ).read_text()
        self.assertIn("deployment_url: ${{ steps.deploy.outputs.deployment-url }}", workflow)
        self.assertIn("DEPLOYMENT_URL: ${{ needs.deploy.outputs.deployment_url }}", workflow)

    def test_wallet_tour_artifact_is_rendered_and_validated(self) -> None:
        import imageio_ffmpeg

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "demo.mp4"
            # Exercise both encoding passes with the chart color and subtle row shading.
            colors = [(255, 255, 0), (254, 240, 224), (247, 247, 247), (255, 255, 255)]
            frame = Image.new("RGB", (128, 75))
            for i, color in enumerate(colors):
                frame.paste(color, (32 * i, 0, 32 * (i + 1), frame.height))
            frame.save(root / "frame.png")
            ffmpeg = [imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error"]
            subprocess.run(
                [
                    *ffmpeg,
                    "-framerate",
                    "12",
                    "-i",
                    str(root / "frame.png"),
                    "-vf",
                    CAPTURE_FILTER,
                    *VIDEO_ENCODING,
                    str(video),
                ],
                check=True,
            )
            image = io.BytesIO()
            Image.new("RGB", (50, 50), "red").save(image, format="JPEG")
            archive = root / "media.zip"
            with ZipFile(archive, "w") as zipped:
                zipped.writestr("flatpak/01.jpg", image.getvalue())
                zipped.writestr("flatpak/other.jpg", image.getvalue())
                zipped.write(video, "flatpak/demo.mp4")
                zipped.write(video, "screenshots_demo/private.mp4")
            artifact = {
                "name": "wallet-tour-flatpak-2",
                "expired": False,
                "id": 9,
                "size_in_bytes": archive.stat().st_size,
            }
            with (
                patch("publish.pages", side_effect=[[], [artifact]]),
                patch("publish.request", return_value=archive.read_bytes()),
            ):
                prepare(
                    {"id": 8, "run_attempt": 2, "head_sha": "abcdef", "html_url": "https://example.org"},
                    {"number": 7},
                    root / "page",
                )
            page = (root / "page/index.html").read_text()
            self.assertIn("Flatpak", page)
            self.assertIn("Cold Wallet", page)
            self.assertIn("01.jpg", page)
            self.assertNotIn("other.jpg", page)
            self.assertEqual(page.count("<video controls"), 1)
            validate_bundle(root / "page")
            published = next((root / "page/videos").glob("*.mp4"))
            decoded = subprocess.check_output(
                [*ffmpeg, "-i", str(published), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
            )
            self.assertEqual(len(decoded), 128 * 76 * 3)
            for i, color in enumerate(colors):
                offset = (32 * 128 + 32 * i + 16) * 3
                for actual, expected in zip(decoded[offset : offset + 3], color, strict=True):
                    self.assertAlmostEqual(actual, expected, delta=3)

            video_only = root / "video-only.zip"
            with ZipFile(video_only, "w") as zipped:
                zipped.write(video, "flatpak/demo.mp4")
            render(
                root / "video-page",
                7,
                "abcdef",
                "https://example.org",
                2,
                [{"name": "Flatpak", "status": "captured", "archive": str(video_only)}],
            )
            video_page = (root / "video-page/index.html").read_text()
            self.assertIn("0 screenshots · 1 video", video_page)
            self.assertIn("<video controls", video_page)
            self.assertNotIn("No screenshots were produced.", video_page)

            with published.open("ab") as stream:
                stream.write(b"unexpected")
            with self.assertRaisesRegex(RuntimeError, "hash mismatch"):
                validate_bundle(root / "page")

    def test_prepare_reuses_latest_available_attempt_for_each_platform(self) -> None:
        artifacts = [
            {"name": name, "expired": expired, "size_in_bytes": 1, "id": artifact_id}
            for name, expired, artifact_id in (
                ("cbf-screenshots-3.12-ubuntu-22.04-1", False, 1),
                ("cbf-screenshots-3.12-ubuntu-22.04-2", False, 2),
                ("wallet-tour-flatpak-1", False, 3),
                ("wallet-tour-mac-x86_64-1", False, 4),
                ("wallet-tour-mac-x86_64-2", True, 5),
                ("wallet-tour-flatpak-3", False, 6),
                ("wallet-tour-flatpak-02", False, 7),
            )
        ]
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch(
                "publish.pages",
                side_effect=[
                    [],
                    artifacts,
                    [
                        {"name": "builds / flatpak / test"},
                        {"name": "builds / mac / test (x86_64, macos-15-intel, dmgs-x86_64)"},
                    ],
                ],
            ),
            patch("publish.request", return_value=b"x") as download,
            patch("gallery.render") as render_gallery,
        ):
            prepare(
                {"id": 8, "run_attempt": 2, "head_sha": "abcdef", "html_url": "https://example.org"},
                {"number": 7},
                Path(tmp) / "page",
            )
            self.assertEqual(
                [call.args[0] for call in download.call_args_list],
                ["/actions/artifacts/2/zip", "/actions/artifacts/3/zip", "/actions/artifacts/4/zip"],
            )
            platforms = render_gallery.call_args.args[5]
            self.assertEqual(
                {platform["name"]: platform.get("artifact_attempt") for platform in platforms},
                {"Linux": 2, "Windows": None, "macOS": None, "Flatpak": 1, "macOS Intel": 1},
            )

        duplicate = {"name": "wallet-tour-flatpak-1", "expired": False, "id": 8}
        with self.assertRaisesRegex(RuntimeError, "Duplicate artifact: wallet-tour-flatpak-1"):
            latest_artifact([artifacts[2], duplicate], "wallet-tour-flatpak", 2)

    def test_prepare_reuses_media_only_if_producer_was_not_rerun(self) -> None:
        producer = {"name": "builds / flatpak / test", "conclusion": "success"}
        failed = {"name": producer["name"], "conclusion": "failure"}
        skipped = {"name": producer["name"], "conclusion": "skipped"}
        original = {"name": "wallet-tour-flatpak-1", "expired": False, "size_in_bytes": 1, "id": 1}
        newer = {"name": "wallet-tour-flatpak-3", "expired": False, "size_in_bytes": 1, "id": 3}
        cases: tuple[tuple[str, dict[int, list[dict]], list[dict], list[int]], ...] = (
            ("unrelated reruns", {1: [producer], 2: [], 3: []}, [original], [1]),
            ("intermediate failed capture", {1: [producer], 2: [failed], 3: []}, [original], []),
            ("latest failed capture", {1: [producer], 2: [], 3: [failed]}, [original], []),
            ("latest skipped capture", {1: [producer], 2: [], 3: [skipped]}, [original], []),
            ("unknown producer", {1: [], 2: [], 3: []}, [original], []),
            ("new capture", {1: [producer], 2: [failed], 3: [producer]}, [original, newer], [3]),
        )
        for description, attempts, artifacts, expected in cases:
            with self.subTest(description=description), tempfile.TemporaryDirectory() as tmp:

                def list_pages(path: str, key: str) -> list[dict]:
                    if key == "artifacts":
                        return artifacts
                    return attempts[int(path.split("/attempts/")[1].split("/")[0])]

                with (
                    patch("publish.pages", side_effect=list_pages),
                    patch("publish.request", return_value=b"x") as download,
                    patch("gallery.render"),
                ):
                    prepare(
                        {"id": 8, "run_attempt": 3, "head_sha": "abcdef", "html_url": "https://example.org"},
                        {"number": 7},
                        Path(tmp) / "page",
                    )
                self.assertEqual(
                    [call.args[0] for call in download.call_args_list],
                    [f"/actions/artifacts/{artifact_id}/zip" for artifact_id in expected],
                )

    @unittest.skipUnless(shutil.which("node"), "Node.js is needed to exercise the gallery filter")
    def test_gallery_filter_searches_video_metadata_and_platform(self) -> None:
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch(
                "gallery.screenshots",
                return_value={
                    "Cold Wallet": [("Wallet tour", "videos/example.mp4"), ("01.jpg", "images/a.png")]
                },
            ),
        ):
            root = Path(tmp)
            render(
                root,
                7,
                "abcdef",
                "https://example.org",
                1,
                [{"name": "Flatpak", "status": "captured", "archive": "unused"}],
            )
            page = (root / "index.html").read_text()
            self.assertIn('data-platform="flatpak"', page)
            self.assertIn('data-search="video demo.mp4"', page)
            script = page.split("<script>", 1)[1].split("</script>", 1)[0]
            harness = (
                """
const video = {dataset: {search: 'video demo.mp4'}, textContent: 'Download wallet tour (MP4)'};
const image = {dataset: {}, textContent: '01.jpg'};
const test = {dataset: {test: 'cold wallet'}, closest: () => ({dataset: {platform: 'flatpak'}}),
              querySelectorAll: () => [video, image]};
let filter;
const document = {
  querySelector: () => ({addEventListener: (_, callback) => { filter = callback; }}),
  querySelectorAll: () => [test]
};
"""
                + script
                + """
for (const [query, videoHidden, imageHidden] of [
  ['video', false, true], ['demo.mp4', false, true], ['FLATPAK', false, false],
  ['cold wallet', false, false], ['01.jpg', true, false], ['missing', true, true], ['', false, false]
]) {
  filter({target: {value: query}});
  if (video.hidden !== videoHidden || image.hidden !== imageHidden || test.hidden !== (videoHidden && imageHidden))
    throw Error('Incorrect filter results for ' + query);
}
"""
            )
            node = shutil.which("node")
            assert node is not None
            subprocess.run([node, "-e", harness], check=True, capture_output=True, text=True)

    def test_gallery_labels_media_from_an_earlier_attempt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "screenshots.zip"
            with ZipFile(archive, "w") as zipped:
                zipped.writestr("screenshots_test/image.png", png("red"))
            render(
                root / "page",
                7,
                "abcdef",
                "https://example.org",
                2,
                [{"name": "Linux", "status": "success", "archive": str(archive), "artifact_attempt": 1}],
            )
            self.assertIn("media from attempt 1", (root / "page/index.html").read_text())

    def test_packaging_screenshots_are_collected_and_rendered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for method in ("flatpak", "deb", "appimage"):
                directory = root / "output" / f"screenshots_update_light_full-window-{method}"
                directory.mkdir(parents=True)
                (directory / "1.0_test_update_screenshots_screenshot_Window.png").write_bytes(png("red"))
            collect(root / "output", root / "collected")
            archive = root / "screenshots.zip"
            with ZipFile(archive, "w") as zipped:
                for image in (root / "collected").rglob("*.png"):
                    zipped.write(image, image.relative_to(root / "collected"))
            render(
                root / "page",
                7,
                "abcdef",
                "https://example.org/run/1",
                1,
                [{"name": "Linux", "status": "success", "archive": str(archive)}],
            )
            page = (root / "page/index.html").read_text()
            self.assertIn("3 screenshots", page)
            self.assertIn('data-test="test_update_screenshots"', page)
            for method in ("flatpak", "deb", "appimage"):
                self.assertIn(f"update_light_full-window-{method} /", page)

    def test_collection_ignores_links_and_non_images(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "output/screenshots_test"
            folder.mkdir(parents=True)
            (folder / "one.png").write_bytes(png("red"))
            (folder / "config.json").write_text("secret")
            (folder / "config_dir").symlink_to(root, target_is_directory=True)
            (folder / "link.png").symlink_to(folder / "one.png")
            (root / "output/screenshots_link").symlink_to(folder, target_is_directory=True)
            collect(root / "output", root / "result")
            self.assertEqual(
                [
                    p.relative_to(root / "result").as_posix()
                    for p in (root / "result").rglob("*")
                    if p.is_file()
                ],
                ["screenshots_test/one.png"],
            )

    def test_untrusted_zip_and_multiple_images(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "input.zip"
            link = ZipInfo("screenshots_one/link.png")
            link.create_system = 3
            link.external_attr = 0o120777 << 16
            with ZipFile(archive, "w") as z:
                z.writestr(
                    "screenshots_1_test_wallet/2.0_test_wallet_screenshot_Window.png", png("red", (700, 500))
                )
                z.writestr("screenshots_1_test_wallet/3.0_test_wallet_screenshot_Window.png", png("blue"))
                z.writestr("screenshots_1_test_wallet/config_dir/wallet.png", png("red"))
                z.writestr("screenshots_1_test_wallet/../escape.png", png("red"))
                z.writestr("/screenshots_1_test_wallet/absolute.png", png("red"))
                z.writestr("screenshots_1_test_wallet/bad.png", b"not a png")
                z.writestr("screenshots_1_test_wallet/log.txt", "secret")
                z.writestr(link, png("red"))
            groups = screenshots(archive, root / "images")
            self.assertEqual(list(groups), ["test_wallet"])
            self.assertEqual(len(groups["test_wallet"]), 2)
            self.assertEqual(len(list((root / "images").iterdir())), 2)
            thumbnails = list((root / "thumbnails").iterdir())
            self.assertEqual(len(thumbnails), 2)
            for thumbnail in thumbnails:
                with Image.open(thumbnail) as image:
                    self.assertLessEqual(image.width, 480)
                    self.assertLessEqual(image.height, 320)
            render(
                root / "page",
                7,
                "abcdef",
                "https://example.org/run/1",
                1,
                [
                    {"name": "Linux", "status": "failure", "archive": str(archive)},
                    {"name": "Windows", "status": "not run", "archive": str(root / "missing")},
                    {"name": "macOS", "status": "failure", "archive": str(root / "missing")},
                ],
            )
            page = (root / "page/index.html").read_text()
            self.assertIn("2 screenshots", page)
            self.assertIn('src="thumbnails/', page)
            self.assertIn('href="images/', page)
            self.assertIn("Not run.", page)
            self.assertIn("No screenshots were produced.", page)
            self.assertNotIn("wallet.png", page)
            self.assertLess(page.index("2.0_test_wallet"), page.index("3.0_test_wallet"))

    def test_gallery_orders_timestamps_and_numbered_screenshots_numerically(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "input.zip"
            names = [
                "10.0_test_order_screenshot_1.png",
                "2.9_test_order_screenshot_1.png",
                "2.1_test_order_screenshot_1.png",
                "2.01_test_order_screenshot_10.png",
                "2.010_test_order_screenshot_2.png",
                "screenshot_10.png",
                "screenshot_2.png",
            ]
            with ZipFile(archive, "w") as zipped:
                for name in names:
                    zipped.writestr(f"screenshots_test_order/{name}", png("red"))
            render(
                root / "page",
                7,
                "abcdef",
                "https://example.org/run/1",
                1,
                [{"name": "Linux", "status": "success", "archive": str(archive)}],
            )
            page = (root / "page/index.html").read_text()
            expected = [names[4], names[3], names[2], names[1], names[0], names[6], names[5]]
            positions = [page.index(f" / {name}</span>") for name in expected]
            self.assertEqual(positions, sorted(positions))

    def test_status_and_out_of_order_runs(self) -> None:
        jobs = [
            {
                "name": "tests / linux-tests (fulcrum, 3.12) / test",
                "conclusion": "success",
                "status": "completed",
            },
            {
                "name": "tests / linux-tests (cbf, 3.12) / test",
                "conclusion": "failure",
                "status": "completed",
            },
        ]
        self.assertEqual(platform_status(jobs, "linux"), "failure")
        self.assertEqual(platform_status(jobs, "windows"), "not run")
        run = {
            "id": 10,
            "head_branch": "feature",
            "head_sha": "abc",
            "head_repository": {"full_name": "owner/repo"},
            "conclusion": "success",
        }
        pr = {"state": "open", "base": {"ref": "main"}, "head": {"sha": "abc"}}
        self.assertTrue(current_run(run, pr, [run]))
        self.assertFalse(current_run(run, pr, [run, {**run, "id": 11, "conclusion": "cancelled"}]))
        self.assertFalse(current_run({**run, "conclusion": "cancelled"}, pr, [run]))
        self.assertFalse(current_run(run, {**pr, "head": {"sha": "new"}}, [run]))

    def test_attempt_and_bot_comment_updates(self) -> None:
        run = {
            "id": 10,
            "run_attempt": 1,
            "head_branch": "feature",
            "head_sha": "abc",
            "head_repository": {"full_name": "owner/repo"},
            "conclusion": "success",
        }
        pr = {"state": "open", "base": {"ref": "main"}, "head": {"sha": "abc"}}
        with (
            patch("publish.request", side_effect=[{**run, "run_attempt": 2}, pr]),
            patch("publish.pages", return_value=[run]),
        ):
            self.assertFalse(eligible(run, 7))
        unrelated = {"id": 1, "user": {"login": "someone"}, "body": MARKER}
        bot = {"id": 2, "user": {"login": "github-actions[bot]"}, "body": MARKER + " old"}
        with patch("publish.pages", return_value=[unrelated, bot]), patch("publish.request") as request:
            update_comment(7, MARKER + " new")
            request.assert_called_once_with("/issues/comments/2", "PATCH", {"body": MARKER + " new"})
        with patch("publish.pages", return_value=[unrelated]), patch("publish.request") as request:
            update_comment(7, MARKER + " new")
            request.assert_called_once_with("/issues/7/comments", "POST", {"body": MARKER + " new"})
        with patch("publish.pages", return_value=[bot]), patch("publish.request") as request:
            update_comment(7, bot["body"])
            request.assert_not_called()

    def test_cloudflare_project_and_alias_are_isolated(self) -> None:
        project: dict[str, object] = {
            "name": "test-gallery",
            "subdomain": "test-gallery.pages.dev",
            "production_branch": "main",
            "domains": [],
            "source": None,
        }
        self.assertEqual(cloudflare_project(project, "test-gallery", "pr-7"), "test-gallery.pages.dev")
        self.assertEqual(
            cloudflare_project(
                {**project, "subdomain": "test-gallery-123.pages.dev"}, "test-gallery", "pr-7"
            ),
            "test-gallery-123.pages.dev",
        )
        for unsafe in (
            {**project, "domains": ["bitcoin-safe.org"]},
            {**project, "source": {"type": "github"}},
            {**project, "production_branch": "pr-7"},
            {**project, "name": "website"},
            {**project, "subdomain": "bitcoin-safe.org"},
            {**project, "domains": None},
        ):
            with self.subTest(project=unsafe), self.assertRaises(RuntimeError):
                cloudflare_project(unsafe, "test-gallery", "pr-7")
        self.assertEqual(
            verify_alias("https://pr-7.test-gallery.pages.dev", 7, "test-gallery.pages.dev"),
            "https://pr-7.test-gallery.pages.dev/",
        )
        for url in (
            "https://bitcoin-safe.org/",
            "https://pr-8.test-gallery.pages.dev",
            "http://pr-7.test-gallery.pages.dev",
            "https://pr-7.test-gallery.pages.dev/?next=1",
        ):
            with self.subTest(url=url), self.assertRaises(RuntimeError):
                verify_alias(url, 7, "test-gallery.pages.dev")

    def test_limits_apply_across_all_platforms(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = png("red")
            archives = [root / "linux.zip", root / "windows.zip"]
            for archive in archives:
                with ZipFile(archive, "w") as zipped:
                    zipped.writestr("screenshots_test/1_test_demo_screenshot_Window.png", image)
            platforms = [
                {"name": "Linux", "status": "success", "archive": str(archives[0])},
                {"name": "Windows", "status": "success", "archive": str(archives[1])},
            ]
            limits = GalleryLimits()
            cases = [
                (replace(limits, max_entries=1), "entry limit"),
                (replace(limits, max_screenshots=1), "screenshot limit"),
                (replace(limits, max_input_bytes=len(image) * 2 - 1), "input limit"),
                (replace(limits, max_pixels=49), "pixel limit"),
                (replace(limits, max_output_bytes=1), "output size limit"),
            ]
            for i, (limit, message) in enumerate(cases):
                with self.subTest(limit=message), self.assertRaisesRegex(RuntimeError, message):
                    render(root / f"output-{i}", 7, "abc", "https://example.org", 1, platforms, limit)

    def test_bundle_allows_only_expected_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "input.zip"
            with ZipFile(archive, "w") as zipped:
                zipped.writestr("screenshots_test/1_test_demo_screenshot_Window.png", png("red"))
            target = root / "public"
            render(
                target,
                7,
                "abc",
                "https://example.org",
                1,
                [{"name": "Linux", "status": "success", "archive": str(archive)}],
            )
            validate_bundle(target)
            (target / "functions").mkdir()
            with self.assertRaisesRegex(RuntimeError, "Unexpected"):
                validate_bundle(target)
            (target / "functions").rmdir()
            (target / "thumbnails" / "bad.png").symlink_to(target / "index.html")
            with self.assertRaisesRegex(RuntimeError, "Invalid gallery image path"):
                validate_bundle(target)

    def test_redirect_strips_authorization_and_limits_download(self) -> None:
        handler = SafeRedirect()
        req = urllib.request.Request(
            "https://api.github.com/file", headers={"Authorization": "Bearer secret"}
        )
        same = handler.redirect_request(req, None, 302, "Found", Message(), "https://api.github.com/other")
        cross = handler.redirect_request(req, None, 302, "Found", Message(), "https://storage.example/file")
        downgrade = handler.redirect_request(req, None, 302, "Found", Message(), "http://api.github.com/file")
        self.assertIsNotNone(same)
        self.assertIsNotNone(cross)
        self.assertIsNotNone(downgrade)
        assert same and cross and downgrade
        self.assertEqual(same.get_header("Authorization"), "Bearer secret")
        self.assertIsNone(cross.get_header("Authorization"))
        self.assertIsNone(downgrade.get_header("Authorization"))
        response = MagicMock()
        response.headers.get.return_value = "application/zip"
        response.__enter__.return_value = response
        response.read.return_value = b"1234"
        opener = MagicMock()
        opener.open.return_value = response
        with (
            patch("urllib.request.build_opener", return_value=opener),
            self.assertRaisesRegex(RuntimeError, "download limit"),
        ):
            request("/artifact", max_bytes=3)
        response.read.assert_called_once_with(4)

    def test_publisher_import_requires_no_pillow(self) -> None:
        result = subprocess.run(
            [sys.executable, "-S", "-c", "import publish, bundle"],
            env={
                **os.environ,
                "GITHUB_REPOSITORY": "owner/repo",
                "GITHUB_TOKEN": "test",
                "PYTHONPATH": "tools/pr_screenshots",
            },
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_rejects_forged_zip_directory_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "bad.zip"
            with ZipFile(archive, "w") as zipped:
                zipped.writestr("one", "1")
                zipped.writestr("two", "2")
            data = bytearray(archive.read_bytes())
            end = data.rfind(b"PK\x05\x06")
            data[end + 8 : end + 12] = b"\x01\x00\x01\x00"
            archive.write_bytes(data)
            with self.assertRaisesRegex(RuntimeError, "entry count"):
                check_archive(archive, GalleryBudget(GalleryLimits()))

    def test_download_budget_is_shared_between_artifacts(self) -> None:
        run = {"id": 1, "run_attempt": 1}
        artifacts = [
            {"name": f"cbf-screenshots-3.12-{platform}-1", "expired": False, "size_in_bytes": 5, "id": i}
            for i, platform in enumerate(("ubuntu-22.04", "windows-latest"))
        ]
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, {"SCREENSHOT_MAX_DOWNLOAD_BYTES": "9"}),
        ):
            with (
                patch("publish.pages", side_effect=[[], artifacts]),
                patch("publish.request", return_value=b"12345"),
            ):
                with self.assertRaisesRegex(RuntimeError, "download limit"):
                    prepare(run, {"number": 7}, Path(tmp) / "public")

    def test_workspace_cannot_include_wrangler_functions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workspace = root / "gallery-work"
            public = workspace / "public"
            public.mkdir(parents=True)
            (public / "index.html").write_text("gallery")
            validate_workspace(workspace)
            (workspace / "functions").mkdir()
            with self.assertRaisesRegex(RuntimeError, "workspace"):
                validate_workspace(workspace)

    def test_deployment_rechecks_current_run_before_ready(self) -> None:
        run = {
            "id": 1,
            "event": "pull_request",
            "conclusion": "success",
            "head_repository": {"full_name": "owner/repo"},
            "head_sha": "a" * 40,
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            event = root / "event.json"
            event.write_text(json.dumps({"workflow_run": run}))
            env = {
                "GITHUB_EVENT_PATH": str(event),
                "GITHUB_OUTPUT": str(root / "output"),
                "CLOUDFLARE_SCREENSHOT_PROJECT": "gallery",
            }
            with (
                patch.dict(os.environ, env),
                patch.object(sys, "argv", ["publish.py", "verify"]),
                patch("publish.find_pr", return_value={"number": 7}),
                patch("publish.eligible", side_effect=[True, False]),
                patch("publish.verify_project", return_value="gallery.pages.dev"),
                patch("bundle.validate_workspace"),
            ):
                main()
                self.assertFalse((root / "output").exists())

    def test_bundle_rejects_invalid_data_and_missing_thumbnail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "input.zip"
            with ZipFile(archive, "w") as zipped:
                zipped.writestr("screenshots_test/1_test_demo_screenshot_Window.png", png("red"))
            target = root / "public"
            render(
                target,
                7,
                "abc",
                "https://example.org",
                1,
                [{"name": "Linux", "status": "success", "archive": str(archive)}],
            )
            image = next((target / "images").iterdir())
            original = image.read_bytes()
            image.write_bytes(b"not a png")
            with self.assertRaisesRegex(RuntimeError, "non-PNG"):
                validate_bundle(target)
            image.write_bytes(png("blue"))
            with self.assertRaisesRegex(RuntimeError, "hash mismatch"):
                validate_bundle(target)
            image.write_bytes(original)
            next((target / "thumbnails").iterdir()).unlink()
            with self.assertRaisesRegex(RuntimeError, "missing thumbnails"):
                validate_bundle(target)

    def test_individual_limits_fail_instead_of_publishing_partially(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "input.zip"
            with ZipFile(archive, "w") as zipped:
                zipped.writestr("screenshots_test/1_test_demo_screenshot_Window.png", png("red"))
            for constant, message in (
                ("MAX_IMAGE_BYTES", "input size limit"),
                ("MAX_IMAGE_PIXELS", "pixel limit"),
            ):
                with patch(f"gallery.{constant}", 1), self.assertRaisesRegex(RuntimeError, message):
                    screenshots(archive, root / "images")


if __name__ == "__main__":
    unittest.main()
