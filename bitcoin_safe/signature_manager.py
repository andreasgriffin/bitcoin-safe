#
# Bitcoin-Safe
# Copyright (C) 2024-2026 Andreas Griffin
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

import glob
import hashlib
import logging
import os
import platform
import re
import shutil
import subprocess
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any, Protocol

import pysequoia
import requests
from pysequoia.packet import Packet, PacketPile, Tag  # pyright: ignore[reportMissingModuleSource]

from bitcoin_safe.i18n import translate
from bitcoin_safe.network_utils import cached_get
from bitcoin_safe.util import default_timeout

gnupg = None
logger = logging.getLogger(__name__)


def keyserver_url_for_fingerprint(fingerprint: str) -> str | None:
    """Return keys.openpgp.org URL for a full fingerprint."""
    fp = fingerprint.replace(" ", "").upper()
    if len(fp) != 40:
        return None
    return f"https://keys.openpgp.org/vks/v1/by-fingerprint/{fp}"


class PGPDecodingError(Exception):
    pass


class PGPMissingSignature(Exception):
    pass


class PGPDownloadError(Exception):
    pass


class VerifiedSignature(Protocol):
    certificate: str
    signing_key: str | None


@dataclass
class FilenameInfo:
    app_name: str
    extension: str
    version: str
    architecture: str | None = None
    extra_info: str | None = None

    @classmethod
    def modify_filename_remove_architecture(cls, filename: str) -> tuple[str, str] | None:
        # Capture architecture specifically
        """Modify filename remove architecture."""
        arch_regex = r"(.*?)([-_.](x86_64|arm64|aarch64|amd64))(.*)"
        match = re.match(arch_regex, filename)
        if match:
            # Reconstruct the filename without the architecture part
            parts_without_arch = match.group(1) + match.group(4)
            architecture = match.group(3)  # Capture the architecture
            return (parts_without_arch, architecture)
        return None  # Return None if no architecture or matching issue

    @classmethod
    def from_filename(cls, filename: str) -> FilenameInfo | None:
        """From filename."""
        architecture = None
        if res := cls.modify_filename_remove_architecture(filename=filename):
            filename, architecture = res

        # try with 4 digit version numbering
        regex = (
            r"(?P<app_name>.+?)"  # Capture app name up to the version, non-greedy
            r"[-_.](?P<version>\d+\.\d+\.\d+\.\d+[a-zA-Z0-9]*)?"  # Capture version number,
            # potentially including additional alphanumeric characters
            r"(?:[-_.](?P<extra_info>[^-]+))?"  # Optionally capture extra info with generalized separator
            r"\.(?P<extension>[^._-]+)$"  # Capture the extension, ensure no inclusion of '-' or '_'
        )

        match = re.match(regex, filename)
        if match:
            return FilenameInfo(**match.groupdict(), architecture=architecture)

        # try with 3 digit version numbering
        regex = (
            r"(?P<app_name>.+?)"  # Capture app name up to the version, non-greedy
            r"[-_.](?P<version>\d+\.\d+\.\d+[a-zA-Z0-9]*)?"  # Capture version number,
            # potentially including additional alphanumeric characters
            r"(?:[-_.](?P<extra_info>[^-]+))?"  # Optionally capture extra info with generalized separator
            r"\.(?P<extension>[^._-]+)$"  # Capture the extension, ensure no inclusion of '-' or '_'
        )

        match = re.match(regex, filename)
        if match:
            return FilenameInfo(**match.groupdict(), architecture=architecture)

        return None


@dataclass
class SimpleGPGKey:
    key: str
    repository: str  # org/repo_name
    prefix: str
    manifest_ending: str | None = None

    def get_tag_if_mine(self, filename: str) -> str | None:
        """Get tag if mine."""
        info = FilenameInfo.from_filename(filename)
        if not info or not info.app_name or not info.version:
            return None

        if info.app_name.lower() == self.prefix.lower():
            return info.version
        return None


@dataclass
class Asset:
    tag: str
    url: str
    name: str


@dataclass
class GitHubRelease:
    tag: str
    prerelease: bool
    assets: list[Asset]


