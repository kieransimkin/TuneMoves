# Spatial audio and Dolby Atmos development path

This increment adds a **native offline spatial PCM renderer** and experimental
object-based ADM interchange, not a certified Dolby Atmos implementation. No
Dolby code, licensed encoder, renderer, proprietary metadata or branding claim
is bundled. No hosted service is used.

## Author positions

In the desktop app, choose **Audio → Track spatial position** and select a
track. Drag the orange point around the top-down panner or type the azimuth;
set elevation, stereo spread and gain alongside it. The blue points represent
the two stereo channel positions. Add, move or remove motion keyframes by MIDI
tick; the first keyframe stays at zero. **OK** applies one undoable edit;
**Cancel** leaves the project unchanged. Save the project to retain your edits. Scrub **Motion preview** to check the
interpolated direction using the project tempo map without altering a keyframe.
Click a keyframe to return to editing.

Use **Audio → Render spatial stereo preview** to audition horizontal panning.
It uses the normal render/cancellation path and does not use HRTFs. **Audio →
Export spatial WAV** renders 5.1, 7.1, 7.1.4 or Ambisonics to disk, without
replacing your current stereo audition. ADM options remain CLI-only.

Use `tunemoves show` to obtain track UUIDs. Apply a `set_spatial` command with
`edit`, using the same revision guard and undoable session API as musical edits.
For example, save the following as `spatial.json`, replacing the UUID:

```json
{
  "type": "set_spatial",
  "track_id": "00000000-0000-0000-0000-000000000000",
  "spatial": {
    "binaural_mode": "mid",
    "keyframes": [
      {"tick": 0, "azimuth": -30, "elevation": 0, "spread": 60, "gain_db": 0},
      {"tick": 1920, "azimuth": 90, "elevation": 45, "spread": 20, "gain_db": -3}
    ]
  }
}
```

```sh
tunemoves edit song.json --commands spatial.json -o spatial-song.json
tunemoves render spatial-song.json surround.wav --spatial 7.1.4 --master-gain-db -6
tunemoves render spatial-song.json ambix.wav --spatial ambix --master-gain-db -6
tunemoves render spatial-song.json objects.wav --spatial adm --master-gain-db -6
tunemoves render spatial-song.json cartesian-candidate.wav --spatial adm-cartesian --master-gain-db -6
```

The first keyframe must be at tick zero and all subsequent ticks strictly
increase. Azimuth is in degrees, front=0, right=90, rear=±180. Elevation ranges
from -90 to +90. Spread is the angular separation of the two source channels.
Gain interpolates in dB. Positions are linearly interpolated in output sample
time between tempo-mapped keyframes, using the shortest azimuth path; a 180-degree
tie moves in the negative direction. The last position holds through tails.

The stereo source channels each become a point object with a conservative
-3.01 dB level per object. This deliberately provides headroom when summing
correlated channels; the result is not necessarily loudness-matched to stereo.
Original stereo rendering (`render` without `--spatial`) is unchanged. Existing
mixer mute/solo/gain, source verification, instrument caches, cancellation,
atomic publication and hashed receipts are retained. Audio and instruments are
spatialized before their final mix, rather than upmixing the stereo master.

## Outputs

| Option | Result |
| --- | --- |
| `spatial-stereo` | Equal-power horizontal preview; not binaural/HRTF. |
| `5.1` / `7.1` | Channel-masked 24-bit speaker WAV. |
| `7.1.4` | Twelve-channel 24-bit WAVEFORMATEXTENSIBLE; FL FR FC LFE BL BR SL SR TFL TFR TBL TBR. |
| `ambix` | Four-channel ACN/SN3D first-order Ambisonic PCM, W Y Z X. |
| `adm` | General polar-coordinate object ADM in BW64, with AXML/CHNA and 24-bit/48 kHz independent object channels. |
| `adm-cartesian` | Experimental Cartesian object ADM in RIFF/BWF or RF64, intended for Dolby-profile interoperability testing. Not a Dolby Atmos master. |

The native speaker preview uses adjacent-speaker equal-power angular panning,
with elevation blending between the ear-level ring and the height ring. It is
not the ITU reference renderer; elevation is clamped to the available height
layer (negative elevation maps to the ear-level ring); LFE is intentionally
silent, with no automatic bass management. Ambisonics retains full directional
coordinates. The source engine currently produces PCM16 or PCM16-derived
samples; the 24-bit export does not restore lost source precision. Final output
is quantized once, and the receipt reports clipped samples; no dither or true
peak/loudness certification is implemented. For ADM, position changes are
sampled at up to 20 ms during motion. Audio is kept separate and spatial gain
is baked into each object channel. ADM is limited to 128 mono object channels;
the Cartesian candidate reserves the first ten conventional bed object IDs
and supports up to 118 object channels. Both modes use 48 kHz.

`binaural_mode` is persistent authoring intent (off/near/mid/far) in the
project and receipt, **not** a Dolby binaural metadata implementation. No
physical device routing, HRTF rendering, live head tracking, native Atmos SDK
or 7.1.2 ADM bed authoring is implemented yet. The shared timeline snapshot
exposes the authored positions; keyframe editing on the timeline itself remains
future work.

## Dolby interoperability gates

Dolby's published ADM profile specifies a restricted ADM representation and
additional Dolby metadata. The Cartesian candidate implements only a subset
of the container, ID, coordinate and PCM rules; it deliberately omits the
Dolby metadata chunk rather than fabricate encoder settings. Do not deliver
it to a distributor as Atmos. Verify import through an independently licensed
Dolby Atmos creation workflow, author beds and objects and binaural metadata,
run renderer/loudness/true-peak QC and generate the validated deliverable using
supported tools. Dolby Digital Plus/JOC, TrueHD Atmos and Dolby AC-4 encoding
are separate licensed capabilities. No command-line encoder interface is
invented here.

Next: qualify general ADM with the EBU reference renderer; qualify the
Cartesian candidate in Dolby tools; implement a proper bed and object model,
profile-validated metadata and optional licensed local host adapter; add
shared-timeline automation lanes, HRTF monitoring and live spatial
output. Keep spatial generation local; any hosted operation uses FlowProviders.

References:
- [Dolby Atmos ADM Profile specification](https://professionalsupport.dolby.com/s/article/Dolby-Atmos-ADM-Profile-specification)
- [Dolby Atmos Renderer](https://professional.dolby.com/product/dolby-atmos-content-creation/dolby-atmos-renderer/)
- [Dolby Atmos conversion tools](https://professionalsupport.dolby.com/s/dolby-atmos-tools)
- [EBU ADM and BW64](https://adm.ebu.io/guidelines/reference/excursions/bw64_and_adm.html)
- [EBU ADM Renderer](https://ear.readthedocs.io/en/latest/)
