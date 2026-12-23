# Releasing

Releases are cut from a git tag. The GitHub Actions workflow
([`.github/workflows/release.yml`](../.github/workflows/release.yml)) runs the
full test suite (it calls [`tests.yml`](../.github/workflows/tests.yml)), builds
the binaries only once that is green, and drafts the GitHub Release; the release
notes come straight from [`CHANGELOG.md`](../CHANGELOG.md), so there is one
place to keep current.

## Day to day

As you land changes, add a bullet under the **`## [Unreleased]`** heading in
`CHANGELOG.md`, grouped under `Added` / `Changed` / `Fixed` / `Removed`. Keep it
short and user-facing (what changed for someone using the app), not a commit log.

## Cutting a release

1. **Pick the version** (`MAJOR.MINOR.PATCH`, [SemVer](https://semver.org)).
2. **Update the changelog:** rename `## [Unreleased]` to `## [X.Y.Z] - YYYY-MM-DD`,
   add a fresh empty `## [Unreleased]` above it, and add a link line at the
   bottom (`[X.Y.Z]: https://github.com/varghele/dielichtmaschine/releases/tag/vX.Y.Z`).
3. **Bump `_version.py`** to `"X.Y.Z"` (dropping the `-dev` suffix - a
   milestone branch carries the next version as `"X.Y.Z-dev"`, whose
   release notes resolve to the `[Unreleased]` section; after tagging,
   set the next cycle's `"X.Y+1.0-dev"`).
4. **Re-render the brand assets** (`python scripts/render_brand_assets.py`) -
   the README banner's rating plate stamps the version at render time -
   and commit the regenerated PNGs.
   Then run the desk tests (`tests/README.md`): they play the exports in
   QLC+ and drive the real window, which CI cannot do.
5. **Commit** those together, e.g. `chore(release): vX.Y.Z`.
6. *(Optional, first time / risky changes)* dry-run the build: GitHub -> **Actions**
   -> "Release Build" -> **Run workflow**. This runs the tests and builds
   artifacts but creates no release.
7. **Tag and push:**
   ```sh
   git push
   git tag vX.Y.Z
   git push origin vX.Y.Z
   ```
8. The workflow runs the test suite, builds Windows + Linux, starts each build
   once (`--smoke-test` opens the window and closes it), then drafts a
   GitHub Release whose notes are the `## [X.Y.Z]` changelog section (via
   [`scripts/changelog_release_notes.py`](../scripts/changelog_release_notes.py)).
9. **Publish:** GitHub -> **Releases** -> open the `vX.Y.Z` draft -> review -> **Publish**.

## Translations

The release builds are English only; German is parked (ROADMAP, "Out of
scope"). View > Language offers every language with a compiled `.qm` file and
is hidden when there is none. To get German in a source checkout run `python scripts/update_translations.py` with `lrelease`
on the PATH (`pip install PySide6-Essentials` in an environment of its own).

To review a language, write its texts to a table, fill the `correction`
column where a text should change, and read it back:

```sh
python scripts/review_translations.py export german.csv
python scripts/review_translations.py apply german.csv
```

## Notes

- The release body is the changelog section verbatim - edit the changelog, not
  the draft, so the two never drift.
- Changelog version headings are **without** the `v` (`## [1.0.0]`); tags have it
  (`v1.0.0`). The extractor strips the `v` when matching.
- The build installs with `-c constraints/qt-gl.txt`, so the shipped Qt/GL stack
  is the exact one the win32 goldens were compared against. To move to a newer
  Qt, bump the pins and regenerate the win32 goldens in the same commit
  (`tests/README.md`, "Pinned Qt/GL stack").
- If a tag has no matching changelog section, the notes fall back to a link to
  `CHANGELOG.md` (the build still succeeds).
