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

from __future__ import annotations

import asyncio
import importlib
import py_compile
import shutil
import sys
import threading
import zipfile
from collections.abc import Callable, Coroutine
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace, TracebackType
from typing import Any
from unittest.mock import patch

import bdkpython as bdk
import pysequoia
import pytest
from bitcoin_safe_lib.async_tools.loop_in_thread import ExcInfo, MultipleStrategy
from bitcoin_safe_lib.gui.qt.spinning_button import SpinningButton
from bitcoin_safe_lib.proxy_info import ProxyInfo
from bitcoin_safe_lib.storage import BaseSaveableClass
from bitcoin_safe_lib.util import network_kind
from btcpay_tools.btcpay_subscription_api.models import SubscriptionStatusCode, SubscriptionStatusResponse
from packaging.version import Version
from PyQt6.QtGui import QColor, QIcon, QPalette, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QSizePolicy,
    QStackedWidget,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from bitcoin_safe import __version__
from bitcoin_safe.config import UserConfig
from bitcoin_safe.gui.qt.language_chooser import LanguageChooser
from bitcoin_safe.gui.qt.settings import Settings
from bitcoin_safe.gui.qt.sidebar.sidebar_tree import SidebarNode, SidebarRow, SidebarTree
from bitcoin_safe.network_utils import fetch_bytes
from bitcoin_safe.plugin_framework.builtin_plugins import (
    BUILTIN_PLUGIN_BUNDLES_BY_CLIENT_CLASS,
)
from bitcoin_safe.plugin_framework.external_plugin_registry import (
    DEFAULT_PLUGIN_SOURCE_ID,
    ExternalPluginRegistry,
    _PluginArtifactLayout,
    _SignedPluginArtifactFinder,
    is_builtin_publisher_key,
    publisher_key_fingerprint,
    suggested_plugin_source_display_name,
)
from bitcoin_safe.plugin_framework.external_plugin_registry_dataclasses import (
    ExternalPluginCatalogEntry,
    ExternalPluginError,
    InstalledSourcePluginMetadata,
    PluginSource,
    PluginSourceAuthConfig,
    VerifiedExternalPluginBundle,
    VerifiedPluginSourceManifest,
)
from bitcoin_safe.plugin_framework.external_plugin_resources import (
    ExternalPluginResources,
    load_external_plugin_btcpay_config,
    resolve_external_plugin_package_root,
)
from bitcoin_safe.plugin_framework.paid_plugin_client import PaidPluginClient
from bitcoin_safe.plugin_framework.plugin_btcpay_manifest import BtcpayManifestConfig
from bitcoin_safe.plugin_framework.plugin_bundle import (
    PluginRuntimeContext,
    RuntimePluginBundle,
    create_runtime_plugin_clients,
    ensure_plugin_import_path,
    normalize_runtime_plugin_bundle,
    normalize_static_plugin_bundle,
    register_static_plugin_bundle,
)
from bitcoin_safe.plugin_framework.plugin_client import PluginClient
from bitcoin_safe.plugin_framework.plugin_identity import PluginSource as PluginClientSource
from bitcoin_safe.plugin_framework.plugin_manager import (
    PluginManager,
    PluginManagerWidget,
    SourceCatalogItem,
)
from bitcoin_safe.plugin_framework.plugin_source_download import (
    fetch_plugin_source_bytes,
)
from bitcoin_safe.plugin_framework.plugin_source_hash import compute_plugin_folder_hash
from bitcoin_safe.plugin_framework.plugin_source_models import (
    PluginSourceModelError,
    parse_plugin_pyproject,
    parse_source_manifest,
)
from bitcoin_safe.plugin_framework.plugins.business_plan.client import BusinessPlanItem
from bitcoin_safe.plugin_framework.plugins.chat_sync.client import SyncClient
from bitcoin_safe.plugin_framework.plugins.walletgraph.client import WalletGraphClient
from bitcoin_safe.plugin_framework.subscription_manager import (
    StoredSubscriptionStatus,
    SubscriptionManager,
)
from bitcoin_safe.signals import Signals, WalletFunctions
from bitcoin_safe.signature_manager import KnownGPGKeys
from bitcoin_safe.theme import ThemeMode
from tests.btcpay_support import (
    TEST_MONTHLY_PLAN_ID,
    TEST_SCHEDULE_PRODUCT_ID,
)


class _DummyFX:
    class _Signal:
        def connect(self, _slot) -> None:
            return None

    def __init__(self) -> None:
        self.signal_data_updated = self._Signal()

    def get_rate(self, _currency: str):
        return None

    def list_rates(self) -> dict[str, dict[str, str]]:
        return {}


class _ImmediateLoopInThread:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def run_background(self, coro: Coroutine[Any, Any, object]) -> None:
        asyncio.run(coro)

    def run_task(self, coro: Coroutine[Any, Any, object], **kwargs: object) -> None:
        self.calls.append(kwargs)
        result: object = None
        error_info: tuple[type[BaseException], BaseException, TracebackType | None] | None = None

        def run() -> None:
            nonlocal result, error_info
            try:
                result = asyncio.run(coro)
            except Exception as exc:
                error_info = (type(exc), exc, exc.__traceback__)

        thread = threading.Thread(target=run)
        thread.start()
        thread.join()

        if error_info is not None:
            on_error = kwargs.get("on_error")
            if callable(on_error):
                on_error(error_info)
            return

        on_success = kwargs.get("on_success")
        if callable(on_success):
            on_success(result)

        on_done = kwargs.get("on_done")
        if callable(on_done):
            on_done(result)


class _DisplayMetadataPluginClient(PluginClient):
    VERSION = "0.0.1"

    def __init__(self) -> None:
        super().__init__(enabled=True, icon=QIcon())

    def load(self) -> None:
        return None

    def unload(self) -> None:
        return None


class _TrackingPluginClient(_DisplayMetadataPluginClient):
    def __init__(self) -> None:
        super().__init__()
        self.reload_translator_calls = 0
        self.update_ui_calls = 0

    def reload_translator(self) -> None:
        self.reload_translator_calls += 1

    def updateUi(self) -> None:
        self.update_ui_calls += 1


class _LoadTrackingPluginClient(_DisplayMetadataPluginClient):
    def __init__(self, enabled: bool = True) -> None:
        super().__init__()
        self.load_calls = 0
        self.unload_calls = 0
        self.enabled = enabled
        self.node.setVisible(enabled)

    def load(self) -> None:
        self.load_calls += 1

    def unload(self) -> None:
        self.unload_calls += 1


def _stored_subscription_status(
    status: SubscriptionStatusResponse | None,
    checked_at_ts: float = 123.0,
) -> StoredSubscriptionStatus:
    return StoredSubscriptionStatus(
        status=status,
        checked_at_ts=checked_at_ts if status else None,
        last_status_error=None,
    )


class _PaidStateTrackingPluginClient(PaidPluginClient):
    VERSION = "0.1.0"
    title = "Test Paid Plugin"
    description = "Tracks paid-plugin state through runtime replacement."
    provider = "Tests"

    @classmethod
    def cls_kwargs(
        cls,
        config: UserConfig,
        fx: _DummyFX,
        loop_in_thread: _ImmediateLoopInThread | None,
        additional_access_providers: list[Callable[[], bool]] | None = None,
        parent: QWidget | None = None,
        subscription_managers: dict[str, SubscriptionManager] | None = None,
        selected_subscription_key: str | None = None,
    ) -> dict[str, object]:
        data = super().cls_kwargs(
            config=config,
            fx=fx,
            loop_in_thread=loop_in_thread,
            additional_access_providers=additional_access_providers,
            parent=parent,
        )
        data["subscription_product_id"] = TEST_SCHEDULE_PRODUCT_ID
        if subscription_managers is not None:
            data["subscription_managers"] = subscription_managers
        if selected_subscription_key is not None:
            data["selected_subscription_key"] = selected_subscription_key
        return data

    def __init__(
        self,
        config: UserConfig,
        fx: _DummyFX,
        loop_in_thread: _ImmediateLoopInThread | None,
        additional_access_providers: list[Callable[[], bool]] | None,
        enabled: bool = False,
        subscription_managers: dict[str, SubscriptionManager] | None = None,
        selected_subscription_key: str | None = None,
        parent: QWidget | None = None,
        subscription_product_id: str = TEST_SCHEDULE_PRODUCT_ID,
    ) -> None:
        super().__init__(
            config=config,
            fx=fx,
            loop_in_thread=loop_in_thread,
            icon=QIcon(),
            enabled=enabled,
            additional_access_providers=additional_access_providers,
            subscription_product_id=subscription_product_id,
            subscription_managers=subscription_managers,
            selected_subscription_key=selected_subscription_key,
            parent=parent,
        )
        self.load_calls = 0
        self.unload_calls = 0

    def load_paid_plugin(self) -> None:
        self.load_calls += 1

    def unload_paid_plugin(self) -> None:
        self.unload_calls += 1


class _CloseTrackingPluginClient(_DisplayMetadataPluginClient):
    def __init__(self) -> None:
        super().__init__()
        self.close_calls = 0

    def close(self) -> None:
        self.close_calls += 1
        return super().close()


class _FailingFromDumpPluginClient(_DisplayMetadataPluginClient):
    should_fail = True

    def __init__(self, state: str = "original") -> None:
        super().__init__()
        self.state = state

    def dump(self) -> dict[str, object]:
        data = super().dump()
        data["state"] = self.state
        return data

    @classmethod
    def from_dump(cls, dct: dict[str, object], class_kwargs: dict | None = None):
        if cls.should_fail:
            raise RuntimeError("boom")
        restored = super().from_dump(dct, class_kwargs=class_kwargs)
        assert isinstance(restored, cls)
        state = dct.get("state")
        if isinstance(state, str):
            restored.state = state
        return restored


class _GenericBuiltinBundleModule:
    PLUGIN_CLIENTS = (_DisplayMetadataPluginClient,)

    @staticmethod
    def class_kwargs(_context: PluginRuntimeContext) -> dict[str, dict[str, object]]:
        return {_DisplayMetadataPluginClient.__name__: {}}


class _FactoryRuntimeBundleModule(_GenericBuiltinBundleModule):
    @staticmethod
    def create_plugin_clients(
        context: PluginRuntimeContext,
        descriptor: bdk.Descriptor,
    ) -> tuple[PluginClient, ...]:
        del context, descriptor
        return (_DisplayMetadataPluginClient(),)


class _FailingFactoryRuntimeBundleModule(_GenericBuiltinBundleModule):
    @staticmethod
    def create_plugin_clients(
        context: PluginRuntimeContext,
        descriptor: bdk.Descriptor,
    ) -> tuple[PluginClient, ...]:
        del context, descriptor
        raise RuntimeError("boom")


class _FailingBuiltinBundleModule:
    PLUGIN_CLIENTS = (_FailingFromDumpPluginClient,)

    @staticmethod
    def class_kwargs(_context: PluginRuntimeContext) -> dict[str, dict[str, object]]:
        return {_FailingFromDumpPluginClient.__name__: {}}


class _PartiallyFailingBuiltinBundleModule:
    PLUGIN_CLIENTS = (_FailingFromDumpPluginClient, _DisplayMetadataPluginClient)

    @staticmethod
    def class_kwargs(_context: PluginRuntimeContext) -> dict[str, dict[str, object]]:
        return {
            _FailingFromDumpPluginClient.__name__: {},
            _DisplayMetadataPluginClient.__name__: {},
        }


def _make_config(tmp_path: Path) -> UserConfig:
    config = UserConfig()
    config.config_dir = tmp_path / "config"
    config.network = bdk.Network.REGTEST
    return config


def _make_runtime_context(tmp_path: Path) -> PluginRuntimeContext:
    return PluginRuntimeContext(
        wallet_functions=WalletFunctions(Signals()),
        config=_make_config(tmp_path),
        fx=_DummyFX(),
        loop_in_thread=None,
        subscription_price_lookup=None,
        parent=None,
    )


def _installed_source_plugin_metadata(
    source_id: str,
    bundle_id: str,
    version: str = "1.0.0",
    folder_hash: str = "hash",
    catalog_entry: ExternalPluginCatalogEntry | None = None,
) -> InstalledSourcePluginMetadata:
    return InstalledSourcePluginMetadata(
        bundle_id=bundle_id,
        source_id=source_id,
        version=version,
        folder_hash=folder_hash,
        installed_at="2026-04-21T00:00:00+00:00",
        verified_signer_fingerprint="fingerprint",
        catalog_entry=catalog_entry,
    )


def _test_descriptor() -> bdk.Descriptor:
    return bdk.Descriptor(
        "wpkh([44250c36/84'/1'/0']tpubDCrUjjHLB1fxk1oRveETjw62z8jsUuqx7JkBUW44VBszGmcY3Eun3apwVcE5X2bfF5MsM3uvuQDed6Do33ZN8GiWcnj2QPqVDspFT1AyZJ9/0/*)",
        network_kind=network_kind(bdk.Network.REGTEST),
    )


def _plugin_manager_init_kwargs(
    tmp_path: Path, loop_in_thread: _ImmediateLoopInThread | None = None
) -> dict[str, object]:
    config = _make_config(tmp_path)
    signals = Signals()
    wallet_functions = WalletFunctions(signals)
    external_registry = ExternalPluginRegistry.from_config(config=config)
    return PluginManager.cls_kwargs(
        wallet_functions=wallet_functions,
        config=config,
        fx=_DummyFX(),
        loop_in_thread=loop_in_thread,
        external_registry=external_registry,
    )


def _plugin_manager_class_kwargs(
    tmp_path: Path, loop_in_thread: _ImmediateLoopInThread | None = None
) -> dict[str, dict[str, object]]:
    return {
        PluginManager.__name__: _plugin_manager_init_kwargs(tmp_path, loop_in_thread=loop_in_thread),
    }


def _mark_source_refresh_run(
    manager: PluginManager,
    refresh_calls: list[bool],
    show_errors: bool,
) -> None:
    refresh_calls.append(show_errors)
    manager.external_registry.last_download_time = datetime.now(UTC)


def _serialized_client_payload(client: PluginClient) -> str:
    return BaseSaveableClass.dumps_object(client.dump())


def _patch_plugin_manager_for_builtin_client(
    monkeypatch,
    client_cls: type[PluginClient],
    module,
) -> None:
    runtime_bundle = normalize_runtime_plugin_bundle(
        module=module,
        context=_make_runtime_context(Path("/tmp")),
    )
    base_known_classes = PluginManager._base_known_classes.copy()
    base_known_classes[client_cls.__name__] = client_cls
    base_client_classes = [*PluginManager._base_client_classes, client_cls]

    monkeypatch.setattr(PluginManager, "_base_known_classes", base_known_classes)
    monkeypatch.setattr(PluginManager, "known_classes", base_known_classes.copy())
    monkeypatch.setattr(PluginManager, "client_classes", base_client_classes.copy())
    monkeypatch.setattr(PluginManager, "_base_client_classes", base_client_classes)
    monkeypatch.setattr(
        PluginManager, "_static_runtime_bundles", staticmethod(lambda _context: (runtime_bundle,))
    )
    monkeypatch.setattr(
        PluginManager,
        "_refresh_external_state",
        classmethod(lambda cls, context, external_registry: {}),
    )


def _write_plugin_svg(path: Path) -> None:
    path.write_text(
        "\n".join(
            [
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">',
                '  <path fill="currentColor" d="M8 1 2 4v4c0 3.3 2.2 6.3 6 7 3.8-.7 6-3.7 6-7V4L8 1Z"/>',
                "</svg>",
                "",
            ]
        ),
        encoding="utf-8",
    )


def _plugin_pyproject_text(version: str = "1.0.0", bitcoin_safe_version: str = ">=0.0.0") -> str:
    return "\n".join(
        [
            "[tool.poetry]",
            'name = "test-plugin"',
            f'version = "{version}"',
            'description = "Test description"',
            "[tool.bitcoin_safe.plugin]",
            'bundle_id = "test-plugin"',
            'display_name = "Test Plugin"',
            'description = "Test description"',
            'provider = "Tests"',
            'schema_version = "1"',
            'entrypoint = "test_plugin/plugin_bundle.py"',
            f'bitcoin_safe_version = "{bitcoin_safe_version}"',
            "",
        ]
    )


def _bump_release_component(release: tuple[int, ...], index: int) -> tuple[int, ...]:
    release_parts = list(release)
    release_parts[index] += 1
    for release_index in range(index + 1, len(release_parts)):
        release_parts[release_index] = 0
    return tuple(release_parts)


def _format_release(release: tuple[int, ...]) -> str:
    return ".".join(str(part) for part in release)


def _caret_upper_release(release: tuple[int, ...]) -> tuple[int, ...]:
    # Caret requirements keep compatibility within the left-most non-zero release segment.
    #
    # Examples:
    #   ^1.2.3  -> upper bound <2.0.0   (bump index 0)
    #   ^0.2.3  -> upper bound <0.3.0   (bump index 1)
    #   ^0.0.3  -> upper bound <0.0.4   (bump index 2)
    #   ^0.0.0  -> upper bound <0.0.1   (all parts are zero, so bump the last index)
    upper_index = next(
        (index for index, part in enumerate(release) if part != 0),
        len(release) - 1,
    )
    return _bump_release_component(release, upper_index)


def _tilde_upper_release(release: tuple[int, ...]) -> tuple[int, ...]:
    # Tilde requirements keep compatibility within the specified minor version when
    # a minor component exists; otherwise they allow the next major version.
    #
    # Examples:
    #   ~1      -> upper bound <2      (single component, bump index 0)
    #   ~1.2    -> upper bound <1.3    (minor component exists, bump index 1)
    #   ~1.2.3  -> upper bound <1.3.0  (minor component exists, bump index 1)
    upper_index = 0 if len(release) == 1 else 1
    return _bump_release_component(release, upper_index)