class GitHubAssetDownloader:
    def __init__(self, repository: str, proxies: dict | None) -> None:
        """Initialize instance."""
        self.repository = repository
        self.proxies = proxies
        logger.debug(f"initialized {self.__class__.__name__}")

    @staticmethod
    def _release_from_payload(payload: dict[str, Any]) -> GitHubRelease:
        tag = str(payload.get("tag_name", ""))
        assets_payload = payload.get("assets", [])
        assets = []
        if isinstance(assets_payload, list):
            assets = [
                Asset(
                    tag=tag,
                    url=asset["browser_download_url"],
                    name=asset["name"],
                )
                for asset in assets_payload
            ]
        return GitHubRelease(
            tag=tag,
            prerelease=bool(payload.get("prerelease", False)),
            assets=assets,
        )

    def _get_release(self, api_url: str, raise_errors: bool = False) -> GitHubRelease | None:
        """Get a single release."""
        try:
            logger.debug(f"Get assets from {api_url}")
            response = cached_get(api_url, {}, self.proxies, default_timeout(self.proxies))
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict) or not isinstance(payload.get("tag_name"), str):
                if raise_errors:
                    raise ValueError("Invalid release response")
                return None
            return self._release_from_payload(payload)
        except requests.RequestException:
            if raise_errors:
                raise
            logger.error(f"Failed to download: {api_url}")
            return None

    def _get_releases(self, api_url: str, raise_errors: bool = False) -> list[GitHubRelease]:
        """Get releases."""
        try:
            logger.debug(f"Get releases from {api_url}")
            response = cached_get(api_url, {}, self.proxies, default_timeout(self.proxies))
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, list):
                if raise_errors:
                    raise ValueError("Invalid releases response")
                return []
            return [
                self._release_from_payload(release_payload)
                for release_payload in payload
                if isinstance(release_payload, dict) and not bool(release_payload.get("draft", False))
            ]
        except requests.RequestException:
            if raise_errors:
                raise
            logger.error(f"Failed to download: {api_url}")
            return []

    def get_assets_by_tag(self, tag: str) -> list[Asset]:
        """Get assets by tag."""
        release = self._get_release(f"https://api.github.com/repos/{self.repository}/releases/tags/{tag}")
        return release.assets if release else []

    def get_assets_latest(self) -> list[Asset]:
        """Get assets latest."""
        release = self.get_latest_release()
        return release.assets if release else []

    def get_latest_release(self, raise_errors: bool = False) -> GitHubRelease | None:
        """Get latest stable release."""
        return self._get_release(
            f"https://api.github.com/repos/{self.repository}/releases/latest", raise_errors
        )

    def get_releases(self, raise_errors: bool = False) -> list[GitHubRelease]:
        """Get releases."""
        return self._get_releases(f"https://api.github.com/repos/{self.repository}/releases", raise_errors)


