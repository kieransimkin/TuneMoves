# Recover unsaved project edits

TuneMoves checkpoints unsaved desktop edits locally in the background.
The timer checks for changes about every 750 ms and coalesces rapid edits.
An unexpected exit can still lose edits made after the last completed
checkpoint. The normal project file is never overwritten by recovery.

After reopening TuneMoves, use **File > Recover unsaved project**, select a
checkpoint, and click **Open recovered copy**. This opens an unsaved copy
rather than silently choosing a newer version. Use **Save As** and choose a
new file. The original saved project stays intact. You can explicitly discard
a previous checkpoint in the dialog when you no longer need it.

The current session's checkpoint is retired after a successful save or
after you confirm discard and actually leave that project. Canceling the
open/save dialog does not discard unsaved recovery data. Restoring a copy
keeps the old checkpoint until you explicitly discard it.

Recovery stores the score and references to existing audio, SoundFonts and
plug-ins, not new copies of those files or the Undo stack. Use a portable
bundle to move media with the project. An open audio recording or render
is not stored before it is committed to the score. Nothing is uploaded.

The recovery store holds up to 16 checkpoints and roughly 128 MiB of private
local data. It does not silently prune previous work when full. A damaged
checkpoint is reported in the list and left untouched. Recovery is separate
from a normal save and does not replace backups. Set
`TUNEMOVES_RECOVERY_DIR` to an existing writable drive location if you want
the dedicated recovery folder elsewhere.

## CLI

```sh
tunemoves recovery-list
tunemoves recovery-restore SESSION_ID --output recovered-song.tunemoves.json
```

Use a checkpoint session ID from the list and a new output filename. This
does not remove the checkpoint or replace the original.
