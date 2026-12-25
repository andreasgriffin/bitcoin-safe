## Required

- [ ] Any non-trivial PR was reviewed by a frontier AI. PRs touching core python files the result must be pasted.
- [ ] UI/Design/Menu changes **were** tested on _macOS_ and _Windows_ (add the `pytest-mac` and `pytest-win` PR labels to run CI tests there), because they create endless problems. Optionally attach full-window screenshots in **both light and dark mode** from the `pytest-output-<python-version>-<os>-<backend>-<section>` CI artifacts:
  - `screenshots_*_test_full_window_theme_screenshots_light/` 
  - `screenshots_*_test_full_window_theme_screenshots_dark/`
- `pre-commit install` before any commit. If pre-commit wasn't run for all commits, you can squash all commits   `git reset --soft $(git merge-base main HEAD) && git commit -m "squash"` and ensure the squashed commit is properly formatted
- All commits must be signed. If some are not, you can squash all commits   `git reset --soft $(git merge-base main HEAD) && git commit -m "squash"` and ensure the squashed commit is signed


## Optional

- [ ] Release notes are updated
- [ ] Instruct AI 
```
create a concise summary (bullet points, no stats) for this pr and make a good title
```