class SignatureVerifyer:
    """PGP verification helper built on top of `PySequoia`.

    Disclaimer: PySequoia performs cryptographic verification directly and
    does not consult the system keyring/trust model; callers must supply keys.
    Keep these constraints in mind when relying on these verification helpers.
    """

    _CLEAR_SIGNED_HEADER = b"-----BEGIN PGP SIGNED MESSAGE-----"
    _SIGNATURE_HEADER = b"-----BEGIN PGP SIGNATURE-----"

    def __init__(self, list_of_known_keys: list[SimpleGPGKey] | None, proxies: dict | None) -> None:
        """Initialize instance."""
        self.list_of_known_keys = list_of_known_keys if list_of_known_keys else []
        self.public_keys: dict[str, pysequoia.Cert] = {}
        self.proxies = proxies
        self.import_known_keys()

    @staticmethod
    def _normalize_fingerprint(value: object) -> str:
        return str(value).replace(" ", "").upper()

    @staticmethod
    def _hash_algorithm_name(signature: pysequoia.Sig | Packet) -> str | None:
        value = str(signature.hash_algorithm).strip()
        if not value:
            return None
        prefix = "HashAlgorithm."
        return value.removeprefix(prefix) if value.startswith(prefix) else value

    @staticmethod
    def _is_expired(expires_at: datetime | None) -> bool:
        return expires_at is not None and expires_at <= datetime.now(UTC)

    @classmethod
    def _signature_expiration(cls, signature: pysequoia.Sig | Packet) -> datetime | None:
        if isinstance(signature, pysequoia.Sig):
            return signature.expiration

        # Inline/clear-signed messages expose signature timing through packet metadata.
        if signature.signature_expiration_time is not None:
            return signature.signature_expiration_time
        if signature.signature_created is None or signature.signature_validity_period is None:
            return None

        return signature.signature_created + signature.signature_validity_period

    @classmethod
    def _sig_errors(cls, signature: pysequoia.Sig | Packet) -> list[str]:
        """Return error string if signature is weak/expired/unsupported, else None."""
        if not isinstance(signature, (pysequoia.Sig, Packet)):
            return [translate("pgp", "{t} not a PGPSignature").format(t=type(signature))]  # type: ignore

        fingerprint = cls._normalize_fingerprint(signature.issuer_fingerprint)
        if not fingerprint or fingerprint == "NONE":
            return [translate("pgp", "No fingerprint in signature {s}").format(s=signature)]

        hash_algorithm_name = cls._hash_algorithm_name(signature)
        if hash_algorithm_name is None:
            return [translate("pgp", "Unsupported PGP hash algorithm.")]
        if hash_algorithm_name in {"MD5", "SHA1", "RipeMD"}:
            return [translate("pgp", "Weak PGP hash algorithm.")]
        if cls._is_expired(cls._signature_expiration(signature)):
            return [translate("pgp", "Signature is expired.")]
        return []

    @staticmethod
    def _key_errors(key: pysequoia.Cert) -> list[str]:
        """Return error string if key is revoked/expired, else None."""
        if key.is_revoked:
            return [translate("pgp", "Public key is revoked.")]
        if SignatureVerifyer._is_expired(key.expiration):
            return [translate("pgp", "Public key is expired.")]
        return []

    def import_public_key_file(self, path: Path) -> pysequoia.Cert:
        """Import public key file."""
        return self.import_public_key_block(path.read_text(encoding="utf-8"))

    def import_public_key_block(self, public_key_block: str) -> pysequoia.Cert:
        """Import a public key block and return its fingerprint.

        :param public_key_block: The public key block in ASCII armor format.
        :return: The fingerprint of the imported public key.
        """

        public_key = pysequoia.Cert.from_bytes(public_key_block.encode("utf-8"))
        fingerprint = self._normalize_fingerprint(public_key.fingerprint)
        self.public_keys[fingerprint] = public_key
        print(f"Public key imported with fingerprint: {fingerprint}")
        return public_key

    @staticmethod
    def _message_bytes(payload: str | bytes) -> bytes:
        if isinstance(payload, bytes):
            return payload
        return payload.encode("utf-8")

    @staticmethod
    def _extract_signed_message_signatures(message_bytes: bytes) -> list[Packet]:
        packet_pile = PacketPile.from_bytes(message_bytes)
        signatures: list[Packet] = []
        for packet in packet_pile:
            # Signed messages may carry more than one signature packet.
            if packet.tag == Tag.Signature:
                signatures.append(packet)
        if signatures:
            return signatures
        raise PGPMissingSignature("Signed message contains no signatures.")

    def parse_signed_pgp_message(self, signed_message: str | bytes) -> tuple[bytes, list[Packet]]:
        """
        Parse a signed OpenPGP payload and return its bytes and signature metadata.

        Raises:
            ValueError: if the input is empty or the message is not signed
            generic Exception: if parsing fails
        """
        message_bytes = self._message_bytes(signed_message)
        if not message_bytes.strip():
            raise PGPDecodingError("No signed message provided.")

        try:
            # Packet parsing is the source of truth for clear-signed, inline-signed, or raw bytes input.
            signatures = self._extract_signed_message_signatures(message_bytes)
        except PGPMissingSignature:
            raise
        except Exception as exc:
            logger.error("Could not parse signed PGP message", exc_info=True)
            raise PGPDecodingError(f"Could not parse signed PGP message: {exc}") from exc

        for signature in signatures:
            if sig_error := self._sig_errors(signature):
                raise PGPDecodingError(",".join(sig_error))

        return message_bytes, signatures

    @classmethod
    def _extract_clear_signed_plaintext(cls, message_bytes: bytes) -> bytes:
        header_end = re.search(rb"\r?\n\r?\n", message_bytes)
        if not header_end:
            raise PGPDecodingError("Clear-signed message contains no plaintext separator.")

        signature_start = message_bytes.find(cls._SIGNATURE_HEADER, header_end.end())
        if signature_start < 0:
            raise PGPMissingSignature("Signed message contains no signatures.")

        dash_escaped = message_bytes[header_end.end() : signature_start]
        if dash_escaped.endswith(b"\r\n"):
            dash_escaped = dash_escaped[:-2]
        elif dash_escaped.endswith(b"\n"):
            dash_escaped = dash_escaped[:-1]
        else:
            raise PGPDecodingError("Cleartext is not separated from its signature.")

        if dash_escaped.startswith(b"- "):
            dash_escaped = dash_escaped[2:]
        return dash_escaped.replace(b"\n- ", b"\n")

    def extract_unverified_signed_message_plaintext(self, signed_message: str | bytes) -> bytes:
        """Extract plaintext from a signed OpenPGP message without verifying its signature.

        This supports clear-signed and inline-signed messages. The returned bytes
        are untrusted until the caller verifies the complete signed message.
        """
        message_bytes, _signatures = self.parse_signed_pgp_message(signed_message)
        armored_message = message_bytes.strip()
        if armored_message.startswith(self._CLEAR_SIGNED_HEADER):
            return self._extract_clear_signed_plaintext(armored_message)

        literal_packets = [
            packet.literal_data
            for packet in PacketPile.from_bytes(armored_message)
            if packet.tag == Tag.Literal and packet.literal_data is not None
        ]
        if len(literal_packets) != 1:
            raise PGPDecodingError("Signed message does not contain exactly one plaintext payload.")
        return literal_packets[0]

    def download_public_key_from_signed_message(self, signed_message: str | bytes) -> tuple[str, str | None]:
        """Download a public key from a keyserver based on the signed message signature.

        Returns (public_key_block, error, fingerprint).
        """
        _message_bytes, signatures = self.parse_signed_pgp_message(signed_message)
        fingerprint = self._normalize_fingerprint(signatures[0].issuer_fingerprint)

        if not fingerprint or fingerprint == "NONE":
            raise PGPDownloadError("Could not extract fingerprint from signed message.")
        if len(fingerprint) != 40:
            raise PGPDownloadError("Signed message does not contain a full fingerprint.")

        url = keyserver_url_for_fingerprint(fingerprint)
        if not url:
            raise PGPDownloadError("Signed message does not contain a full fingerprint.")

        try:
            response = requests.get(url, timeout=default_timeout(self.proxies), proxies=self.proxies)
            response.raise_for_status()
        except requests.RequestException as exc:
            logger.error(f"Could not download public key from {url}: {exc}")
            raise PGPDownloadError(f"Could not download public key: {exc}") from exc

        key_block = response.text.strip()
        if "BEGIN PGP PUBLIC KEY BLOCK" not in key_block:
            logger.error("Downloaded content does not look like a public key.")
            raise PGPDownloadError("Downloaded content is not a valid public key.")

        # Import so subsequent verifications can reuse it.
        try:
            key = self.import_public_key_block(key_block)
        except Exception as exc:
            logger.error(f"Downloaded key could not be imported: {exc}")
            raise PGPDownloadError(f"Downloaded key could not be imported: {exc}") from exc

        return key_block, self._normalize_fingerprint(key.fingerprint)

    def import_known_keys(self) -> None:
        """Import known keys."""
        for key in self.list_of_known_keys:
            self.import_public_key_block(key.key)

    @staticmethod
    def verify_manifest_hashes(manifest_file: Path) -> bool:
        # Check if the manifest file exists
        """Verify manifest hashes."""
        if not manifest_file.exists():
            print("Manifest file does not exist.")
            return False

        file_found = False  # To track if at least one file is found

        with manifest_file.open("r") as file:
            for line in file:
                # Extract expected hash and file name from each line
                parts = line.strip().split(" *")
                if len(parts) != 2:
                    print("Invalid line format in manifest:", line)
                    continue  # Skip invalid lines

                expected_hash, file_name = parts
                file_path = manifest_file.parent / file_name

                # Check if the file exists
                if not file_path.exists():
                    logger.debug(f"File {file_name} listed in the manifest does not exist.")
                    continue  # It's okay if some files don't exist, but at least one must be found

                file_found = True  # Mark that we've found at least one file

                # Compute the file's SHA-256 hash
                file_hash = hashlib.sha256()
                with open(file_path, "rb") as f:
                    for chunk in iter(partial(f.read, 4096), b""):
                        file_hash.update(chunk)

                # Compare the computed hash with the expected hash
                if file_hash.hexdigest() != expected_hash:
                    logger.error(f"Hash mismatch for {file_name}.")
                    return False

        if not file_found:
            print("None of the files listed in the manifest are present.")
            return False  # Return False if none of the files are found

        return True

    def get_valid_manifest(self, signature_file: Path) -> Path | None:
        """Get valid manifest."""
        manifest = signature_file.parent / signature_file.name.removesuffix(".asc")
        return manifest if self.verify_manifest_hashes(manifest) else None

    def verify_signature(self, binary_filename: Path, expected_public_key: SimpleGPGKey) -> bool:
        """Verify signature."""
        signature_file = self.get_signature_file(binary_filename)
        if not signature_file:
            signature_file = self.get_signature_from_web(binary_filename)
            if not signature_file:
                logger.error("Could not download signature file")
                return False

        key = self.get_key(binary_filename)
        try:
            public_key = self.import_public_key_block(expected_public_key.key)
        except Exception:
            logger.error(f"Import of {expected_public_key.key=} failed.")
            return False

        binary_file_to_check = binary_filename
        if key and key.manifest_ending:
            manifest_file = self.get_valid_manifest(signature_file)
            if not manifest_file:
                return False
            binary_file_to_check = manifest_file

        verification_result = self._verify_file(
            public_keys=[public_key],
            binary_file=binary_file_to_check,
            signature_file=signature_file,
        )

        return verification_result

    @staticmethod
    def _store_for_public_keys(public_keys: Iterable[pysequoia.Cert]):
        known_keys = list(public_keys)

        def store(_identifiers: list[str]) -> list[pysequoia.Cert]:
            # Sequoia can only verify against certs returned here; all other keys are ignored.
            # If the caller passes one pinned cert, only that cert and its subkeys can succeed.
            return list(known_keys)

        return store

    def _resolve_verified_signer_keys(
        self,
        valid_sigs: list[VerifiedSignature],
        public_keys: Iterable[pysequoia.Cert],
    ) -> tuple[list[pysequoia.Cert], str | None]:
        signer_keys: list[pysequoia.Cert] = []
        public_keys_by_fingerprint = {
            self._normalize_fingerprint(key.fingerprint): key for key in public_keys
        }
        for valid_sig in valid_sigs:
            # valid_sigs points to the signing certificate, even when a subkey made the signature.
            signer_fingerprint = self._normalize_fingerprint(valid_sig.certificate)
            public_key = public_keys_by_fingerprint.get(signer_fingerprint)
            if not public_key:
                return [], translate("pgp", "public key not present")

            if key_error := self._key_errors(public_key):
                return [], ",".join(key_error)

            signer_keys.append(public_key)

        if not signer_keys:
            return [], translate("pgp", "No good signatures")
        return signer_keys, None

    def _verify_signed_message_with_public_keys(
        self,
        signed_message: str | bytes,
        public_keys: Iterable[pysequoia.Cert],
    ) -> tuple[list[pysequoia.Cert], str | None]:
        message_bytes, signatures = self.parse_signed_pgp_message(signed_message)
        for signature in signatures:
            if sig_error := self._sig_errors(signature):
                return [], ",".join(sig_error)

        known_keys = list(public_keys)
        if not known_keys:
            return [], translate("pgp", "public key not present")

        try:
            # Verify the full signed payload against the supplied certificate store.
            verification = pysequoia.verify(
                bytes=message_bytes,
                store=self._store_for_public_keys(known_keys),
            )
        except RuntimeError as exc:
            logger.debug("%s signed message verification failed: %s", self.__class__.__name__, exc)
            return [], translate("pgp", "Failed verification")

        valid_sigs = list(verification.valid_sigs)
        signer_keys, error = self._resolve_verified_signer_keys(valid_sigs, known_keys)
        if error:
            return [], error

        # Treat the message as valid only if every parsed signature packet was verified.
        valid_signing_keys = Counter(
            self._normalize_fingerprint(valid_sig.signing_key)
            for valid_sig in valid_sigs
            if valid_sig.signing_key is not None
        )
        for signature in signatures:
            issuer_fingerprint = self._normalize_fingerprint(signature.issuer_fingerprint)
            if valid_signing_keys[issuer_fingerprint] <= 0:
                return [], translate("pgp", "Failed verification")
            valid_signing_keys[issuer_fingerprint] -= 1

        if sum(valid_signing_keys.values()) != 0:
            return [], translate("pgp", "Failed verification")

        return signer_keys, None

    def _verify_file(
        self, public_keys: Iterable[pysequoia.Cert], binary_file: Path | str, signature_file: Path | str
    ) -> bool:
        """Verify file."""
        try:
            signature = pysequoia.Sig.from_file(str(signature_file))
            if sig_error := self._sig_errors(signature):
                logger.error(",".join(sig_error))
                return False

            known_keys = list(public_keys)
            # Detached signatures verify the file bytes plus the separate signature object.
            verification = pysequoia.verify(
                file=str(binary_file),
                signature=signature,
                store=self._store_for_public_keys(known_keys),
            )
            signer_keys, _error = self._resolve_verified_signer_keys(
                list(verification.valid_sigs),
                known_keys,
            )
            return bool(signer_keys)

        except Exception as e:
            logger.debug(f"{self.__class__.__name__}: {e}")
            logger.error(f"Verification failed: {e}")
            return False

    def verify_detached_signature(self, binary_file: Path, signature_file: Path) -> bool:
        """Verify a detached signature against the currently imported public keys."""
        if not binary_file.exists():
            logger.error("Binary file %s does not exist.", binary_file)
            return False
        if not signature_file.exists():
            logger.error("Signature file %s does not exist.", signature_file)
            return False

        return self._verify_file(
            public_keys=self.public_keys.values(),
            binary_file=binary_file,
            signature_file=signature_file,
        )

    def verify_detached_signature_with_fingerprint(
        self, binary_file: Path, signature_file: Path
    ) -> tuple[bool, str | None]:
        """Verify a detached signature and return the verified signer fingerprint."""
        if not binary_file.exists():
            logger.error("Binary file %s does not exist.", binary_file)
            return False, None
        if not signature_file.exists():
            logger.error("Signature file %s does not exist.", signature_file)
            return False, None

        try:
            signature = pysequoia.Sig.from_file(str(signature_file))
            if sig_error := self._sig_errors(signature):
                logger.error(",".join(sig_error))
                return False, None

            known_keys = list(self.public_keys.values())
            verification = pysequoia.verify(
                file=str(binary_file),
                signature=signature,
                store=self._store_for_public_keys(known_keys),
            )
            signer_keys, _error = self._resolve_verified_signer_keys(
                list(verification.valid_sigs),
                known_keys,
            )
            if not signer_keys:
                return False, None

            # Return the verified certificate fingerprint, not the raw signing subkey fingerprint.
            signer_fingerprint = self._normalize_fingerprint(signer_keys[0].fingerprint)
            return True, signer_fingerprint
        except Exception as exc:
            logger.debug("%s detached signature fingerprint lookup failed: %s", self.__class__.__name__, exc)
            logger.error("Verification failed: %s", exc)
            return False, None

    def verify_signed_message_block(
        self, signed_message: str | bytes, public_key_block: str | None = None
    ) -> tuple[list[pysequoia.Cert], str | None]:
        """Verify an ASCII-armored PGP signed message.

        Fetches the public key based on the fingerprint if necessary.

        Returns a tuple of (verified, error, first signer_fingerprint).
        """
        if not self._message_bytes(signed_message).strip():
            return [], translate("pgp", "No signed message provided.")

        try:
            self.parse_signed_pgp_message(signed_message)
        except PGPMissingSignature:
            return [], translate("pgp", "Message does not contain a signature.")
        except Exception as exc:
            logger.error(f"Could not parse signed message: {exc}")
            return [], translate("pgp", "Could not parse signed message: {exc}").format(exc=exc)

        keys = list(self.public_keys.values())

        if public_key_block and public_key_block.strip():
            try:
                self.import_public_key_block(public_key_block)
                keys = list(self.public_keys.values())
            except Exception as exc:
                logger.error(f"Could not import public key: {exc}")
                return [], translate("pgp", "Could not import public key: {exc}").format(exc=exc)
        else:
            # First try any already-loaded keys before hitting the keyserver.
            _signer_keys, _error = self._verify_signed_message_with_public_keys(signed_message, keys)
            if _signer_keys:
                return _signer_keys, _error

            try:
                downloaded_key, _fingerprint = self.download_public_key_from_signed_message(signed_message)
                # Import the downloaded cert so the actual verification step can reuse it.
                self.import_public_key_block(downloaded_key)
                keys = list(self.public_keys.values())
            except Exception as e:
                return [], str(e)

        return self._verify_signed_message_with_public_keys(signed_message, keys)

    @staticmethod
    def _get_asset_url(assets: list[Asset], ending: str) -> str | None:
        """Get asset url."""
        for asset in assets:
            if asset.name.endswith(ending):
                return asset.url
        return None

    @staticmethod
    def _download_file(download_url: str, filename: Path, proxies: dict | None) -> Path:
        """Download file."""
        sig_response = requests.get(download_url, timeout=default_timeout(proxies), proxies=proxies)
        sig_response.raise_for_status()
        with open(filename, "wb") as f:
            f.write(sig_response.content)
        return filename

    @staticmethod
    def _download_asset_file(
        assets: list[Asset], target_directory: Path, asset_ending: str, proxies: dict | None
    ) -> Path | None:
        """Download asset file."""
        if url := SignatureVerifyer._get_asset_url(assets, asset_ending):
            url_filename = Path(url).name
            filename = target_directory / url_filename
            SignatureVerifyer._download_file(url, filename, proxies=proxies)
            return filename
        return None

    def get_signature_file(self, binary_filename: Path) -> Path | None:
        """Get signature file."""
        key = self.get_key(binary_filename)
        if key and key.manifest_ending:
            manifest_files = glob.glob(str(binary_filename.parent / f"*{key.manifest_ending}"))
            sig_files = glob.glob(str(binary_filename.parent / f"*{key.manifest_ending}.asc"))

            if not manifest_files or not sig_files:
                return None
            return Path(sig_files[0])
        else:
            return binary_filename.parent / (binary_filename.name + ".asc")

    def is_signature_file_available(self, binary_filename: Path) -> bool:
        """Is signature file available."""
        sig_file = self.get_signature_file(binary_filename)
        return sig_file.exists() if sig_file else False

    def get_key(self, binary_filename: Path) -> SimpleGPGKey | None:
        """Get key."""
        for key in self.list_of_known_keys:
            tag = key.get_tag_if_mine(binary_filename.name)
            if tag:
                return key
        return None

    def get_signature_from_web(self, binary_filename: Path) -> Path | None:
        """Get signature from web."""
        sig_filename = None
        key = self.get_key(binary_filename)
        if not key:
            return None
        tag = key.get_tag_if_mine(binary_filename.name)
        if not tag:
            return None

        assets = GitHubAssetDownloader(repository=key.repository, proxies=self.proxies).get_assets_by_tag(tag)
        if assets:
            if key.manifest_ending:
                self._download_asset_file(
                    assets,
                    target_directory=binary_filename.parent,
                    asset_ending=key.manifest_ending,
                    proxies=self.proxies,
                )
                sig_filename = self._download_asset_file(
                    assets,
                    target_directory=binary_filename.parent,
                    asset_ending=f"{key.manifest_ending}.asc",
                    proxies=self.proxies,
                )
            else:
                sig_filename = self._download_asset_file(
                    assets,
                    target_directory=binary_filename.parent,
                    asset_ending=f"{binary_filename.name}.asc",
                    proxies=self.proxies,
                )
        return sig_filename


