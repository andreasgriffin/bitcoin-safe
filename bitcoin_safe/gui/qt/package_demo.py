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

"""Fixed, regtest-only tour for packaged application screenshots."""

import json
from pathlib import Path
from time import monotonic
from typing import TypedDict

import bdkpython as bdk
from PyQt6.QtCore import QEventLoop, QPoint, Qt, QTimer
from PyQt6.QtGui import QColor, QImage, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication, QSplitter, QToolTip, QWidget

from bitcoin_safe.config import UserConfig
from bitcoin_safe.constants import APP_NAME
from bitcoin_safe.gui.qt.address_dialog import AddressDialog
from bitcoin_safe.gui.qt.demo_video import FPS, DemoVideo
from bitcoin_safe.gui.qt.main import MainWindow
from bitcoin_safe.gui.qt.my_treeview import MyItemDataRole
from bitcoin_safe.gui.qt.qt_wallet import QTWallet
from bitcoin_safe.gui.qt.ui_tx.ui_tx_viewer import UITx_Viewer
from bitcoin_safe.gui.qt.wizard.wizard import TutorialStep, Wizard
from bitcoin_safe.gui.qt.wizard.wizard_step_setup import WalletSetupOptions
from bitcoin_safe.hardware_signers import HardwareSigners
from bitcoin_safe.network_config import Peer, PeerSelectionMode, get_mempool_url
from bitcoin_safe.pythonbdk_types import BlockchainType
from bitcoin_safe.theme import ThemeMode, apply_theme_mode
from bitcoin_safe.wallet import ProtoWallet, Wallet

WALLET_NAME = "Cold Wallet"


class Scenario(TypedDict):
    labels: dict[str, str]
    descriptor: str
    recipients: dict[str, str]
    balance: int
    port: int


