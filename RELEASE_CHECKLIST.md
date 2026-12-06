## Before tagging

* `poetry update` to ensure an up-to-date lock file
* Update all translations

## Prepare 1

* Write `release-notes/<version>.md`
* Run `python .update_version.py` to refresh the checked-in packaging and Flathub files
* `python tools/release.py`  (as draft)

* tag the main commit with the version
* Build for all platforms
* Sign all binaries

* Create release notes for github, nostr, substr, X


## Prepare Plugins

* `poetry update` in the plugins directory --> Update (if necessary) bitcoin safe compatibility strings.  Pytest and deploy.

## Submit package releases
* Once the draft release has its version tag on main and the signed Windows installer has finished uploading, run **Actions → Submit package releases** with the version number (for example `2.4.1`). This generates the Flathub files and opens PRs in [Flathub](https://github.com/flathub/org.bitcoin_safe.BitcoinSafe) and [WinGet](https://github.com/microsoft/winget-pkgs), skipping an existing open PR for that version. The workflow can be rerun if one submission fails.
* Configure the repository Actions secret `PACKAGE_SUBMISSION_TOKEN` with a GitHub classic personal access token with `public_repo` permission, belonging to an account that can read the draft release, create forks, push to those forks, and open PRs in both upstream repositories. The workflow creates forks under that account if necessary.
* Test the Flathub build.

## Publish

* Publish release on github
* `bash fetch_release.sh` in website repo
* Publish release notes
* Merge the Flathub PR. Check the update on https://flathub.org/en/apps/org.bitcoin_safe.BitcoinSafe.
* The WinGet PR is created as a draft because the installer URL is private while the GitHub release is a draft. After publishing the release, mark the PR ready for review and check its validation results.


## Maybe
* Update features in https://github.com/thebitcoinhole/software-wallets  and check in https://github.com/bitcoin-dot-org/Bitcoin.org/
