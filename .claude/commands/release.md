---
description: Bump the version, test, and build the .deb
argument-hint: [new version, e.g. 0.2.0]
---
1. Set `__version__` in `calendula/__init__.py` to $ARGUMENTS (if none is given, bump the patch number).
2. Run `make test`. Stop and report if it fails.
3. Run `make deb` and confirm `build/calendula_<version>_all.deb` exists.
4. Add a short entry to `CHANGELOG.md` (create it if missing) based on `git log` since the last version tag.
5. Commit with message `Release <version>`, then tell me the path of the .deb. Don't push or tag unless I ask.
