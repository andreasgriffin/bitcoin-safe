#
# Bitcoin-Safe
# Copyright (C) 2025-2026 Andreas Griffin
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

from __future__ import annotations

import sys
from dataclasses import dataclass
from html import escape
from typing import cast

from bitcoin_safe_lib.gui.qt.signal_tracker import SignalProtocol
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QFont, QMouseEvent, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from bitcoin_safe import __version__
from bitcoin_safe.bitcoin_quotes import BitcoinQuote, get_random_quote
from bitcoin_safe.constants import APP_NAME, LOGO_NAME
from bitcoin_safe.gui.qt.util import get_icon_path, svg_tools
from bitcoin_safe.html_utils import link
from bitcoin_safe.util_os import webopen


class LicenseDialog(QDialog):
    def __init__(self, parent=None):
        """Initialize instance."""
        super().__init__(parent)
        self.setWindowTitle(self.tr("License Info"))
        self.setWindowIcon(svg_tools.get_QIcon(LOGO_NAME))
        self.setModal(True)
        self.initUI()

    def initUI(self):
        """InitUI."""
        layout = QVBoxLayout(self)

        # Create a QWidget to hold the content
        content_widget = QWidget()
        content_layout = QVBoxLayout(content_widget)

        # Adding QLabel
        label = QLabel(
            """                       
<p><b>{app_name}</b></p>

<p>{app_name}: A desktop software for managing your cold storage wallets.<br>
Copyright (C) 2024  Andreas Griffin</p>

<p>This program is free software: you can redistribute it and/or modify<br>
it under the terms of version 3 of the GNU General Public License as<br>
published by the Free Software Foundation.</p>

<p>This program is distributed in the hope that it will be useful,<br>
but WITHOUT ANY WARRANTY; without even the implied warranty of<br>
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the<br>
GNU General Public License for more details.</p>

<p>You should have received a copy of the GNU General Public License<br>
along with this program.  If not, see {link}.</p>
                       
<p>THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS
BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN
ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN
CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.          </p>             
                       
<p><b>Included libraries and software components</b></p>                       
<p><b>UR</b></p>                       

    <p>This software uses the 'ur' library, copyrighted by Foundation Devices, Inc. &copy; 2020. The 'ur' library is provided under the BSD-2-Clause Plus Patent License. The terms of this license permit redistribution and use in source and binary forms, with or without modification, subject to the following conditions:</p>
    <ol>
        <li>Redistributions of the source code must retain the above copyright notice, this list of conditions, and the following disclaimer.</li>
        <li>Redistributions in binary form must reproduce the above copyright notice, this list of conditions, and the following disclaimer in the documentation and/or other materials provided with the distribution.</li>
    </ol>
    <p>THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDERS OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES.</p>

<p><b>Electrum</b></p>                                       


<p>Electrum - lightweight Bitcoin client<br>
Copyright (C) 2023 The Electrum Developers</p>    

<p>Permission is hereby granted, free of charge, to any person
obtaining a copy of this software and associated documentation files
(the "Software"), to deal in the Software without restriction,
including without limitation the rights to use, copy, modify, merge,
publish, distribute, sublicense, and/or sell copies of the Software,
and to permit persons to whom the Software is furnished to do so,
subject to the following conditions:</p>    

<p>The above copyright notice and this permission notice shall be
included in all copies or substantial portions of the Software.</p>    

<p>THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS
BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN
ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN
CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.</p>    

<p><b>GeoIP rough location data</b></p>

<p>This software includes rough IP geolocation data generated from two open datasets:</p>

<p><b>DB-IP City Lite</b><br>
Contains IP geolocation data from DB-IP (https://db-ip.com).<br>
License: Creative Commons Attribution 4.0 International (CC BY 4.0)<br>
https://creativecommons.org/licenses/by/4.0/</p>

<p><b>Natural Earth country geometries</b><br>
Contains country geometry data from Natural Earth.<br>
License: Public Domain<br>
https://www.naturalearthdata.com/about/terms-of-use/</p>
                    
                       """.format(
                app_name=APP_NAME,
                link=link("https://www.gnu.org/licenses/gpl-3.0.html"),
            ),
            self,
        )
        label.setOpenExternalLinks(True)  # Allows opening links
        label.setTextFormat(Qt.TextFormat.RichText)  # Set text as rich text
        label.setWordWrap(True)
        content_layout.addWidget(label)

        # Create a QScrollArea
        scroll_area = QScrollArea(self)
        scroll_area.setWidgetResizable(True)  # Important to make the scroll area adapt to the content
        scroll_area.setWidget(content_widget)
        layout.addWidget(scroll_area)

        # Adding QDialogButtonBox
        button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        button_box.accepted.connect(self.accept)
        layout.addWidget(button_box)

        self.setLayout(layout)


@dataclass(frozen=True)
class UpdateStatus:
    is_checked: bool
    has_update: bool
    latest_version: str | None
    manage_updates: bool = False
    no_compatible_update: bool = False


