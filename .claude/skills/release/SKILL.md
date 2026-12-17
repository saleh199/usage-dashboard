---
name: release
description: Use when releasing a new version of the usage-saver plugin from this repository.
argument-hint: "[patch|minor|major|x.y.z]"
disable-model-invocation: true
---

# Release usage-saver

Argument: `$ARGUMENTS` (`patch`, `minor`, `major` or an exact version; `patch` if empty).

Stop and report at the first step that fails.

1. **Check the branch.** Be on `main`, run `git fetch origin`, and confirm `main` is not behind `origin/main`.
   List uncommitted changes and ask whether they belong in the release. If there are none and no commits since
   the last version change, there is nothing to release.
2. **Run the tests** with the `usage-saver:test-runner` agent: `python3 -m unittest discover -s tests -v`.
   All must pass.
3. **Review** uncommitted and unpushed changes with the `usage-saver:diff-reviewer` agent.
4. **Bump `version`** in `plugin/.claude-plugin/plugin.json`. It is the only place the version is stored;
   `marketplace.json` has none. Without a bump, installed copies do not update.
   Add a `## x.y.z - YYYY-MM-DD` section at the top of `CHANGELOG.md`: what changed for users, and any step they
   must take.
5. **Commit** the release files by name. Message: what changed, then `release x.y.z`
   (for example `Put install requirements first; release 0.4.0`). No `Co-Authored-By` or other Claude trailer.
6. **Ask before pushing.** The GitHub repository is public. Show the version and `git log origin/main..HEAD`,
   then wait for a yes, which also covers the GitHub release in step 10.
7. **Push** with `git push origin main`. If it fails on missing HTTPS credentials, use:
   `git -c credential.helper= -c credential.helper='!gh auth git-credential' push origin main`
8. **Verify** that `git fetch origin && git rev-parse HEAD origin/main` prints the same hash twice.
9. **Wait for CI** on that commit: `gh run list --commit "$(git rev-parse HEAD)"`, then
   `gh run watch <id> --exit-status`.
10. **Publish the GitHub release**, which also creates the tag. Put that version's changelog section, without its
    heading, in a file outside the repository, then run
    `gh release create vx.y.z --target "$(git rev-parse HEAD)" --title vx.y.z --notes-file <file>`.
    Report the version, hash and release URL.
