# Portable project bundles

Use **File > Pack project bundle** to collect the current score, all PCM
assets registered in the score (including unused ones), and its dry instrument freeze WAVs in a single ZIP. The bundle
is a new file; source audio and the open project are not overwritten. The ZIP
stores audio byte-for-byte and keeps only one copy of identical media. Save
the ZIP as created; re-compressing or editing it with another ZIP program is
not supported.

Choose **Include SoundFonts** only for banks you are allowed to copy. They
are excluded by default. VST3 binaries, user sample libraries, model weights
and render caches are never included. Instrument assignments, plugin state
and content identity remain in the score. Relink excluded banks or matching
VST3 installations at the destination. A valid frozen instrument can render
using its included dry print before the original plugin is installed. An
already-stale freeze is not silently repaired.

Use **File > Restore project bundle** to verify the ZIP, pick a parent, and
create a new project folder. TuneMoves checks member names, sizes, content
fingerprints and project references, then validates restored media before
publishing the project file. No plugin is loaded during packaging or restore.
The ordinary `project.tunemoves.json` and its `media` folder belong together.
If moving the restored project again, pack another bundle or restore the
original ZIP at the new location so the paths are rebound.

Pack and restore run in the background and can be stopped with **File > Cancel
bundle job**. A stop during final folder publication can leave verified media
in the new folder without a project file; restore again to a different folder.
Restoring never replaces unsaved edits in the current desktop project.

## CLI

```sh
tunemoves bundle-pack song.tunemoves.json song.zip
tunemoves bundle-verify song.zip
tunemoves bundle-restore song.zip restored-song
```

Use `bundle-pack --soundfonts` to opt in to copying assigned banks. The
verify command checks the manifest, score references and stored bytes without
extracting media. Restore additionally checks the PCM and bundled SoundFont
formats. ZIP checksums are integrity checks, not authentication. Bundle
contents still include the score, metadata and any embedded original MIDI,
so inspect them before sharing. TuneMoves does not upload the bundle.