class RandomQuoteLabel(QLabel):
    _refresh_href = "bitcoin-safe://next"

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent=parent)
        self._current_quote: BitcoinQuote | None = None

        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(True)
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.setOpenExternalLinks(False)
        self.setToolTip(self.tr("Click the quote or the link below to show another item"))
        self.setMaximumWidth(420)
        self.linkActivated.connect(self._handle_link_activated)

        self.refresh_quote()

    def refresh_quote(self) -> None:
        self._current_quote = get_random_quote(self._current_quote)
        if self._current_quote.url:
            self.unsetCursor()
        else:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setText(self._format_quote(self._current_quote))

    def mousePressEvent(self, ev: QMouseEvent | None) -> None:
        if (
            ev
            and ev.button() == Qt.MouseButton.LeftButton
            and self._current_quote
            and not self._current_quote.url
        ):
            self.refresh_quote()
            ev.accept()
            return
        super().mousePressEvent(ev)

    def _handle_link_activated(self, href: str) -> None:
        if href == self._refresh_href:
            self.refresh_quote()
            return
        webopen(href)
        self.refresh_quote()

    def _format_quote(self, quote: BitcoinQuote) -> str:
        if quote.url:
            return self._format_resource(quote)
        return self._format_quote_entry(quote)

    def _format_quote_entry(self, quote: BitcoinQuote) -> str:
        escaped_quote = escape(quote.title)
        escaped_author = escape(quote.author)
        return (
            '<div style="text-align: center;">'
            f'<span style="font-style: italic;">{escaped_quote}</span><br>'
            f"<span>{escaped_author}</span>"
            "</div>"
        )

    def _format_resource(self, resource: BitcoinQuote) -> str:
        escaped_title = escape(resource.title)
        escaped_author = escape(resource.author)
        return (
            '<div style="text-align: center;">'
            f'<a href="{escape(resource.url or "")}">{escaped_title}</a><br>'
            f"<span>{escaped_author}</span>"
            "</div>"
        )


class AboutTab(QWidget):
    signal_update_action_requested = cast(SignalProtocol[[]], pyqtSignal())

    def __init__(
        self,
        license_dialog: LicenseDialog,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent=parent)

        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        layout.setSpacing(10)

        logo_label = QLabel(parent=self)
        logo_label.setPixmap(QPixmap(get_icon_path("logo-padded.png")))
        logo_label.setFixedSize(96, 96)
        logo_label.setScaledContents(True)

        title_label = QLabel(APP_NAME, parent=self)
        title_font = QFont()
        title_font.setPointSize(20)
        title_font.setBold(True)
        title_label.setFont(title_font)
        title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        tagline_label = QLabel(self.tr("A secure bitcoin savings wallet for everyone."), parent=self)
        tagline_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tagline_label.setWordWrap(True)

        version_label = QLabel(
            self.tr("Version {version}").format(version=__version__),
            parent=self,
        )
        version_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        version_row_widget = QWidget(parent=self)
        version_row_layout = QHBoxLayout(version_row_widget)
        version_row_layout.setContentsMargins(0, 0, 0, 0)
        version_row_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        version_status_label = QLabel(self.tr("(newest version)"), parent=self)
        version_status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        version_status_label.setVisible(False)

        update_button = QPushButton(self.tr("Update available"), parent=self)
        update_button.setVisible(False)
        update_button.clicked.connect(self._handle_update_clicked)

        version_row_layout.addWidget(version_label)
        version_row_layout.addWidget(version_status_label)
        version_row_layout.addWidget(update_button)

        foss_label = QLabel(self.tr("FOSS - Free & Open Source Software"), parent=self)
        foss_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        show_reproducible_label = sys.platform.startswith(("linux", "win"))
        reproducible_label = QLabel(
            self.tr("Binaries are {link}.").format(
                link=link(
                    "https://walletscrutiny.com/desktop/bitcoin.safe/",
                    self.tr("reproducible"),
                )
            ),
            parent=self,
        )
        reproducible_label.setHidden(not show_reproducible_label)
        reproducible_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        reproducible_label.setTextFormat(Qt.TextFormat.RichText)
        reproducible_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        reproducible_label.setOpenExternalLinks(True)

        licence_label = QLabel(f'<a href="#">{self.tr("Licence")}</a>', parent=self)
        licence_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        licence_label.setTextFormat(Qt.TextFormat.RichText)
        licence_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        licence_label.setCursor(Qt.CursorShape.PointingHandCursor)
        licence_label.linkActivated.connect(license_dialog.exec)

        quote_label = RandomQuoteLabel(parent=self)

        layout.addStretch()
        layout.addWidget(logo_label, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title_label)
        layout.addWidget(tagline_label)
        layout.addSpacing(6)
        layout.addWidget(version_row_widget)
        layout.addSpacing(6)
        layout.addWidget(foss_label)
        layout.addWidget(reproducible_label)
        layout.addWidget(licence_label)
        layout.addSpacing(6)
        layout.addWidget(quote_label, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addStretch()

        self._version_status_label = version_status_label
        self._update_button = update_button
        self.set_update_status(UpdateStatus(is_checked=False, has_update=False, latest_version=None))

    def set_update_status(self, status: UpdateStatus) -> None:
        """Set the update status for the version row."""
        has_update = status.has_update and bool(status.latest_version)
        show_status = status.is_checked and not has_update and not status.manage_updates
        self._version_status_label.setText(
            self.tr("(no compatible update)") if status.no_compatible_update else self.tr("(newest version)")
        )
        self._version_status_label.setVisible(show_status)
        self._update_button.setVisible(has_update or status.manage_updates)
        if status.manage_updates:
            self._update_button.setText(
                self.tr("New release available") if has_update else self.tr("Manage updates")
            )
        elif has_update and status.latest_version:
            self._update_button.setText(
                self.tr("Update to {version} available").format(version=status.latest_version)
            )

    def _handle_update_clicked(self) -> None:
        self.signal_update_action_requested.emit()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    dialog = LicenseDialog()
    dialog.show()
    sys.exit(app.exec())