class GPGSignatureVerifyer:
    def __init__(
        self,
        list_of_known_keys: list[SimpleGPGKey] | None,
    ) -> None:
        """Initialize instance."""
        self.list_of_known_keys = list_of_known_keys if list_of_known_keys else []
        self._gpg: Any = None
        self.import_known_keys()

    @staticmethod
    def _get_gpg_path() -> str | None:
        """Get gpg path."""
        command = "gpg"
        gpg_path = shutil.which(command)
        if gpg_path:
            try:
                subprocess.run(
                    [command, "--version"],
                    check=True,
                    capture_output=True,
                )
                return command
            except subprocess.CalledProcessError:
                return None
        elif platform.system() == "Windows":
            import winreg

            try:
                # Open the registry key
                with winreg.OpenKey(  # type: ignore
                    winreg.HKEY_LOCAL_MACHINE,  # type: ignore
                    r"SOFTWARE\WOW6432Node\GnuPG",
                    0,
                    winreg.KEY_READ,  # type: ignore
                ) as key:
                    # Read the value of the Install Directory
                    install_dir, _ = winreg.QueryValueEx(key, "Install Directory")  # type: ignore
                    gpg_path = os.path.join(install_dir, "bin", "gpg.exe")
                    if os.path.isfile(gpg_path):
                        return gpg_path
            except FileNotFoundError:
                pass
            except OSError as e:
                logger.error(f"Error accessing registry: {e}")
            return None
        return None

    @classmethod
    def is_gnupg_installed(cls) -> bool:
        """Is gnupg installed."""
        return bool(cls._get_gpg_path())

    @property
    def gpg(self) -> Any:
        """Gpg."""
        if self._gpg:
            return self._gpg

        if self.is_gnupg_installed():
            global gnupg
            import gnupg as _gnupg

            gnupg = _gnupg

            gpg_path = self._get_gpg_path()
            if not gpg_path:
                raise OSError("GnuPG path could not be determined.")
            self._gpg = gnupg.GPG(gpgbinary=gpg_path)
            return self._gpg
        else:
            raise OSError("GnuPG is not installed on this system.")

    def import_known_keys(self) -> None:
        """Import known keys."""
        for key in self.list_of_known_keys:
            self.gpg.import_keys(key.key)

    def import_public_key_block(self, public_key_block: str) -> str:
        """Import a public key block into the GnuPG keyring and return its fingerprint.

        :param public_key_block: The public key block in ASCII armor format.
        :return: The fingerprint of the imported public key.
        """
        import_result = self.gpg.import_keys(public_key_block)

        if not import_result.results:
            raise ValueError("Failed to import public key.")

        # The 'fingerprint' attribute is available in the import result.
        # For multiple keys, this simple implementation assumes you're interested in the first.
        fingerprint = import_result.results[0]["fingerprint"]
        print(f"Public key imported with fingerprint: {fingerprint}")
        return fingerprint