def wait(ms: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


class Recorder:
    def __init__(self, window: MainWindow, media: Path):
        self.window = window
        self.media = media
        self.position = window.rect().center()
        self.foreground: QWidget = window
        self.index = 0
        self.video = DemoVideo(self.framed_window())
        self.previous: QPixmap | None = None
        self.on_card = False
        self.transition = False

    def framed_window(self) -> QPixmap:
        """Capture the native frame for both gallery stills and video."""
        # macOS can temporarily move focus away while the wallet opens.
        failure = "Wallet capture timed out"
        for attempt in range(50):
            if attempt:
                wait(100)
            if modal := QApplication.activeModalWidget():
                failure = f"Wallet blocked by {type(modal).__name__}"
                continue
            if not self.foreground.isActiveWindow():
                failure = "Wallet window did not regain focus"
                self.foreground.raise_()
                self.foreground.activateWindow()
                continue
            screen = self.window.screen()
            frame = self.window.frameGeometry()
            if not screen or not screen.geometry().contains(frame) or frame == self.window.geometry():
                raise RuntimeError("Capture requires a window manager and room for the whole window")
            if not frame.contains(self.foreground.frameGeometry()):
                raise RuntimeError("Address details extend outside the wallet capture")
            origin = frame.topLeft() - screen.geometry().topLeft()
            image = screen.grabWindow(x=origin.x(), y=origin.y(), width=frame.width(), height=frame.height())
            if not image.isNull():
                return image
            failure = "Native screen capture returned a null pixmap"
        raise RuntimeError(f"{failure} ({QApplication.platformName()})")

    @staticmethod
    def save_ppm(image: QPixmap, path: Path) -> None:
        # Avoid packaged Qt image codecs for both stills and video.
        rgb = image.toImage().convertToFormat(QImage.Format.Format_RGB888)
        width, height = rgb.width(), rgb.height()
        stride = rgb.bytesPerLine()
        data = rgb.constBits().asstring(rgb.sizeInBytes())
        with path.open("wb") as stream:
            stream.write(f"P6\n{width} {height}\n255\n".encode("ascii"))
            for row in range(height):
                stream.write(data[row * stride : row * stride + width * 3])

    def frame(self, screenshot: int = 0) -> None:
        if self.window.notification_bar_testnet.isVisible():
            raise RuntimeError("Regtest banner still visible")
        image = self.framed_window()
        if screenshot:
            self.save_ppm(image, self.media / f"{screenshot:02}.ppm")
        offset = self.window.geometry().topLeft() - self.window.frameGeometry().topLeft()
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor("#1976d2"))
        painter.setBrush(QColor(25, 118, 210, 65))
        painter.drawEllipse(self.position + offset, 10, 10)
        painter.end()
        self.write(self.video.compose(image))

    def scene(self, caption: str, subtitle: str = "") -> None:
        wait(150)  # Let Qt paint the new tab before the transition.
        self.video.caption = caption
        self.video.subtitle = subtitle
        self.transition = True

    def card(
        self, title: str = APP_NAME, subtitle: str = "Secure Bitcoin Wallet Management", closing: bool = False
    ) -> None:
        self.video.caption = ""
        self.transition = True
        image = self.video.card(title, subtitle, closing)
        for _ in range(3 * FPS):
            self.write(image)

    def write(self, image: QPixmap) -> None:
        if self.transition and self.previous is not None:
            # Dissolve over half a second without pausing the application.
            steps = FPS // 2
            for i in range(1, steps):
                # Keep the caption legible by dissolving only the window
                # between scenes. Title cards use the entire canvas.
                blend = image.copy()
                painter = QPainter(blend)
                if self.video.caption and not self.on_card:
                    painter.setClipRect(
                        0, self.video.banner_height, self.video.size.width(), self.video.size.height()
                    )
                painter.setOpacity(1 - i / steps)
                painter.drawPixmap(0, 0, self.previous)
                painter.end()
                self.save_frame(blend)
        self.transition = False
        self.on_card = not self.video.caption
        self.previous = image
        self.save_frame(image)

    def save_frame(self, image: QPixmap) -> None:
        self.save_ppm(image, self.media / f"frame{self.index:04}.ppm")
        self.index += 1

    def move(self, target: QWidget, point: QPoint | None = None) -> None:
        start = self.position
        # Address details live in a separate native window.
        local = target.rect().center() if point is None else point
        end = self.window.mapFromGlobal(target.mapToGlobal(local))
        for i in range(1, FPS + 1):
            t = i / FPS
            self.position = start + (end - start) * (t * t * (3 - 2 * t))
            self.frame()
            wait(60)

    def hold(self, screenshot: int = 0, seconds: int = 3) -> None:
        for i in range(seconds * FPS):
            self.frame(screenshot if i == seconds * FPS - 1 else 0)
            wait(60)


