# Contributing

Small, focused changes are welcome. If a task has already been claimed, coordinate on the issue first rather than duplicating work.

1. Open or identify an issue with a reproducible problem or concrete feature.
2. Fork and branch. Create synthetic data only; never include personal data, internal paths, tokens or confidential datasets.
3. Add a regression test covering the behavior. Preserve plain Python 3.10+ and offline defaults.
4. Run `python -m unittest discover -s tests -v` and the README quick start.
5. Open a pull request explaining expected and actual behavior, limitations, and verification. Link relevant official documentation for metadata format changes.

Reviewers check correctness, privacy implications, tests and documented limitations. Large scope changes or new dependencies should be discussed first. Treat other contributors respectfully.
