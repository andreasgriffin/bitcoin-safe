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

import argparse
import gzip
import hashlib
import logging
import os
import platform
import shutil
import subprocess
import tarfile
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from appimage_to_deb_converter import Appimage2debConverter
from bitcoin_safe.app_metadata import APP_METADATA, resolve_metainfo_release_date
from translation_handler import TranslationHandler, run_local

from bitcoin_safe import __version__
from bitcoin_safe.execute_config import ENABLE_THREADING, ENABLE_TIMERS, IS_PRODUCTION
from bitcoin_safe.signature_manager import (
    KnownGPGKeys,
    SignatureSigner,
    SignatureVerifyer,
)
from tools.release import get_git_tag

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.DEBUG)


assert IS_PRODUCTION
assert ENABLE_THREADING
assert ENABLE_TIMERS

TARGET_LITERAL = Literal["windows", "mac", "appimage", "deb", "flatpak"]
DEFAULT_MODULE_NAME = "bitcoin_safe"
DEFAULT_LOCALE_DIR = "gui/locales"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
FLATPAK_APP_ID = APP_METADATA.flatpak_app_id
FLATPAK_METAINFO_PATH = (
    PROJECT_ROOT / "tools" / "build_linux" / "flathub_flatpak" / f"{FLATPAK_APP_ID}.metainfo.xml"
)
FLATPAK_DOCKER_IMAGE = "bitcoin_safe-flatpak-builder-img"


def calc_hashes_of_files(folder: Path) -> dict[Path, str]:
    """Calculates SHA-256 hashes for all files in a specified directory and returns a
    dictionary where the keys are the file paths and the values are the SHA-256 hashes.

    :param folder: Path object representing the directory to scan
    :return: Dictionary mapping file paths to their hashes
    """
    hashes = {}
    for file_path in folder.glob("*"):
        if file_path.is_file():  # Ensure it's a file
            # Open the file in binary read mode
            with open(file_path, "rb") as file:
                file_data = file.read()
                # Calculate SHA-256 hash
                hash_sha256 = hashlib.sha256(file_data).hexdigest()
                hashes[file_path] = hash_sha256
    return hashes


