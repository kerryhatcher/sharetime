# Agent Instructions

## Committing

- **Commit frequently.** Make a commit after each logical unit of work — a feature, a bugfix, a refactor, or a config change. Do not batch unrelated changes into a single commit.
- **Use Conventional Commits.** All commit messages must follow the [Conventional Commits](https://www.conventionalcommits.org/) specification:

  ```
  <type>(<scope>): <description>

  [optional body]

  [optional footer(s)]
  ```

  Common types:
  - `feat` — a new feature
  - `fix` — a bug fix
  - `docs` — documentation changes
  - `style` — formatting, whitespace, semicolons, etc. (no code change)
  - `refactor` — code restructuring without behavior change
  - `perf` — performance improvement
  - `test` — adding or correcting tests
  - `chore` — build process, tooling, dependency updates

  Examples:
  - `feat(timer): add pause persistence on app shutdown`
  - `fix(rotation): persist assignments after each rotation`
  - `docs: add AGENTS.md with commit conventions`
  - `refactor(config): extract persistence into reusable helper`

- **Keep the subject line under 72 characters.** Use the body for detail if needed.
- **Write descriptions in the imperative mood** ("add feature" not "added feature").
- **Do not commit generated files or secrets.** Double-check staged files before committing.

## Version Bumping

- **Bump the version after every `feat` or `fix` commit** using Commitizen.
- Run `uv run cz bump --changelog` — this reads the conventional commit history since the last tag, determines the correct semver bump, updates `version` in `pyproject.toml`, updates `CHANGELOG.md`, creates a git tag, and commits the bump.
- Always use `--changelog` so the changelog stays in sync.
- Do **not** manually edit the version in `pyproject.toml` or `CHANGELOG.md`. Let Commitizen manage both.
- For a preview without making changes, run `uv run cz bump --dry-run --yes`.
- Bump rules (enforced by Commitizen):
  - `feat:` → minor bump (0.1.0 → 0.2.0)
  - `fix:` → patch bump (0.1.0 → 0.1.1)
  - `feat!:` or `BREAKING CHANGE` in body → major bump (0.1.0 → 1.0.0)
  - `chore:`, `docs:`, `refactor:`, etc. → no bump
- After bumping, push the new tag: `git push --follow-tags`.

## General Practices

- Read existing code and conventions before making changes.
- Run syntax checks and tests before committing.
- Prefer small, focused commits over large ones.