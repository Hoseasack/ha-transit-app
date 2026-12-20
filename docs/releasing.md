# Releasing

The `Release` workflow builds the zip and makes a **draft** GitHub release.
Nothing is public until you publish the draft yourself.

Do the "Before a release" steps in [manual-test.md](manual-test.md) first.

1. In `CHANGELOG.md`, change `## 0.1.0 (unreleased)` to
   `## 0.1.0 (YYYY-MM-DD)` with the release date.
2. Check `version` in `custom_components/transit_api/manifest.json` is `0.1.0`.
3. Commit and merge to `main`.
4. Tag and push:

   ```bash
   git tag v0.1.0
   git push origin v0.1.0
   ```

5. Open the **Actions** tab and wait for **Release** to go green. It stops with
   a clear error if the tag, the manifest version and the changelog disagree, or
   if the tests fail.
6. Open **Releases**, check the draft (notes come from the changelog, and
   `transit_api.zip` is attached), then choose **Publish release**.

The zip holds a `transit_api` folder. To install it by hand, unzip it into
`config/custom_components`.

If you tagged the wrong commit, delete the draft release and the tag
(`git push origin :refs/tags/v0.1.0`), then tag again.
