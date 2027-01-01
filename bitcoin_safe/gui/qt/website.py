"""Language-aware links to the Bitcoin Safe website."""

from urllib.parse import urlsplit, urlunsplit

from bitcoin_safe_lib.util_os import webopen
from PyQt6.QtCore import QLocale

from bitcoin_safe.app_metadata import APP_METADATA

# Website language prefixes, as published in the site's alternate-language links.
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
WEBSITE_LANGUAGES = {
    "en",
    "es",
    "fr",
    "ko",
    "ru",
    "ca",
    "ar",
    "th",
    "zh",
    "hi",
    "it",
    "de",
    "my",
    "ja",
    "fa",
    "pt",
    "pl",
    "id",
    "tr",
    "uk",
    "pt-br",
    "bn",
    "sv",
    "ta",
    "vi",
}


def homepage_url(url: str, language_code: str | None = None) -> str:
    """Build a localized homepage URL from a path, preserving query and fragment.

    For example, pt_BR uses /pt-br/, while de_DE uses /de/. Unknown languages
    fall back to English; URLs on other domains are left alone.
    """
    parts = urlsplit(url)
    homepage = urlsplit(APP_METADATA.homepage)
    if parts.netloc or parts.scheme:
        if parts.scheme not in {"http", "https"} or parts.netloc.lower().removeprefix("www.") != (
            homepage.netloc.lower().removeprefix("www.")
        ):
            return url
    else:
        parts = parts._replace(scheme=homepage.scheme, netloc=homepage.netloc)
    locale = (language_code or QLocale().name()).replace("_", "-").lower()
    language = locale if locale in WEBSITE_LANGUAGES else locale.split("-")[0]
    if language not in WEBSITE_LANGUAGES:
        language = "en"
    path = parts.path.lstrip("/")
    first, separator, remainder = path.partition("/")
    if first.lower() in WEBSITE_LANGUAGES:
        path = remainder if separator else ""
    return urlunsplit((parts.scheme, parts.netloc, f"/{language}/{path}", parts.query, parts.fragment))


def open_homepage(url: str = "") -> bool:
    """Open a website link using the current application language."""
    return webopen(homepage_url(url))
