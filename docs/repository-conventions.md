# Repository conventions and Potbot-derived fixes

TuneMoves carries forward the reusable repository and storage fixes developed in Potbot and then generalized in VibeFlow and FlowProviders. This document records their purpose and limits. Exact inspected commits, paths, Git blob identities and source SHA-256 values are in [repository-source-provenance.json](repository-source-provenance.json).

## Source lineage

The main implementation reference is [VibeFlow at f4ea61366a1dd17a2b3b50a72a95225e3fb39b3e](https://github.com/kieransimkin/VibeFlow/tree/f4ea61366a1dd17a2b3b50a72a95225e3fb39b3e). Its [development guide](https://github.com/kieransimkin/VibeFlow/blob/f4ea61366a1dd17a2b3b50a72a95225e3fb39b3e/docs/DEVELOPMENT.md) explicitly traces this work to [Potbot commit 060dddf16ee5ed57c188d09cb080147891848b59](https://github.com/Synsphere/Potbot/tree/060dddf16ee5ed57c188d09cb080147891848b59).

The checkout line-ending checker is adapted from [FlowProviders at d985fd3de6946fedda062004dcad731f6482a8ea](https://github.com/kieransimkin/FlowProviders/blob/d985fd3de6946fedda062004dcad731f6482a8ea/scripts/check_checkout.py). Before adaptation, all six directly reused source files were compared with their recorded Git blob SHA values; they matched. Those source hashes identify the original files, not the renamed TuneMoves versions.

The applicable framework consists of the temporary-storage helper, pytest isolation, check/build runner, PowerShell test wrapper, Git attributes and checkout checker. It does not copy a running application, model cache or private user state.

## Git, packaging and metadata

- Normalize repository text to LF, including PowerShell scripts. BAT/CMD files use CRLF on checkout while Git stores normalized text.
- Mark media, MIDI, model weights, archives, fonts and native libraries as binary. The committed attributes file is authoritative; never fix a repository-specific issue by changing global Git settings.
- Keep virtual environments, dependency caches, local configuration and credentials, databases, model downloads, generated audio, test scratch and packaging output out of source distributions and the initial ZIP.
- Use the normal Python source layout, explicit package data and typed-package marker. State the application, distribution, import and CLI names clearly.
- Follow the DanceFlow metadata style: Kieran Simkin as author, the DanceFlow ecosystem link, readable feature/status documentation and relevant repository, issue, release and documentation URLs. Prospective URLs do not imply that hosting or a package registration already exists.
- Update README documentation in the same change as behavior. Keep verified current state in MODEL.md and dated engineering decisions in MEMORY.md.
- Check a patch against its exact original revision. Preserve unrelated user changes and published releases; report source identity and actual validation.

## Temporary storage and atomic writes

The Windows failure learned in Potbot was not solved by broad ACL changes. Owned scratch directories use their selected parent's inherited Windows ACLs, avoiding the behavior of private-mode directory creation that can replace inherited access. POSIX scratch remains private to the owning account.

Each operation creates a short, unique owned child. An explicit temporary root or pytest basetemp is treated as a parent: it is never a shared directory to delete. Windows defaults belong under LocalAppData; short POSIX CI roots avoid Unix-domain-socket path-length failures. The temporary root is configurable, without hardcoded workstation drive letters.

Before expensive work, the helper checks exclusive creation, write/flush, readback, rename and deletion in the actual parent, including child-directory access. A failure must stop that operation with its real error. An access denial is not treated as a random filename collision.

Atomic project writes allocate an exclusive sibling temporary file on the destination filesystem. Writers and file handles close before replacement. Only a name successfully allocated by the current operation may be removed after failure. This avoids cross-filesystem rename failures and accidental deletion of another process's file.

Cleanup operates only on the allocated tree. Writers must stop first. Transient Windows sharing/lock errors receive bounded retries; permanent failure names the retained tree and fails the check. POSIX teardown checks directory identity and does not follow external symlinks or alter unrelated file permissions. The workflow never grants broad permissions, takes ownership of existing roots, clears shared temporary folders or silently moves model caches to another drive.

## Test and build workflow

The shared Python runner provides focused tests by default, an explicit full-suite mode, a build mode and an installed-wheel mode. The PowerShell wrapper delegates to the same runner. Both report the actual interpreter and failures.

Pytest gets isolated process temporary files, basetemp and cache. TEMP, TMP, TMPDIR and Python's cached temporary-directory setting are restored after use. Cleanup is registered early so partially configured sessions are handled. Test fixtures remain small and synthetic.

Routine tests must not start a tray, make paid provider requests, download weights, mutate user projects or require real devices. Optional integration tests identify their actual requirements. CI should qualify Windows, macOS and Linux, build the wheel and source distribution, and test the installed wheel without a source-path override masking packaging errors.

For a future release, the tag must match the package version. Build and publish the exact qualified artifacts with checksums; do not overwrite immutable releases. A successful build, publication and installation on the user's computer are separate facts.

## Architecture boundaries

Hosted external services belong behind FlowProviders. Music analysis belongs in StemLab. The existing react-timeline-sequence UI is the timeline implementation. VibeFlow owns its shared tray, notification supervision and producer discovery; TuneMoves should integrate with its released API when that feature is implemented.

These boundaries prevent duplicated service clients, analysis engines, timeline code or competing tray supervisors. Heavy model runtimes and incompatible analysis backends remain separate from the lightweight repository foundation.

## Potbot infrastructure that stays in Potbot

Potbot's sandbox, host-custody controls, WSL workspace and Xpra environment remain mandatory where Potbot requires them. They are not required or copied into this standalone TuneMoves skeleton. The same applies to Potbot's VM image migration, firewall/UAC repair scripts, coding-agent runtime, PostgreSQL/vector store and Syn transport implementation.

This distinction does not relax Potbot's rules. It preserves the scope of reusable engineering fixes without importing an unrelated application architecture.

## Licence and validation limits

TuneMoves follows the GPL-3.0-only convention used by RasterMoves and VibeFlow for its own code and the adapted VibeFlow framework. Other DanceFlow components have their own licences; the provenance JSON records the observed declarations without inventing missing dependency terms. Model weights, plugins and generated assets are separately governed.

Portable checks can verify project persistence, MIDI files, schemas, storage behavior and packaging. They cannot establish native Windows driver behavior, hardware MIDI timing, third-party plugin compatibility or visible desktop notification delivery. Record those checks as pending until run in the corresponding environment.
