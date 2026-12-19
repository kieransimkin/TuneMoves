# Music and Audio Synthesis Models

## Research snapshot: 19 December 2026

Prepared for Kieran Simkin. Local suitability assumes Dragon has an NVIDIA RTX 4060 Ti with 8GB VRAM and 32GB system RAM, running Windows with WSL available.

This report compares current hosted platforms and downloadable weights. It is based on official documentation, model cards, repositories, licence texts and published evaluations. No generation or listening comparison was performed, and no model was installed or benchmarked on Dragon. Hardware recommendations are assessments of the available evidence.

The companion `Music-Audio-Architectures-Papers-and-Patents-2026-12-19.md` follows the scientific and patent evidence into the actual generation layers, including December 2026 papers and their release status. The additional citation tracing added StepAudio 3 Music and LiveAudio to this survey.

## Recommended shortlist

| Requirement | First candidates to evaluate | Reason for this recommendation |
|---|---|---|
| Complete vocal songs with a production interface | Suno v6.1; Mureka V9.6 where available; ACE Music v1 | Strong current hosted contenders, with different editing and export workflows |
| Rework an existing musical idea through conversation | Lyria 4; Suno; ACE Music v1.1 Preview | Section edits, reference audio or score guidance |
| Complete songs locally on Dragon | ACE Music v1 Flash; ACE-Step 1.5 standard 2B | Explicit low-memory deployment paths |
| Local instrumental music and samples | Stable Audio 3 Medium; Small Music | Downloadable models designed for musical audio rather than intelligible sung lyrics |
| Local sound effects | Stable Audio 3 Small SFX | Lightweight specialist with a documented consumer-hardware path |
| Sound synchronized to an existing video | LiveAudio for streaming research; MMAudio and Sony Woosh VFlow for other video workflows | Video-conditioned audio; restrictive public-weight licences matter |
| Exact notes and lyrics for a singer | Synthesizer V Studio 2 Pro; DiffSinger with OpenUtau | Note, phoneme and expression editing |
| Spoken audio | Eleven v4 hosted; Qwen3-TTS locally | Purpose-built speech synthesis and voice control |

These are recommendations by task, not a claim that one model wins every quality comparison. Supporting sources and qualifications follow.

## 1. What “state of the art” currently means

The live Artificial Analysis vocal benchmark placed Mureka V9.6 at 1166±18 Elo, ACE Music v1 at 1155±16, and Suno v6 at 1148±15. Their reported 95% intervals overlap. Its instrumental board placed Suno v6 and Mureka V9.6 almost level at 1145±19 and 1144±21. This is stronger evidence than a vendor saying its own model is best, but remains a preference test on that benchmark's prompts.

