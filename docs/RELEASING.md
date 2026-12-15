# Releasing proxsight

Maintainer checklist for publishing a version to PyPI. Commands run from the repository
root, as the GitHub account that owns the repository.

## First release only

1. **Create the GitHub repository and push.** Check which `gh` account is active first:

   ```bash
   gh auth switch --user viowins
   gh repo create viowins/proxsight --public --source . --remote origin --push
   ```

2. **Turn on private vulnerability reporting:** repository *Settings → Code security →
   Private vulnerability reporting → Enable*. `SECURITY.md` links to it.

   While there, upload `docs/assets/social-preview.png` under *Settings → General →
   Social preview*. Its source is `scripts/social-preview.html`.

3. **Create a PyPI account with 2FA** at <https://pypi.org/account/register/>, and one on
   <https://test.pypi.org/account/register/> for a dry run. Create an API token on each
   (*Account settings → API tokens*). Until the project exists, the token scope has to be
   "Entire account"; replace it with a project-scoped token after the first upload.

## Every release

1. **Update the version** in `pyproject.toml`, run `uv lock`, and move the `Unreleased`
   entries in `CHANGELOG.md` under a new `## [X.Y.Z] - YYYY-MM-DD` heading. Update the
   compare links at the bottom.

2. **Check everything locally:**

   ```bash
   uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
   rm -rf dist && uv build
   uvx twine check --strict dist/*
   uvx --isolated --from dist/proxsight-X.Y.Z-py3-none-any.whl proxsight --version
   ```

3. **Check for real data.** Both commands must print nothing. The first finds IP
   addresses outside the documentation ranges, the second finds token-shaped values other
   than the fake ones used in tests. Also search for any hostnames and names you know
   from your own environment.

   ```bash
   git grep -nE '\b([0-9]{1,3}\.){3}[0-9]{1,3}\b' | grep -vE '192\.0\.2\.|198\.51\.100\.|203\.0\.113\.|127\.0\.0\.1|0\.0\.0\.0'
   git grep -nE '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}' -- ':!uv.lock' | grep -vE '11111111-2222|aaaaaaaa-bbbb|00000000-0000'
   ```

4. **Commit, push and wait for CI to pass** on `main`.

5. **Dry run on TestPyPI** (optional, recommended for the first release):

   ```bash
   read -s "UV_PUBLISH_TOKEN?TestPyPI token: " && export UV_PUBLISH_TOKEN
   uv publish --publish-url https://test.pypi.org/legacy/
   unset UV_PUBLISH_TOKEN
   uvx --isolated --index https://test.pypi.org/simple/ --index-strategy unsafe-best-match \
       proxsight@X.Y.Z --version
   ```

   A version number can only be uploaded once per index, on TestPyPI too.

6. **Publish to PyPI:**

   ```bash
   read -s "UV_PUBLISH_TOKEN?PyPI token: " && export UV_PUBLISH_TOKEN
   uv publish
   unset UV_PUBLISH_TOKEN
   ```

7. **Tag and create the GitHub release:**

   ```bash
   git tag -a vX.Y.Z -m "proxsight X.Y.Z"
   git push origin vX.Y.Z
   gh release create vX.Y.Z dist/* --title "proxsight X.Y.Z" --notes-file <(sed -n '/^## \[X.Y.Z\]/,/^## \[/p' CHANGELOG.md | sed '1d;$d')
   ```

8. **Verify the published package** in a clean environment:

   ```bash
   uvx --isolated --refresh proxsight@X.Y.Z --version
   ```

## Later: trusted publishing

Instead of API tokens, PyPI can accept uploads from a GitHub Actions workflow
([trusted publishing](https://docs.pypi.org/trusted-publishers/)). That removes the
long-lived token entirely and is worth setting up once releases become regular.