def tour(window: MainWindow, root: Path, scenario: Scenario) -> None:
    window.notification_bar_testnet.close()
    tab = open_funded_wallet(window, root, scenario)
    recorder = Recorder(window, root / "media")
    recorder.card()
    recorder.scene("Check your transaction history")
    recorder.hold(1, seconds=1)
    history = tab.history_list
    model = history.model()
    if not model or not (viewport := history.viewport()):
        raise RuntimeError("Transaction history unavailable")
    deposit = model.index(model.rowCount() // 2, history.Columns.LABEL)
    recorder.move(viewport, history.visualRect(deposit).center())
    history.setCurrentIndex(deposit)
    recorder.hold(seconds=2)
    if not tab.wallet_balance_chart.highlight_series.count():
        raise RuntimeError("Selected deposit missing from balance chart")
    show_address_details(tab, recorder)
    recorder.scene("Categorize addresses for college savings, business and more")
    recorder.move(tab.address_node.header_row)
    tab.address_node.select()
    recorder.hold(5, seconds=2)
    preview_payment(tab, recorder, scenario["recipients"]["Default"])
    plugins = tab.get_plugins_node()
    if not plugins:
        raise RuntimeError("Wallet plugins unavailable")
    recorder.move(plugins.header_row)
    plugins.select()
    recorder.scene("Add plugins for business and collaboration")
    recorder.hold(4)
    show_wallet_templates(window, recorder)
    recorder.card(closing=True)
    (root / "video.json").write_text(json.dumps({"frames": recorder.index, "fps": FPS}))


def open_funded_wallet(window: MainWindow, root: Path, scenario: Scenario) -> QTWallet:
    proto = ProtoWallet.from_descriptor(WALLET_NAME, scenario["descriptor"], bdk.Network.REGTEST)
    wallet = Wallet.from_protowallet(proto, window.config, window.loop_in_thread, default_category="Default")
    wallet.keystores[0].hardware_signer_id = HardwareSigners.jade_plus.id
    for txid, label in scenario["labels"].items():
        wallet.labels.set_tx_label(txid, label)
    for category, address in scenario["recipients"].items():
        wallet.labels.add_category(category)
        wallet.labels.set_addr_category(address, category)
    tab = QTWallet(
        wallet,
        window.config,
        window.wallet_functions,
        window.mempool_manager,
        window.fx,
        window.loop_in_thread,
        file_path=str(root / f"{WALLET_NAME}.wallet"),
        parent=window,
        external_registry=window.external_registry,
    )
    tab.save_to(tab.file_path)
    window.add_qt_wallet(tab)
    window.welcome_screen.remove_me()
    tab.sync()
    deadline = monotonic() + 90
    while wallet.get_balance().confirmed != scenario["balance"] or tab.should_show_initial_sync_placeholder():
        if monotonic() > deadline:
            raise TimeoutError(f"Demo wallet sync failed: {wallet.get_balance()}")
        wait(250)
    wait(1500)
    splitter = tab.history_tab.findChild(QSplitter)
    if splitter:
        splitter.setSizes([310, 450])
    return tab


def show_address_details(tab: QTWallet, recorder: Recorder) -> None:
    receive = tab.quick_receive.group_boxes[0]
    recorder.scene("Copy a receiving address", "Choose a category and copy its address to the clipboard.")
    recorder.move(receive.copy_button)
    receive.copy_button.click()
    wait(300)  # The clipboard confirmation appears on a delayed Qt timer.
    # Keep the native tooltip inside the capture, next to the recorded pointer,
    # without moving the user's system cursor or triggering a second hover tip.
    for widget in QApplication.topLevelWidgets():
        if widget.isVisible() and widget.windowType() == Qt.WindowType.ToolTip:
            widget.move(recorder.window.mapToGlobal(recorder.position) + QPoint(-widget.width(), 16))
    recorder.hold(seconds=3)
    QToolTip.hideText()
    wait(350)
    recorder.move(receive.details_button)
    receive.details_button.click()
    wait(150)
    dialog = next(
        (
            widget
            for widget in QApplication.topLevelWidgets()
            if isinstance(widget, AddressDialog) and widget.isVisible() and widget.address == receive.address
        ),
        None,
    )
    if not dialog or not dialog.tab_advanced or not dialog.tab_validate:
        raise RuntimeError("Address details or signing and validation tabs unavailable")
    recorder.foreground = dialog
    tabs = dialog.recipient_tabs
    bar = tabs.tabBar()
    if not bar:
        raise RuntimeError("Address tab bar unavailable")
    for page, caption in (
        (dialog.tab_advanced, "Sign message with this address."),
        (dialog.tab_validate, "Validate on your hardware signer (USB or QR)."),
    ):
        recorder.scene(caption)
        index = tabs.indexOf(page)
        recorder.move(bar, bar.tabRect(index).center())
        tabs.setCurrentWidget(page)
        wait(150)
        if not page.isVisible():
            raise RuntimeError(f"Could not open the {tabs.tabText(index)} tab")
        recorder.hold(7 if page is dialog.tab_validate else 0, seconds=2)
    recorder.move(dialog.close_button)
    dialog.close_button.click()
    recorder.foreground = recorder.window


def preview_payment(tab: QTWallet, recorder: Recorder, funding_address: str) -> None:
    wallet = tab.wallet
    recorder.move(tab.send_node.header_row)
    tab.send_node.select()
    recorder.scene("Send easily")
    recorder.hold(seconds=1)
    creator = tab.uitx_creator
    recipient = creator.recipients.get_recipient_group_boxes()[0]
    recorder.move(recipient)
    recipient.address = str(wallet.get_address(force_new=True).address)
    recorder.hold(seconds=1)
    recipient.label = "Savings"
    recipient.amount = 7_250_000
    recorder.move(creator.button_toggle_source)
    creator.button_toggle_source.click()
    recorder.hold(seconds=1)
    creator.column_inputs.checkBox_manual_coin_select.setChecked(True)
    wait(400)
    # Use the largest deposit in Default, keeping other categories separate.
    largest = max(
        (coin for coin in wallet.get_all_utxos() if coin.address == funding_address),
        key=lambda coin: coin.txout.value.to_sat(),
    )
    creator.utxo_list.select_rows(
        [largest.outpoint],
        creator.utxo_list.key_column,
        role=MyItemDataRole.ROLE_KEY,
        scroll_to_last=True,
    )
    recorder.scene("Optional UTXO selection")
    recorder.hold(6, seconds=2)
    recorder.move(creator.button_ok)
    creator.button_ok.click()
    deadline = monotonic() + 15
    while not (viewer := recorder.window.findChild(UITx_Viewer)) or not viewer.isVisible():
        if monotonic() > deadline:
            raise TimeoutError("PSBT viewer did not open")
        wait(100)
    if len(viewer.extract_tx().input()) != 1:
        raise RuntimeError("Expected a single-input PSBT")
    recorder.scene("Sign with hardware signer")
    recorder.hold(seconds=2)
    diagram = next(button for button in viewer.header_button_group.buttons() if button.text() == "Diagram")
    recorder.move(diagram)
    diagram.click()
    recorder.scene("Transaction visualization")
    recorder.hold(2, seconds=2)


def show_wallet_templates(window: MainWindow, recorder: Recorder) -> None:
    recorder.card("Create a new wallet", "Follow the setup wizard step by step")
    setup = window.open_qtprotowallet_setup((1, 1), "Family Vault", show_tutorial=True)
    if not setup or not isinstance(setup.wizard, Wizard):
        raise RuntimeError("Could not open setup wizard")
    recorder.scene("Single signature · One signer")
    options = setup.wizard.tab_generators[TutorialStep.wallet_setup]
    if not isinstance(options, WalletSetupOptions):
        raise RuntimeError("Wallet templates unavailable")
    recorder.hold(seconds=2)
    multisig = options.template_options[WalletSetupOptions.WalletTemplate.two_of_three]
    recorder.move(multisig)
    multisig.signal_selected.emit(multisig.template)
    recorder.scene("Multisignature · Two of three signers")
    recorder.hold(3)
    window.close_tab(setup.tabs)


def run_demo(app: QApplication, directory: str) -> None:
    root = Path(directory)
    (root / "media").mkdir()
    UserConfig.config_dir = root / "profile"
    UserConfig.config_dir.mkdir()
    UserConfig.config_file = UserConfig.config_dir / "demo.conf"
    UserConfig.window_properties_config_file = UserConfig.config_dir / "window.conf"
    config = UserConfig()
    config.network = bdk.Network.REGTEST
    config.theme_mode = ThemeMode.LIGHT
    config.language_code = "en"
    scenario: Scenario = json.loads((root / "scenario.json").read_text())
    network = config.network_config
    # Show live mainnet fees while the wallet syncs only with the local regtest node.
    network.mempool_url = get_mempool_url(bdk.Network.BITCOIN)["default"]
    network.server_type = BlockchainType.CompactBlockFilter
    network.cbf_connections = 1
    network.peer_selection_mode = PeerSelectionMode.only_configured
    network.configured_peers.append(Peer.parse(url=f"127.0.0.1:{scenario['port']}", network=config.network))
    apply_theme_mode(app, config.theme_mode)
    window = MainWindow(config=config, package_demo=True)
    window.resize(1200, 760)
    window.show()
    window.raise_()
    window.activateWindow()
    try:
        wait(500)
        # Leave room for native borders even on smaller Windows runner desktops.
        if screen := window.screen():
            available = screen.availableGeometry()
            decorations = window.frameGeometry().size() - window.size()
            window.resize(window.size().boundedTo(available.size() - decorations))
            frame = window.frameGeometry()
            frame.moveCenter(available.center())
            window.move(frame.topLeft())
            print(f"Wallet tour window: {window.width()}x{window.height()}, available: {available.size()}")
        tour(window, root, scenario)
    finally:
        window.close()