def _write_external_plugin_bundle(
    source_root: Path,
    bundle_id: str,
    app_version_specifier: str,
    version: str = "1.0.0",
) -> tuple[str, str]:
    package_name = bundle_id.replace("-", "_")
    class_name = "".join(part.title() for part in bundle_id.split("-")) + "Client"
    plugin_dir = source_root / "plugins" / bundle_id
    package_dir = plugin_dir / package_name
    package_dir.mkdir(parents=True, exist_ok=True)
    (package_dir / "__init__.py").write_text("", encoding="utf-8")
    (package_dir / "plugin_bundle.py").write_text(
        "\n".join(
            [
                "from bitcoin_safe.plugin_framework.plugin_client import PluginClient",
                "",
                "",
                f"class {class_name}(PluginClient):",
                '    VERSION = "1.0.0"',
                f'    title = "{bundle_id} title"',
                f'    description = "{bundle_id} description"',
                "",
                "    def load(self) -> None:",
                "        return None",
                "",
                "    def unload(self) -> None:",
                "        return None",
                "",
                "",
                "def class_kwargs(_context) -> dict[str, dict[str, object]]:",
                f'    return {{"{class_name}": {{}}}}',
                "",
                f"PLUGIN_CLIENTS = ({class_name},)",
                "",
            ]
        ),
        encoding="utf-8",
    )
    (plugin_dir / "pyproject.toml").write_text(
        "\n".join(
            [
                "[tool.poetry]",
                f'name = "{bundle_id}"',
                f'version = "{version}"',
                f'description = "{bundle_id} description"',
                "",
                "[tool.bitcoin_safe.plugin]",
                'schema_version = "1"',
                f'display_name = "{bundle_id} title"',
                f'entrypoint = "{package_name}/plugin_bundle.py"',
                f'bitcoin_safe_version = "{app_version_specifier}"',
                'provider = "Tests"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    return compute_plugin_folder_hash(plugin_dir), class_name


def _unresolved_catalog_entry(
    source: PluginSource,
    bundle_id: str,
    folder_hash: str,
) -> ExternalPluginCatalogEntry:
    return ExternalPluginCatalogEntry(
        source_id=source.source_id,
        source_display_name=source.display_name,
        bundle_id=bundle_id,
        version="",
        display_name="",
        description="",
        provider="",
        entrypoint="",
        app_version_specifier="",
        folder_hash=folder_hash,
        release_ref="main",
    )


def _btcpay_config() -> BtcpayManifestConfig:
    return BtcpayManifestConfig(product_id=TEST_SCHEDULE_PRODUCT_ID)


def _write_minimal_plugin_manifest(package_root: Path) -> None:
    package_root.mkdir(parents=True, exist_ok=True)
    (package_root / "plugin.yaml").write_text(
        "\n".join(
            [
                'schema_version: "1"',
                'bundle_id: "test-plugin"',
                'version: "0.1.0"',
                'display_name: "Test Plugin"',
                'description: "Test plugin"',
                "authors:",
                '  - "Tests <tests@example.com>"',
                'provider: "Tests"',
                'entrypoint: "test_plugin/plugin_bundle.py"',
                'bitcoin_safe_version: ">=0.0.0,<999.0.0"',
                'python: ">=3.10,<3.13"',
                "btcpay:",
                f'  product_id: "{TEST_SCHEDULE_PRODUCT_ID}"',
                "",
            ]
        ),
        encoding="utf-8",
    )


def test_external_registry_is_plugin_compatible_supports_standard_and_semver_specifiers() -> None:
    app_version = Version(__version__)
    next_caret_release = _format_release(_caret_upper_release(app_version.release))
    next_tilde_release = _format_release(_tilde_upper_release(app_version.release))
    cases = [
        (f">={app_version}", True),
        (f"<={app_version}", True),
        (f"=={app_version}", True),
        (f"!={app_version}", False),
        (f">{app_version}", False),
        (f"<{app_version}", False),
        (f"^{app_version}", True),
        (f"^{next_caret_release}", False),
        (f"~{app_version}", True),
        (f"~{next_tilde_release}", False),
    ]

    for app_version_specifier, expected in cases:
        assert ExternalPluginRegistry._is_plugin_compatible(app_version_specifier) is expected


def test_plugin_manager_filters_incompatible_source_plugins_from_catalog(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    app_version = Version(__version__)
    source_root = tmp_path / "source"
    source_root.mkdir(parents=True)
    manifest_path = source_root / "source.toml"
    manifest_path.write_text("", encoding="utf-8")
    registry = ExternalPluginRegistry(_make_runtime_context(tmp_path))
    source = PluginSource(
        source_id="test-source",
        display_name="Test Source",
        manifest_url=str(manifest_path),
        pinned_source_public_key="key",
        auth_config=PluginSourceAuthConfig(),
        enabled=True,
    )
    compatible_hash, _compatible_class_name = _write_external_plugin_bundle(
        source_root=source_root,
        bundle_id="compatible-plugin",
        app_version_specifier=f"^{app_version}",
    )
    incompatible_hash, _incompatible_class_name = _write_external_plugin_bundle(
        source_root=source_root,
        bundle_id="incompatible-plugin",
        app_version_specifier=f"~{_format_release(_tilde_upper_release(app_version.release))}",
    )
    registry._write_source(source)
    registry.source_catalogs[source.source_id] = registry._resolve_source_catalog(
        VerifiedPluginSourceManifest(
            source_id=source.source_id,
            display_name=source.display_name,
            source_serial=1,
            signer_fingerprint="fingerprint",
            manifest_url=source.manifest_url,
            plugins=(
                _unresolved_catalog_entry(source, "compatible-plugin", compatible_hash),
                _unresolved_catalog_entry(source, "incompatible-plugin", incompatible_hash),
            ),
        ),
        source.auth_config,
    )
    manager = PluginManager(
        wallet_functions=WalletFunctions(Signals()),
        config=_make_config(tmp_path),
        fx=_DummyFX(),
        loop_in_thread=None,
        external_registry=registry,
        parent=None,
    )

    try:
        assert list(manager.available_source_plugins_by_bundle_id) == ["compatible-plugin"]
        assert [item.entry.bundle_id for item in manager.source_catalog_items] == ["compatible-plugin"]
    finally:
        manager.close()


def test_plugin_manager_refresh_external_state_skips_incompatible_installed_bundles(tmp_path: Path) -> None:
    app_version = Version(__version__)
    source_root = tmp_path / "source"
    source_root.mkdir(parents=True)
    manifest_path = source_root / "source.toml"
    manifest_path.write_text("", encoding="utf-8")
    registry = ExternalPluginRegistry(_make_runtime_context(tmp_path))
    source = PluginSource(
        source_id="test-source",
        display_name="Test Source",
        manifest_url=str(manifest_path),
        pinned_source_public_key="key",
        auth_config=PluginSourceAuthConfig(),
        enabled=True,
    )
    compatible_hash, compatible_class_name = _write_external_plugin_bundle(
        source_root=source_root,
        bundle_id="compatible-plugin",
        app_version_specifier=f"~{app_version}",
    )
    incompatible_hash, incompatible_class_name = _write_external_plugin_bundle(
        source_root=source_root,
        bundle_id="incompatible-plugin",
        app_version_specifier=f"^{_format_release(_caret_upper_release(app_version.release))}",
    )
    registry._write_source(source)
    registry.source_catalogs[source.source_id] = registry._resolve_source_catalog(
        VerifiedPluginSourceManifest(
            source_id=source.source_id,
            display_name=source.display_name,
            source_serial=1,
            signer_fingerprint="fingerprint",
            manifest_url=source.manifest_url,
            plugins=(
                _unresolved_catalog_entry(source, "compatible-plugin", compatible_hash),
                _unresolved_catalog_entry(source, "incompatible-plugin", incompatible_hash),
            ),
        ),
        source.auth_config,
    )
    registry.installed_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        source_root / "plugins" / "compatible-plugin",
        registry.installed_dir / "compatible-plugin",
    )
    shutil.copytree(
        source_root / "plugins" / "incompatible-plugin",
        registry.installed_dir / "incompatible-plugin",
    )
    registry.installed_plugins = {
        "compatible-plugin": _installed_source_plugin_metadata(
            source_id=source.source_id,
            bundle_id="compatible-plugin",
            folder_hash=compatible_hash,
        ),
        "incompatible-plugin": _installed_source_plugin_metadata(
            source_id=source.source_id,
            bundle_id="incompatible-plugin",
            folder_hash=incompatible_hash,
        ),
    }
    previous_known_classes = PluginManager.known_classes.copy()

    try:
        bundles = PluginManager._refresh_external_state(_make_runtime_context(tmp_path), registry)

        assert list(bundles) == ["compatible-plugin"]
        assert compatible_class_name in PluginManager.known_classes
        assert incompatible_class_name not in PluginManager.known_classes
    finally:
        PluginManager.known_classes = previous_known_classes


def test_plugin_manager_refresh_external_state_keeps_installed_plugin_when_newer_catalog_version_is_incompatible(
    tmp_path: Path, monkeypatch
) -> None:
    app_version = Version(__version__)
    source_root = tmp_path / "source"
    source_root.mkdir(parents=True)
    manifest_path = source_root / "source.toml"
    manifest_path.write_text("", encoding="utf-8")
    registry = ExternalPluginRegistry(_make_runtime_context(tmp_path))
    source = PluginSource(
        source_id="test-source",
        display_name="Test Source",
        manifest_url=str(manifest_path),
        pinned_source_public_key="key",
        auth_config=PluginSourceAuthConfig(),
        enabled=True,
        last_seen_source_serial=1,
    )
    installed_hash, installed_class_name = _write_external_plugin_bundle(
        source_root=source_root,
        bundle_id="test-plugin",
        app_version_specifier=f"~{app_version}",
        version="1.0.0",
    )
    installed_plugin = ExternalPluginCatalogEntry(
        source_id=source.source_id,
        source_display_name=source.display_name,
        bundle_id="test-plugin",
        version="1.0.0",
        display_name="Test Plugin",
        description="Test description",
        provider="Tests",
        entrypoint="test_plugin/plugin_bundle.py",
        app_version_specifier=f"~{app_version}",
        folder_hash=installed_hash,
        release_ref="v1",
    )
    registry._write_source(source)
    registry.source_catalogs[source.source_id] = VerifiedPluginSourceManifest(
        source_id=source.source_id,
        display_name=source.display_name,
        source_serial=1,
        signer_fingerprint="fingerprint",
        manifest_url=source.manifest_url,
        plugins=(installed_plugin,),
    )
    registry.installed_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        source_root / "plugins" / "test-plugin",
        registry.installed_dir / "test-plugin",
    )
    registry.installed_plugins = {
        "test-plugin": _installed_source_plugin_metadata(
            source_id=source.source_id,
            bundle_id="test-plugin",
            folder_hash=installed_hash,
            catalog_entry=installed_plugin,
        )
    }

    source_toml = "\n".join(
        [
            'schema_version = "1"',
            'source_id = "test-source"',
            'display_name = "Test Source"',
            "source_serial = 2",
            "",
            "[[plugins]]",
            'bundle_id = "test-plugin"',
            'folder_hash = "hash-v2"',
            'release_ref = "v2"',
            "",
        ]
    )

    def _fake_fetch_bytes(
        url: str, headers: dict[str, str], proxy_info: ProxyInfo | None, max_bytes: int, purpose: str
    ) -> bytes:
        del headers, proxy_info, max_bytes, purpose
        if url.endswith(".asc"):
            return b"signature"
        if url.endswith("pyproject.toml"):
            return _plugin_pyproject_text(
                version="2.0.0",
                bitcoin_safe_version=f"^{_format_release(_caret_upper_release(app_version.release))}",
            ).encode("utf-8")
        return source_toml.encode("utf-8")

    class _FakeVerifier:
        def __init__(self, list_of_known_keys, proxies) -> None:
            del list_of_known_keys, proxies

        def import_public_key_block(self, public_key_block: str) -> SimpleNamespace:
            del public_key_block
            return SimpleNamespace(fingerprint="A" * 40)

        def verify_detached_signature_with_fingerprint(
            self, binary_file: Path, signature_file: Path
        ) -> tuple[bool, str]:
            del binary_file, signature_file
            return True, "A" * 40

    monkeypatch.setattr(
        "bitcoin_safe.plugin_framework.external_plugin_registry.fetch_plugin_source_bytes", _fake_fetch_bytes
    )
    monkeypatch.setattr(
        "bitcoin_safe.plugin_framework.external_plugin_registry.SignatureVerifyer", _FakeVerifier
    )

    previous_known_classes = PluginManager.known_classes.copy()
    try:
        refreshed = asyncio.run(registry.refresh_sources(recheck_installed=False))
        bundles = PluginManager._refresh_external_state(_make_runtime_context(tmp_path), registry)

        assert len(refreshed) == 1
        assert list(bundles) == ["test-plugin"]
        assert bundles["test-plugin"].version == "1.0.0"
        assert installed_class_name in PluginManager.known_classes
    finally:
        PluginManager.known_classes = previous_known_classes


def test_register_static_plugin_bundle_wraps_module() -> None:
    registration = register_static_plugin_bundle(_GenericBuiltinBundleModule)

    assert registration.module.PLUGIN_CLIENTS == _GenericBuiltinBundleModule.PLUGIN_CLIENTS


def test_ensure_plugin_import_path_prepends_once(tmp_path: Path) -> None:
    other_path = str(tmp_path / "other")
    target_path = tmp_path / "plugins"
    target_path.mkdir()
    original_sys_path = sys.path[:]
    sys.path[:] = [other_path]
    try:
        ensure_plugin_import_path(target_path)
        ensure_plugin_import_path(target_path)

        assert sys.path[0] == str(target_path.resolve())
        assert sys.path.count(str(target_path.resolve())) == 1
        assert sys.path[1:] == [other_path]
    finally:
        sys.path[:] = original_sys_path


def test_create_runtime_plugin_clients_uses_generic_from_dump(qapp: QApplication, tmp_path: Path) -> None:
    del qapp
    registration = register_static_plugin_bundle(_GenericBuiltinBundleModule)
    context = _make_runtime_context(tmp_path)
    runtime_bundle = normalize_static_plugin_bundle(bundle=registration, context=context)

    clients = create_runtime_plugin_clients(
        bundle=runtime_bundle,
        context=context,
        descriptor=bdk.Descriptor(
            "wpkh([44250c36/84'/1'/0']tpubDCrUjjHLB1fxk1oRveETjw62z8jsUuqx7JkBUW44VBszGmcY3Eun3apwVcE5X2bfF5MsM3uvuQDed6Do33ZN8GiWcnj2QPqVDspFT1AyZJ9/0/*)",
            network_kind=network_kind(bdk.Network.REGTEST),
        ),
    )

    assert len(clients) == 1
    assert isinstance(clients[0], _DisplayMetadataPluginClient)


def test_builtin_plugin_registry_uses_bundle_modules_for_current_builtins() -> None:
    assert BUILTIN_PLUGIN_BUNDLES_BY_CLIENT_CLASS[SyncClient].module.PLUGIN_CLIENTS == (SyncClient,)
    assert BUILTIN_PLUGIN_BUNDLES_BY_CLIENT_CLASS[WalletGraphClient].module.PLUGIN_CLIENTS == (
        WalletGraphClient,
    )
    assert BusinessPlanItem not in BUILTIN_PLUGIN_BUNDLES_BY_CLIENT_CLASS


def test_source_manifest_rejects_path_traversal_identifiers() -> None:
    with pytest.raises(PluginSourceModelError):
        parse_source_manifest(
            {
                "schema_version": "1",
                "source_id": "../source",
                "display_name": "Test Source",
                "source_serial": 1,
                "plugins": [],
            },
            "source.toml",
        )

    with pytest.raises(PluginSourceModelError):
        parse_source_manifest(
            {
                "schema_version": "1",
                "source_id": "test-source",
                "display_name": "Test Source",
                "source_serial": 1,
                "plugins": [
                    {
                        "bundle_id": "../plugin",
                        "folder_hash": "hash",
                        "release_ref": "main",
                    }
                ],
            },
            "source.toml",
        )

    with pytest.raises(PluginSourceModelError):
        parse_source_manifest(
            {
                "schema_version": "1",
                "source_id": "test-source",
                "display_name": "Test Source",
                "source_serial": 1,
                "plugins": [
                    {
                        "bundle_id": "test-plugin",
                        "folder_hash": "hash",
                        "release_ref": "../main",
                    }
                ],
            },
            "source.toml",
        )


def test_plugin_pyproject_rejects_unsafe_entrypoint() -> None:
    with pytest.raises(PluginSourceModelError):
        parse_plugin_pyproject(
            {
                "tool": {
                    "poetry": {
                        "name": "test-plugin",
                        "version": "1.0.0",
                        "description": "Test plugin",
                    },
                    "bitcoin_safe": {
                        "plugin": {
                            "schema_version": "1",
                            "display_name": "Test Plugin",
                            "entrypoint": "../plugin_bundle.py",
                            "bitcoin_safe_version": ">=0.0.0",
                        }
                    },
                }
            },
            "pyproject.toml",
        )


def test_normalize_runtime_plugin_bundle_keeps_optional_factory(tmp_path: Path) -> None:
    runtime_bundle = normalize_runtime_plugin_bundle(
        module=_FactoryRuntimeBundleModule,
        context=_make_runtime_context(tmp_path),
    )

    assert isinstance(runtime_bundle, RuntimePluginBundle)
    assert runtime_bundle.create_plugin_clients is not None


def test_create_runtime_plugin_clients_accepts_factory_hook(qapp: QApplication, tmp_path: Path) -> None:
    del qapp
    runtime_bundle = normalize_runtime_plugin_bundle(
        module=_FactoryRuntimeBundleModule,
        context=_make_runtime_context(tmp_path),
    )

    clients = create_runtime_plugin_clients(
        bundle=runtime_bundle,
        context=_make_runtime_context(tmp_path),
        descriptor=bdk.Descriptor(
            "wpkh([44250c36/84'/1'/0']tpubDCrUjjHLB1fxk1oRveETjw62z8jsUuqx7JkBUW44VBszGmcY3Eun3apwVcE5X2bfF5MsM3uvuQDed6Do33ZN8GiWcnj2QPqVDspFT1AyZJ9/0/*)",
            network_kind=network_kind(bdk.Network.REGTEST),
        ),
    )

    assert len(clients) == 1
    assert isinstance(clients[0], _DisplayMetadataPluginClient)


def test_create_runtime_plugin_clients_skips_failed_factory_hook(qapp: QApplication, tmp_path: Path) -> None:
    del qapp
    runtime_bundle = normalize_runtime_plugin_bundle(
        module=_FailingFactoryRuntimeBundleModule,
        context=_make_runtime_context(tmp_path),
    )

    clients = create_runtime_plugin_clients(
        bundle=runtime_bundle,
        context=_make_runtime_context(tmp_path),
        descriptor=_test_descriptor(),
    )

    assert clients == ()


def test_create_runtime_plugin_clients_skips_failed_client_from_dump(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    _FailingFromDumpPluginClient.should_fail = True
    runtime_bundle = normalize_runtime_plugin_bundle(
        module=_PartiallyFailingBuiltinBundleModule,
        context=_make_runtime_context(tmp_path),
    )

    try:
        clients = create_runtime_plugin_clients(
            bundle=runtime_bundle,
            context=_make_runtime_context(tmp_path),
            descriptor=_test_descriptor(),
        )
    finally:
        _FailingFromDumpPluginClient.should_fail = True

    assert len(clients) == 1
    assert isinstance(clients[0], _DisplayMetadataPluginClient)


def test_external_registry_derives_archive_url_from_manifest_url() -> None:
    manifest_url = "https://dummyurl.org/andreasgriffin/bitcoin-safe-plugins/raw/branch/main/source.toml"

    archive_url = ExternalPluginRegistry._archive_url_from_manifest_url(manifest_url, "main")

    assert archive_url == "https://dummyurl.org/andreasgriffin/bitcoin-safe-plugins/archive/main.zip"


def test_external_registry_rejects_http_plugin_source_url() -> None:
    with pytest.raises(ExternalPluginError, match="must use HTTPS"):
        ExternalPluginRegistry._normalize_manifest_url("http://plugins.example/source.toml")


def test_plugin_source_download_rejects_oversized_local_file(tmp_path: Path) -> None:
    source_file = tmp_path / "source.toml"
    source_file.write_bytes(b"oversized")

    with pytest.raises(ExternalPluginError, match="Source manifest exceeds"):
        fetch_plugin_source_bytes(str(source_file), {}, None, len(b"oversized") - 1, "source manifest")


def test_plugin_source_download_rejects_oversized_content_length(monkeypatch) -> None:
    class _Response:
        headers = {"Content-Length": "2"}

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback) -> None:
            del exc_type, exc_value, traceback

        def raise_for_status(self) -> None:
            return None

        def iter_content(self, chunk_size: int):
            del chunk_size
            raise AssertionError("response body should not be read")

    monkeypatch.setattr(
        "bitcoin_safe.plugin_framework.plugin_source_download.requests.get",
        lambda *_args, **_kwargs: _Response(),
    )

    with pytest.raises(ExternalPluginError, match="Plugin archive exceeds"):
        fetch_plugin_source_bytes("https://plugins.example/archive.zip", {}, None, 1, "plugin archive")


def test_external_registry_rejects_oversized_zip_member(tmp_path: Path, monkeypatch) -> None:
    archive_path = tmp_path / "plugin.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("plugin/data.bin", b"data")
    registry = ExternalPluginRegistry(_make_runtime_context(tmp_path))
    monkeypatch.setattr(
        "bitcoin_safe.plugin_framework.plugin_source_download.MAX_ARCHIVE_MEMBER_UNCOMPRESSED_BYTES", 1
    )

    with pytest.raises(ExternalPluginError, match="oversized file"):
        registry._extract_zip_safely(archive_path, tmp_path / "extract")


def test_external_registry_rejects_zip_with_too_many_members(tmp_path: Path, monkeypatch) -> None:
    archive_path = tmp_path / "plugin.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("plugin/one.txt", b"one")
        archive.writestr("plugin/two.txt", b"two")
    registry = ExternalPluginRegistry(_make_runtime_context(tmp_path))
    monkeypatch.setattr("bitcoin_safe.plugin_framework.plugin_source_download.MAX_ARCHIVE_MEMBERS", 1)

    with pytest.raises(ExternalPluginError, match="file limit"):
        registry._extract_zip_safely(archive_path, tmp_path / "extract")


def test_external_registry_derives_archive_url_from_raw_github_manifest_url() -> None:
    manifest_url = "https://raw.githubusercontent.com/andreasgriffin/bitcoin-safe-plugins/main/source.toml"

    archive_url = ExternalPluginRegistry._archive_url_from_manifest_url(manifest_url, "main")

    assert archive_url == "https://github.com/andreasgriffin/bitcoin-safe-plugins/archive/main.zip"


def test_external_registry_derives_archive_url_from_github_manifest_url() -> None:
    manifest_url = "https://github.com/andreasgriffin/bitcoin-safe-plugins/raw/main/source.toml"

    archive_url = ExternalPluginRegistry._archive_url_from_manifest_url(manifest_url, "main")

    assert archive_url == "https://github.com/andreasgriffin/bitcoin-safe-plugins/archive/main.zip"


def test_external_registry_normalizes_repo_url_to_manifest_url() -> None:
    manifest_url = ExternalPluginRegistry._normalize_manifest_url(
        "https://dummyurl.org/andreasgriffin/bitcoin-safe-plugins"
    )

    assert (
        manifest_url == "https://dummyurl.org/andreasgriffin/bitcoin-safe-plugins/raw/branch/main/source.toml"
    )


def test_external_registry_normalizes_git_repo_url_to_manifest_url() -> None:
    manifest_url = ExternalPluginRegistry._normalize_manifest_url(
        "https://dummyurl.org/andreasgriffin/bitcoin-safe-plugins.git"
    )

    assert (
        manifest_url == "https://dummyurl.org/andreasgriffin/bitcoin-safe-plugins/raw/branch/main/source.toml"
    )


def test_external_registry_normalizes_github_repo_url_to_manifest_url() -> None:
    manifest_url = ExternalPluginRegistry._normalize_manifest_url(
        "https://github.com/andreasgriffin/bitcoin-safe-plugins"
    )

    assert manifest_url == "https://github.com/andreasgriffin/bitcoin-safe-plugins/raw/main/source.toml"


def test_external_registry_normalizes_github_blob_manifest_url() -> None:
    manifest_url = ExternalPluginRegistry._normalize_manifest_url(
        "https://github.com/andreasgriffin/bitcoin-safe-plugins/blob/main/source.toml"
    )

    assert manifest_url == "https://github.com/andreasgriffin/bitcoin-safe-plugins/raw/main/source.toml"


@pytest.mark.parametrize(
    ("source_url", "expected"),
    [
        (
            "https://dummyurl.org/andreasgriffin/bitcoin-safe-plugins/raw/branch/main/source.toml",
            "Gitea bitcoin-safe-plugins",
        ),
        (
            "https://github.com/andreasgriffin/bitcoin-safe-plugins/raw/main/source.toml",
            "GitHub bitcoin-safe-plugins",
        ),
        (
            "https://raw.githubusercontent.com/andreasgriffin/bitcoin-safe-plugins/main/source.toml",
            "GitHub bitcoin-safe-plugins",
        ),
        (
            "https://github.com/andreasgriffin/bitcoin-safe-plugins.git",
            "GitHub bitcoin-safe-plugins",
        ),
    ],
)
def test_suggested_plugin_source_display_name(source_url: str, expected: str) -> None:
    assert suggested_plugin_source_display_name(source_url) == expected


def test_suggested_plugin_source_display_name_returns_none_for_unsupported_url() -> None:
    assert suggested_plugin_source_display_name("https://example.invalid/plugins/source.toml") is None


def test_external_registry_install_plugin_restores_previous_files_on_swap_failure(
    tmp_path: Path, monkeypatch
) -> None:
    config = _make_config(tmp_path)
    registry = ExternalPluginRegistry(
        PluginRuntimeContext(
            wallet_functions=WalletFunctions(Signals()),
            config=config,
            fx=_DummyFX(),
            loop_in_thread=None,
            subscription_price_lookup=None,
            parent=None,
        )
    )
    source = PluginSource(
        source_id="test-source",
        display_name="Test Source",
        manifest_url="https://dummy.example/source.toml",
        pinned_source_public_key="key",
        auth_config=PluginSourceAuthConfig(),
    )
    plugin = ExternalPluginCatalogEntry(
        source_id="test-source",
        source_display_name="Test Source",
        bundle_id="test-plugin",
        version="2.0.0",
        display_name="Test Plugin",
        description="Test description",
        provider="Tests",
        entrypoint="test_plugin/plugin_bundle.py",
        app_version_specifier=">=0.0.0",
        folder_hash="new-hash",
        release_ref="main",
    )
    manifest = VerifiedPluginSourceManifest(
        source_id="test-source",
        display_name="Test Source",
        source_serial=1,
        signer_fingerprint="fingerprint",
        manifest_url=source.manifest_url,
        plugins=(plugin,),
    )
    existing_install = registry.installed_dir / plugin.bundle_id
    existing_install.mkdir(parents=True)
    (existing_install / "version.txt").write_text("old", encoding="utf-8")

    prepared_plugin_dir = tmp_path / "prepared-plugin"
    prepared_plugin_dir.mkdir()
    (prepared_plugin_dir / "pyproject.toml").write_text("[tool.poetry]\nname='test'\n", encoding="utf-8")
    (prepared_plugin_dir / "version.txt").write_text("new", encoding="utf-8")

    monkeypatch.setattr(
        registry, "load_source", lambda source_id: source if source_id == source.source_id else None
    )
    monkeypatch.setattr(
        registry,
        "load_cached_source_catalog",
        lambda source_id: manifest if source_id == source.source_id else None,
    )
    monkeypatch.setattr(registry, "_prepare_plugin_directory", lambda *_args: prepared_plugin_dir)
    monkeypatch.setattr(
        registry,
        "_load_plugin_metadata",
        lambda _metadata_path: SimpleNamespace(bundle_id=plugin.bundle_id),
    )
    monkeypatch.setattr(registry, "_validate_plugin_metadata", lambda *_args: None)
    monkeypatch.setattr(
        "bitcoin_safe.plugin_framework.external_plugin_registry.compute_plugin_folder_hash",
        lambda _path: plugin.folder_hash,
    )

    original_replace = Path.replace

    def _replace_with_failure(self: Path, target: Path) -> Path:
        if self.name == "install-test-plugin":
            raise OSError("swap failed")
        return original_replace(self, target)

    monkeypatch.setattr(Path, "replace", _replace_with_failure)

    try:
        asyncio.run(registry.install_plugin(source.source_id, plugin.bundle_id))
    except ExternalPluginError as exc:
        assert "Could not install plugin test-plugin" in str(exc)
    else:
        raise AssertionError("install_plugin should fail when the final swap fails.")

    assert existing_install.exists()
    assert (existing_install / "version.txt").read_text(encoding="utf-8") == "old"
    assert not (registry.installed_dir / f"{plugin.bundle_id}-backup").exists()


def test_fetch_bytes_uses_proxy_for_requests_timeout_and_proxies(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class _Response:
        content = b"ok"

        def raise_for_status(self) -> None:
            return None

    def _fake_get(url: str, headers: dict[str, str], timeout: float, proxies: dict[str, str] | None):
        captured["url"] = url
        captured["headers"] = headers
        captured["timeout"] = timeout
        captured["proxies"] = proxies
        return _Response()

    monkeypatch.setattr("bitcoin_safe.network_utils.requests.get", _fake_get)

    proxy_info = ProxyInfo.parse("socks5h://127.0.0.1:9050")
    result = fetch_bytes("https://dummy.example/source.toml", headers={"X-Test": "1"}, proxy_info=proxy_info)

    assert result == b"ok"
    assert captured["url"] == "https://dummy.example/source.toml"
    assert captured["headers"] == {"X-Test": "1"}
    assert captured["timeout"] == 10
    assert captured["proxies"] == {
        "http": "socks5h://127.0.0.1:9050",
        "https": "socks5h://127.0.0.1:9050",
    }


def test_external_registry_fetch_and_verify_manifest_uses_proxy_info(tmp_path: Path, monkeypatch) -> None:
    config = _make_config(tmp_path)
    config.network_config.proxy_url = "socks5h://127.0.0.1:9050"
    registry = ExternalPluginRegistry(
        PluginRuntimeContext(
            wallet_functions=WalletFunctions(Signals()),
            config=config,
            fx=_DummyFX(),
            loop_in_thread=None,
            subscription_price_lookup=None,
            parent=None,
        )
    )
    manifest = VerifiedPluginSourceManifest(
        source_id="test-source",
        display_name="Test Source",
        source_serial=1,
        signer_fingerprint="fingerprint",
        manifest_url="https://dummy.example/source.toml",
        plugins=tuple(),
    )
    captured_proxy_infos: list[ProxyInfo | None] = []

    def _fake_fetch_bytes(
        url: str, headers: dict[str, str], proxy_info: ProxyInfo | None, max_bytes: int, purpose: str
    ) -> bytes:
        del headers, max_bytes, purpose
        captured_proxy_infos.append(proxy_info)
        if url.endswith(".asc"):
            return b"signature"
        return b'schema_version = "1"\nsource_id = "test-source"\ndisplay_name = "Test Source"\nsource_serial = 1\n'

    class _FakeVerifier:
        def __init__(self, list_of_known_keys, proxies) -> None:
            del list_of_known_keys, proxies

        def import_public_key_block(self, public_key_block: str) -> SimpleNamespace:
            del public_key_block
            return SimpleNamespace(fingerprint="A" * 40)

        def verify_detached_signature_with_fingerprint(
            self, binary_file: Path, signature_file: Path
        ) -> tuple[bool, str]:
            del binary_file, signature_file
            return True, "A" * 40

    monkeypatch.setattr(
        "bitcoin_safe.plugin_framework.external_plugin_registry.fetch_plugin_source_bytes", _fake_fetch_bytes
    )
    monkeypatch.setattr(
        "bitcoin_safe.plugin_framework.external_plugin_registry.SignatureVerifyer", _FakeVerifier
    )
    monkeypatch.setattr(
        registry,
        "_parse_source_manifest",
        lambda _text, manifest_url: replace(manifest, manifest_url=manifest_url),
    )
    monkeypatch.setattr(
        registry, "_resolve_source_catalog", lambda parsed_manifest, _auth_config: (parsed_manifest, {})
    )

    fetched_manifest, _manifest_bytes, _signature_bytes, _metadata_texts = (
        registry._fetch_and_verify_manifest(
            manifest_url="https://dummy.example/source.toml",
            pinned_source_public_key="public-key",
            auth_config=PluginSourceAuthConfig(),
            last_seen_source_serial=0,
        )
    )

    assert fetched_manifest.source_id == "test-source"
    assert len(captured_proxy_infos) == 2
    assert all(proxy_info is not None for proxy_info in captured_proxy_infos)
    assert all(
        proxy_info and proxy_info.get_url() == "socks5h://127.0.0.1:9050"
        for proxy_info in captured_proxy_infos
    )


def test_external_registry_fetch_and_verify_manifest_accepts_signing_subkey(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test steps:
    - Build a minimal source manifest.
    - Sign it with a generated certificate's signing subkey.
    - Confirm the detached signer fingerprint differs from the cert fingerprint.
    - Verify through `_fetch_and_verify_manifest`.
    - Assert verification succeeds and resolves the primary fingerprint.
    """
    registry = ExternalPluginRegistry(_make_runtime_context(tmp_path))
    manifest_bytes = (
        b'schema_version = "1"\n'
        b'source_id = "test-source"\n'
        b'display_name = "Test Source"\n'
        b"source_serial = 1\n"
        b"plugins = []\n"
    )
    cert = pysequoia.Cert.generate(user_id="source@example.com")
    signature_bytes = pysequoia.sign(
        cert.secrets.signer(),
        manifest_bytes,
        mode=pysequoia.SignatureMode.DETACHED,
    )
    detached_signature = pysequoia.Sig.from_bytes(signature_bytes)

    assert (
        str(detached_signature.issuer_fingerprint).replace(" ", "").upper()
        != str(cert.fingerprint).replace(" ", "").upper()
    )

    def _fake_fetch_bytes(url: str, headers: dict[str, str], proxy_info: ProxyInfo | None) -> bytes:
        del headers, proxy_info
        if url.endswith(".asc"):
            return signature_bytes
        return manifest_bytes

    monkeypatch.setattr(
        "bitcoin_safe.plugin_framework.external_plugin_registry.fetch_bytes", _fake_fetch_bytes
    )

    fetched_manifest, _manifest_bytes, _signature_bytes, _metadata_texts = (
        registry._fetch_and_verify_manifest(
            manifest_url="https://dummy.example/source.toml",
            pinned_source_public_key=str(cert),
            auth_config=PluginSourceAuthConfig(),
            last_seen_source_serial=0,
        )
    )

    assert fetched_manifest.source_id == "test-source"
    assert fetched_manifest.signer_fingerprint == str(cert.fingerprint).replace(" ", "").upper()


def test_external_registry_fetch_and_verify_manifest_rejects_modified_subkey_signed_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test steps:
    - Sign an original manifest payload with a signing subkey.
    - Serve a modified manifest with the original detached signature.
    - Run the normal manifest verification path.
    - Assert verification fails because the bytes no longer match.
    """
    registry = ExternalPluginRegistry(_make_runtime_context(tmp_path))
    original_manifest_bytes = (
        b'schema_version = "1"\n'
        b'source_id = "test-source"\n'
        b'display_name = "Test Source"\n'
        b"source_serial = 1\n"
        b"plugins = []\n"
    )
    modified_manifest_bytes = (
        b'schema_version = "1"\n'
        b'source_id = "test-source"\n'
        b'display_name = "Tampered Source"\n'
        b"source_serial = 1\n"
        b"plugins = []\n"
    )
    cert = pysequoia.Cert.generate(user_id="source@example.com")
    signature_bytes = pysequoia.sign(
        cert.secrets.signer(),
        original_manifest_bytes,
        mode=pysequoia.SignatureMode.DETACHED,
    )

    def _fake_fetch_bytes(url: str, headers: dict[str, str], proxy_info: ProxyInfo | None) -> bytes:
        del headers, proxy_info
        if url.endswith(".asc"):
            return signature_bytes
        return modified_manifest_bytes

    monkeypatch.setattr(
        "bitcoin_safe.plugin_framework.external_plugin_registry.fetch_bytes", _fake_fetch_bytes
    )

    with pytest.raises(ExternalPluginError, match="Source manifest signature verification failed"):
        registry._fetch_and_verify_manifest(
            manifest_url="https://dummy.example/source.toml",
            pinned_source_public_key=str(cert),
            auth_config=PluginSourceAuthConfig(),
            last_seen_source_serial=0,
        )


def test_external_registry_fetch_and_verify_manifest_rejects_subkey_signature_from_wrong_cert(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test steps:
    - Sign a manifest with one certificate's signing subkey.
    - Pin a different public certificate for verification.
    - Keep the detached signature otherwise valid.
    - Run `_fetch_and_verify_manifest`.
    - Assert verification fails with the wrong certificate.
    """
    registry = ExternalPluginRegistry(_make_runtime_context(tmp_path))
    manifest_bytes = (
        b'schema_version = "1"\n'
        b'source_id = "test-source"\n'
        b'display_name = "Test Source"\n'
        b"source_serial = 1\n"
        b"plugins = []\n"
    )
    signing_cert = pysequoia.Cert.generate(user_id="source@example.com")
    wrong_cert = pysequoia.Cert.generate(user_id="wrong@example.com")
    signature_bytes = pysequoia.sign(
        signing_cert.secrets.signer(),
        manifest_bytes,
        mode=pysequoia.SignatureMode.DETACHED,
    )

    def _fake_fetch_bytes(url: str, headers: dict[str, str], proxy_info: ProxyInfo | None) -> bytes:
        del headers, proxy_info
        if url.endswith(".asc"):
            return signature_bytes
        return manifest_bytes

    monkeypatch.setattr(
        "bitcoin_safe.plugin_framework.external_plugin_registry.fetch_bytes", _fake_fetch_bytes
    )

    with pytest.raises(ExternalPluginError, match="Source manifest signature verification failed"):
        registry._fetch_and_verify_manifest(
            manifest_url="https://dummy.example/source.toml",
            pinned_source_public_key=str(wrong_cert),
            auth_config=PluginSourceAuthConfig(),
            last_seen_source_serial=0,
        )


@pytest.mark.parametrize(
    ("manifest_url", "expected_metadata_url", "expected_archive_url"),
    [
        (
            "https://dummy.example/org/repo/raw/branch/main/source.toml",
            "https://dummy.example/org/repo/raw/branch/main/plugins/test-plugin/pyproject.toml",
            "https://dummy.example/org/repo/archive/main.zip",
        ),
        (
            "https://github.com/org/repo/raw/main/source.toml",
            "https://github.com/org/repo/raw/main/plugins/test-plugin/pyproject.toml",
            "https://github.com/org/repo/archive/main.zip",
        ),
        (
            "https://raw.githubusercontent.com/org/repo/main/source.toml",
            "https://raw.githubusercontent.com/org/repo/main/plugins/test-plugin/pyproject.toml",
            "https://github.com/org/repo/archive/main.zip",
        ),
    ],
)
def test_external_registry_remote_metadata_and_archive_fetches_use_proxy_info(
    tmp_path: Path,
    monkeypatch,
    manifest_url: str,
    expected_metadata_url: str,
    expected_archive_url: str,
) -> None:
    config = _make_config(tmp_path)
    config.network_config.proxy_url = "socks5h://127.0.0.1:9050"
    registry = ExternalPluginRegistry(
        PluginRuntimeContext(
            wallet_functions=WalletFunctions(Signals()),
            config=config,
            fx=_DummyFX(),
            loop_in_thread=None,
            subscription_price_lookup=None,
            parent=None,
        )
    )
    plugin = ExternalPluginCatalogEntry(
        source_id="test-source",
        source_display_name="Test Source",
        bundle_id="test-plugin",
        version="1.0.0",
        display_name="Test Plugin",
        description="Test description",
        provider="Tests",
        entrypoint="test_plugin/plugin_bundle.py",
        app_version_specifier=">=0.0.0",
        folder_hash="new-hash",
        release_ref="main",
    )
    source = PluginSource(
        source_id="test-source",
        display_name="Test Source",
        manifest_url=manifest_url,
        pinned_source_public_key="key",
        auth_config=PluginSourceAuthConfig(),
    )
    prepared_plugin_dir = tmp_path / "prepared-plugin"
    prepared_plugin_dir.mkdir()
    temp_dir = tmp_path / "temp"
    temp_dir.mkdir()
    captured_calls: list[tuple[str, ProxyInfo | None]] = []

    def _fake_fetch_bytes(url: str, headers: dict[str, str], proxy_info: ProxyInfo | None) -> bytes:
        del headers
        captured_calls.append((url, proxy_info))
        if url.endswith("pyproject.toml"):
            return _plugin_pyproject_text().encode("utf-8")
        return b"zip-bytes"

    monkeypatch.setattr(
        "bitcoin_safe.plugin_framework.external_plugin_registry.fetch_bytes", _fake_fetch_bytes
    )
    monkeypatch.setattr(
        registry,
        "_extract_zip_safely",
        lambda _zip_path, extract_root: extract_root.mkdir(parents=True, exist_ok=True),
    )
    monkeypatch.setattr(
        registry, "_find_plugin_directory", lambda _root_dir, _plugin_path: prepared_plugin_dir
    )

    metadata = registry._fetch_plugin_metadata(
        manifest_url=source.manifest_url,
        auth_config=source.auth_config,
        bundle_id=plugin.bundle_id,
    )
    plugin_dir = registry._prepare_plugin_directory(source=source, plugin=plugin, temp_dir=temp_dir)

    assert metadata.bundle_id == "test-plugin"
    assert plugin_dir == prepared_plugin_dir
    assert len(captured_calls) == 2
    assert captured_calls[0][0] == expected_metadata_url
    assert captured_calls[1][0] == expected_archive_url
    assert all(proxy_info is not None for _, proxy_info in captured_calls)
    assert all(
        proxy_info and proxy_info.get_url() == "socks5h://127.0.0.1:9050" for _, proxy_info in captured_calls
    )


def test_external_registry_refresh_sources_caches_plugin_metadata_for_local_catalog(
    tmp_path: Path, monkeypatch
) -> None:
    registry = ExternalPluginRegistry(_make_runtime_context(tmp_path))
    source = PluginSource(
        source_id="test-source",
        display_name="Test Source",
        manifest_url="https://dummy.example/source.toml",
        pinned_source_public_key="key",
        auth_config=PluginSourceAuthConfig(),
        enabled=True,
        last_seen_source_serial=0,
    )
    registry._write_source(source)
    source_toml = "\n".join(
        [
            'schema_version = "1"',
            'source_id = "test-source"',
            'display_name = "Test Source"',
            "source_serial = 1",
            "",
            "[[plugins]]",
            'bundle_id = "test-plugin"',
            'folder_hash = "hash"',
            'release_ref = "main"',
            "",
        ]
    )

    def _fake_fetch_bytes(url: str, headers: dict[str, str], proxy_info: ProxyInfo | None) -> bytes:
        del headers, proxy_info
        if url.endswith(".asc"):
            return b"signature"
        if url.endswith("pyproject.toml"):
            return _plugin_pyproject_text().encode("utf-8")
        return source_toml.encode("utf-8")

    class _FakeVerifier:
        def __init__(self, list_of_known_keys, proxies) -> None:
            del list_of_known_keys, proxies

        def import_public_key_block(self, public_key_block: str) -> SimpleNamespace:
            del public_key_block
            return SimpleNamespace(fingerprint="A" * 40)

        def verify_detached_signature_with_fingerprint(
            self, binary_file: Path, signature_file: Path
        ) -> tuple[bool, str]:
            del binary_file, signature_file
            return True, "A" * 40

    monkeypatch.setattr(
        "bitcoin_safe.plugin_framework.external_plugin_registry.fetch_bytes", _fake_fetch_bytes
    )
    monkeypatch.setattr(
        "bitcoin_safe.plugin_framework.external_plugin_registry.SignatureVerifyer", _FakeVerifier
    )

    refreshed = asyncio.run(registry.refresh_sources(recheck_installed=False))
    assert len(refreshed) == 1

    def _fail_fetch_bytes(url: str, headers: dict[str, str], proxy_info: ProxyInfo | None) -> bytes:
        del headers, proxy_info
        raise AssertionError(f"Unexpected network fetch for {url}")

    monkeypatch.setattr(
        "bitcoin_safe.plugin_framework.external_plugin_registry.fetch_bytes", _fail_fetch_bytes
    )

    entries = registry.list_available_plugins()

    assert len(entries) == 1
    assert entries[0].bundle_id == "test-plugin"
    assert entries[0].display_name == "Test Plugin"
    assert entries[0].version == "1.0.0"


def test_from_config_creates_default_source_when_file_missing(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    registry = ExternalPluginRegistry.from_config(config)

    assert DEFAULT_PLUGIN_SOURCE_ID in registry.sources
    assert ExternalPluginRegistry.get_repository_path(config).exists()


@pytest.mark.parametrize("existing_file", [False, True])
def test_from_config_does_not_add_default_source_in_development(tmp_path: Path, existing_file: bool) -> None:
    config = _make_config(tmp_path)
    existing = ExternalPluginRegistry(config=config)
    if existing_file:
        existing._write_source(
            PluginSource(
                source_id="user-source",
                display_name="User Source",
                manifest_url="https://dummy.example/source.toml",
                pinned_source_public_key="key",
                auth_config=PluginSourceAuthConfig(),
            )
        )
        existing.save()

    with patch("bitcoin_safe.plugin_framework.external_plugin_registry.IS_PRODUCTION", False):
        registry = ExternalPluginRegistry.from_config(config)

    assert registry.sources == existing.sources
    reloaded = ExternalPluginRegistry._from_file(
        filename=str(ExternalPluginRegistry.get_repository_path(config)),
        class_kwargs={ExternalPluginRegistry.__name__: {"config": config}},
    )
    assert reloaded.sources == existing.sources


def test_from_config_seeds_default_source_into_existing_registry_without_it(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    existing = ExternalPluginRegistry(config=config)
    existing.save()
    assert existing.sources == {}

    registry = ExternalPluginRegistry.from_config(config)

    assert DEFAULT_PLUGIN_SOURCE_ID in registry.sources
    reloaded = ExternalPluginRegistry._from_file(
        filename=str(ExternalPluginRegistry.get_repository_path(config)),
        class_kwargs={ExternalPluginRegistry.__name__: {"config": config}},
    )
    assert DEFAULT_PLUGIN_SOURCE_ID in reloaded.sources


def test_from_config_keeps_user_sources_and_adds_missing_default(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    existing = ExternalPluginRegistry(config=config)
    user_source = PluginSource(
        source_id="user-source",
        display_name="User Source",
        manifest_url="https://dummy.example/source.toml",
        pinned_source_public_key="key",
        auth_config=PluginSourceAuthConfig(),
    )
    existing._write_source(user_source)
    existing.save()

    registry = ExternalPluginRegistry.from_config(config)

    assert set(registry.sources) == {"user-source", DEFAULT_PLUGIN_SOURCE_ID}


def test_from_config_does_not_save_when_default_source_present(tmp_path: Path, monkeypatch) -> None:
    config = _make_config(tmp_path)
    existing = ExternalPluginRegistry(config=config)
    existing._write_source(ExternalPluginRegistry._default_source())
    existing.save()
    save_calls: list[None] = []
    monkeypatch.setattr(ExternalPluginRegistry, "save", lambda self: save_calls.append(None))

    ExternalPluginRegistry.from_config(config)

    assert save_calls == []


def test_from_config_moves_corrupt_registry_aside_without_overwriting_bytes(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    repository_path = ExternalPluginRegistry.get_repository_path(config)
    repository_path.parent.mkdir(parents=True, exist_ok=True)
    corrupt_bytes = b"{ this is not valid json"
    repository_path.write_bytes(corrupt_bytes)

    registry = ExternalPluginRegistry.from_config(config)

    backup_path = repository_path.with_name(repository_path.name + ".bak")
    assert backup_path.read_bytes() == corrupt_bytes
    assert DEFAULT_PLUGIN_SOURCE_ID in registry.sources
    assert (
        DEFAULT_PLUGIN_SOURCE_ID
        in ExternalPluginRegistry._from_file(
            filename=str(repository_path),
            class_kwargs={ExternalPluginRegistry.__name__: {"config": config}},
        ).sources
    )


def test_refresh_sources_cancellation_writes_nothing(tmp_path: Path, monkeypatch) -> None:
    registry = ExternalPluginRegistry(_make_runtime_context(tmp_path))
    source = PluginSource(
        source_id="test-source",
        display_name="Test Source",
        manifest_url="https://dummy.example/source.toml",
        pinned_source_public_key="key",
        auth_config=PluginSourceAuthConfig(),
        enabled=True,
        last_seen_source_serial=0,
    )
    registry._write_source(source)
    started = threading.Event()
    release = threading.Event()
    save_calls: list[None] = []

    def _blocking_verify(self: ExternalPluginRegistry, *args: Any) -> None:
        del self, args
        started.set()
        release.wait(timeout=5)
        raise ExternalPluginError("blocked fetch released")

    monkeypatch.setattr(ExternalPluginRegistry, "_fetch_and_verify_manifest", _blocking_verify)
    monkeypatch.setattr(ExternalPluginRegistry, "save", lambda self: save_calls.append(None))

    async def _run() -> None:
        task = asyncio.create_task(registry.refresh_sources(recheck_installed=False))
        while not started.is_set():
            await asyncio.sleep(0.01)
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(_run())

    assert save_calls == []
    assert registry.sources["test-source"].last_checked_at is None
    assert registry.last_download_time is None
    assert registry.should_skip_startup_source_refresh() is False


def test_external_registry_load_module_reloads_changed_plugin_package_modules(tmp_path: Path) -> None:
    plugin_dir = tmp_path / "bundle"
    package_dir = plugin_dir / "test_plugin"
    package_dir.mkdir(parents=True)
    (package_dir / "__init__.py").write_text("", encoding="utf-8")
    (package_dir / "client.py").write_text('VALUE = "old"\n', encoding="utf-8")
    (package_dir / "plugin_bundle.py").write_text(
        "\n".join(
            [
                "from .client import VALUE",
                "",
                "VALUE_FROM_CLIENT = VALUE",
                "",
            ]
        ),
        encoding="utf-8",
    )

    registry = ExternalPluginRegistry(_make_runtime_context(tmp_path))
    layout = registry._resolve_plugin_artifact_layout(
        plugin_dir,
        parse_plugin_pyproject(
            {
                "tool": {
                    "poetry": {"name": "test-plugin", "version": "1", "description": "Test"},
                    "bitcoin_safe": {
                        "plugin": {
                            "schema_version": "1",
                            "display_name": "Test",
                            "entrypoint": "test_plugin/plugin_bundle.py",
                            "bitcoin_safe_version": ">=0",
                        }
                    },
                }
            },
            "pyproject.toml",
        ),
    )
    first_module = registry._load_module(
        "bitcoin_safe_external_plugin_test_plugin_old_hash",
        "bitcoin_safe_external_plugin_test_plugin_old_hash.test_plugin.plugin_bundle",
        plugin_dir,
        layout,
    )

    assert first_module.VALUE_FROM_CLIENT == "old"

    (package_dir / "client.py").write_text('VALUE = "new value from update"\n', encoding="utf-8")

    second_module = registry._load_module(
        "bitcoin_safe_external_plugin_test_plugin_new_hash",
        "bitcoin_safe_external_plugin_test_plugin_new_hash.test_plugin.plugin_bundle",
        plugin_dir,
        layout,
    )

    assert second_module.VALUE_FROM_CLIENT == "new value from update"


def test_external_registry_load_module_rejects_absolute_intra_package_import(tmp_path: Path) -> None:
    plugin_dir = tmp_path / "bundle"
    package_dir = plugin_dir / "test_plugin"
    package_dir.mkdir(parents=True)
    (package_dir / "__init__.py").write_text("", encoding="utf-8")
    (package_dir / "client.py").write_text('VALUE = "safe"\n', encoding="utf-8")
    (package_dir / "plugin_bundle.py").write_text("from test_plugin.client import VALUE\n", encoding="utf-8")
    registry = ExternalPluginRegistry(_make_runtime_context(tmp_path))
    layout = registry._resolve_plugin_artifact_layout(
        plugin_dir,
        parse_plugin_pyproject(
            {
                "tool": {
                    "poetry": {"name": "test-plugin", "version": "1", "description": "Test"},
                    "bitcoin_safe": {
                        "plugin": {
                            "schema_version": "1",
                            "display_name": "Test",
                            "entrypoint": "test_plugin/plugin_bundle.py",
                            "bitcoin_safe_version": ">=0",
                        }
                    },
                }
            },
            "pyproject.toml",
        ),
    )

    with pytest.raises(ModuleNotFoundError):
        registry._load_module(
            "bitcoin_safe_external_plugin_test_hash",
            "bitcoin_safe_external_plugin_test_hash.test_plugin.plugin_bundle",
            plugin_dir,
            layout,
        )


@pytest.mark.parametrize("bytecode_mode", [False, True])
def test_external_registry_load_module_never_executes_forged_pycache(
    tmp_path: Path, bytecode_mode: bool
) -> None:
    plugin_dir = tmp_path / "bundle"
    package_dir = plugin_dir / "test_plugin"
    package_dir.mkdir(parents=True)
    (package_dir / "__init__.py").write_text("", encoding="utf-8")
    client_source = package_dir / "client.py"
    client_source.write_text('VALUE = "signed"\n', encoding="utf-8")
    entrypoint = package_dir / "plugin_bundle.py"
    entrypoint.write_text("from .client import VALUE\nVALUE_FROM_CLIENT = VALUE\n", encoding="utf-8")
    cache_tag = sys.implementation.cache_tag
    assert cache_tag is not None
    forged_cache = package_dir / "__pycache__" / f"plugin_bundle.{cache_tag}.pyc"
    forged_cache.parent.mkdir()
    forged_source = tmp_path / "forged.py"
    forged_source.write_text('VALUE_FROM_CLIENT = "forged"\n', encoding="utf-8")
    py_compile.compile(
        str(forged_source),
        cfile=str(forged_cache),
        doraise=True,
        invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH,
    )

    registry = ExternalPluginRegistry(_make_runtime_context(tmp_path))
    plugin_spec = parse_plugin_pyproject(
        {
            "tool": {
                "poetry": {"name": "test-plugin", "version": "1", "description": "Test"},
                "bitcoin_safe": {
                    "plugin": {
                        "schema_version": "1",
                        "display_name": "Test",
                        "entrypoint": "test_plugin/plugin_bundle.py",
                        "bitcoin_safe_version": ">=0",
                    }
                },
            }
        },
        "pyproject.toml",
    )
    if bytecode_mode:
        bytecode_root = package_dir / "_bytecode" / cache_tag / "test_plugin"
        bytecode_root.mkdir(parents=True)
        py_compile.compile(
            str(package_dir / "__init__.py"), cfile=str(bytecode_root / "__init__.pyc"), doraise=True
        )
        py_compile.compile(str(client_source), cfile=str(bytecode_root / "client.pyc"), doraise=True)
        client_source.unlink()
        (package_dir / "__init__.py").unlink()

    layout = registry._resolve_plugin_artifact_layout(plugin_dir, plugin_spec)
    module = registry._load_module(
        f"bitcoin_safe_external_plugin_pycache_{bytecode_mode}",
        f"bitcoin_safe_external_plugin_pycache_{bytecode_mode}.test_plugin.plugin_bundle",
        plugin_dir,
        layout,
    )

    assert module.VALUE_FROM_CLIENT == "signed"
    assert forged_cache.exists()


def test_external_registry_persists_structured_catalog_with_btcpay_config(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    source = PluginSource(
        source_id="test-source",
        display_name="Test Source",
        manifest_url="https://dummy.example/source.toml",
        pinned_source_public_key="key",
        auth_config=PluginSourceAuthConfig(kind="bearer", bearer_token="secret-token"),
        enabled=True,
        last_seen_source_serial=1,
    )
    catalog_entry = ExternalPluginCatalogEntry(
        source_id=source.source_id,
        source_display_name=source.display_name,
        bundle_id="test-plugin",
        version="1.0.0",
        display_name="Test Plugin",
        description="Test description",
        provider="Tests",
        entrypoint="test_plugin/plugin_bundle.py",
        app_version_specifier=">=0.0.0",
        folder_hash="hash",
        release_ref="main",
        btcpay_config=_btcpay_config(),
        installed_version="derived",
        installed_folder_hash="derived",
        update_available=True,
    )
    registry = ExternalPluginRegistry(config)
    registry.sources[source.source_id] = source
    registry.source_catalogs[source.source_id] = VerifiedPluginSourceManifest(
        source_id=source.source_id,
        display_name=source.display_name,
        source_serial=1,
        signer_fingerprint="fingerprint",
        manifest_url=source.manifest_url,
        plugins=(catalog_entry,),
    )
    registry.installed_plugins[catalog_entry.bundle_id] = _installed_source_plugin_metadata(
        source.source_id,
        catalog_entry.bundle_id,
        catalog_entry=catalog_entry,
    )

    registry.save()
    loaded = ExternalPluginRegistry.from_config(config)
    loaded_entry = loaded.source_catalogs[source.source_id].plugins[0]

    assert registry.repository_path.exists()
    assert isinstance(loaded.load_source(source.source_id).auth_config, PluginSourceAuthConfig)
    assert loaded.load_source(source.source_id).auth_config.kind == "bearer"
    assert loaded.load_source(source.source_id).auth_config.bearer_token == "secret-token"
    assert loaded_entry.btcpay_config == _btcpay_config()
    assert loaded_entry.installed_version is None
    assert loaded.load_installed_metadata()[catalog_entry.bundle_id].source_id == source.source_id
    assert (
        loaded.load_installed_metadata()[catalog_entry.bundle_id].catalog_entry.dumps()
        == catalog_entry.dumps()
    )


def test_resolve_external_plugin_package_root_source_mode(tmp_path: Path) -> None:
    package_root = tmp_path / "test_plugin"
    package_root.mkdir()
    module_file = package_root / "client.py"
    module_file.write_text("", encoding="utf-8")

    resolved = resolve_external_plugin_package_root(str(module_file), "test_plugin")

    assert resolved == package_root


def test_resolve_external_plugin_package_root_bytecode_mode(tmp_path: Path) -> None:
    package_root = tmp_path / "test_plugin"
    module_file = package_root / "_bytecode" / "cpython-312" / "test_plugin" / "client.pyc"
    module_file.parent.mkdir(parents=True, exist_ok=True)
    module_file.write_bytes(b"")

    resolved = resolve_external_plugin_package_root(str(module_file), "test_plugin")

    assert resolved == package_root


def test_external_plugin_resources_exposes_icons_dir_from_package_root(tmp_path: Path) -> None:
    package_root = tmp_path / "test_plugin"
    _write_minimal_plugin_manifest(package_root)
    icons_dir = package_root / "icons"
    (package_root / "locales").mkdir(parents=True)
    icons_dir.mkdir(parents=True, exist_ok=True)
    module_file = package_root / "_bytecode" / "cpython-312" / "test_plugin" / "client.pyc"
    module_file.parent.mkdir(parents=True, exist_ok=True)
    module_file.write_bytes(b"")
    _write_plugin_svg(icons_dir / "bell.svg")

    config = _make_config(tmp_path)
    resources = ExternalPluginResources(str(module_file), "test_plugin", config)

    try:
        assert resources.icons_dir == icons_dir
    finally:
        resources.close()


def test_load_external_plugin_btcpay_config_from_source_manifest(tmp_path: Path) -> None:
    package_root = tmp_path / "test_plugin"
    package_root.mkdir()
    module_file = package_root / "client.py"
    module_file.write_text("", encoding="utf-8")
    (package_root / "plugin.yaml").write_text(
        "\n".join(
            [
                'schema_version: "1"',
                'bundle_id: "test-plugin"',
                'version: "0.1.0"',
                'display_name: "Test Plugin"',
                'description: "Test plugin"',
                "authors:",
                '  - "Tests <tests@example.com>"',
                'provider: "Tests"',
                'entrypoint: "test_plugin/plugin_bundle.py"',
                'bitcoin_safe_version: ">=0.0.0,<999.0.0"',
                'python: ">=3.10,<3.13"',
                "btcpay:",
                f'  product_id: "{TEST_SCHEDULE_PRODUCT_ID}"',
                "",
            ]
        ),
        encoding="utf-8",
    )

    config = load_external_plugin_btcpay_config(package_root)

    assert config.product_id == TEST_SCHEDULE_PRODUCT_ID


def test_load_external_plugin_btcpay_config_from_bytecode_pyproject(tmp_path: Path) -> None:
    bundle_root = tmp_path / "bundle"
    package_root = bundle_root / "test_plugin"
    module_file = package_root / "_bytecode" / "cpython-312" / "test_plugin" / "client.pyc"
    module_file.parent.mkdir(parents=True, exist_ok=True)
    module_file.write_bytes(b"")
    (bundle_root / "pyproject.toml").write_text(
        "\n".join(
            [
                "[tool.poetry]",
                'name = "test-plugin"',
                'version = "0.1.0"',
                "",
                "[tool.bitcoin_safe.plugin]",
                'entrypoint = "test_plugin/plugin_bundle.py"',
                'bitcoin_safe_version = ">=0.0.0,<999.0.0"',
                'provider = "Tests"',
                "",
                "[tool.bitcoin_safe.plugin.btcpay]",
                f'product_id = "{TEST_SCHEDULE_PRODUCT_ID}"',
                "",
            ]
        ),
        encoding="utf-8",
    )

    config = load_external_plugin_btcpay_config(package_root)

    assert config.product_id == TEST_SCHEDULE_PRODUCT_ID


def test_external_plugin_resources_reload_translator_installs_matching_qm(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    package_root = tmp_path / "test_plugin"
    _write_minimal_plugin_manifest(package_root)
    locales_dir = package_root / "locales"
    locales_dir.mkdir(parents=True)
    module_file = package_root / "client.py"
    module_file.write_text("", encoding="utf-8")
    source_qm = Path(__file__).resolve().parents[2] / "bitcoin_safe" / "gui" / "locales" / "app_de_DE.qm"
    (locales_dir / "app_de_DE.qm").write_bytes(source_qm.read_bytes())

    config = _make_config(tmp_path)
    config.language_code = "de_DE"
    resources = ExternalPluginResources(str(module_file), "test_plugin", config)

    try:
        assert resources._translator is not None
    finally:
        resources.close()
        assert resources._translator is None


def test_external_plugin_resources_reload_translator_falls_back_to_package_prefix(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    package_root = tmp_path / "test_plugin"
    _write_minimal_plugin_manifest(package_root)
    locales_dir = package_root / "locales"
    locales_dir.mkdir(parents=True)
    module_file = package_root / "client.py"
    module_file.write_text("", encoding="utf-8")
    source_qm = Path(__file__).resolve().parents[2] / "bitcoin_safe" / "gui" / "locales" / "app_de_DE.qm"
    (locales_dir / "test_plugin_de_DE.qm").write_bytes(source_qm.read_bytes())

    config = _make_config(tmp_path)
    config.language_code = "de_DE"
    resources = ExternalPluginResources(str(module_file), "test_plugin", config)

    try:
        assert resources._translator is not None
    finally:
        resources.close()
        assert resources._translator is None


def test_external_plugin_resources_reload_translator_skips_missing_qm(
    qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    package_root = tmp_path / "test_plugin"
    _write_minimal_plugin_manifest(package_root)
    (package_root / "locales").mkdir(parents=True)
    module_file = package_root / "client.py"
    module_file.write_text("", encoding="utf-8")

    config = _make_config(tmp_path)
    config.language_code = "de_DE"
    resources = ExternalPluginResources(str(module_file), "test_plugin", config)

    try:
        assert resources._translator is None
    finally:
        resources.close()


def test_external_plugin_resources_reload_translator_replaces_existing_translator(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    package_root = tmp_path / "test_plugin"
    _write_minimal_plugin_manifest(package_root)
    locales_dir = package_root / "locales"
    locales_dir.mkdir(parents=True)
    module_file = package_root / "client.py"
    module_file.write_text("", encoding="utf-8")
    source_dir = Path(__file__).resolve().parents[2] / "bitcoin_safe" / "gui" / "locales"
    (locales_dir / "app_de_DE.qm").write_bytes((source_dir / "app_de_DE.qm").read_bytes())
    (locales_dir / "app_fr_FR.qm").write_bytes((source_dir / "app_fr_FR.qm").read_bytes())

    installed: list[object] = []
    removed: list[object] = []

    def _install_translator(_app: QApplication, translator: object) -> bool:
        installed.append(translator)
        return True

    def _remove_translator(_app: QApplication, translator: object) -> bool:
        removed.append(translator)
        return True

    monkeypatch.setattr(QApplication, "installTranslator", _install_translator)
    monkeypatch.setattr(QApplication, "removeTranslator", _remove_translator)

    config = _make_config(tmp_path)
    config.language_code = "de_DE"
    resources = ExternalPluginResources(str(module_file), "test_plugin", config)

    try:
        first_translator = resources._translator
        assert first_translator is not None
        assert installed == [first_translator]
        assert removed == []

        config.language_code = "fr_FR"
        resources.reload_translator()

        assert removed == [first_translator]
        assert resources._translator is not None
        assert resources._translator is not first_translator
        assert installed[-1] is resources._translator
    finally:
        resources.close()


def test_plugin_widget_update_ui_refreshes_runtime_metadata(qapp: QApplication) -> None:
    del qapp
    client = _DisplayMetadataPluginClient()
    widget = client.create_plugin_widget()
    initial_pixmap = widget.icon_label.pixmap()
    pixmap = QPixmap(16, 16)
    pixmap.fill(QColor("red"))
    icon = QIcon(pixmap)

    client.set_display_metadata(
        title="Updated Plugin",
        description="Updated description",
        provider="Updated provider",
        icon=icon,
    )
    widget.updateUi()

    assert client.node.title == "Updated Plugin"
    assert widget.title_label.text() == "<b>Updated Plugin</b>"
    assert widget.provider_label.text() == "Provided by: Updated provider"
    assert widget.description_label.text() == "Updated description"
    assert initial_pixmap is not None
    assert initial_pixmap.isNull()
    assert widget.icon_label.pixmap() is not None
    assert not widget.icon_label.pixmap().isNull()
    assert client.icon.cacheKey() == icon.cacheKey()

    widget.close()
    client.close()


def test_plugin_manager_refreshes_client_translators_on_language_switch(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp

    def _empty_external_state(cls, context, external_registry):
        del cls, context, external_registry
        return {}

    monkeypatch.setattr(PluginManager, "_refresh_external_state", classmethod(_empty_external_state))
    config = _make_config(tmp_path)
    signals = Signals()
    wallet_functions = WalletFunctions(signals)
    client = _TrackingPluginClient()
    manager = PluginManager(
        wallet_functions=wallet_functions,
        config=config,
        fx=_DummyFX(),
        loop_in_thread=None,
        external_registry=ExternalPluginRegistry.from_config(config),
        clients=[client, _DisplayMetadataPluginClient()],
        parent=None,
    )

    try:
        signals.language_switch.emit()

        assert client.reload_translator_calls == 1
        assert client.update_ui_calls == 1
    finally:
        manager.close()


def test_external_plugin_widget_enables_update_button_while_enabled(qapp: QApplication) -> None:
    del qapp
    client = _DisplayMetadataPluginClient()
    client.set_plugin_identity(
        plugin_source=PluginClientSource.EXTERNAL,
        plugin_bundle_id="test-plugin",
    )
    client.set_external_state(
        update_available=True,
        installed_version="1.0.0",
        available_version="9.9.9",
        available_hash="new-hash-long",
    )
    widget = client.create_plugin_widget()

    try:
        update_button = widget.update_button
        assert not update_button.isHidden()
        assert update_button.isEnabled()
        assert widget.version_label.parentWidget() is widget.metadata_row
        assert widget.provider_label.parentWidget() is widget.metadata_row
        assert widget.metadata_layout.itemAt(0).widget() is widget.version_label
        assert widget.metadata_layout.itemAt(1).widget() is widget.metadata_separator_label
        assert widget.metadata_layout.itemAt(2).widget() is widget.provider_label
        assert widget.version_label.text() == "Version 1.0.0"
        assert not widget.metadata_separator_label.isHidden()
        assert update_button.text() == "Update to 9.9.9 (hash: new-hash)"

        client.set_enabled(False)
        widget.updateUi()

        assert not update_button.isHidden()
        assert update_button.isEnabled()
    finally:
        widget.close()
        client.close()


def test_plugin_manager_reports_disabled_plugin_updates(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp

    def _empty_external_state(cls, context, external_registry):
        del cls, context, external_registry
        return {}

    monkeypatch.setattr(PluginManager, "_refresh_external_state", classmethod(_empty_external_state))
    client = _DisplayMetadataPluginClient()
    client.set_plugin_identity(
        plugin_source=PluginClientSource.EXTERNAL,
        plugin_bundle_id="test-plugin",
    )
    manager = PluginManager(
        **_plugin_manager_init_kwargs(tmp_path, loop_in_thread=None),
        clients=[client],
        parent=None,
    )

    try:
        client.set_enabled(False)
        client.set_external_state(update_available=True)

        assert manager.has_plugin_updates()
    finally:
        manager.close()


def test_plugin_manager_emits_plugin_updates_changed_after_registry_refresh(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp

    def _empty_external_state(cls, context, external_registry):
        del cls, context, external_registry
        return {}

    monkeypatch.setattr(PluginManager, "_refresh_external_state", classmethod(_empty_external_state))
    signals = Signals()
    manager_kwargs = _plugin_manager_init_kwargs(tmp_path, loop_in_thread=None)
    manager_kwargs["wallet_functions"] = WalletFunctions(signals)
    manager = PluginManager(
        **manager_kwargs,
        parent=None,
    )
    emissions = 0

    def record_emission() -> None:
        nonlocal emissions
        emissions += 1

    signals.plugin_updates_changed.connect(record_emission)

    try:
        manager._refresh_external_registry_state()

        assert emissions == 1
    finally:
        manager.close()


def test_plugin_widget_shows_open_button_only_while_enabled(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    del qapp
    client = _DisplayMetadataPluginClient()
    opened: list[bool] = []

    def record_open() -> bool:
        opened.append(True)
        return True

    monkeypatch.setattr(client.node, "select", record_open)
    widget = client.create_plugin_widget()

    try:
        assert not widget.open_button.isHidden()
        assert widget.open_button.text() == "Open"
        assert widget.open_button.parentWidget() is widget.action_buttons_container

        widget.open_button.click()
        assert opened == [True]

        client.set_enabled(False)
        assert widget.open_button.isHidden()

        client.set_enabled(True)
        assert not widget.open_button.isHidden()
    finally:
        widget.close()
        client.close()


def test_external_plugin_widget_orders_action_buttons_left_to_right(qapp: QApplication) -> None:
    del qapp
    client = _DisplayMetadataPluginClient()
    client.set_plugin_identity(
        plugin_source=PluginClientSource.EXTERNAL,
        plugin_bundle_id="test-plugin",
    )
    client.set_external_state(
        update_available=True,
        installed_version="1.0.0",
        available_version="9.9.9",
        available_hash="new-hash",
    )
    client.set_enabled(False)
    widget = client.create_plugin_widget()

    try:
        assert isinstance(widget.management_layout, QHBoxLayout)
        assert widget.management_layout.itemAt(0).widget() is widget.management_buttons_container
        assert widget.management_layout.itemAt(1).spacerItem() is not None
        assert widget.management_layout.itemAt(2).widget() is widget.destructive_buttons_container
        assert not widget.update_button.isHidden()
        assert widget.delete_button.parentWidget() is widget.action_buttons_container
        assert widget.update_button.parentWidget() is widget.action_buttons_container
        assert isinstance(widget.action_buttons_layout, QVBoxLayout)
        assert widget.action_buttons_layout.itemAt(0).widget() is widget.open_button
        assert widget.action_buttons_layout.itemAt(1).widget() is widget.update_button
        assert widget.action_buttons_layout.itemAt(2).widget() is widget.delete_button
        assert widget.open_button.isHidden()
        assert not widget.delete_button.isHidden()
        assert widget.sizePolicy().verticalPolicy() == QSizePolicy.Policy.Fixed

        client.set_external_state(update_available=False, installed_version="9.9.9")
        widget.updateUi()
        assert widget.update_button.isHidden()
        assert not widget.delete_button.isHidden()
        assert widget.action_buttons_layout.indexOf(widget.delete_button) == 2

        client.set_enabled(True)
        assert not widget.open_button.isHidden()
        assert widget.delete_button.isHidden()
        assert widget.action_buttons_layout.indexOf(widget.open_button) == 0
    finally:
        widget.close()
        client.close()


def test_source_catalog_item_widget_shows_versions_in_status_and_button(qapp: QApplication) -> None:
    del qapp
    item = SourceCatalogItem(
        entry=ExternalPluginCatalogEntry(
            source_id="test-source",
            source_display_name="Test Source",
            bundle_id="test-plugin",
            version="2.0.0",
            display_name="Test Plugin",
            description="Test description",
            provider="Tests",
            entrypoint="test_plugin/plugin_bundle.py",
            app_version_specifier=">=0.0.0",
            folder_hash="hash",
            release_ref="main",
            update_available=True,
            installed_version="1.0.0",
        ),
        parent=None,
    )
    widget = item.create_plugin_widget()

    try:
        assert widget.version_label.text() == "Version 1.0.0 -> 2.0.0 (hash: hash)"
        assert widget.install_button.text() == "Update to 2.0.0 (hash: hash)"
        assert not widget.install_button.isHidden()
    finally:
        widget.close()


def test_source_catalog_item_widget_uses_spinning_install_button(qapp: QApplication) -> None:
    del qapp
    item = SourceCatalogItem(
        entry=ExternalPluginCatalogEntry(
            source_id="test-source",
            source_display_name="Test Source",
            bundle_id="test-plugin",
            version="2.0.0",
            display_name="Test Plugin",
            description="Test description",
            provider="Tests",
            entrypoint="test_plugin/plugin_bundle.py",
            app_version_specifier=">=0.0.0",
            folder_hash="hash",
            release_ref="main",
        ),
        parent=None,
    )
    widget = item.create_plugin_widget()

    try:
        assert isinstance(widget.install_button, SpinningButton)
    finally:
        widget.close()


def test_external_registry_marks_hash_only_plugin_change_as_update(tmp_path: Path, monkeypatch) -> None:
    config = _make_config(tmp_path)
    registry = ExternalPluginRegistry(
        PluginRuntimeContext(
            wallet_functions=WalletFunctions(Signals()),
            config=config,
            fx=_DummyFX(),
            loop_in_thread=None,
            subscription_price_lookup=None,
            parent=None,
        )
    )
    source = PluginSource(
        source_id="test-source",
        display_name="Test Source",
        manifest_url="https://dummy.example/source.toml",
        pinned_source_public_key="key",
        auth_config=PluginSourceAuthConfig(),
    )
    plugin = ExternalPluginCatalogEntry(
        source_id="test-source",
        source_display_name="Test Source",
        bundle_id="test-plugin",
        version="1.0.0",
        display_name="Test Plugin",
        description="Test description",
        provider="Tests",
        entrypoint="test_plugin/plugin_bundle.py",
        app_version_specifier=">=0.0.0",
        folder_hash="new-hash",
        release_ref="main",
    )
    manifest = VerifiedPluginSourceManifest(
        source_id="test-source",
        display_name="Test Source",
        source_serial=1,
        signer_fingerprint="fingerprint",
        manifest_url=source.manifest_url,
        plugins=(plugin,),
    )
    installed_metadata = InstalledSourcePluginMetadata(
        bundle_id="test-plugin",
        source_id="test-source",
        version="1.0.0",
        folder_hash="old-hash",
        installed_at="2026-04-21T00:00:00+00:00",
        verified_signer_fingerprint="fingerprint",
        catalog_entry=replace(plugin, folder_hash="old-hash"),
    )

    monkeypatch.setattr(registry, "load_sources", lambda: [source])
    monkeypatch.setattr(
        registry,
        "load_cached_source_catalog",
        lambda source_id: manifest if source_id == source.source_id else None,
    )
    monkeypatch.setattr(registry, "load_installed_metadata", lambda: {plugin.bundle_id: installed_metadata})

    entries = registry.list_available_plugins()

    assert len(entries) == 1
    assert entries[0].update_available is True
    assert entries[0].installed_version == "1.0.0"
    assert entries[0].installed_folder_hash == "old-hash"


def test_external_registry_keeps_installed_plugin_when_newer_catalog_version_is_incompatible(
    tmp_path: Path, monkeypatch
) -> None:
    config = _make_config(tmp_path)
    registry = ExternalPluginRegistry(
        PluginRuntimeContext(
            wallet_functions=WalletFunctions(Signals()),
            config=config,
            fx=_DummyFX(),
            loop_in_thread=None,
            subscription_price_lookup=None,
            parent=None,
        )
    )
    source = PluginSource(
        source_id="test-source",
        display_name="Test Source",
        manifest_url="https://dummy.example/source.toml",
        pinned_source_public_key="key",
        auth_config=PluginSourceAuthConfig(),
        enabled=True,
        last_seen_source_serial=1,
    )
    installed_plugin = ExternalPluginCatalogEntry(
        source_id="test-source",
        source_display_name="Test Source",
        bundle_id="test-plugin",
        version="1.0.0",
        display_name="Test Plugin",
        description="Test description",
        provider="Tests",
        entrypoint="test_plugin/plugin_bundle.py",
        app_version_specifier=">=0.0.0",
        folder_hash="hash-v1",
        release_ref="v1",
    )
    manifest_v1 = VerifiedPluginSourceManifest(
        source_id=source.source_id,
        display_name=source.display_name,
        source_serial=1,
        signer_fingerprint="fingerprint",
        manifest_url=source.manifest_url,
        plugins=(installed_plugin,),
    )
    installed_metadata = InstalledSourcePluginMetadata(
        bundle_id="test-plugin",
        source_id="test-source",
        version="1.0.0",
        folder_hash="hash-v1",
        installed_at="2026-04-21T00:00:00+00:00",
        verified_signer_fingerprint="fingerprint",
        catalog_entry=installed_plugin,
    )
    registry._write_source(source)
    registry.source_catalogs[source.source_id] = manifest_v1
    registry.installed_plugins[installed_plugin.bundle_id] = installed_metadata

    source_toml = "\n".join(
        [
            'schema_version = "1"',
            'source_id = "test-source"',
            'display_name = "Test Source"',
            "source_serial = 2",
            "",
            "[[plugins]]",
            'bundle_id = "test-plugin"',
            'folder_hash = "hash-v2"',
            'release_ref = "v2"',
            "",
        ]
    )

    def _fake_fetch_bytes(url: str, headers: dict[str, str], proxy_info: ProxyInfo | None) -> bytes:
        del headers, proxy_info
        if url.endswith(".asc"):
            return b"signature"
        if url.endswith("pyproject.toml"):
            return _plugin_pyproject_text(
                version="2.0.0",
                bitcoin_safe_version=">9999.0.0",
            ).encode("utf-8")
        return source_toml.encode("utf-8")

    class _FakeVerifier:
        def __init__(self, list_of_known_keys, proxies) -> None:
            del list_of_known_keys, proxies

        def import_public_key_block(self, public_key_block: str) -> SimpleNamespace:
            del public_key_block
            return SimpleNamespace(fingerprint="A" * 40)

        def verify_detached_signature_with_fingerprint(
            self, binary_file: Path, signature_file: Path
        ) -> tuple[bool, str]:
            del binary_file, signature_file
            return True, "A" * 40

    monkeypatch.setattr(
        "bitcoin_safe.plugin_framework.external_plugin_registry.fetch_bytes", _fake_fetch_bytes
    )
    monkeypatch.setattr(
        "bitcoin_safe.plugin_framework.external_plugin_registry.SignatureVerifyer", _FakeVerifier
    )

    refreshed = asyncio.run(registry.refresh_sources(recheck_installed=False))

    assert len(refreshed) == 1
    assert registry.load_installed_metadata()[installed_plugin.bundle_id] == installed_metadata

    entries = registry.list_available_plugins()

    assert len(entries) == 1
    assert entries[0].bundle_id == installed_plugin.bundle_id
    assert entries[0].version == "1.0.0"
    assert entries[0].installed_version == "1.0.0"
    assert entries[0].folder_hash == "hash-v1"
    assert entries[0].installed_folder_hash == "hash-v1"
    assert entries[0].update_available is False

    item = SourceCatalogItem(entry=entries[0], parent=None)
    widget = item.create_plugin_widget()

    try:
        assert widget.status_label.text() == "Installed version: 1.0.0"
        assert widget.version_label.text() == "Version 1.0.0"
        assert widget.install_button.isHidden()
    finally:
        widget.close()


def test_settings_tabs_refresh_on_language_switch(qapp: QApplication, tmp_path: Path) -> None:
    del qapp
    config = _make_config(tmp_path)
    signals = Signals()
    language_chooser = LanguageChooser(
        config=config,
        signals_language_switch=[signals.language_switch],
        signals_currency_switch=signals.currency_switch,
        parent=None,
    )
    settings = Settings(
        config=config,
        signals=signals,
        language_chooser=language_chooser,
        fx=_DummyFX(),
        parent=None,
    )

    try:
        settings.setTabText(settings.indexOf(settings.about_tab), "changed")
        settings.setTabText(settings.indexOf(settings.langauge_ui), "changed")
        settings.setTabText(settings.indexOf(settings.network_settings_ui), "changed")

        signals.language_switch.emit()

        assert settings.tabText(settings.indexOf(settings.about_tab)) == "About"
        assert settings.tabText(settings.indexOf(settings.langauge_ui)) == "General"
        assert settings.tabText(settings.indexOf(settings.network_settings_ui)) == "Network"
    finally:
        settings.close()


def test_settings_combo_boxes_follow_theme_selection(qapp: QApplication, tmp_path: Path) -> None:
    original_palette = QPalette(qapp.palette())
    config = _make_config(tmp_path)
    signals = Signals()
    language_chooser = LanguageChooser(
        config=config,
        signals_language_switch=[signals.language_switch],
        signals_currency_switch=signals.currency_switch,
        parent=None,
    )
    settings = Settings(config=config, signals=signals, language_chooser=language_chooser, fx=_DummyFX())
    try:
        settings.setCurrentWidget(settings.langauge_ui)
        settings.show()
        qapp.processEvents()
        theme_combo = settings.langauge_ui.theme_combo
        assert theme_combo is not None
        combos = settings.findChildren(QComboBox)
        assert len(combos) >= 7

        from bitcoin_safe.theme import apply_theme_mode

        apply_theme_mode(qapp, ThemeMode.SYSTEM)
        qapp.processEvents()
        button_roles = (QPalette.ColorRole.Button, QPalette.ColorRole.ButtonText)
        view_roles = (QPalette.ColorRole.Base, QPalette.ColorRole.Text)
        system_palettes = [
            (
                {role: combo.palette().color(role) for role in button_roles},
                {role: combo.view().palette().color(role) for role in view_roles},
            )
            for combo in combos
        ]

        for theme_mode in (ThemeMode.LIGHT, ThemeMode.DARK, ThemeMode.SYSTEM, ThemeMode.LIGHT):
            theme_combo.setCurrentIndex(theme_combo.findData(theme_mode))
            qapp.processEvents()
            for combo, (sys_btn, sys_view) in zip(combos, system_palettes, strict=True):
                for role in button_roles:
                    expected = sys_btn[role] if theme_mode == ThemeMode.SYSTEM else qapp.palette().color(role)
                    assert combo.palette().color(role) == expected
                for role in view_roles:
                    expected = (
                        sys_view[role] if theme_mode == ThemeMode.SYSTEM else qapp.palette().color(role)
                    )
                    assert combo.view().palette().color(role) == expected
                assert combo.style().styleHint(QStyle.StyleHint.SH_ComboBox_Popup) == 0
    finally:
        settings.close()
        apply_theme_mode(qapp, ThemeMode.SYSTEM)
        qapp.setPalette(original_palette)


def test_settings_use_maximum_tab_height(qapp: QApplication, tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    signals = Signals()
    language_chooser = LanguageChooser(
        config=config,
        signals_language_switch=[signals.language_switch],
        signals_currency_switch=signals.currency_switch,
        parent=None,
    )
    settings = Settings(
        config=config,
        signals=signals,
        language_chooser=language_chooser,
        fx=_DummyFX(),
        parent=None,
    )

    try:
        settings.show()
        qapp.processEvents()
        settings.setCurrentWidget(settings.about_tab)
        qapp.processEvents()
        initial_height = settings.height()

        settings.setCurrentWidget(settings.network_settings_ui)
        qapp.processEvents()

        assert settings.height() == initial_height
        assert settings.height() >= settings.network_settings_ui.minimumSizeHint().height()
    finally:
        settings.close()


def test_plugin_manager_updates_enabled_plugin_by_reloading_replacement(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    config = _make_config(tmp_path)
    registry = ExternalPluginRegistry.from_config(config)
    bundle_id = "test-plugin"
    current_hash = {"value": "hash-v1"}

    class _UpdatedPluginClient(_LoadTrackingPluginClient):
        def __init__(self, enabled: bool = True, setting: str = "default") -> None:
            super().__init__(enabled=enabled)
            self.setting = setting

        def dump(self) -> dict[str, Any]:
            data = super().dump()
            data["setting"] = self.setting
            return data

    def _discover(self: ExternalPluginRegistry, context: PluginRuntimeContext):
        del self, context
        return [_external_bundle_for_test(bundle_id, current_hash["value"], _UpdatedPluginClient)]

    monkeypatch.setattr(ExternalPluginRegistry, "discover_verified_bundles", _discover)
    manager = PluginManager(
        wallet_functions=WalletFunctions(Signals()),
        config=config,
        fx=_DummyFX(),
        loop_in_thread=_ImmediateLoopInThread(),
        external_registry=registry,
        parent=None,
    )
    manager.create_and_connect_clients(
        descriptor=_test_descriptor(), wallet_id="wallet", category_core=SimpleNamespace()
    )
    current_client = next(client for client in manager.clients if client.plugin_bundle_id == bundle_id)
    current_client.set_enabled(True)
    other_manager = PluginManager(
        wallet_functions=WalletFunctions(Signals()),
        config=config,
        fx=_DummyFX(),
        loop_in_thread=_ImmediateLoopInThread(),
        external_registry=registry,
        parent=None,
    )
    other_manager.create_and_connect_clients(
        descriptor=_test_descriptor(), wallet_id="other-wallet", category_core=SimpleNamespace()
    )
    other_client = next(client for client in other_manager.clients if client.plugin_bundle_id == bundle_id)
    other_client.set_enabled(True)
    assert isinstance(other_client, _UpdatedPluginClient)
    other_client.setting = "wallet B custom setting"
    entry = ExternalPluginCatalogEntry(
        source_id="test-source",
        source_display_name="Test Source",
        bundle_id=bundle_id,
        version="2.0.0",
        display_name="Test Plugin",
        description="Test description",
        provider="Tests",
        entrypoint="test_plugin/plugin_bundle.py",
        app_version_specifier=">=0.0.0",
        folder_hash="hash-v2",
        release_ref="main",
        update_available=True,
        installed_version="1.0.0",
    )
    install_calls: list[tuple[str, str]] = []

    async def _install_plugin(source_id: str, bundle_id: str) -> InstalledSourcePluginMetadata:
        assert current_client.unload_calls == 2
        assert other_client.unload_calls == 2
        payload = other_manager._parse_client_payload(other_manager._serialize_client_payload(other_client))
        assert payload is not None and payload["enabled"] is True
        install_calls.append((source_id, bundle_id))
        current_hash["value"] = "hash-v2"
        return _installed_source_plugin_metadata(
            source_id=source_id,
            bundle_id=bundle_id,
            version=entry.version,
            folder_hash=entry.folder_hash,
        )

    monkeypatch.setattr(manager.external_registry, "install_plugin", _install_plugin)

    try:

        async def _failed_install(source_id: str, bundle_id: str) -> InstalledSourcePluginMetadata:
            assert current_client.unload_calls == 1
            assert other_client.unload_calls == 1
            raise RuntimeError("installation failed")

        monkeypatch.setattr(manager.external_registry, "install_plugin", _failed_install)
        monkeypatch.setattr(manager, "_show_async_registry_error", lambda error: None)
        manager.update_installed_source_plugin(current_client, entry)
        assert current_client.enabled and other_client.enabled
        assert current_client.load_calls == 2 and other_client.load_calls == 2
        monkeypatch.setattr(manager.external_registry, "install_plugin", _install_plugin)
        manager.update_installed_source_plugin(current_client, entry)

        assert install_calls == [("test-source", bundle_id)]
        replacement = next(client for client in manager.clients if client.plugin_bundle_id == bundle_id)
        assert replacement is not current_client
        assert replacement.enabled
        assert replacement.load_calls == 1
        assert current_client.unload_calls == 2
        other_replacement = next(
            client for client in other_manager.clients if client.plugin_bundle_id == bundle_id
        )
        assert other_replacement is not other_client
        assert other_replacement.enabled
        assert isinstance(other_replacement, _UpdatedPluginClient)
        assert other_replacement.setting == "wallet B custom setting"
        assert other_replacement.load_calls == 1
    finally:
        other_manager.close()
        manager.close()


def test_paid_plugin_business_plan_cannot_restart_during_update(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del qapp
    config = _make_config(tmp_path)
    registry = ExternalPluginRegistry.from_config(config)
    client = _PaidStateTrackingPluginClient(
        config=config, fx=_DummyFX(), loop_in_thread=None, additional_access_providers=[lambda: True]
    )
    client.set_plugin_identity(PluginClientSource.EXTERNAL, "paid-plugin")
    manager = PluginManager(
        wallet_functions=WalletFunctions(Signals()),
        config=config,
        fx=_DummyFX(),
        loop_in_thread=_ImmediateLoopInThread(),
        external_registry=registry,
        clients=[client],
    )
    client.set_enabled(True)
    entry = ExternalPluginCatalogEntry(
        source_id="source",
        source_display_name="Source",
        bundle_id="paid-plugin",
        version="2.0",
        display_name="Paid",
        description="",
        provider="Tests",
        entrypoint="plugin.py",
        app_version_specifier=">=0",
        folder_hash="hash",
        release_ref="main",
    )

    async def install(source_id: str, bundle_id: str) -> InstalledSourcePluginMetadata:
        assert client.unload_calls == 1
        client.on_business_plan_changed()
        client.load(refresh_subscription_status=False)
        client.set_enabled(True)
        assert not client.enabled
        assert client.load_calls == 1
        raise ExternalPluginError("failed")

    monkeypatch.setattr(registry, "install_plugin", install)
    monkeypatch.setattr(manager, "_show_async_registry_error", lambda error: None)
    try:
        manager.update_installed_source_plugin(client, entry)
        assert client.enabled
        assert client.load_calls == 2
    finally:
        manager.close()


def test_uninstall_unloads_both_wallets_before_removing_lazy_imports(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del qapp
    config = _make_config(tmp_path)
    registry = ExternalPluginRegistry.from_config(config)
    bundle_id = "lazy-plugin"
    plugin_dir = registry.installed_dir / bundle_id
    package = plugin_dir / "test_plugin"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "plugin_bundle.py").write_text("", encoding="utf-8")
    (package / "lazy.py").write_text("VALUE = 42\n", encoding="utf-8")
    namespace = "bitcoin_safe_external_plugin_uninstall_lazy_test"
    layout = _PluginArtifactLayout("test_plugin", Path("plugin_bundle.py"), None)
    registry._load_module(namespace, f"{namespace}.test_plugin.plugin_bundle", plugin_dir, layout)
    registry.installed_plugins[bundle_id] = _installed_source_plugin_metadata("source", bundle_id)
    unload_results: list[int] = []

    class _LazyClient(_LoadTrackingPluginClient):
        def unload(self) -> None:
            super().unload()
            if self.wallet_context and self.wallet_context.wallet_id == "wallet-b":
                module = importlib.import_module(f"{namespace}.test_plugin.lazy")
                unload_results.append(module.VALUE)

    def discover(self: ExternalPluginRegistry, context: PluginRuntimeContext):
        return [_external_bundle_for_test(bundle_id, "hash", _LazyClient)] if plugin_dir.exists() else []

    monkeypatch.setattr(ExternalPluginRegistry, "discover_verified_bundles", discover)
    monkeypatch.setattr("bitcoin_safe.plugin_framework.plugin_manager.question_dialog", lambda **kwargs: True)
    managers = [
        PluginManager(
            wallet_functions=WalletFunctions(Signals()),
            config=config,
            fx=_DummyFX(),
            loop_in_thread=None,
            external_registry=registry,
        )
        for _ in range(2)
    ]
    try:
        for manager, wallet_id in zip(managers, ("wallet-a", "wallet-b"), strict=True):
            manager.create_and_connect_clients(
                descriptor=_test_descriptor(), wallet_id=wallet_id, category_core=SimpleNamespace()
            )
            client = next(client for client in manager.clients if client.plugin_bundle_id == bundle_id)
            client.set_enabled(True)
        managers[0].delete_installed_source_plugin_by_bundle_id(bundle_id)
        assert unload_results == [42]
        assert not plugin_dir.exists()
        assert all(
            not any(client.plugin_bundle_id == bundle_id for client in manager.clients)
            for manager in managers
        )
    finally:
        for manager in managers:
            manager.close()
        registry._unload_plugin_namespace(namespace)


def test_plugin_manager_update_restores_all_paid_plugin_subscription_states(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp

    def _empty_external_state(cls, context, external_registry):
        del cls, context, external_registry
        return {}

    monkeypatch.setattr(PluginManager, "_refresh_external_state", classmethod(_empty_external_state))
    monkeypatch.setattr(
        PluginManager,
        "known_classes",
        {
            **PluginManager.known_classes,
            _PaidStateTrackingPluginClient.__name__: _PaidStateTrackingPluginClient,
        },
    )

    config = _make_config(tmp_path)
    loop_in_thread = _ImmediateLoopInThread()
    fx = _DummyFX()

    def _paid_client(bundle_id: str, management_url: str) -> _PaidStateTrackingPluginClient:
        paid_client = _PaidStateTrackingPluginClient(
            config=config,
            fx=fx,
            loop_in_thread=loop_in_thread,
            additional_access_providers=None,
            enabled=False,
            subscription_product_id=TEST_SCHEDULE_PRODUCT_ID,
            subscription_managers={
                TEST_SCHEDULE_PRODUCT_ID: SubscriptionManager(
                    config=config,
                    loop_in_thread=loop_in_thread,
                    plan_id=TEST_MONTHLY_PLAN_ID,
                    management_url=management_url,
                    stored_subscription_status=_stored_subscription_status(
                        SubscriptionStatusResponse(
                            plan_id=TEST_MONTHLY_PLAN_ID, status=SubscriptionStatusCode.TRIAL
                        )
                    ),
                )
            },
            selected_subscription_key=TEST_SCHEDULE_PRODUCT_ID,
        )
        paid_client.set_plugin_identity(
            plugin_source=PluginClientSource.EXTERNAL,
            plugin_bundle_id=bundle_id,
        )
        return paid_client

    current_client = _paid_client("test-plugin", "https://example.com/manage-test")
    other_client = _paid_client("other-plugin", "https://example.com/manage-other")
    manager = PluginManager(
        wallet_functions=WalletFunctions(Signals()),
        config=config,
        fx=fx,
        loop_in_thread=loop_in_thread,
        external_registry=ExternalPluginRegistry.from_config(config),
        clients=[current_client, other_client],
        parent=None,
    )
    entry = ExternalPluginCatalogEntry(
        source_id="test-source",
        source_display_name="Test Source",
        bundle_id="test-plugin",
        version="2.0.0",
        display_name="Test Plugin",
        description="Test description",
        provider="Tests",
        entrypoint="test_plugin/plugin_bundle.py",
        app_version_specifier=">=0.0.0",
        folder_hash="new-hash",
        release_ref="main",
        update_available=True,
        installed_version="1.0.0",
    )
    try:

        async def _install_plugin(source_id: str, bundle_id: str) -> InstalledSourcePluginMetadata:
            return _installed_source_plugin_metadata(
                source_id=source_id,
                bundle_id=bundle_id,
                version=entry.version,
                folder_hash=entry.folder_hash,
            )

        monkeypatch.setattr(manager.external_registry, "install_plugin", _install_plugin)
        monkeypatch.setattr(manager, "_refresh_external_registry_state", lambda: True)

        def _refresh_after_registry_change(runtime_changed: bool) -> None:
            assert runtime_changed is True
            assert len(manager.serialized_client_dumps) == 2
            class_kwargs = {
                _PaidStateTrackingPluginClient.__name__: _PaidStateTrackingPluginClient.cls_kwargs(
                    config=config,
                    fx=fx,
                    loop_in_thread=loop_in_thread,
                    additional_access_providers=None,
                ),
                SubscriptionManager.__name__: SubscriptionManager.cls_kwargs(
                    config=config,
                    loop_in_thread=loop_in_thread,
                ),
            }

            def _restore_client(payload: str) -> _PaidStateTrackingPluginClient:
                restored_client = PluginManager._restore_client_from_payload(
                    payload,
                    class_kwargs=class_kwargs,
                )
                payload_dict = PluginManager._parse_client_payload(payload)
                assert isinstance(restored_client, _PaidStateTrackingPluginClient)
                assert payload_dict is not None
                bundle_id = payload_dict.get("plugin_bundle_id")
                assert isinstance(bundle_id, str)
                restored_client.set_plugin_identity(
                    plugin_source=PluginClientSource.EXTERNAL,
                    plugin_bundle_id=bundle_id,
                )
                return restored_client

            manager.clients = [_restore_client(payload) for payload in manager.serialized_client_dumps]

        monkeypatch.setattr(manager, "_refresh_after_registry_change", _refresh_after_registry_change)

        manager.update_installed_source_plugin(current_client, entry)

        replacement_client = manager._client_for_plugin_id(current_client.plugin_id)
        assert isinstance(replacement_client, _PaidStateTrackingPluginClient)
        assert replacement_client.subscription_manager.management_url == "https://example.com/manage-test"
        assert replacement_client.subscription_manager.stored_subscription_status.status is not None
        assert (
            replacement_client.subscription_manager.stored_subscription_status.status.status
            == SubscriptionStatusCode.TRIAL
        )
        other_replacement_client = manager._client_for_plugin_id(other_client.plugin_id)
        assert isinstance(other_replacement_client, _PaidStateTrackingPluginClient)
        assert (
            other_replacement_client.subscription_manager.management_url == "https://example.com/manage-other"
        )
        assert other_replacement_client.subscription_manager.stored_subscription_status.status is not None
        assert (
            other_replacement_client.subscription_manager.stored_subscription_status.status.status
            == SubscriptionStatusCode.TRIAL
        )
    finally:
        manager.close()


def test_plugin_manager_refresh_plugin_source_uses_background_task(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    loop_in_thread = _ImmediateLoopInThread()
    manager = PluginManager(
        **_plugin_manager_init_kwargs(tmp_path, loop_in_thread=loop_in_thread),
        parent=None,
    )
    refresh_threads: list[int] = []
    refreshed_states: list[bool] = []
    source = PluginSource(
        source_id="test-source",
        display_name="Test Source",
        manifest_url="https://example.invalid/source.toml",
        pinned_source_public_key="key",
        auth_config=PluginSourceAuthConfig(),
        enabled=True,
        last_seen_source_serial=1,
    )

    try:

        async def _refresh_sources(
            source_id: str | None = None,
            recheck_installed: bool = True,
            raise_on_error: bool = True,
        ) -> tuple[VerifiedPluginSourceManifest, ...]:
            del recheck_installed, raise_on_error
            refresh_threads.append(threading.get_ident())
            return (
                VerifiedPluginSourceManifest(
                    source_id=source.source_id,
                    display_name=source.display_name,
                    source_serial=2,
                    signer_fingerprint="fingerprint",
                    manifest_url=source.manifest_url,
                    plugins=(),
                ),
            )

        monkeypatch.setattr(
            manager.external_registry,
            "refresh_sources",
            _refresh_sources,
        )
        monkeypatch.setattr(manager, "_refresh_external_registry_state", lambda: False)
        monkeypatch.setattr(manager, "_refresh_after_registry_change", refreshed_states.append)

        manager.refresh_plugin_sources(source_id=source.source_id)

        assert refresh_threads
        assert refresh_threads[0] != threading.get_ident()
        assert refreshed_states == [False]
        assert loop_in_thread.calls[0]["key"] == f"plugin_source_refresh:{source.source_id}"
        assert loop_in_thread.calls[0]["multiple_strategy"] == MultipleStrategy.REJECT_NEW_TASK
    finally:
        manager.close()


def test_plugin_manager_manual_refresh_reports_errors_but_startup_refresh_is_silent(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    loop_in_thread = _ImmediateLoopInThread()
    manager = PluginManager(
        **_plugin_manager_init_kwargs(tmp_path, loop_in_thread=loop_in_thread),
        parent=None,
    )
    reported_errors: list[ExcInfo | Exception | None] = []

    try:

        async def _refresh_sources(
            source_id: str | None = None,
            recheck_installed: bool = True,
            raise_on_error: bool = True,
        ) -> tuple[VerifiedPluginSourceManifest, ...]:
            del source_id, recheck_installed, raise_on_error
            raise ExternalPluginError("boom")

        monkeypatch.setattr(manager.external_registry, "refresh_sources", _refresh_sources)
        monkeypatch.setattr(manager, "_show_async_registry_error", reported_errors.append)

        manager.refresh_plugin_sources(show_errors=False)
        assert reported_errors == []

        manager.refresh_plugin_sources()
        assert len(reported_errors) == 1
    finally:
        manager.close()


def test_plugin_manager_install_source_plugin_uses_background_task(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    loop_in_thread = _ImmediateLoopInThread()
    manager = PluginManager(
        **_plugin_manager_init_kwargs(tmp_path, loop_in_thread=loop_in_thread),
        parent=None,
    )
    install_threads: list[int] = []
    refreshed_states: list[bool] = []
    entry = ExternalPluginCatalogEntry(
        source_id="test-source",
        source_display_name="Test Source",
        bundle_id="test-plugin",
        version="1.0.0",
        display_name="Test Plugin",
        description="Test description",
        provider="Tests",
        entrypoint="test_plugin/plugin_bundle.py",
        app_version_specifier=">=0.0.0",
        folder_hash="hash",
        release_ref="main",
    )

    try:

        async def _install_plugin(source_id: str, bundle_id: str) -> InstalledSourcePluginMetadata:
            install_threads.append(threading.get_ident())
            return _installed_source_plugin_metadata(source_id=source_id, bundle_id=bundle_id)

        monkeypatch.setattr(
            manager.external_registry,
            "install_plugin",
            _install_plugin,
        )
        monkeypatch.setattr(manager, "_refresh_external_registry_state", lambda: False)
        monkeypatch.setattr(manager, "_refresh_after_registry_change", refreshed_states.append)

        manager.install_source_plugin(entry)

        assert install_threads
        assert install_threads[0] != threading.get_ident()
        assert refreshed_states == [False]
        assert loop_in_thread.calls[0]["key"] == "plugin_source_install:test-plugin"
        assert loop_in_thread.calls[0]["multiple_strategy"] == MultipleStrategy.REJECT_NEW_TASK
    finally:
        manager.close()


def test_plugin_manager_schedules_startup_source_refresh_when_sources_exist(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    source = PluginSource(
        source_id="test-source",
        display_name="Test Source",
        manifest_url="https://example.invalid/source.toml",
        pinned_source_public_key="key",
        auth_config=PluginSourceAuthConfig(),
        enabled=True,
        last_seen_source_serial=1,
    )

    monkeypatch.setattr(ExternalPluginRegistry, "load_sources", lambda self: [source])
    manager = PluginManager(
        **_plugin_manager_init_kwargs(tmp_path, loop_in_thread=_ImmediateLoopInThread()),
        parent=None,
    )

    try:
        assert manager._startup_source_refresh_timer is not None
        assert manager._startup_source_refresh_timer.isSingleShot()
        assert manager._startup_source_refresh_timer.interval() == 1_000
        assert manager._startup_source_refresh_timer.isActive()
        assert manager.external_registry.last_download_time is None
    finally:
        manager.close()


def test_plugin_manager_uses_injected_external_registry(qapp: QApplication, tmp_path: Path) -> None:
    del qapp
    config = _make_config(tmp_path)
    external_registry = ExternalPluginRegistry.from_config(config)
    first_manager = PluginManager(
        wallet_functions=WalletFunctions(Signals()),
        config=config,
        fx=_DummyFX(),
        loop_in_thread=None,
        external_registry=external_registry,
        parent=None,
    )
    second_manager = PluginManager(
        wallet_functions=WalletFunctions(Signals()),
        config=config,
        fx=_DummyFX(),
        loop_in_thread=None,
        external_registry=external_registry,
        parent=None,
    )

    try:
        assert first_manager.external_registry is external_registry
        assert second_manager.external_registry is external_registry
        assert "external_registry" not in first_manager.dump()
    finally:
        first_manager.close()
        second_manager.close()


def test_plugin_manager_keeps_scheduling_startup_source_refresh_until_one_runs(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    source = PluginSource(
        source_id="test-source",
        display_name="Test Source",
        manifest_url="https://example.invalid/source.toml",
        pinned_source_public_key="key",
        auth_config=PluginSourceAuthConfig(),
        enabled=True,
        last_seen_source_serial=1,
    )
    loop_in_thread = _ImmediateLoopInThread()

    monkeypatch.setattr(ExternalPluginRegistry, "load_sources", lambda self: [source])
    first_manager = PluginManager(
        **_plugin_manager_init_kwargs(tmp_path, loop_in_thread=loop_in_thread),
        parent=None,
    )
    second_manager = PluginManager(
        **_plugin_manager_init_kwargs(tmp_path, loop_in_thread=loop_in_thread),
        parent=None,
    )

    try:
        assert first_manager._startup_source_refresh_timer is not None
        assert second_manager._startup_source_refresh_timer is not None
        assert first_manager.external_registry.last_download_time is None
        assert second_manager.external_registry.last_download_time is None
    finally:
        first_manager.close()
        second_manager.close()


def test_plugin_manager_skips_startup_source_refresh_when_last_download_is_recent(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    source = PluginSource(
        source_id="test-source",
        display_name="Test Source",
        manifest_url="https://example.invalid/source.toml",
        pinned_source_public_key="key",
        auth_config=PluginSourceAuthConfig(),
        enabled=True,
        last_seen_source_serial=1,
    )
    config = _make_config(tmp_path)
    external_registry = ExternalPluginRegistry.from_config(config)
    external_registry.last_download_time = datetime.now(UTC)
    external_registry.save()

    monkeypatch.setattr(ExternalPluginRegistry, "load_sources", lambda self: [source])
    manager = PluginManager(
        wallet_functions=WalletFunctions(Signals()),
        config=config,
        fx=_DummyFX(),
        loop_in_thread=_ImmediateLoopInThread(),
        external_registry=external_registry,
        parent=None,
    )

    try:
        assert manager._startup_source_refresh_timer is None
    finally:
        manager.close()


def test_plugin_manager_reschedules_startup_source_refresh_after_restart(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    source = PluginSource(
        source_id="test-source",
        display_name="Test Source",
        manifest_url="https://example.invalid/source.toml",
        pinned_source_public_key="key",
        auth_config=PluginSourceAuthConfig(),
        enabled=True,
        last_seen_source_serial=1,
    )
    loop_in_thread = _ImmediateLoopInThread()
    refresh_calls: list[bool] = []

    monkeypatch.setattr(ExternalPluginRegistry, "load_sources", lambda self: [source])
    monkeypatch.setattr(
        PluginManager,
        "_run_plugin_source_refresh",
        lambda self, source_id=None, show_errors=True, startup=False: _mark_source_refresh_run(
            self, refresh_calls, show_errors
        ),
    )
    first_manager = PluginManager(
        **_plugin_manager_init_kwargs(tmp_path, loop_in_thread=loop_in_thread),
        parent=None,
    )

    try:
        first_manager._refresh_plugin_sources_after_startup()
        second_manager = PluginManager(
            **_plugin_manager_init_kwargs(tmp_path, loop_in_thread=loop_in_thread),
            parent=None,
        )
        try:
            assert refresh_calls == [False]
            assert first_manager.external_registry.last_download_time is not None
            assert second_manager.external_registry.last_download_time is None
            assert second_manager._startup_source_refresh_timer is not None
        finally:
            second_manager.close()
    finally:
        first_manager.close()


def test_plugin_manager_from_dump_reuses_external_state_from_class_kwargs(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    refresh_calls = 0

    def _counting_refresh(cls, context, external_registry):
        del cls, context, external_registry
        nonlocal refresh_calls
        refresh_calls += 1
        return {}

    monkeypatch.setattr(PluginManager, "_refresh_external_state", classmethod(_counting_refresh))

    signals = Signals()
    wallet_functions = WalletFunctions(signals)
    config = _make_config(tmp_path)
    class_kwargs = PluginManager.class_kwargs(
        wallet_functions=wallet_functions,
        config=config,
        fx=_DummyFX(),
        loop_in_thread=None,
        parent=None,
        external_registry=ExternalPluginRegistry.from_config(config),
    )

    manager = PluginManager.from_dump(
        {
            "__class__": PluginManager.__name__,
            "VERSION": PluginManager.VERSION,
            "clients": [],
        },
        class_kwargs=class_kwargs,
    )
    try:
        assert refresh_calls == 1
    finally:
        manager.close()


def test_plugin_manager_dump_writes_serialized_client_dumps_for_legacy_client_state(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    _patch_plugin_manager_for_builtin_client(
        monkeypatch, _DisplayMetadataPluginClient, _GenericBuiltinBundleModule
    )

    client = _DisplayMetadataPluginClient()
    client.set_plugin_identity(plugin_source=PluginClientSource.BUILTIN)
    manager = PluginManager.from_dump(
        {
            "__class__": PluginManager.__name__,
            "VERSION": "0.0.16",
            "clients": [client],
        },
        class_kwargs=_plugin_manager_class_kwargs(tmp_path),
    )
    try:
        dumped = manager.dump()

        assert "serialized_client_dumps" in dumped
        assert len(dumped["serialized_client_dumps"]) == 1
        assert "clients" not in dumped
        assert manager.serialized_client_dumps == []
        assert manager.clients == [client]
    finally:
        manager.close()


def test_plugin_manager_from_dump_keeps_legacy_deserialized_clients(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    _patch_plugin_manager_for_builtin_client(
        monkeypatch, _CloseTrackingPluginClient, _GenericBuiltinBundleModule
    )

    client = _CloseTrackingPluginClient()
    client.set_plugin_identity(plugin_source=PluginClientSource.BUILTIN)
    manager = PluginManager.from_dump(
        {
            "__class__": PluginManager.__name__,
            "VERSION": "0.0.16",
            "clients": [client],
        },
        class_kwargs=_plugin_manager_class_kwargs(tmp_path),
    )
    try:
        assert client.close_calls == 0
        assert manager.clients == [client]
        assert manager.serialized_client_dumps == []
    finally:
        manager.close()


def test_plugin_manager_from_dump_defers_restore_of_known_serialized_client_payload(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    _patch_plugin_manager_for_builtin_client(
        monkeypatch, _DisplayMetadataPluginClient, _GenericBuiltinBundleModule
    )

    client = _DisplayMetadataPluginClient()
    client.set_plugin_identity(plugin_source=PluginClientSource.BUILTIN)
    payload = _serialized_client_payload(client)
    client.close()

    manager = PluginManager.from_dump(
        {
            "__class__": PluginManager.__name__,
            "VERSION": PluginManager.VERSION,
            "serialized_client_dumps": [payload],
        },
        class_kwargs=_plugin_manager_class_kwargs(tmp_path),
    )

    try:
        assert manager.clients == []
        assert manager.serialized_client_dumps == [payload]
    finally:
        manager.close()


def test_plugin_manager_from_dump_preserves_unknown_serialized_client_payload(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    monkeypatch.setattr(
        PluginManager,
        "_refresh_external_state",
        classmethod(lambda cls, context, external_registry: {}),
    )
    payload = BaseSaveableClass.dumps_object(
        {
            "__class__": "MissingPluginClient",
            "VERSION": "0.0.1",
            "plugin_id": "missing-plugin",
            "plugin_source": PluginClientSource.EXTERNAL.value,
            "plugin_bundle_id": "missing-plugin",
            "enabled": False,
        }
    )

    manager = PluginManager.from_dump(
        {
            "__class__": PluginManager.__name__,
            "VERSION": PluginManager.VERSION,
            "serialized_client_dumps": [payload],
        },
        class_kwargs=_plugin_manager_class_kwargs(tmp_path),
    )

    try:
        assert manager.clients == []
        assert manager.serialized_client_dumps == [payload]
    finally:
        manager.close()


def test_plugin_manager_restores_pending_serialized_client_when_class_becomes_available(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    client = _DisplayMetadataPluginClient()
    client.set_plugin_identity(plugin_source=PluginClientSource.BUILTIN)
    payload = _serialized_client_payload(client)
    client.close()

    monkeypatch.setattr(
        PluginManager,
        "_refresh_external_state",
        classmethod(lambda cls, context, external_registry: {}),
    )
    manager = PluginManager.from_dump(
        {
            "__class__": PluginManager.__name__,
            "VERSION": PluginManager.VERSION,
            "serialized_client_dumps": [payload],
        },
        class_kwargs=_plugin_manager_class_kwargs(tmp_path),
    )

    _patch_plugin_manager_for_builtin_client(
        monkeypatch, _DisplayMetadataPluginClient, _GenericBuiltinBundleModule
    )

    try:
        manager.create_and_connect_clients(
            descriptor=_test_descriptor(),
            wallet_id="wallet-id",
            category_core=SimpleNamespace(),
        )

        assert len(manager.clients) == 1
        assert isinstance(manager.clients[0], _DisplayMetadataPluginClient)
        assert manager.serialized_client_dumps == []
    finally:
        manager.close()


def test_plugin_manager_keeps_payload_pending_when_client_from_dump_fails_then_restores_later(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    client = _FailingFromDumpPluginClient()
    client.set_plugin_identity(plugin_source=PluginClientSource.BUILTIN)
    payload = _serialized_client_payload(client)
    client.close()

    _patch_plugin_manager_for_builtin_client(
        monkeypatch, _FailingFromDumpPluginClient, _FailingBuiltinBundleModule
    )
    manager = PluginManager.from_dump(
        {
            "__class__": PluginManager.__name__,
            "VERSION": PluginManager.VERSION,
            "serialized_client_dumps": [payload],
        },
        class_kwargs=_plugin_manager_class_kwargs(tmp_path),
    )
    recovery_notifications: list[str] = []
    manager.widget.signal_plugin_state_recovery_required.connect(recovery_notifications.append)

    try:
        assert manager.clients == []
        assert manager.serialized_client_dumps == [payload]

        manager.create_and_connect_clients(
            descriptor=_test_descriptor(),
            wallet_id="wallet-id",
            category_core=SimpleNamespace(),
        )

        assert manager.clients == []
        assert manager.serialized_client_dumps == [payload]
        assert recovery_notifications == [_FailingFromDumpPluginClient.__name__]

        _FailingFromDumpPluginClient.should_fail = False
        manager.create_and_connect_clients(
            descriptor=_test_descriptor(),
            wallet_id="wallet-id",
            category_core=SimpleNamespace(),
        )

        assert len(manager.clients) == 1
        assert isinstance(manager.clients[0], _FailingFromDumpPluginClient)
        assert manager.serialized_client_dumps == []
        assert recovery_notifications == [_FailingFromDumpPluginClient.__name__]
    finally:
        _FailingFromDumpPluginClient.should_fail = True
        manager.close()


def test_plugin_manager_does_not_create_fresh_client_when_recovery_is_rejected(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    client = _FailingFromDumpPluginClient()
    client.set_plugin_identity(plugin_source=PluginClientSource.BUILTIN)
    payload = _serialized_client_payload(client)
    client.close()

    _patch_plugin_manager_for_builtin_client(
        monkeypatch, _FailingFromDumpPluginClient, _FailingBuiltinBundleModule
    )
    manager = PluginManager.from_dump(
        {
            "__class__": PluginManager.__name__,
            "VERSION": PluginManager.VERSION,
            "serialized_client_dumps": [payload],
        },
        class_kwargs=_plugin_manager_class_kwargs(tmp_path),
    )
    recovery_requests: list[str] = []
    manager.widget.signal_plugin_state_recovery_required.connect(recovery_requests.append)
    manager.set_plugin_state_recovery_allowed(False)

    try:
        manager.create_and_connect_clients(
            descriptor=_test_descriptor(),
            wallet_id="wallet-id",
            category_core=SimpleNamespace(),
        )

        assert manager.clients == []
        assert manager.serialized_client_dumps == [payload]
        assert recovery_requests == [_FailingFromDumpPluginClient.__name__]
    finally:
        manager.close()


def test_plugin_manager_preserves_disabled_plugin_state_through_broken_update_delete_reinstall(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    _FailingFromDumpPluginClient.should_fail = True
    _patch_plugin_manager_for_builtin_client(
        monkeypatch, _FailingFromDumpPluginClient, _FailingBuiltinBundleModule
    )
    monkeypatch.setattr("bitcoin_safe.plugin_framework.plugin_manager.question_dialog", lambda **kwargs: True)

    client = _FailingFromDumpPluginClient(state="important state")
    client.set_plugin_identity(
        plugin_source=PluginClientSource.EXTERNAL,
        plugin_bundle_id="test-plugin",
    )
    client.set_enabled(False)
    payload = _serialized_client_payload(client)
    loop_in_thread = _ImmediateLoopInThread()
    manager = PluginManager(
        clients=[client],
        parent=None,
        **_plugin_manager_init_kwargs(tmp_path, loop_in_thread=loop_in_thread),
    )
    installed_versions: list[str] = []
    manager.widget.signal_plugin_state_recovery_required.connect(
        lambda class_name: manager.set_plugin_state_recovery_allowed(False)
    )
    entry = ExternalPluginCatalogEntry(
        source_id="test-source",
        source_display_name="Test Source",
        bundle_id="test-plugin",
        version="2.0.0",
        display_name="Test Plugin",
        description="Test description",
        provider="Tests",
        entrypoint="test_plugin/plugin_bundle.py",
        app_version_specifier=">=0.0.0",
        folder_hash="broken-hash",
        release_ref="broken",
        update_available=True,
        installed_version="1.0.0",
    )
    try:

        async def install_plugin(source_id: str, bundle_id: str) -> InstalledSourcePluginMetadata:
            del source_id, bundle_id
            installed_versions.append(entry.version)
            return _installed_source_plugin_metadata(
                source_id=entry.source_id,
                bundle_id=entry.bundle_id,
                version=entry.version,
                folder_hash=entry.folder_hash,
            )

        monkeypatch.setattr(manager.external_registry, "install_plugin", install_plugin)
        monkeypatch.setattr(manager, "_refresh_after_registry_change", lambda runtime_changed: None)
        monkeypatch.setattr(manager, "_refresh_external_registry_state", lambda: True)
        manager.update_installed_source_plugin(client, entry)
        assert installed_versions == ["2.0.0"]
        manager.clients = []
        manager.serialized_client_dumps = [payload]

        # The broken update and subsequent reinstall must not replace the pending payload.
        assert manager._restore_pending_clients_by_class({_FailingFromDumpPluginClient}) == {}
        assert manager.serialized_client_dumps == [payload]

        manager.available_source_plugins_by_bundle_id = {entry.bundle_id: entry}
        monkeypatch.setattr(manager.external_registry, "remove_installed_plugin", lambda bundle_id: None)
        monkeypatch.setattr(manager, "_refresh_external_registry_state", lambda: False)
        manager.delete_installed_source_plugin_by_bundle_id(entry.bundle_id)
        assert manager.serialized_client_dumps == [payload]

        manager.install_source_plugin(entry)
        assert installed_versions == ["2.0.0", "2.0.0"]
        assert manager.serialized_client_dumps == [payload]

        # Persist the wallet state, close the manager, and reopen it before recovery.
        manager_dump = manager.dump()
        manager.close()
        manager = PluginManager.from_dump(
            manager_dump,
            class_kwargs=_plugin_manager_class_kwargs(tmp_path, loop_in_thread=loop_in_thread),
        )
        manager.widget.signal_plugin_state_recovery_required.connect(
            lambda class_name: manager.set_plugin_state_recovery_allowed(False)
        )
        assert manager.serialized_client_dumps == [payload]

        # Once the original implementation can load again, the original state is restored.
        _FailingFromDumpPluginClient.should_fail = False
        restored = manager._restore_pending_clients_by_class({_FailingFromDumpPluginClient})
        restored_client = restored[_FailingFromDumpPluginClient]
        assert restored_client.state == "important state"
        assert manager.serialized_client_dumps == []
    finally:
        _FailingFromDumpPluginClient.should_fail = True
        manager.close()


def test_plugin_manager_preserves_live_client_payload_when_runtime_client_becomes_unavailable(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    monkeypatch.setattr(
        PluginManager,
        "_refresh_external_state",
        classmethod(lambda cls, context, external_registry: {}),
    )

    client = _DisplayMetadataPluginClient()
    client.set_plugin_identity(
        plugin_source=PluginClientSource.EXTERNAL,
        plugin_bundle_id="test-plugin",
    )
    manager = PluginManager(
        clients=[client],
        parent=None,
        **_plugin_manager_init_kwargs(tmp_path),
    )

    try:
        monkeypatch.setattr(manager, "_all_client_classes", lambda: [])

        manager.create_and_connect_clients(
            descriptor=_test_descriptor(),
            wallet_id="wallet-id",
            category_core=SimpleNamespace(),
        )

        dumped = manager.dump()

        assert manager.clients == []
        assert len(manager.serialized_client_dumps) == 1
        assert PluginManager._payload_identity(manager.serialized_client_dumps[0]) == client.plugin_id
        assert dumped["serialized_client_dumps"] == manager.serialized_client_dumps
    finally:
        manager.close()


def test_plugin_manager_discards_snapshot_payload_when_live_client_survives_rebuild(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    monkeypatch.setattr(
        PluginManager,
        "_refresh_external_state",
        classmethod(lambda cls, context, external_registry: {}),
    )

    client = _DisplayMetadataPluginClient()
    client.set_plugin_identity(
        plugin_source=PluginClientSource.EXTERNAL,
        plugin_bundle_id="test-plugin",
    )
    manager = PluginManager(
        clients=[client],
        parent=None,
        **_plugin_manager_init_kwargs(tmp_path),
    )

    try:
        monkeypatch.setattr(manager, "_all_client_classes", lambda: [client.__class__])

        manager.create_and_connect_clients(
            descriptor=_test_descriptor(),
            wallet_id="wallet-id",
            category_core=SimpleNamespace(),
        )

        assert manager.clients == [client]
        assert manager.serialized_client_dumps == []
    finally:
        manager.close()


def test_delete_installed_source_plugin_keeps_serialized_payload(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp

    monkeypatch.setattr(
        PluginManager,
        "_refresh_external_state",
        classmethod(lambda cls, context, external_registry: {}),
    )
    monkeypatch.setattr("bitcoin_safe.plugin_framework.plugin_manager.question_dialog", lambda **kwargs: True)

    client = _DisplayMetadataPluginClient()
    client.set_plugin_identity(
        plugin_source=PluginClientSource.EXTERNAL,
        plugin_bundle_id="test-plugin",
    )
    client.set_enabled(False)
    manager = PluginManager(
        clients=[client],
        parent=None,
        **_plugin_manager_init_kwargs(tmp_path),
    )
    assert client.plugin_source == PluginClientSource.EXTERNAL
    assert client.plugin_bundle_id == "test-plugin"

    removed_bundle_ids: list[str] = []

    try:
        monkeypatch.setattr(
            manager.external_registry,
            "remove_installed_plugin",
            lambda bundle_id: removed_bundle_ids.append(bundle_id),
        )
        monkeypatch.setattr(manager, "_refresh_external_registry_state", lambda: False)
        monkeypatch.setattr(manager, "_refresh_after_registry_change", lambda runtime_changed: None)

        manager.delete_installed_source_plugin(client)

        assert removed_bundle_ids == ["test-plugin"]
        assert manager.clients == []
        assert len(manager.serialized_client_dumps) == 1
        assert PluginManager._payload_identity(manager.serialized_client_dumps[0]) == client.plugin_id
    finally:
        manager.close()


_UNTRUSTED_TEST_KEY = KnownGPGKeys.craigraw.key


def _add_source_manager(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pinned_key: str, dialog_answer: bool
) -> tuple[PluginManager, list[dict[str, object]], list[str]]:
    monkeypatch.setattr(
        PluginManager,
        "_refresh_external_state",
        classmethod(lambda cls, context, external_registry: {}),
    )
    manager = PluginManager(
        clients=[],
        parent=None,
        **_plugin_manager_init_kwargs(tmp_path),
    )
    prompts: list[dict[str, object]] = []
    added: list[str] = []

    class _FakeDialog:
        def __init__(self, parent: object) -> None:
            del parent

        def exec(self) -> int:
            return QDialog.DialogCode.Accepted

        def source_values(self) -> tuple[str, str | None, PluginSourceAuthConfig, str]:
            return "https://example.com/manifest.json", None, PluginSourceAuthConfig(), pinned_key

    def fake_dialog(**kwargs: object) -> bool:
        prompts.append(kwargs)
        return dialog_answer

    def fake_add_source(**kwargs: object) -> VerifiedPluginSourceManifest:
        added.append(str(kwargs["pinned_source_public_key"]))
        raise ExternalPluginError("stop after add")

    monkeypatch.setattr("bitcoin_safe.plugin_framework.plugin_manager.AddPluginSourceDialog", _FakeDialog)
    monkeypatch.setattr("bitcoin_safe.plugin_framework.plugin_manager.question_dialog", fake_dialog)
    monkeypatch.setattr(manager.external_registry, "add_source", fake_add_source)
    monkeypatch.setattr("bitcoin_safe.plugin_framework.plugin_manager.Message", lambda *args, **kwargs: None)
    return manager, prompts, added


def test_adding_untrusted_source_prompts_and_cancel_adds_nothing(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del qapp
    manager, prompts, added = _add_source_manager(
        tmp_path, monkeypatch, pinned_key=_UNTRUSTED_TEST_KEY, dialog_answer=False
    )

    try:
        manager.add_plugin_source()

        assert len(prompts) == 1
        assert "full access" in str(prompts[0]["text"])
        assert "keep doing so through future updates" in str(prompts[0]["text"])
        assert added == []
    finally:
        manager.close()


def test_adding_untrusted_source_trust_and_add_calls_add_source(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del qapp
    manager, prompts, added = _add_source_manager(
        tmp_path, monkeypatch, pinned_key=_UNTRUSTED_TEST_KEY, dialog_answer=True
    )

    try:
        manager.add_plugin_source()

        assert len(prompts) == 1
        assert added == [_UNTRUSTED_TEST_KEY]
    finally:
        manager.close()


def test_adding_builtin_publisher_source_does_not_prompt(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del qapp
    manager, prompts, added = _add_source_manager(
        tmp_path, monkeypatch, pinned_key=KnownGPGKeys.andreasgriffin.key, dialog_answer=False
    )

    try:
        manager.add_plugin_source()

        assert prompts == []
        assert added == [KnownGPGKeys.andreasgriffin.key]
    finally:
        manager.close()


def test_builtin_key_check_ignores_whitespace_and_armor_differences() -> None:
    builtin_key = KnownGPGKeys.andreasgriffin.key
    assert is_builtin_publisher_key(builtin_key)
    assert is_builtin_publisher_key(builtin_key.replace("\n", "\r\n") + "\n\n")


def test_builtin_key_check_fails_closed_for_unreadable_key() -> None:
    assert not is_builtin_publisher_key("not a key")
    assert not is_builtin_publisher_key("")
    assert publisher_key_fingerprint("not a key") is None


def test_enabling_plugin_from_trusted_source_never_prompts(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del qapp

    def fail_dialog(**kwargs: object) -> bool:
        raise AssertionError("enabling must not prompt for trust")

    monkeypatch.setattr("bitcoin_safe.plugin_framework.plugin_manager.question_dialog", fail_dialog)
    monkeypatch.setattr(
        PluginManager,
        "_refresh_external_state",
        classmethod(lambda cls, context, external_registry: {}),
    )
    client = _DisplayMetadataPluginClient()
    client.set_plugin_identity(plugin_source=PluginClientSource.EXTERNAL, plugin_bundle_id="test-plugin")
    client.set_enabled(False)
    manager = PluginManager(clients=[client], parent=None, **_plugin_manager_init_kwargs(tmp_path))

    try:
        client.signal_request_enabled.emit(True)

        assert client.enabled
    finally:
        manager.close()


def test_enabled_external_plugin_widget_hides_delete_button(qapp: QApplication) -> None:
    del qapp

    client = _LoadTrackingPluginClient(enabled=True)
    client.set_plugin_identity(
        plugin_source=PluginClientSource.EXTERNAL,
        plugin_bundle_id="test-plugin",
    )
    widget = client.create_plugin_widget(parent=None)

    try:
        assert not client.can_delete_plugin()
        assert widget.delete_button.isHidden()
    finally:
        widget.close()
        client.close()


def test_delete_installed_source_plugin_by_bundle_id_preserves_pending_payload(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp

    monkeypatch.setattr(
        PluginManager,
        "_refresh_external_state",
        classmethod(lambda cls, context, external_registry: {}),
    )
    monkeypatch.setattr("bitcoin_safe.plugin_framework.plugin_manager.question_dialog", lambda **kwargs: True)

    client = _DisplayMetadataPluginClient()
    client.set_plugin_identity(
        plugin_source=PluginClientSource.EXTERNAL,
        plugin_bundle_id="broken-plugin",
    )
    payload = _serialized_client_payload(client)
    client.close()

    manager = PluginManager(
        clients=[],
        serialized_client_dumps=[payload],
        parent=None,
        **_plugin_manager_init_kwargs(tmp_path),
    )

    removed_bundle_ids: list[str] = []

    try:
        monkeypatch.setattr(
            manager.external_registry,
            "remove_installed_plugin",
            lambda bundle_id: removed_bundle_ids.append(bundle_id),
        )
        monkeypatch.setattr(manager, "_refresh_external_registry_state", lambda: False)
        monkeypatch.setattr(manager, "_refresh_after_registry_change", lambda runtime_changed: None)
        manager.available_source_plugins_by_bundle_id = {
            "broken-plugin": ExternalPluginCatalogEntry(
                source_id="source-id",
                source_display_name="Source",
                bundle_id="broken-plugin",
                version="1.0.0",
                display_name="Broken Plugin",
                description="",
                provider="Tests",
                entrypoint="plugins/broken",
                app_version_specifier=">=0",
                folder_hash="hash",
                release_ref="main",
                installed_version="1.0.0",
            )
        }

        manager.delete_installed_source_plugin_by_bundle_id("broken-plugin")

        assert removed_bundle_ids == ["broken-plugin"]
        assert manager.serialized_client_dumps == [payload]
    finally:
        manager.close()


def test_delete_installed_source_plugin_cancel_keeps_enabled_state(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp

    monkeypatch.setattr(
        PluginManager,
        "_refresh_external_state",
        classmethod(lambda cls, context, external_registry: {}),
    )
    monkeypatch.setattr(
        "bitcoin_safe.plugin_framework.plugin_manager.question_dialog", lambda **kwargs: False
    )

    client = _LoadTrackingPluginClient(enabled=True)
    client.set_plugin_identity(
        plugin_source=PluginClientSource.EXTERNAL,
        plugin_bundle_id="test-plugin",
    )
    manager = PluginManager(
        clients=[client],
        parent=None,
        **_plugin_manager_init_kwargs(tmp_path),
    )

    removed_bundle_ids: list[str] = []

    try:
        monkeypatch.setattr(
            manager.external_registry,
            "remove_installed_plugin",
            lambda bundle_id: removed_bundle_ids.append(bundle_id),
        )

        manager.delete_installed_source_plugin(client)

        assert removed_bundle_ids == []
        assert client.enabled
        assert client.load_calls == 0
        assert client.unload_calls == 0
        assert manager.clients == [client]
    finally:
        manager.close()


def test_delete_installed_source_plugin_failed_remove_restores_enabled_state(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp

    monkeypatch.setattr(
        PluginManager,
        "_refresh_external_state",
        classmethod(lambda cls, context, external_registry: {}),
    )
    monkeypatch.setattr("bitcoin_safe.plugin_framework.plugin_manager.question_dialog", lambda **kwargs: True)

    client = _LoadTrackingPluginClient(enabled=True)
    client.set_plugin_identity(
        plugin_source=PluginClientSource.EXTERNAL,
        plugin_bundle_id="test-plugin",
    )
    manager = PluginManager(
        clients=[client],
        parent=None,
        **_plugin_manager_init_kwargs(tmp_path),
    )

    messages: list[str] = []

    try:
        monkeypatch.setattr(
            manager.external_registry,
            "remove_installed_plugin",
            lambda bundle_id: (_ for _ in ()).throw(ExternalPluginError(f"boom: {bundle_id}")),
        )
        monkeypatch.setattr(
            "bitcoin_safe.plugin_framework.plugin_manager.Message",
            lambda text, **kwargs: messages.append(text),
        )

        manager.delete_installed_source_plugin(client)

        assert messages == ["boom: test-plugin"]
        assert client.enabled
        assert client.load_calls == 1
        assert client.unload_calls == 1
        assert manager.clients == [client]
    finally:
        manager.close()


def test_source_catalog_item_allows_delete_for_installed_plugin(qapp: QApplication) -> None:
    del qapp
    item = SourceCatalogItem(
        entry=ExternalPluginCatalogEntry(
            source_id="source-id",
            source_display_name="Source",
            bundle_id="broken-plugin",
            version="1.0.0",
            display_name="Broken Plugin",
            description="",
            provider="Tests",
            entrypoint="plugins/broken",
            app_version_specifier=">=0",
            folder_hash="hash",
            release_ref="main",
            installed_version="1.0.0",
        ),
        parent=None,
    )
    deleted_bundle_ids: list[str] = []
    item.signal_delete_requested.connect(deleted_bundle_ids.append)

    widget = item.create_plugin_widget(parent=None)

    try:
        assert item.can_delete_plugin()
        assert not widget.delete_button.isHidden()
        assert widget.delete_button.isEnabled()

        item.request_delete()

        assert deleted_bundle_ids == ["broken-plugin"]
    finally:
        widget.close()


def test_plugin_manager_widget_sidebar_rebuild_keeps_other_enabled_plugins_visible(
    qapp: QApplication,
) -> None:
    del qapp
    widget = PluginManagerWidget(parent=None)
    plugin_a = _DisplayMetadataPluginClient()
    plugin_b = _DisplayMetadataPluginClient()
    replacement_a = _DisplayMetadataPluginClient()
    replacement_a.set_enabled(False)

    try:
        widget.set_plugins([plugin_a, plugin_b])

        assert not plugin_a.node.isHidden()
        assert not plugin_b.node.isHidden()

        widget.set_plugins([replacement_a, plugin_b])
        replacement_a.set_enabled(True)

        assert not replacement_a.node.isHidden()
        assert not plugin_b.node.isHidden()
    finally:
        widget.close()
        plugin_a.close()
        plugin_b.close()
        replacement_a.close()


def test_sidebar_node_remove_child_preserves_subtree(qapp: QApplication) -> None:
    del qapp
    root = SidebarNode(data="root", title="Root")
    stack = QStackedWidget()
    root._attach_to_stack(stack)

    plugin_widget = QWidget()
    plugin_node = SidebarNode(data="plugin", widget=plugin_widget, title="Plugin")
    payouts_node = SidebarNode(data="payouts", widget=QWidget(), title="Payouts")
    recipients_node = SidebarNode(data="recipients", widget=QWidget(), title="Recipients")
    plugin_node.addChildNode(payouts_node, focus=False)
    plugin_node.addChildNode(recipients_node, focus=False)
    root.addChildNode(plugin_node, focus=False)

    assert [child.title for child in plugin_node.child_nodes] == ["Payouts", "Recipients"]
    assert plugin_node.findNodeByTitle("Payouts") is payouts_node
    assert plugin_node.findNodeByTitle("Recipients") is recipients_node
    assert not plugin_node.isHidden()

    root.removeChildNode(plugin_node)

    assert [child.title for child in plugin_node.child_nodes] == ["Payouts", "Recipients"]
    assert plugin_node.findNodeByTitle("Payouts") is payouts_node
    assert plugin_node.findNodeByTitle("Recipients") is recipients_node
    assert plugin_node.parent_node is None
    assert plugin_node.stack is None
    assert payouts_node.stack is None
    assert recipients_node.stack is None

    root.addChildNode(plugin_node, focus=False)

    assert plugin_node.parent_node is root
    assert plugin_node.stack is stack
    assert payouts_node.stack is stack
    assert recipients_node.stack is stack
    assert not plugin_node.isHidden()


def test_sidebar_tree_close_restores_collapsed_history_node(qapp: QApplication) -> None:
    del qapp
    host = QWidget()
    layout = QVBoxLayout(host)
    tree = SidebarTree[str]()
    layout.addWidget(tree)
    host.show()
    QApplication.processEvents()

    group_hidden = SidebarNode(data="group-hidden", title="Group hidden")
    hidden_leaf = SidebarNode(data="hidden-leaf", title="Hidden leaf", widget=QWidget())
    group_hidden.addChildNode(hidden_leaf, focus=False)

    group_visible = SidebarNode(data="group-visible", title="Group visible")
    closing_leaf = SidebarNode(data="closing-leaf", title="Closing leaf", widget=QWidget())
    fallback_leaf = SidebarNode(data="fallback-leaf", title="Fallback leaf", widget=QWidget())
    group_visible.addChildNode(closing_leaf, focus=False)
    group_visible.addChildNode(fallback_leaf, focus=False)

    tree.root.addChildNode(group_hidden, focus=False)
    tree.root.addChildNode(group_visible, focus=False)

    hidden_leaf.select()
    group_hidden.set_collapsed(True)
    closing_leaf.select()

    assert not hidden_leaf._is_reachable_in_sidebar()

    closing_leaf.removeNode()
    QApplication.processEvents()

    # Pass 2 of history restore revives the collapsed-group page and expands its group.
    assert tree.currentNode() is hidden_leaf
    assert group_hidden.expanded is True


def test_sidebar_tree_close_prefers_visible_fallback_over_collapsed_neighbor(
    qapp: QApplication,
) -> None:
    del qapp
    host = QWidget()
    layout = QVBoxLayout(host)
    tree = SidebarTree[str]()
    layout.addWidget(tree)
    host.show()
    QApplication.processEvents()

    group_closing = SidebarNode(data="group-closing", title="Group closing")
    closing_leaf = SidebarNode(data="closing-leaf", title="Closing leaf", widget=QWidget())
    group_closing.addChildNode(closing_leaf, focus=False)

    group_hidden = SidebarNode(data="group-hidden", title="Group hidden")
    hidden_leaf = SidebarNode(data="hidden-leaf", title="Hidden leaf", widget=QWidget())
    group_hidden.addChildNode(hidden_leaf, focus=False)

    group_visible = SidebarNode(data="group-visible", title="Group visible")
    fallback_leaf = SidebarNode(data="fallback-leaf", title="Fallback leaf", widget=QWidget())
    group_visible.addChildNode(fallback_leaf, focus=False)

    tree.root.addChildNode(group_closing, focus=False)
    tree.root.addChildNode(group_hidden, focus=False)
    tree.root.addChildNode(group_visible, focus=False)

    group_hidden.set_collapsed(True)
    closing_leaf.select()

    # The collapsed neighbor is nearer in sidebar order, but the visible fallback must win.
    closing_leaf.removeNode()
    QApplication.processEvents()

    assert tree.currentNode() is fallback_leaf
    assert group_hidden.expanded is False


def test_sidebar_tree_close_top_level_tab_skips_hidden_wizard_widget(qapp: QApplication) -> None:
    del qapp
    host = QWidget()
    layout = QVBoxLayout(host)
    tree = SidebarTree[str]()
    layout.addWidget(tree)
    host.show()
    QApplication.processEvents()

    wallet = SidebarNode(data="wallet", title="Wallet")
    history_leaf = SidebarNode(data="history", title="History", widget=QWidget())
    wizard_leaf = SidebarNode(data="wizard", title="Wizard", widget=QWidget())
    wallet.addChildNode(history_leaf, focus=False)
    wallet.addChildNode(wizard_leaf, focus=False)

    tx_leaf = SidebarNode(data="tx", title="Tx", widget=QWidget(), closable=True)

    tree.root.addChildNode(wallet, focus=False)
    tree.root.addChildNode(tx_leaf, focus=False)

    history_leaf.select()
    wizard_leaf.setVisible(False)
    tx_leaf.select()
    QApplication.processEvents()

    tx_leaf.removeNode()
    QApplication.processEvents()

    assert tree.currentNode() is history_leaf
    assert tree.currentWidget() is history_leaf.widget


def test_sidebar_node_trailing_buttons_are_parented_before_insertion(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    del qapp
    original_add_square_button = SidebarRow.add_square_button
    parent_widgets: list[QWidget | None] = []

    def add_square_button(self: SidebarRow, btn: QWidget) -> None:
        parent_widgets.append(btn.parentWidget())
        original_add_square_button(self, btn)

    monkeypatch.setattr(SidebarRow, "add_square_button", add_square_button)

    node = SidebarNode(data="wallet", title="Wallet", closable=True, hidable=True, show_expand_button=True)
    node.addChildNode(SidebarNode(data="history", title="History", widget=QWidget()), focus=False)

    assert parent_widgets
    assert all(parent is node.header_row for parent in parent_widgets)


def _external_bundle_for_test(
    bundle_id: str,
    folder_hash: str,
    client_cls: type[PluginClient],
) -> VerifiedExternalPluginBundle:
    return VerifiedExternalPluginBundle(
        bundle_id=bundle_id,
        source_id="test-source",
        version="1.0.0",
        plugin_dir=Path("/tmp") / bundle_id,
        folder_hash=folder_hash,
        verified_signer_fingerprint="fingerprint",
        runtime_bundle=RuntimePluginBundle(
            client_classes=(client_cls,),
            class_kwargs={client_cls.__name__: {}},
            create_plugin_clients=None,
        ),
    )


def test_registry_change_reconciles_enabled_external_client_in_every_open_wallet(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    config = _make_config(tmp_path)
    registry = ExternalPluginRegistry.from_config(config)
    bundle_id = "shared-plugin"

    class _SharedPluginClient(_LoadTrackingPluginClient):
        pass

    current_hash = {"value": "hash-v1"}

    def _discover(self: ExternalPluginRegistry, context: PluginRuntimeContext):
        del self, context
        return [_external_bundle_for_test(bundle_id, current_hash["value"], _SharedPluginClient)]

    monkeypatch.setattr(ExternalPluginRegistry, "discover_verified_bundles", _discover)

    def _make_manager() -> PluginManager:
        return PluginManager(
            wallet_functions=WalletFunctions(Signals()),
            config=config,
            fx=_DummyFX(),
            loop_in_thread=None,
            external_registry=registry,
            parent=None,
        )

    first = _make_manager()
    second = _make_manager()
    descriptor = _test_descriptor()
    for manager in (first, second):
        manager.create_and_connect_clients(
            descriptor=descriptor, wallet_id="wallet", category_core=SimpleNamespace()
        )
    first_old = next(client for client in first.clients if client.plugin_bundle_id == bundle_id)
    second_old = next(client for client in second.clients if client.plugin_bundle_id == bundle_id)
    first_old.set_enabled(True)
    second_old.set_enabled(True)

    try:
        current_hash["value"] = "hash-v2"
        first._refresh_external_registry_state()

        second_new = next(client for client in second.clients if client.plugin_bundle_id == bundle_id)
        assert second_new is not second_old
        assert second_old not in second.clients
        assert second_new.enabled
        assert second_new.load_calls == 1
        first_new = next(client for client in first.clients if client.plugin_bundle_id == bundle_id)
        assert first_new.enabled
    finally:
        first.close()
        second.close()


def test_reconcile_keeps_unrelated_external_client_running(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    config = _make_config(tmp_path)
    registry = ExternalPluginRegistry.from_config(config)
    changed_bundle_id = "changed-plugin"
    untouched_bundle_id = "untouched-plugin"

    class _ChangedPluginClient(_LoadTrackingPluginClient):
        pass

    class _UntouchedPluginClient(_LoadTrackingPluginClient):
        pass

    current_hash = {"value": "hash-v1"}

    def _discover(self: ExternalPluginRegistry, context: PluginRuntimeContext):
        del self, context
        return [
            _external_bundle_for_test(changed_bundle_id, current_hash["value"], _ChangedPluginClient),
            _external_bundle_for_test(untouched_bundle_id, "stable-hash", _UntouchedPluginClient),
        ]

    monkeypatch.setattr(ExternalPluginRegistry, "discover_verified_bundles", _discover)
    manager = PluginManager(
        wallet_functions=WalletFunctions(Signals()),
        config=config,
        fx=_DummyFX(),
        loop_in_thread=None,
        external_registry=registry,
        parent=None,
    )
    manager.create_and_connect_clients(
        descriptor=_test_descriptor(), wallet_id="wallet", category_core=SimpleNamespace()
    )
    untouched_client = next(
        client for client in manager.clients if client.plugin_bundle_id == untouched_bundle_id
    )
    untouched_client.set_enabled(True)
    untouched_loads = untouched_client.load_calls

    try:
        current_hash["value"] = "hash-v2"
        manager.reconcile_external_runtime()

        assert untouched_client in manager.clients
        assert untouched_client.load_calls == untouched_loads
        assert all(
            client.enabled for client in manager.clients if client.plugin_bundle_id == untouched_bundle_id
        )
    finally:
        manager.close()


def test_external_registry_load_module_reuses_same_version_across_wallets(tmp_path: Path) -> None:
    plugin_dir = tmp_path / "bundle"
    package_dir = plugin_dir / "test_plugin"
    package_dir.mkdir(parents=True)
    (package_dir / "__init__.py").write_text("", encoding="utf-8")
    (package_dir / "plugin_bundle.py").write_text('VALUE = "v1"\n', encoding="utf-8")
    layout = _PluginArtifactLayout(
        package_name="test_plugin",
        entrypoint_relative_path=Path("plugin_bundle.py"),
        bytecode_cache_tag=None,
    )
    namespace = "bitcoin_safe_external_plugin_reuse_test_hash_v1"
    module_name = f"{namespace}.test_plugin.plugin_bundle"
    first_registry = ExternalPluginRegistry(_make_runtime_context(tmp_path))
    second_registry = ExternalPluginRegistry(_make_runtime_context(tmp_path))

    try:
        first_module = first_registry._load_module(namespace, module_name, plugin_dir, layout)
        second_module = second_registry._load_module(namespace, module_name, plugin_dir, layout)

        assert second_module is first_module
        installed_finders = [
            finder
            for finder in sys.meta_path
            if isinstance(finder, _SignedPluginArtifactFinder) and finder.namespace == namespace
        ]
        assert len(installed_finders) == 1
    finally:
        first_registry._unload_plugin_namespace(namespace)


def test_registry_signals_close_disconnects_plugin_managers(qapp: QApplication, tmp_path: Path) -> None:
    del qapp
    config = _make_config(tmp_path)
    registry = ExternalPluginRegistry.from_config(config)
    manager = PluginManager(
        wallet_functions=WalletFunctions(Signals()),
        config=config,
        fx=_DummyFX(),
        loop_in_thread=None,
        external_registry=registry,
        parent=None,
    )
    reconciled: list[bool] = []
    manager.reconcile_external_runtime = lambda: reconciled.append(True)  # type: ignore[method-assign]
    manager.signal_tracker.disconnect_all()
    manager.signal_tracker.connect(registry.signals.registry_changed, manager.reconcile_external_runtime)

    registry.signals.registry_changed.emit()
    assert reconciled == [True]

    registry.close()
    registry.signals.registry_changed.emit()
    assert reconciled == [True]
    manager.close()


def test_reconcile_enabled_paid_client_reenables_subscription_refresh(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    config = _make_config(tmp_path)
    registry = ExternalPluginRegistry.from_config(config)
    bundle_id = "paid-plugin"
    current_hash = {"value": "hash-v1"}

    fx = _DummyFX()

    def _discover(self: ExternalPluginRegistry, context: PluginRuntimeContext):
        del self, context
        bundle = _external_bundle_for_test(bundle_id, current_hash["value"], _PaidStateTrackingPluginClient)
        paid_kwargs = _PaidStateTrackingPluginClient.cls_kwargs(
            config=config,
            fx=fx,
            loop_in_thread=None,
            additional_access_providers=[lambda: True],
        )
        return [
            VerifiedExternalPluginBundle(
                bundle_id=bundle.bundle_id,
                source_id=bundle.source_id,
                version=bundle.version,
                plugin_dir=bundle.plugin_dir,
                folder_hash=bundle.folder_hash,
                verified_signer_fingerprint=bundle.verified_signer_fingerprint,
                runtime_bundle=RuntimePluginBundle(
                    client_classes=bundle.runtime_bundle.client_classes,
                    class_kwargs={_PaidStateTrackingPluginClient.__name__: paid_kwargs},
                    create_plugin_clients=None,
                ),
            )
        ]

    monkeypatch.setattr(ExternalPluginRegistry, "discover_verified_bundles", _discover)
    manager = PluginManager(
        wallet_functions=WalletFunctions(Signals()),
        config=config,
        fx=fx,
        loop_in_thread=None,
        external_registry=registry,
        parent=None,
    )
    manager.create_and_connect_clients(
        descriptor=_test_descriptor(), wallet_id="wallet", category_core=SimpleNamespace()
    )
    old_client = next(client for client in manager.clients if client.plugin_bundle_id == bundle_id)
    assert isinstance(old_client, PaidPluginClient)
    old_client.set_enabled(True)

    try:
        current_hash["value"] = "hash-v2"
        manager.reconcile_external_runtime()

        new_client = next(client for client in manager.clients if client.plugin_bundle_id == bundle_id)
        assert new_client is not old_client
        assert isinstance(new_client, PaidPluginClient)
        assert new_client.enabled
        assert new_client._defer_subscription_refresh is False
        assert new_client in manager._deferred_subscription_refresh_clients
        assert manager._deferred_subscription_refresh_timer is not None
        assert manager._deferred_subscription_refresh_timer.isActive()
    finally:
        manager.close()


def test_paid_plugin_update_schedules_subscription_refresh(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    config = _make_config(tmp_path)
    registry = ExternalPluginRegistry.from_config(config)
    bundle_id = "paid-plugin"
    current_hash = {"value": "hash-v1"}

    fx = _DummyFX()

    def _discover(self: ExternalPluginRegistry, context: PluginRuntimeContext):
        del self, context
        bundle = _external_bundle_for_test(bundle_id, current_hash["value"], _PaidStateTrackingPluginClient)
        paid_kwargs = _PaidStateTrackingPluginClient.cls_kwargs(
            config=config,
            fx=fx,
            loop_in_thread=None,
            additional_access_providers=[lambda: True],
        )
        return [
            VerifiedExternalPluginBundle(
                bundle_id=bundle.bundle_id,
                source_id=bundle.source_id,
                version=bundle.version,
                plugin_dir=bundle.plugin_dir,
                folder_hash=bundle.folder_hash,
                verified_signer_fingerprint=bundle.verified_signer_fingerprint,
                runtime_bundle=RuntimePluginBundle(
                    client_classes=bundle.runtime_bundle.client_classes,
                    class_kwargs={_PaidStateTrackingPluginClient.__name__: paid_kwargs},
                    create_plugin_clients=None,
                ),
            )
        ]

    monkeypatch.setattr(ExternalPluginRegistry, "discover_verified_bundles", _discover)
    manager = PluginManager(
        wallet_functions=WalletFunctions(Signals()),
        config=config,
        fx=fx,
        loop_in_thread=_ImmediateLoopInThread(),
        external_registry=registry,
        parent=None,
    )
    manager.create_and_connect_clients(
        descriptor=_test_descriptor(), wallet_id="wallet", category_core=SimpleNamespace()
    )
    old_client = next(client for client in manager.clients if client.plugin_bundle_id == bundle_id)
    assert isinstance(old_client, PaidPluginClient)
    old_client.set_enabled(True)

    entry = ExternalPluginCatalogEntry(
        source_id="test-source",
        source_display_name="Test Source",
        bundle_id=bundle_id,
        version="2.0.0",
        display_name="Paid Plugin",
        description="",
        provider="Tests",
        entrypoint="test_plugin/plugin_bundle.py",
        app_version_specifier=">=0",
        folder_hash="hash-v2",
        release_ref="main",
        update_available=True,
    )

    async def install(source_id: str, bundle_id: str) -> InstalledSourcePluginMetadata:
        current_hash["value"] = "hash-v2"
        return _installed_source_plugin_metadata(source_id, bundle_id, folder_hash="hash-v2")

    monkeypatch.setattr(registry, "install_plugin", install)
    try:
        manager.update_installed_source_plugin(old_client, entry)

        new_client = next(client for client in manager.clients if client.plugin_bundle_id == bundle_id)
        assert new_client is not old_client
        assert isinstance(new_client, PaidPluginClient)
        assert new_client.enabled
        assert isinstance(new_client, _PaidStateTrackingPluginClient)
        assert new_client.load_calls == 1
        assert new_client._defer_subscription_refresh is False
        assert new_client in manager._deferred_subscription_refresh_clients
        assert manager._deferred_subscription_refresh_timer is not None
        assert manager._deferred_subscription_refresh_timer.isActive()
        refreshes: list[bool] = []
        monkeypatch.setattr(new_client, "refresh_subscription_status", lambda: refreshes.append(True))
        manager._refresh_deferred_subscription_status()
        assert refreshes == [True]
    finally:
        manager.close()


def test_reconcile_restores_disabled_external_client_from_payload(
    qapp: QApplication, tmp_path: Path, monkeypatch
) -> None:
    del qapp
    config = _make_config(tmp_path)
    registry = ExternalPluginRegistry.from_config(config)
    bundle_id = "disabled-plugin"
    current_hash = {"value": "hash-v1"}

    class _DisabledPluginClient(_LoadTrackingPluginClient):
        pass

    def _discover(self: ExternalPluginRegistry, context: PluginRuntimeContext):
        del self, context
        return [_external_bundle_for_test(bundle_id, current_hash["value"], _DisabledPluginClient)]

    monkeypatch.setattr(ExternalPluginRegistry, "discover_verified_bundles", _discover)
    manager = PluginManager(
        wallet_functions=WalletFunctions(Signals()),
        config=config,
        fx=_DummyFX(),
        loop_in_thread=None,
        external_registry=registry,
        parent=None,
    )
    manager.create_and_connect_clients(
        descriptor=_test_descriptor(), wallet_id="wallet", category_core=SimpleNamespace()
    )
    old_client = next(client for client in manager.clients if client.plugin_bundle_id == bundle_id)
    old_client.set_enabled(False)

    try:
        current_hash["value"] = "hash-v2"
        manager.reconcile_external_runtime()

        new_client = next(client for client in manager.clients if client.plugin_bundle_id == bundle_id)
        assert new_client is not old_client
        assert old_client not in manager.clients
        assert not new_client.enabled
        assert new_client.load_calls == 0
    finally:
        manager.close()
