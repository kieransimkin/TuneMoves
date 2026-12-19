# Canonical shared timeline development artifact

`react-timeline-sequence-86b4d9185411.tgz` is an npm package built from canonical
commit [`86b4d9185411560a341d39ebb8197b77a13fdb53`](https://github.com/kieransimkin/react-timeline-sequence/commit/86b4d9185411560a341d39ebb8197b77a13fdb53),
proposed in [draft PR #10](https://github.com/kieransimkin/react-timeline-sequence/pull/10).
The source manifest is 0.8.2; **this is not a published 0.8.2 npm release**. Public
npm 0.8.1 was the latest observed release on 19 December 2026 and does not contain
the new controlled note-editing API.

The shared repository does not commit built `dist` exports. A normal Git source
dependency therefore cannot provide those exports when installation lifecycle
scripts are disabled. This interim package includes the exact canonical build,
declarations, MIT licence and its normal package documentation. No alternative
timeline implementation is maintained inside TuneMoves.

The adjacent provenance JSON records the immutable source commit/tree, build
commands, runtime versions and SHA-256/SHA-512 digests. `npm run verify:vendor`
compares the archive, manifest and lockfile before every UI build. `npm ci
--ignore-scripts` installs the checked-in artifact without rebuilding it or
contacting a model/inference service. Other npm dependencies still require their
normal package registry or cache during development installation.

To reproduce: check out the exact source commit, run `npm ci --ignore-scripts`,
`npm run typecheck`, `npm test`, `npm run build`, and `npm pack --ignore-scripts`.
Compare the built `dist` files and package archive to this artifact. Replace the
pin with an ordinary published release when upstream review and release are
complete; do not silently substitute the currently published older API.
