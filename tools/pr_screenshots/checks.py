#
# Bitcoin-Safe
# Copyright (C) 2026 Andreas Griffin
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
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

from PIL import Image

from collect import collect
from gallery import render, screenshots

with patch.dict(os.environ, {"GITHUB_REPOSITORY": "owner/repo", "GITHUB_TOKEN": "test"}):
    from publish import (
        MARKER,
        cloudflare_project,
        current_run,
        eligible,
        platform_status,
        update_comment,
        verify_alias,
    )


def png(color: str, size: tuple[int, int] = (5, 5)) -> bytes:
    data = io.BytesIO()
    Image.new("RGB", size, color).save(data, format="PNG")
    return data.getvalue()


class GalleryTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