class SignatureSigner(GPGSignatureVerifyer):
    def __init__(
        self,
        version: str,
        app_name: str,
        list_of_known_keys: list[SimpleGPGKey] | None,
        file_dir: str = "dist/",
    ) -> None:
        """Initialize instance."""
        super().__init__(list_of_known_keys=list_of_known_keys)

        self.file_dir = file_dir
        self.version = version
        self.app_name = app_name

    def get_files_to_sign(self) -> list[Path]:
        """Get files to sign."""
        return [
            f
            for f in Path(self.file_dir).iterdir()
            if f.is_file() and (not f.name.endswith(".asc")) and (not f.name.startswith("."))
        ]

    def sign_files(self, key: SimpleGPGKey) -> list[Path]:
        """Sign files."""
        my_fingerprint = self.import_public_key_block(key.key)

        files = self.get_files_to_sign()
        for file_path in files:
            with open(file_path, "rb") as f:
                result = self.gpg.sign_file(
                    f,
                    keyid=f"{my_fingerprint}!",
                    detach=True,
                    output=str(file_path) + ".asc",
                )
            if not result:
                raise RuntimeError(f"Signing failed for {file_path}")
            print(f"File signed: {file_path.name}.asc")

        return files


@dataclass
class KnownGPGKeys:
    andreasgriffin = SimpleGPGKey(
        key="""
-----BEGIN PGP PUBLIC KEY BLOCK-----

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
26s3OWCbYId2XIroAoNjRiIp
=aRyX
-----END PGP PUBLIC KEY BLOCK-----               
                   """,
        repository="andreasgriffin/bitcoin-safe",
        prefix="bitcoin-safe",
    )
    craigraw = SimpleGPGKey(
        repository="sparrowwallet/sparrow",
        prefix="sparrow",
        manifest_ending="manifest.txt",
        key="""
-----BEGIN PGP PUBLIC KEY BLOCK-----
Comment: GPGTools - http://gpgtools.org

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
EmR2yA==
=t5JY
-----END PGP PUBLIC KEY BLOCK-----

               """,
    )

    @classmethod
    def all(cls) -> list[SimpleGPGKey]:
        """All."""
        return [v for v in cls.__dict__.values() if isinstance(v, SimpleGPGKey)]
