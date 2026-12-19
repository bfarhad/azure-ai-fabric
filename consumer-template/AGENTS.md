# AGENTS.md

Instructions for AI agents working in this repository. Edit this file to match your project.

## Project

One paragraph: what this project is, who uses it.

## Layout

- `src/`: application code
- `tests/`: tests
- `openspec/`: specs. `openspec/specs/` is the current truth; `openspec/changes/<id>/` holds proposed changes.

## Commands

- Install: `<command>`
- Build: `<command>`
- Test: `<command>`
- Lint: `<command>`

All of build, test and lint must pass before you finish.

## Conventions

- Language and style rules, naming, error handling.
- Do not add dependencies without an entry in the change's `design.md`.

## Never

- Edit pipelines, CI configuration, `.github/`, `.claude/`, `CLAUDE.md`, `AGENTS.md`, or anything under `.ai-fabric/`.
- Commit secrets, keys or tokens.
- Run git commands that change history or talk to a remote. The runner does the commit and push.
