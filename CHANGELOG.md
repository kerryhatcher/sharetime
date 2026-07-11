# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/),
and this project adheres to [Semantic Versioning](https://semver.org/).

## 0.3.1 (2026-07-11)

### Fix

- **ui**: replace unsupported CSS margin/multiplier values in AboutScreen

## 0.3.0 (2026-07-11)

### Feat

- **ui**: add About screen to command palette with metadata from pyproject.toml

## 0.2.0 (2026-07-11)

### Feat

- **ui**: display app version on the far right of the status bar

## 0.1.0 (2025-07-11)

### Feat

- **clock**: make clock size dynamic based on terminal dimensions
- **clock**: expand clock digits to fill vertical space
- **rotation**: add stations, people, and rotation management

### Refactor

- **clock**: use 5×9 digit patterns for aspect-ratio-correct tall display

### Chore

- add .python-version file
- replace cargo gitignore with python best practices