Sources: [AA vocal leaderboard](https://artificialanalysis.ai/music/leaderboard/vocals), [AA instrumental leaderboard](https://artificialanalysis.ai/music/leaderboard/instrumental).

The boards inspected did not include Suno v6.1 or Lyria 4, released on 14 and 15 December respectively. Nor does a hosted ACE Music v1 result establish the quality of local Flash or v1.1 Preview.

Open-model comparisons need similar care. ACE's published results distinguish YuE2's current and legacy audio decoders; that change alone alters the apparent ordering on SongBench. Some results select the best of multiple generations, and an automatic music score is not the same measurement as a blinded listener preference. Treat claims that an open model “beats Suno” as hypotheses to test on your own material.

Source: [ACE Flash evaluation methodology and results](https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/RESULTS.md).

For your work, I would weight lyric retention, British pronunciation, rap timing, bass clarity, arrangement continuity and successful local edits more heavily than a small aggregate-score advantage.

## 2. Hosted frontier platforms

### Suno v6.1 and v6.1-wild

Suno released both on 14 December. Its stated improvements include clearer pronunciation, cleaner instrumental sound, less stem leakage, better consistency through longer songs, stronger MIDI adherence and better bracketed production cues. The wild variant increases variation between takes. These are provider claims, not findings from a listening test for this report.

Source: [v6.1 release](https://suno.com/blog/v6-1-and-v6-1-wild-crisper-vocals-more-control-and-bigger-exploration).

The v6 family allows up to eight minutes in one generation. The wider application accepts lyrics, text, uploaded audio and visual references, and provides covers, extension and section edits. This makes Suno a useful baseline for the performance-directed lyrics you already write.

Sources: [duration](https://help.suno.com/en/articles/13924929), [v6 capabilities](https://help.suno.com/en/articles/13924481).

Custom Models adapt the hosted system to a user's catalogue; the product page specifies at least six tracks. They are not downloadable model checkpoints. An official MCP now supports account-connected creation, uploads and remix operations. That establishes supported agent integration, rather than a general public REST API for arbitrary commercial services.

Sources: [Custom Models](https://suno.com/custom-models), [official MCP](https://suno.com/mcp).

Current monthly list prices are $10 Pro, $30 Premier and $120 Platinum; annual billing discounts those amounts. The plans list 20, 60 and 120 song downloads per month respectively. Free has no downloads or commercial rights. Paid plans include commercial-use rights; Studio is on Premier/Platinum. Taxes are additional. Download quotas are separate from generation credits.

Source: [current pricing](https://suno.com/pricing).

Bridge beta generates parts in a DAW session, but currently requires macOS, Ableton Live 12 and Premier. It is not presently the native Windows route for Dragon.

Source: [Bridge requirements](https://suno.com/bridge).

### Mureka V9.6, with a rollout/documentation caveat

The official API platform advertises V9.6 and it appears in the independent leaderboard. However, the consumer subscription page, detailed endpoint schema and changelog still describe V9.5 extensively. Verify the model exposed to an account rather than assuming universal rollout.

Sources: [API platform](https://platform.mureka.ai/), [consumer plans](https://www.mureka.ai/subscribe).

The documented workflow includes text and lyrics, reference tracks, vocal identity and melody references, editing, remixing, extension and stems. MIDI can be supplied through the melody upload workflow. V9.5 duration control covers 2–5 minutes, but is incompatible with some reference combinations. Its remix endpoint accepts recordings up to eight minutes. These limits should not automatically be attributed to V9.6.

Sources: [song endpoint](https://platform.mureka.ai/docs/api/operations/post-v1-song-generate.html), [changelog](https://platform.mureka.ai/docs/en/changelog.html).

Mureka is a particularly relevant alternative to audition if export volume matters: its paid consumer offering advertises unlimited downloads, with the fuller WAV/MIDI/stem workflow on Premier. A trial should compare how well it retains your melody and handles UK rap delivery.

### ACE Music v1 and v1.1 Preview

Hosted v1 takes a musical description and optional lyrics; its API supports 30–360-second targets and MP3, with WAV/FLAC options. v1.1 Preview adds melody-and-chord guidance in ABC notation, a text representation of a score. The API does not accept MIDI files directly, even though the website has MIDI/keyboard/humming workflows.

Sources: [v1 API](https://acemusic.ai/api-docs/models/acemusic-v1/), [v1.1 Preview API](https://acemusic.ai/api-docs/models/acemusic-v1-1/).

The provider explicitly describes score input as guidance, not a guarantee of exact notes. API generation costs are $0.12 per song for v1 and $0.15 for v1.1 Preview; API balance is separate from website subscriptions. Lyric timestamps and score transcription make this family relevant to Stemlab and DanceRudiments.

Source: [API pricing](https://acemusic.ai/api-docs/pricing/).

### Google Lyria 4

Lyria 4 launched on 15 December. Its notable direction is iterative production: a timestamped song plan, generation around recordings, section replacement, lyric revision and instrument-layer changes. Flow Music provides the broader studio interface; individual features differ by product.

Source: [Lyria 4 announcement](https://blog.google/innovation-and-ai/models-and-research/google-deepmind/lyria-4/).

The Gemini API documents 48kHz stereo MP3/WAV, approximately 45 seconds–5 minutes, and $0.10 for each generation or edit request. Current API audio references are instrumental only. Lyria 3.5 remains relevant for text/image prompting; Lyria 4's documented API inputs are text and audio.

Lyria RealTime and the Live Music API were retired on 15 December. Old tutorials describing them as current real-time options are no longer reliable.

Source: [current music API documentation](https://ai.google.dev/gemini-api/docs/music-generation).

### Eleven Music v2.5

Eleven's current model is music_v2_5. Its API accepts a simple prompt or a structured composition plan, with durations of three seconds–ten minutes and controls for sections and instrumentals.

Source: [compose endpoint](https://elevenlabs.io/docs/api-reference/music/compose).

Short audio references guide production, mood and instrumentation. The documentation explicitly distinguishes this from faithful remixing or melody preservation. Hosted custom finetunes and MCP/API access are available.

Source: [music capabilities](https://elevenlabs.io/docs/overview/capabilities/music).

The plan rights matter for releasing songs: streaming distribution starts at Creator, while higher-quality WAV access starts at Pro. Free downloads are prohibited. Film/TV/radio, some games and music-library distribution have additional restrictions or enterprise requirements. An arbitrary paid tier is therefore not automatically sufficient for every music-release workflow.

Source: [music terms, updated 9 October 2026](https://elevenlabs.io/music-terms).

### StepAudio 3 Music

The September technical report describes ABC arrangement planning, an autoregressive music-token generator and a flow-based acoustic renderer. The current official API supports text, lyrics, dry vocals and reference recordings through the production model ID `stepaudio-3-music`. It is a hosted alternative with unusually detailed scientific documentation; no official public weights were located. External ABC input is still marked coming soon, despite the internal planning representation. The preview model ID retires on 31 December 2026.

Sources: [technical report](https://arxiv.org/abs/2609.16034), [current API guide](https://platform.stepfun.ai/docs/en/guides/models/stepaudio-3-music).

### Other hosted options and restrictions

| Platform | Current role | Material qualification |
|---|---|---|
| Stable Audio 3 Large | Instrumental composition, audio transformation, inpainting and sound design | Hosted web/API and enterprise deployment; no public downloadable weights or intelligible sung lyrics |
| MiniMax Music 3 | Full songs; also downloadable | Music/Lyrics API closed to new paying users since 20 August; existing customers continue |
| Udio | Experimentation and listening | Official help still says audio/video/stem downloads are disabled; no public API |

Sources: [Stable Audio capabilities](https://stability.ai/explainers/make-music-online-with-ai-stable-audio-in-browser), [MiniMax API notice](https://platform.minimax.io/docs/api-reference/music-generation), [Udio downloads](https://help.udio.com/en/articles/12683565-changes-associated-with-the-universal-music-group-umg-partnership), [Udio API](https://help.udio.com/en/articles/10756277-udio-public-api).

## 3. Downloadable music models

The links below lead to official model cards or repositories with their checkpoint downloads.

| Model | Main purpose and conditioning | Output/capability | Assessment |
|---|---|---|---|
| [ACE Music v1 Flash](https://huggingface.co/ACE-Music/ACE-Music-V1-Flash) | Text, optional lyrics, editable ABC melody/chord plan, audio covers | Up to ten minutes; 48kHz stereo; desktop, CLI and HTTP service | First local full-song candidate |
| [ACE-Step 1.5](https://huggingface.co/ACE-Music/Ace-Step1.5) | Lyrics, style text, audio references, BPM/key/metre, repainting | Up to ten minutes; covers and audio editing; LoRA workflow | First local editing/customisation candidate |
| [Stable Audio 3 Small Music](https://huggingface.co/stabilityai/stable-audio-3-small-music) | Text; musical audio generation | Up to two minutes; 433M diffusion model | Light instrumental starting point |
| [Stable Audio 3 Medium](https://huggingface.co/stabilityai/stable-audio-3-medium) | Text/audio; inpainting and continuation | Up to 6m20s; 1.4B; music and SFX | Better instrumental/audio option |
| [YuE2](https://github.com/multimodal-art-projection/YuE) | Lyrics/style and an explicit editable symbolic plan; covers | 48kHz stereo; melody/harmony planning and agent editing | Especially interesting for compositional control |
| [MiniMax Music 3](https://huggingface.co/MiniMaxAI/MiniMax-Music3) | Lyrics and structured descriptions | Up to five minutes; multi-stage song generation | Strong alternative, heavier pipeline |
| [HeartMuLa](https://github.com/HeartMuLa/heartlib) | Lyrics and style tags | Released 3B model; four-minute default maximum | Useful permissive alternative |
| [DiffRhythm2](https://github.com/ASLP-lab/DiffRhythm2) | Lyrics and reference audio | Block-flow full-song generation, up to 210 seconds | Secondary experiment |
| [SongGeneration / LeVo2](https://github.com/levo-demo/LeVo) | Lyrics, descriptions, reference recordings | Mix, vocal and accompaniment modes; up to 4m30s in V2 | Research rather than release-production shortlist |
| [MuLaCover](https://github.com/HeartMuLa/MuLaCover) | Reference audio or melody/chord MIDI, lyrics and style | Controlled covers/remixes | Attractive control, restrictive weight/output licence |

### Which variants actually fit Dragon?

| Model | Published evidence | Dragon recommendation |
|---|---|---|
| ACE Flash | 8GB staged mode uses one worker at a time, around 4.2GiB; measured through an emulated configuration on RTX 3080 | Good first trial; do not extrapolate RTX 5090 speed |
| ACE-Step standard 2B | Official 6–8GB tier: small 0.6B planner, PyTorch, INT8 and CPU offload | Good first trial, batch one |
| ACE-Step XL 4B | At least 12GB with offload, 20GB recommended | Exclude from initial 8GB install |
| Stable Audio 3 Small | Published peak allocation about 1.69–2.40GB | Most comfortable audio candidate |
| Stable Audio 3 Medium | About 5.07–6.52GB; chunked decoding reduces memory | Credible 8GB candidate with GPU headroom |
| YuE2 | Baseline 24GB; experimental Windows 8GB report completed two songs with low-memory settings | Later experiment; limited validation |
| MiniMax Music 3 | Around 23GB normally; documented layer-streaming path fits 8GB | Later experiment; speed and 32GB RAM headroom need measurement |
| HeartMuLa 3B | Lazy loading documented; no reliable complete 8GB baseline established here | Experimental |
| LeVo2 Medium | 12GB without reference audio, 18GB with reference | Not a good first Dragon target |

Sources: [Flash installation](https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/INSTALL.md), [ACE-Step GPU tiers](https://github.com/ACE-Music/ACE-Step-1.5/blob/main/docs/en/GPU_COMPATIBILITY.md), [Stable Audio performance](https://github.com/Stability-AI/stable-audio-3), [YuE2 validation scope](https://github.com/multimodal-art-projection/YuE/blob/main/docs/hardware.md), [MiniMax Diffusers memory guide](https://huggingface.co/docs/diffusers/v0.41.0/api/pipelines/minimax_music3), [HeartMuLa](https://github.com/HeartMuLa/heartlib), [LeVo2 requirements](https://github.com/levo-demo/LeVo).

Stable Audio memory figures are allocated-memory measurements on H200, not 4060 Ti timing or guaranteed total system usage. Use WSL/Linux for implementations dependent on CUDA extensions such as FlashAttention. ACE Flash and ACE-Step explicitly provide Windows options. Docker is not required for these candidate workflows.

HeartMuLa's comparison to Suno refers to an internal 7B model. The public recommendation is its released 3B checkpoint; the repository still lists the 7B release as pending. Do not transfer the internal-model claim to the download.

MiniMax's sample rates also need care: the native vocoder is 44.1kHz stereo, while the reference server resamples to 32kHz. An exported file's sample rate does not, by itself, demonstrate greater sonic quality.

Source: [MiniMax pipeline documentation](https://huggingface.co/docs/diffusers/v0.41.0/api/pipelines/minimax_music3).

## 4. Weight licences and commercial deployment

“Open weights” means the checkpoint can be obtained. It does not imply unrestricted commercial use, open training data, or the right to operate a generation service. Inspect code, weights and output terms separately.

| Model | Relevant terms | Consequence |
|---|---|---|
| ACE-Step 1.5 | Official weights tagged MIT; repository MIT | Most straightforward permissive option in the primary shortlist |
| ACE Flash | Apache code; custom weights, $500k revenue threshold | A service primarily generating music/audio requires separate permission regardless of revenue; incidental use in an assistant/game/video editor is excepted |
| Stable Audio 3 | Community licence, commercial registration and $1M revenue threshold; Gemma component terms | Suitable for qualifying creators/businesses under those conditions |
| YuE2 | Apache code; CC-BY-NC weights with explicit individual-creator permission | Individuals may monetise generated songs; company model use is a separate question |
| MiniMax Music 3 | Custom licence; commercial UI attribution, separate permission above $20M revenue from covered products/services | Commercially usable subject to actual terms; not plain Apache/MIT |
| HeartMuLa / DiffRhythm2 | Apache-2.0 releases | Permissive alternatives |
| MuLaCover | Apache code; weights AND outputs restricted to noncommercial use without written permission | Do not assume HeartMuLa's permissive terms carry over |
| SongGeneration / LeVo2 | Academic/research/education; commercial and production use excluded | Not a default for commercial releases |
| MusicGen / JASCO / MAGNeT | MIT code, noncommercial model weights | Useful research tools, weaker fit for a commercial production backend |

Sources: [ACE-Step weights](https://huggingface.co/ACE-Music/Ace-Step1.5), [Flash actual licence](https://huggingface.co/ACE-Music/ACE-Music-V1-Flash/blob/main/LICENSE), [Stable Audio actual licence](https://huggingface.co/stabilityai/stable-audio-3-small-sfx/blob/main/LICENSE.md), [YuE2 model licence](https://github.com/multimodal-art-projection/YuE/blob/main/MODEL_LICENSE), [MiniMax licence](https://huggingface.co/MiniMaxAI/MiniMax-Music3/blob/main/LICENSE), [MuLaCover licence map](https://github.com/HeartMuLa/MuLaCover/blob/main/LICENSING.md), [LeVo licence](https://github.com/levo-demo/LeVo/blob/main/LICENSE), [MusicGen model card](https://github.com/facebookresearch/audiocraft/blob/main/model_cards/MUSICGEN_MODEL_CARD.md), [AudioCraft](https://github.com/facebookresearch/audiocraft).

For your possible provider/inference work, Flash's service restriction is particularly consequential. Selling finished tracks created under your direction and offering automated prompt-to-song access are different activities in its licence.

## 5. Sound effects, video-to-audio and speech

| Model | Inputs and purpose | Availability and qualification |
|---|---|---|
| [Stable Audio 3 Small SFX](https://huggingface.co/stabilityai/stable-audio-3-small-sfx) | Text; effects, ambience and textures, up to two minutes | Downloadable; good Dragon candidate; Community/Gemma terms |
| [ElevenLabs SFX v3](https://elevenlabs.io/docs/overview/capabilities/sound-effects) | Text including event sequences; up to 30 seconds | Hosted API; use the explicit v3 model ID |
| [MMAudio](https://github.com/hkchengrex/MMAudio) | Video and/or text; synchronized Foley | Around 6GB in documented 16-bit setup; MIT code but CC-BY-NC checkpoints |
| [LiveAudio](https://github.com/streamaudio/LiveAudio) | Streaming text/video-to-audio; November 2026 release | 48kHz stereo, 100ms blocks; approximately 6GB reported on A100; [downloadable CC-BY-NC weights](https://huggingface.co/YuXuAN0622/LiveAudio); Dragon real-time speed unverified |
| [Sony Woosh](https://github.com/SonyResearch/Woosh) | Text-to-audio and video-to-audio; distilled variants | Public weights downloadable and noncommercial; no verified Dragon requirement |
| [TangoFlux](https://github.com/declare-lab/TangoFlux) | Text-to-audio research | Current README restricts research/noncommercial use; do not infer permission from a dependency's licence |
| [Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS) | Spoken text; voice references or descriptive voice design | Apache 0.6B/1.7B checkpoints; 0.6B is the first Dragon trial |
| [Eleven v4](https://elevenlabs.io/docs/overview/capabilities/text-to-speech/eleven-v4) | Expressive speech, delivery instructions and voice cloning | Hosted speech option rather than a dedicated song composer |

Eleven's SFX v3 release says seamless looping is currently a v2 feature. Since v2 is scheduled for removal in March 2027, treat looping support as an integration detail to check, not an assumed v3 capability.

Source: [SFX v3 release](https://elevenlabs.io/blog/sfx-v3-for-developers).

MMAudio is relevant to FrameRudiments if you want effects synchronized to an existing render. A model creating general background music and one aligning a footstep or collision to a video solve different problems. Sony's public Woosh weights should also not inherit claims about its separate private studio-library model.

Source: [Sony Woosh research announcement](https://ai.sony/archive/introducing-woosh-sony-ais-sound-effect-foundation-model).

NVIDIA Fugatto is an interesting demonstration of text/audio-driven transformations and unusual sound combinations. This research did not verify an official downloadable checkpoint or public production API, so it is not in the install shortlist.

Source: [Fugatto project](https://fugatto.github.io/).

## 6. Exact musical control and “other prompts”

A natural-language request for a tempo, chord sequence or melody is usually a preference, not a constraint with a musical correctness guarantee. Decide what must remain exact before choosing the system.

| Control signal | Useful options | What still needs checking |
|---|---|---|
| Lyrics and arrangement directions | Suno, ACE, Mureka, Eleven Music, MiniMax | Missing/repeated words, syllable timing, unwanted section changes |
| Recording or hummed idea | Suno, Lyria product-dependent features, ACE cover/score workflows, MuLaCover | Whether the model preserves melody or merely borrows style |
| Explicit melody/chords | YuE2, Flash, ACE v1.1 ABC, MuLaCover MIDI, JASCO | Symbolic guidance can still be reinterpreted |
| A local edit | Suno, Lyria, ACE-Step repainting, Stable Audio inpainting | Audio outside the selected region and seam quality |
| Video | LiveAudio, MMAudio, Woosh; hosted multimodal product workflows | Timing, event identity and ambience continuity |
| Exact singer notes and phonemes | Synthesizer V; DiffSinger/OpenUtau | Voicebank suitability and licence |

For exact vocal composition, [Synthesizer V Studio 2 Pro](https://dreamtonics.com/synthesizerv/) is proprietary but runs locally and offers note-level control. Version 2.3.0 was released in November, adding phoneme and language capabilities. [OpenUtau](https://github.com/openutau/OpenUtau) with [DiffSinger](https://github.com/openvpi/DiffSinger) provides a downloadable singing-synthesis route. The editor/framework licences do not replace individual voicebank licences.

Sources: [Synthesizer V update](https://dreamtonics.com/synthesizer-v-studio-2-pro-2-3-0-update-and-improvements/), [score import](https://sv2.docs.dreamtonics.com/en/project), [OpenUtau DiffSinger support](https://github.com/openutau/OpenUtau/wiki/DiffSinger-support).

Older [MusicGen](https://github.com/facebookresearch/audiocraft/blob/main/model_cards/MUSICGEN_MODEL_CARD.md) remains a useful instrumental/melody baseline but explicitly does not produce realistic vocals. [JASCO](https://github.com/facebookresearch/audiocraft/blob/main/docs/JASCO.md) is relevant for short clips conditioned on timed chords, drums and melody. Neither is my first general-purpose full-song recommendation now.

## 7. Training your own sound

ACE-Step has an established LoRA workflow. Its detailed training tutorial specifies 16GB minimum and recommends 20GB or more, despite lighter examples elsewhere. Do not equate 8GB inference with comfortable 8GB training.

Source: [ACE-Step training tutorial](https://github.com/ACE-Music/ACE-Step-1.5/blob/main/docs/en/LoRA_Training_Tutorial.md).

Stable Audio 3 supports local LoRA training for Small and Medium, with adjustable and stackable adapters. Its guide suggests around 20–50 captioned clips as a starting point. The memory documentation contains conflicting examples, so a short-clip training trial should precede a promise that a particular configuration trains reliably on Dragon.

Source: [Stable Audio LoRA workflow](https://github.com/Stability-AI/stable-audio-3/blob/main/docs/workflows/lora.md).

Hosted Suno Custom Models, Eleven Music Finetunes and Stable Audio Signature Models offer personalisation without local training. They do not provide portable weights interchangeable with local LoRAs. Likewise, an adapter trained for one open model is not automatically compatible with another architecture or checkpoint.

Sources: [Suno custom models](https://suno.com/custom-models), [Eleven finetunes](https://elevenlabs.io/docs/overview/capabilities/music), [Stable Audio Signature Models](https://stability.ai/news-updates/introducing-stable-audio-signature-models).

For your catalogue, build separate experiments around your UK rap/bassline sound and your liquid-DnB/female-chorus sound. Keep source recordings, lyrics, captions and training settings together. First test whether reference audio alone provides the consistency you want; that determines whether training is worth the effort.

## 8. Suggested evaluation and integration plan

Start with Flash, standard ACE-Step and Stable Audio 3 Small/Medium, then add YuE2 or MiniMax if their particular control or sound justifies the extra complexity.

Use the same original test material across platforms:

1. A 90-second grime/industrial verse with dense consonants and a female hook.
2. A three-minute UK garage song with repeated choruses, a bridge and a deliberate ending.
3. A liquid-DnB instrumental requiring bass clarity and stable drums.
4. One of your guitar or vocal recordings as the reference.
5. A request to repair one line or eight bars while preserving the rest.
6. Short impacts, ambience and transition effects for video work.

Generate several takes per task, loudness-match the listening copies, and record all failures as well as the best result. Measure time to first sound, total render time, peak GPU/RAM use, lyric errors, edit spillover and the number of attempts needed for usable output. Keep an untouched export as well as the listening copy.

For any future FlowProviders integration, advertise capabilities separately: lyrics-to-song, text-to-instrumental, text-to-SFX, video-to-audio, speech, audio transformation, continuation, inpainting and adapter support. Store model/checkpoint version, adapter identity and strength, seed, duration, output format and licence alongside each job. Streaming audio playback is a separate capability from real-time interactive musical control.

The first practical decision is a matched comparison between Suno v6.1, one of the leading hosted alternatives, and Flash/ACE-Step on your own lyrics. Stable Audio should be evaluated alongside them for samples and instrumentals, because its purpose is materially different.
