#
# Bitcoin-Safe
# Copyright (C) 2023-2026 Andreas Griffin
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

from typing import Literal

APP_NAME = "Bitcoin-Safe"
APP_WEBSITE = "www.Bitcoin-Safe.org"
# Keep the historical app bundle filename so Finder replaces existing installs
# when users drag the rebranded application into the Applications folder.
MACOS_BUNDLE_NAME = "Bitcoin Safe.app"
MACOS_BUNDLE_IDENTIFIER = "org.bitcoin-safe.BitcoinSafe"
# Keep the historical Windows installation identity so upgrades replace existing
# installations instead of creating a second installation.
WINDOWS_INSTALL_IDENTITY = "Bitcoin Safe"

# change the min relay fee rate to 0.1, once core >=v30 is adopted by most (including electrum servers)
MIN_RELAY_FEE = 1.0
# Fee rates from a remote mempool service must never exceed this local limit.
MAX_FEE_RATE = 1000.0
LOCAL_TX_LAST_SEEN = 0
INFINITE_SYMBOL_TYPE = Literal["∞"]
INFINITE_SYMBOL: INFINITE_SYMBOL_TYPE = "∞"
CONTACT_EMAIL = "info@bitcoin-safe.org"
SUPPORT_EMAIL = "support@bitcoin-safe.org"
FEEDBACK_EMAIL = "feedback@bitcoin-safe.org"
ANDREAS_GRIFFIN_EMAIL = "andreasgriffin@proton.me"
BUG_REPORT_EMAIL = ANDREAS_GRIFFIN_EMAIL
FORM_LABEL_FIELD_SPACING = 20
LOGO_NAME = "logo-simple-padded.svg"
PLUGINS_ICON_NAME = "bi--puzzle-padded.svg"
