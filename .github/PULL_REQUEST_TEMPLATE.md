## Required

- [ ] Any non-trivial PR was reviewed by a frontier AI. PRs touching core python files the result must be pasted.
- [ ] UI/Design/Menu changes **were** tested on _macOS_ and _Windows_ (add the `pytest-mac` and `pytest-win` PR labels to run CI tests there), because they create endless problems. Optionally attach screenshots from the `pytest-output-<python-version>-<os>-<backend>` CI artifact (under `screenshots_*_test_wallet_tabs_retheme_on_palette_change/`, e.g. `*_screenshot_MainWindow.png` and `*_screenshot_Settings.png`, plus `*_test_wallet_details_screen_rethemes_keystore_card_on_palette_change/` and `*_test_welcome_and_wizard_retheme_on_palette_change/`).
- `pre-commit install` before any commit. If pre-commit wasn't run for all commits, you can squash all commits   `git reset --soft $(git merge-base main HEAD) && git commit -m "squash"` and ensure the squashed commit is properly formatted
- All commits must be signed. If some are not, you can squash all commits   `git reset --soft $(git merge-base main HEAD) && git commit -m "squash"` and ensure the squashed commit is signed


## Optional

- [ ] Release notes are updated
- [ ] Instruct AI 
```
create a concise summary (bullet points, no stats) for this pr and make a good title
```
