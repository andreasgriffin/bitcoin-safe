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

import pytest
from PyQt6.QtCore import QLocale

from bitcoin_safe.app_metadata import APP_METADATA
from bitcoin_safe.gui.qt.website import homepage_url


@pytest.mark.parametrize(
    ("language", "prefix"),
    [
        ("it_IT", "it"),
        ("de-DE", "de"),
        ("pt_BR", "pt-br"),
        ("pt_PT", "pt"),
        ("zh_CN", "zh"),
        ("bn_BD", "bn"),
        ("vi_VN", "vi"),
        ("unknown", "en"),
    ],
)
def test_website_language_mapping(language: str, prefix: str) -> None:
    assert homepage_url("knowledge/example/?a=1#section", language) == (
        f"{APP_METADATA.homepage}/{prefix}/knowledge/example/?a=1#section"
    )


def test_homepage_url_handles_unprefixed_and_external_links() -> None:
    assert homepage_url("https://www.bitcoin-safe.org/download/", "it_IT") == (
        "https://www.bitcoin-safe.org/it/download/"
    )
    assert homepage_url("https://bitcoin-safe.org/pt-br/", "de_DE") == "https://bitcoin-safe.org/de/"
    assert homepage_url("https://example.org/en/page", "de_DE") == "https://example.org/en/page"
    assert homepage_url("download/", "it_IT") == f"{APP_METADATA.homepage}/it/download/"


def test_homepage_url_uses_current_application_locale() -> None:
    previous = QLocale()
    try:
        QLocale.setDefault(QLocale("it_IT"))
        assert homepage_url("") == f"{APP_METADATA.homepage}/it/"
        QLocale.setDefault(QLocale("pt_BR"))
        assert homepage_url("") == f"{APP_METADATA.homepage}/pt-br/"
    finally:
        QLocale.setDefault(previous)


def test_donation_link_placeholder_in_compiled_translations() -> None:
    from pathlib import Path

    from PyQt6.QtCore import QTranslator

    source = (
        "{app_name} is community funded. Your support keeps development independent, "
        "lets us ship new features, and improves security reviews. Larger supporters "
        "can be featured on our <a href='{url}'>supporters page</a>."
    )
    locales = Path("bitcoin_safe/gui/locales")
    for catalog in locales.glob("app_*.qm"):
        translator = QTranslator()
        assert translator.load(str(catalog)), catalog
        translation = translator.translate("DonateDialog", source)
        assert "{url}" in translation, catalog
        assert "{app_name}" in translation, catalog


def test_homepage_address_is_centralized() -> None:
    from dataclasses import replace
    from unittest.mock import patch

    from bitcoin_safe.gui.qt import website

    with patch.object(website, "APP_METADATA", replace(APP_METADATA, homepage="https://example.org")):
        assert website.homepage_url("knowledge/", "it_IT") == "https://example.org/it/knowledge/"
        assert (
            website.homepage_url("https://example.org/en/guide/", "de_DE") == "https://example.org/de/guide/"
        )