class Builder:
    build_dir = "build"

    def __init__(self, module_name, clean_all=False, build_flatpak_on_host=False):
        """Initialize instance."""
        self.module_name = module_name
        self.build_flatpak_on_host = build_flatpak_on_host
        self.version = __version__ if __version__ else "unknown-version"
        if __version__ != get_git_tag():
            # i still proceed with this, since I need to test the builds,
            # before the git tag is set
            logger.error(f"__version__ {__version__} != git tag {get_git_tag()}")

        self.app_name = (
            f"{self.app_name_formatter(module_name)}_{self.version}" if self.version else "unknown-version"
        )

        if clean_all:
            if os.path.exists(self.build_dir):
                shutil.rmtree(self.build_dir, ignore_errors=True)
                print(f"The directory {self.build_dir} has been removed successfully.")
        Path(self.build_dir).mkdir(parents=True, exist_ok=True)

    @staticmethod
    def get_target_arch():
        """Get target arch."""
        arch = platform.machine()
        if arch == "x86_64":
            return "x86_64"
        elif arch in ("arm", "arm64", "aarch64"):
            return "arm64"
        else:
            return "universal2"  # Defaulting to universal for other cases (as a fallback)

    @staticmethod
    def app_name_formatter(module_name: str, join_character="-") -> str:
        """App name formatter."""
        parts = [s.capitalize() for s in module_name.split("_")]

        return join_character.join(parts)

    @staticmethod
    def list_files(directory: str, extension: str) -> list[Path]:
        """List all files in the given directory with the specified extension.

        Args:
            directory (str): The directory to search.
            extension (str): The file extension to filter by (e.g., '.txt', '.py').

        Returns:
            List[Path]: A list of Path objects for files matching the extension.
        """
        dir_path = Path(directory)
        if not dir_path.is_dir():
            raise ValueError(f"{directory} is not a valid directory.")
        return list(dir_path.glob(f"*{extension}"))

    @staticmethod
    def stop_existing_container(container_name: str) -> None:
        """Stop and remove a leftover docker container if it exists."""
        try:
            result = subprocess.run(
                [
                    "docker",
                    "ps",
                    "-a",
                    "--format",
                    "{{.ID}}",
                    "--filter",
                    f"name=^{container_name}$",
                ],
                stdout=subprocess.PIPE,
                check=True,
                text=True,
            )
        except FileNotFoundError:
            logger.warning("Docker command not found. Skipping container cleanup.")
            return
        except subprocess.CalledProcessError as exc:
            logger.warning("Failed to check for existing docker containers: %s", exc)
            return

        container_ids = [c for c in result.stdout.splitlines() if c]
        for container_id in container_ids:
            logger.info("Stopping leftover container '%s' (%s)", container_name, container_id)
            try:
                run_local(f"docker container stop {container_id}")
                run_local(f"docker container rm {container_id}")
            except subprocess.CalledProcessError:
                logger.warning("Failed to stop container '%s'. Attempting to force remove.", container_id)
                try:
                    run_local(f"docker container rm -f {container_id}")
                except subprocess.CalledProcessError as remove_error:
                    raise RuntimeError(
                        f"Unable to stop or remove existing container '{container_name}' ({container_id})."
                    ) from remove_error

    def appimage2deb(self, **kwargs):
        """Appimage2deb."""
        for filename in self.list_files("dist/", extension=".AppImage"):
            release_date = resolve_metainfo_release_date(FLATPAK_METAINFO_PATH, self.version)
            package_name = self.app_name_formatter(self.module_name).lower()
            desktop_file_name = f"{APP_METADATA.flatpak_app_id}.desktop"
            converter = Appimage2debConverter(
                appimage=filename,
                output_deb=filename.with_suffix(".deb"),
                package_name=package_name,
                version=self.version,
                maintainer=APP_METADATA.maintainer,
                description=APP_METADATA.summary,
                homepage=APP_METADATA.homepage,
                desktop_entry_content=APP_METADATA.render_desktop_entry(
                    exec_command=f"/opt/{package_name}/AppRun",
                    icon_name=f"/opt/{package_name}/{package_name}.svg",
                ),
                desktop_file_id=desktop_file_name,
                appstream_component_id=APP_METADATA.flatpak_app_id,
                appstream_metainfo_content=APP_METADATA.render_metainfo(
                    package="deb",
                    launchable_desktop_id=desktop_file_name,
                    release_date=release_date,
                ),
                debian_copyright_content=APP_METADATA.render_debian_copyright(package_name=package_name),
            )
            converter.convert()

    def build_appimage_docker(
        self, no_cache=False, build_commit: None | str | Literal["current_commit"] = "current_commit"
    ):
        """Build appimage docker."""
        self.build_in_docker(
            "bitcoin_safe-appimage-builder-img",
            Path("tools/build_linux/appimage"),
            no_cache=no_cache,
            build_commit=build_commit,
        )

    @staticmethod
    def resolve_build_commit(build_commit: None | str | Literal["current_commit"]) -> None | str:
        """Resolve the build commit marker into a concrete commit hash."""
        if build_commit != "current_commit":
            return build_commit

        result = subprocess.run(["git", "rev-parse", "HEAD"], stdout=subprocess.PIPE, check=True, text=True)
        return result.stdout.strip()

    def prepare_project_root_for_build(
        self,
        project_root: Path,
        build_commit: None | str | Literal["current_commit"],
        clone_namespace: str,
    ) -> Path:
        """Return either the current project root or a fresh clone checked out to build_commit."""
        resolved_build_commit = self.resolve_build_commit(build_commit)
        if not resolved_build_commit:
            logger.info("Not doing fresh clone.")
            return project_root

        logger.info(f"BITCOINSAFE_BUILD_COMMIT={resolved_build_commit}. Doing fresh clone and git checkout.")
        cloned_path = Path(f"/tmp/{clone_namespace}/fresh_clone/bitcoin_safe")
        try:
            run_local(f'rm -rf "{cloned_path}"')
        except subprocess.CalledProcessError:
            logger.info("We need sudo to remove previous FRESH_CLONE.")
            run_local(f'sudo rm -rf "{cloned_path}"')
        os.umask(0o022)
        run_local(f'git clone "{project_root}" "{cloned_path}"')
        original_dir = os.getcwd()
        os.chdir(str(cloned_path))
        run_local(f'git checkout "{resolved_build_commit}"')
        os.chdir(original_dir)
        return cloned_path

    def move_dist_files(self, source_dist_dir: Path, dist_dir: Path) -> None:
        """Move resulting build artifacts into the top-level dist directory."""
        if source_dist_dir == dist_dir:
            return

        os.makedirs(dist_dir, exist_ok=True)
        for file in source_dist_dir.iterdir():
            if not file.is_file():
                continue
            logger.info(f"Moving {file} --> {dist_dir / file.name}")
            shutil.move(
                file,
                dist_dir / (file.name.replace(self.module_name, self.app_name_formatter(self.module_name))),
            )

    def build_flatpak(
        self,
        no_cache=False,
        build_commit: None | str | Literal["current_commit"] = "current_commit",
    ):
        """Build a Flatpak bundle, in Docker by default or on the host when requested."""
        if self.build_flatpak_on_host:
            self.build_flatpak_on_host_bundle(build_commit=build_commit)
            return

        self.build_in_docker(
            FLATPAK_DOCKER_IMAGE,
            Path("tools/build_linux/flathub_flatpak"),
            no_cache=no_cache,
            build_commit=build_commit,
            container_run_args="--privileged --security-opt seccomp=unconfined --user root",
        )

    def build_flatpak_on_host_bundle(
        self,
        build_commit: None | str | Literal["current_commit"] = "current_commit",
    ) -> None:
        """Build, install, and smoke-test a Flatpak bundle on the current host."""
        project_root = Path(".").resolve().absolute()
        project_root_or_freshclone_root = self.prepare_project_root_for_build(
            project_root=project_root,
            build_commit=build_commit,
            clone_namespace="bitcoin_safe-flatpak-host",
        )
        flatpak_script = project_root / "tools" / "build_linux" / "flathub_flatpak" / "build_and_test.sh"

        dist_dir = project_root / "dist"
        dist_dir.mkdir(parents=True, exist_ok=True)

        logger.info("Building Flatpak bundle.")
        subprocess.run(
            [str(flatpak_script), str(project_root_or_freshclone_root), str(dist_dir), FLATPAK_APP_ID],
            check=True,
        )

    def build_windows_exe_and_installer_docker(
        self, no_cache=False, build_commit: None | str | Literal["current_commit"] = "current_commit"
    ):
        """Build windows exe and installer docker."""
        self.build_in_docker(
            "bitcoin_safe-wine-builder-img",
            Path("tools/build_wine"),
            no_cache=no_cache,
            build_commit=build_commit,
        )

    def build_in_docker(
        self,
        docker_image: str,
        build_folder: Path,
        no_cache=False,
        build_commit: None | str | Literal["current_commit"] = "current_commit",
        container_run_args: str = "",
        container_project_root: str = "/opt/wine64/drive_c/bitcoin_safe",
    ):
        """_summary_

        Args:
            docker_image (str): Example: "bitcoin_safe-wine-builder-img"
            build_folder (Path): Example: Path("tools/build_wine"), or Path("tools/build_linux/appimage")
            no_cache (bool, optional): _description_. Defaults to False.
            build_commit (None | str | Literal['current_commit'], optional): _description_. Defaults to 'current_commit'.
                    'current_commit' = which means it will build the current HEAD.
                    None = uses the cwd
                    commit_hash = clones this commit hash into /tmp
        """

        PROJECT_ROOT = Path(".").resolve().absolute()
        PROJECT_ROOT_OR_FRESHCLONE_ROOT = PROJECT_ROOT
        path_build = PROJECT_ROOT / build_folder
        DISTDIR = PROJECT_ROOT / "dist"
        BUILD_UID = PROJECT_ROOT.stat().st_uid
        BUILD_GID = PROJECT_ROOT.stat().st_gid
        BUILD_CACHEDIR = path_build / ".cache"

        # Initialize DOCKER_BUILD_FLAGS
        DOCKER_BUILD_FLAGS = ""

        if no_cache:
            logger.info("BITCOINSAFE_DOCKER_NOCACHE is set. Forcing rebuild of docker image.")
            DOCKER_BUILD_FLAGS = "--pull --no-cache"
            logger.info(f"BITCOINSAFE_DOCKER_NOCACHE is set. Deleting {BUILD_CACHEDIR}")
            run_local(f'rm -rf "{BUILD_CACHEDIR}"')

        resolved_build_commit = self.resolve_build_commit(build_commit)

        if not resolved_build_commit:
            # Local development build
            DOCKER_BUILD_FLAGS += f" --build-arg UID={BUILD_UID}"
            logger.info("Building within current project")

        logger.info("Building docker image.")
        run_local(f'docker build {DOCKER_BUILD_FLAGS} -t {docker_image} "{path_build}"')
        docker_image_id = subprocess.check_output(
            ["docker", "image", "inspect", "--format", "{{.Id}}", docker_image], text=True
        ).strip()

        PROJECT_ROOT_OR_FRESHCLONE_ROOT = self.prepare_project_root_for_build(
            project_root=PROJECT_ROOT,
            build_commit=resolved_build_commit,
            clone_namespace=docker_image.replace(" ", ""),
        )

        Source_Dist_dir = PROJECT_ROOT_OR_FRESHCLONE_ROOT / build_folder / "dist"

        logger.info("Building binary...")
        self.stop_existing_container(f"{docker_image}-container")
        run_local(
            f"docker run "
            f"--name {docker_image}-container "
            f"{container_run_args} "
            f"-e BITCOINSAFE_BUILD_UID={BUILD_UID} "
            f"-e BITCOINSAFE_BUILD_GID={BUILD_GID} "
            f"-e BITCOINSAFE_DOCKER_IMAGE={docker_image} "
            f"-e BITCOINSAFE_DOCKER_IMAGE_ID={docker_image_id} "
            f'-v "{PROJECT_ROOT_OR_FRESHCLONE_ROOT}":{container_project_root} '
            f"--rm "
            f"--workdir {container_project_root}/{build_folder} "
            f"  -i   {docker_image} "
            f"./run_in_docker.sh"
        )

        self.move_dist_files(Source_Dist_dir, DISTDIR)

    def build_dmg(
        self,
        build_commit: None | str | Literal["current_commit"] = "current_commit",
    ):
        """Build dmg."""
        PROJECT_ROOT_OR_FRESHCLONE_ROOT = PROJECT_ROOT = Path(".").resolve().absolute()
        DISTDIR = PROJECT_ROOT / "dist"

        resolved_build_commit = self.resolve_build_commit(build_commit)

        if not resolved_build_commit:
            # Local development build
            logger.info("Building within current project")

        PROJECT_ROOT_OR_FRESHCLONE_ROOT = self.prepare_project_root_for_build(
            project_root=PROJECT_ROOT,
            build_commit=resolved_build_commit,
            clone_namespace=str(resolved_build_commit or "local-build"),
        )

        Source_Dist_dir = PROJECT_ROOT_OR_FRESHCLONE_ROOT / "dist"

        os.chdir(str(PROJECT_ROOT_OR_FRESHCLONE_ROOT))
        run_local(f"bash {PROJECT_ROOT_OR_FRESHCLONE_ROOT / 'tools' / 'build_mac' / 'make_osx.sh'}")

        os.chdir(str(PROJECT_ROOT))

        # Ensure the resulting binary location is independent of fresh_clone
        os.makedirs(DISTDIR, exist_ok=True)
        for file in Source_Dist_dir.iterdir():
            if file.name.endswith(".dmg"):
                logger.info(f"Moving {file} --> {DISTDIR / file.name}")
                # Replace module name with formatted app name in the directory name
                new_name = file.name.replace(self.module_name, self.app_name_formatter(self.module_name))
                if new_name.endswith("-unsigned.dmg"):
                    new_name = new_name.replace("-unsigned.dmg", f"-{self.get_target_arch()}.dmg")
                # Perform the move
                shutil.move(str(file), str(DISTDIR / new_name))

    def package_application(
        self,
        targets: list[TARGET_LITERAL],
        build_commit: None | str | Literal["current_commit"] = None,
    ):
        """Package application."""
        f_map: dict[str, Callable[..., None]] = {
            "appimage": self.build_appimage_docker,
            "windows": self.build_windows_exe_and_installer_docker,
            "mac": self.build_dmg,
            "deb": self.appimage2deb,
            "flatpak": self.build_flatpak,
            "snap": self.build_snap,
        }

        for target in targets:
            f_map[target](build_commit=build_commit)

        if "appimage" in targets:
            # must be done after all builds are finished
            self.package_appimage_tarball()

        # calc hashes
        hashes = calc_hashes_of_files(Path(".") / "dist")
        print("Resulting hashes:")
        for file, hash in hashes.items():
            print(f"{file.name}: {hash}")

        print(f"Packaging completed for version {self.version}.")

    def package_appimage_tarball(self):
        """Ensure AppImage binaries are executable and provide a tarball version."""

        dist_dir = Path("dist")
        if not dist_dir.exists():
            logger.info("No dist directory found. Skipping AppImage tarball packaging.")
            return

        for appimage_path in dist_dir.glob("*.AppImage"):
            logger.info(f"Ensuring executable flag for {appimage_path}")
            appimage_path.chmod(appimage_path.stat().st_mode | 0o111)

            tarball_path = appimage_path.with_suffix(appimage_path.suffix + ".tar.gz")
            logger.info(f"Creating tarball {tarball_path}")
            source_date_epoch = self.resolve_source_date_epoch()
            with tarball_path.open("wb") as file_handle:
                with gzip.GzipFile(
                    filename="",
                    mode="wb",
                    fileobj=file_handle,
                    mtime=source_date_epoch,
                ) as gzip_file_handle:
                    with tarfile.open(fileobj=gzip_file_handle, mode="w") as tar:
                        tar_info = tar.gettarinfo(str(appimage_path), arcname=appimage_path.name)
                        tar_info.mtime = source_date_epoch
                        tar_info.uid = 0
                        tar_info.gid = 0
                        tar_info.uname = ""
                        tar_info.gname = ""
                        with appimage_path.open("rb") as appimage_file_handle:
                            tar.addfile(tar_info, appimage_file_handle)

            logger.info(f"Removing original AppImage {appimage_path}")
            appimage_path.unlink()

    @staticmethod
    def resolve_source_date_epoch() -> int:
        """Resolve a deterministic timestamp for reproducible archive metadata."""
        epoch = os.environ.get("SOURCE_DATE_EPOCH")
        if epoch:
            try:
                return int(epoch)
            except ValueError:
                logger.warning("Invalid SOURCE_DATE_EPOCH value %r. Falling back to git commit time.", epoch)

        try:
            result = subprocess.run(
                ["git", "log", "-1", "--format=%ct"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=True,
                text=True,
            )
            git_epoch = result.stdout.strip()
            if git_epoch:
                return int(git_epoch)
        except (ValueError, subprocess.CalledProcessError, FileNotFoundError):
            logger.warning("Failed to resolve git commit time. Falling back to default SOURCE_DATE_EPOCH.")

        return 1530212462

    def sign(self):
        """Sign."""
        manager = SignatureSigner(
            version=self.version,
            app_name=self.app_name_formatter(self.module_name),
            list_of_known_keys=[KnownGPGKeys.andreasgriffin],
        )
        signed_files = manager.sign_files(KnownGPGKeys.andreasgriffin)
        assert self.verify(signed_files), "Error: Signature Verification failed!!!!"

    def lock(self):
        """Lock."""
        run_local("poetry lock --no-cache --no-update")

    def verify(self, signed_files: list[Path]):
        """Verify."""
        manager = SignatureVerifyer(list_of_known_keys=[KnownGPGKeys.andreasgriffin], proxies=None)

        assert signed_files
        for filepath in signed_files:
            is_valid = manager.verify_signature(
                binary_filename=filepath, expected_public_key=KnownGPGKeys.andreasgriffin
            )
            if not is_valid:
                return False
        return True

    def build_snap(self, **kwargs):
        """Build a Snap package for a Python application."""

        # Create necessary directories
        build_snap_dir = Path(self.build_dir) / "snap"
        bin_dir = build_snap_dir / "bin"
        gui_dir = build_snap_dir / "gui"

        os.makedirs(build_snap_dir, exist_ok=True)
        os.makedirs(bin_dir, exist_ok=True)
        os.makedirs(gui_dir, exist_ok=True)

        # Copy the entire module folder to the build/snap directory
        src_folder = Path(self.module_name)
        dst_folder = build_snap_dir / self.module_name
        if dst_folder.exists():
            shutil.rmtree(dst_folder)  # Remove if already exists to avoid conflicts
        shutil.copytree(src_folder, dst_folder)

        # Copy the application entry point to the build/snap/bin directory
        app_entry_point = src_folder / "__main__.py"
        shutil.copy(app_entry_point, bin_dir)

        # Create desktop file in the gui subfolder
        app_name = self.app_name_formatter(self.module_name).lower()
        desktop_file_path = gui_dir / f"{app_name}.desktop"
        with open(desktop_file_path, "w") as desktop_file:
            desktop_file.write(
                f"""
[Desktop Entry]
Version=1.0
Type=Application
Name={app_name}
Exec={app_name} %F
Icon={app_name}/gui/icons/logo.svg
Comment={app_name} application
Terminal=false
Categories=Utility;
        """
            )

        # Path to snapcraft.yaml
        snapcraft_yaml_path = build_snap_dir / "snapcraft.yaml"

        # Generate a basic snapcraft.yaml if it doesn't exist
        if not snapcraft_yaml_path.exists():
            with open(snapcraft_yaml_path, "w") as snapcraft_file:
                snapcraft_file.write(
                    f"""
name: {app_name}
version: '{self.version}'
summary: {app_name} Snap Package
description: |
    This is a Snap package for {app_name}.

grade: stable
confinement: strict
base: core22  # Base set to Ubuntu 22.04

parts:
    {app_name}:
        plugin: python
        python-packages: ['PyQt6']
        source: .
        stage-packages:
            - libqt6gui6
            - libqt6widgets6
            - libqt6core6
            - libqt6network6
            - libqt6svg6 
            
            
apps:
    {app_name}:
        command: python -m {self.module_name}

        plugs:
            - raw-usb
            - hardware-observe

        desktop: $SNAP/gui/{app_name}.desktop 
            """
                )

        original_dir = os.getcwd()
        # Check if Snapcraft is installed
        os.chdir(build_snap_dir)
        run_local("snapcraft")

        # Find the resulting .snap file
        dist_dir = Path(self.build_dir) / "dist"
        dist_dir.mkdir(exist_ok=True)
        snap_file = next(build_snap_dir.glob("*.snap"), None)

        if snap_file:
            # Move the resulting Snap file to the dist directory
            shutil.move(snap_file, dist_dir / snap_file.name)
            print(f"Snap package built successfully: {dist_dir / snap_file.name}")
        else:
            raise RuntimeError("Snap package build was successful, but the .snap file was not found.")

        # Return to the original directory
        os.chdir(original_dir)


def get_default_targets() -> list[TARGET_LITERAL]:
    """Get default targets."""
    if platform.system() == "Windows":
        return ["windows"]
    elif platform.system() == "Linux":
        return [
            "appimage",
            # "flatpak",
            "deb",
        ]
    elif platform.system() == "Darwin":
        return ["mac"]
    return []


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Package the Python application.")
    parser.add_argument("--clean", action="store_true", help=f"Removes the {Builder.build_dir} folder")
    parser.add_argument(
        "--commit",
        type=str,
        help="The commit to be build. tag|commit_hash|'None'|'current_commit' .   The default is 'current_commit'.  None, will build within the current project.",
        default="current_commit",
    )
    parser.add_argument(
        "--targets",
        nargs="*",
        help=f"The target formats.  The default is {get_default_targets()}",
        default=None,
    )
    parser.add_argument("--sign", action="store_true", help="Signs all files in dist")
    parser.add_argument("--verify", action="store_true", help="Signs all files in dist")
    parser.add_argument(
        "--update_translations", action="store_true", help="Updates the translation locales files"
    )
    parser.add_argument(
        "--insert_chatgpt_translations",
        action="store_true",
        help="Pastes the chatgpt translations into the csv files",
    )
    parser.add_argument("--csv_to_ts", action="store_true", help="Overwrites the ts files with csv as source")
    parser.add_argument(
        "--weblate_correct",
        action="store_true",
        help="Equal to --update_translations and --csv_to_ts. It ensures special characters are restored, which were lost by weblate, by ts-->csv-->ts",
    )
    parser.add_argument(
        "--module_name",
        type=str,
        default=DEFAULT_MODULE_NAME,
        help=f"Project folder that contains the Python sources. Default: {DEFAULT_MODULE_NAME}",
    )
    parser.add_argument(
        "--locale_dir",
        type=str,
        default=DEFAULT_LOCALE_DIR,
        help=f"Locale directory relative to --module_name. Default: {DEFAULT_LOCALE_DIR}",
    )
    parser.add_argument(
        "--lock",
        action="store_true",
        help="poetry lock --no-update --no-cache. This is important to ensure all hashes are included in the lockfile. ",
    )
    parser.add_argument(
        "--build-flatpak-on-host",
        action="store_true",
        help="Build/install/test Flatpak on the current host instead of using the reproducible Docker build path.",
    )
    args = parser.parse_args()
    module_name: str = args.module_name
    locale_dir: str = args.locale_dir

    if args.lock:
        builder = Builder(
            module_name=DEFAULT_MODULE_NAME,
            clean_all=args.clean,
            build_flatpak_on_host=args.build_flatpak_on_host,
        )
        builder.lock()

    if args.commit == "None":
        args.commit = None

    if args.targets is not None:
        # clean args
        targets: list[TARGET_LITERAL] = args.targets
        if not targets:
            print("--targets was given without any values.")
            targets = get_default_targets()
        else:
            print(f"--targets was given with the values: {args.targets}")
            targets = [t.replace(",", "") for t in targets]  # type: ignore

        builder = Builder(
            module_name=DEFAULT_MODULE_NAME,
            clean_all=args.clean,
            build_flatpak_on_host=args.build_flatpak_on_host,
        )
        builder.package_application(targets=targets, build_commit=args.commit)

    if args.update_translations:
        translation_handler = TranslationHandler(module_name=module_name, locale_dir=locale_dir)
        translation_handler.update_translations_from_py()
    if args.csv_to_ts:
        translation_handler = TranslationHandler(module_name=module_name, locale_dir=locale_dir)
        translation_handler.csv_to_ts()
    if args.insert_chatgpt_translations:
        translation_handler = TranslationHandler(module_name=module_name, locale_dir=locale_dir)
        translation_handler.insert_chatgpt_translations()
    if args.weblate_correct:
        translation_handler = TranslationHandler(module_name=module_name, locale_dir=locale_dir)
        translation_handler.update_translations_from_py()
        translation_handler.csv_to_ts()

    if args.sign:
        builder = Builder(
            module_name=DEFAULT_MODULE_NAME,
            clean_all=args.clean,
            build_flatpak_on_host=args.build_flatpak_on_host,
        )
        builder.sign()
