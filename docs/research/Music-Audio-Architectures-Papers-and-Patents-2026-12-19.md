# Music Synthesis: Architectures, Scientific Papers and Patents

## Research snapshot: 19 December 2026

Prepared for Kieran Simkin. This is the technical companion to `Music-and-Audio-Models-Research-2026-12-19.md`, which covers hosted platforms, downloads, licences and Dragon's RTX 4060 Ti 8GB/32GB RAM configuration.

The investigation followed references in current technical reports, searched for subsequent work, inspected scientific archives and conference records, and compared descriptions with official code and model cards. Patent searches covered Google/DeepMind, Stability AI, Suno, Udio/Uncharted Labs, ElevenLabs and Kunlun/Mureka. No listening experiment, local installation or hardware benchmark was performed.

## Main findings

The most useful distinction is between **musical planning**, **compressed audio representation**, **acoustic generation** and **waveform reconstruction**. These functions can be separate models or share a backbone. A product may add prompt expansion, editing, transcription, stem separation and mastering around them. None of those functions automatically establishes the implementation of the core generator.

Recent work is moving in several directions at once: explicit melody and arrangement plans; combined autoregressive and flow models; tokenizers designed for generation as well as compression; renderers trained to tolerate imperfect upstream predictions; and precise temporal conditioning for singing and video. December research adds MiguMusic, Mureka-Synth, SkyAudio-V1 and MuseCodec/MuseGen. Some are research disclosures without verified downloadable weights.

For inspecting an actual local system, the strongest starting points are **ACE-Step 1.5**, **ACE Music V1 Flash**, **YuE2** and **Stable Audio 3**. The last three letters in “SOTA” should not obscure the task being measured: full-song preference, pronunciation, acoustic reconstruction, controllable covers and streaming sound effects are different problems.

## 1. What happens between a prompt and a waveform?

### 1.1 Conditioning: represent the request

A description such as “dark UK garage, conversational male verse, female chorus, distorted sub-bass” is converted into numerical features. A text encoder supplies representations that an audio model can attend to. A separate language model may expand the request into a more structured description. These are distinct operations: embedding a sentence does not itself compose notes.

Lyrics usually receive a distinct input path because they specify words to perform. Audio references can supply melody, timbre, style, speaker identity or a prefix to continue. The meaning of a reference depends on the architecture. Video models may use one encoder for scene meaning and another for precise timing. MIDI/ABC supplies symbolic events; an image can first be translated into a musical description.

Examples: [Eleven composition plans](https://elevenlabs.io/docs/eleven-api/guides/how-to/music/composition-plans), [MMAudio](https://arxiv.org/html/2412.15322v2), [JASCO](https://arxiv.org/abs/2406.10970), and [Google's image-to-music patent](https://patents.google.com/patent/US20250349276A1/en).

### 1.2 Planning: decide what happens over time

Some systems plan implicitly in their generated audio tokens. Others expose an intermediate structure: song sections, chord symbols, melody events or learned codes summarizing a passage. These representations offer different amounts of control. A section named “chorus” is much less specific than a sequence of pitched, timed notes.

MusiCoT's “musical thoughts” are quantized CLAP embeddings, not prose reasoning or sheet music. YuE2 uses readable ABC notation before semantic audio tokens. Lyria 4 describes timestamped song plans, while its model card only gives limited details of the acoustic engine. The word “planning” therefore does not imply that all three systems share a representation.

Sources: [MusiCoT](https://arxiv.org/html/2503.19611v1), [YuE2](https://arxiv.org/html/2609.33757v1), [Lyria 4 announcement](https://blog.google/innovation-and-ai/models-and-research/google-deepmind/lyria-4/).

### 1.3 Compression: make audio manageable

Three minutes of 48kHz stereo contains 48,000 × 180 × 2 = **17,280,000 amplitude values**. A representation with 25 latent frames per second has **4,500 time positions**; a 5Hz planning representation has **900**. These are calculated examples. Each latent position can hold many continuous values or multiple discrete indices, so the temporal reduction is not the file-size compression ratio.

There are two common representation families:

| Representation | Stored/generated object | Consequence |
|---|---|---|
| Discrete codec tokens | Indices selecting learned vectors from codebooks | A language model can predict them using classification and next-token learning |
| Continuous audio latents | A low-rate sequence of numerical vectors | Diffusion or flow models can generate/refine them directly |

Residual vector quantization uses several codebooks to describe successive approximation errors. The first may capture coarse content; later ones improve detail. **Eight codebooks do not mean eight instruments.** Likewise, 64 latent channels are learned feature dimensions, not 64 stems. A 25Hz latent clock does not limit the audible waveform to 12.5Hz: the decoder maps each learned representation into many high-rate waveform samples.

Foundational sources: [SoundStream](https://arxiv.org/abs/2107.03312), [EnCodec](https://arxiv.org/abs/2210.13438), [Descript Audio Codec/RVQGAN](https://arxiv.org/abs/2306.06546). The current [SAME paper](https://arxiv.org/abs/2605.18613) shows why a representation also needs to be easy for a generator to model, not merely good at reconstructing recordings.

### 1.4 Generation: predict tokens or refine latents

An autoregressive model samples the next token conditioned on the request and preceding tokens. Its basic factorization is:

\[
p(a_1,\ldots,a_T\mid c)=\prod_{t=1}^{T}p(a_t\mid a_{<t},c).
\]

Here, `c` is the conditioning and `a` need not be a word; it can be an audio-code index. A causal attention mask prevents the prediction from reading future targets. This creates a natural sequential history, at the cost of many sequential inference steps.

A flow model instead learns a velocity field that transforms noise into the target latent sequence. A numerical solver repeatedly updates the sequence using that predicted field. A diffusion model learns a related denoising process. Both can refine many time positions together. The iteration index is **generation progress**, not the point currently playing in the song.

Hybrids use an autoregressive model for plan/semantic decisions and a flow model for acoustic realization. YuE2 goes further by sharing attention between specialized autoregressive and non-autoregressive branches. MusicFlow demonstrates another alternative: both semantic and acoustic generation can use flow matching.

Sources: [MusicGen](https://arxiv.org/html/2306.05284v3), [MusicFlow, ICML 2024](https://proceedings.mlr.press/v235/prajwal24a.html), [YuE2 released implementation](https://huggingface.co/m-a-p/YuE2-3B/blob/main/modeling_yue2.py).

### 1.5 Decoding: make the samples that speakers reproduce

There is no universal “spectrogram then vocoder” ending. In one design, a neural decoder upsamples continuous or quantized features directly into stereo waveform samples. Another predicts a mel spectrogram and uses a separate learned vocoder. A third predicts a complex spectrum, then uses an inverse short-time Fourier transform.

These alternatives affect fidelity, phase consistency, stereo coherence, compute and streaming behavior. A renderer can synthesize plausible detail absent from its conditioning; it need not reproduce a lossless description. Consequently, changing the acoustic renderer or final decoder can alter the sound even when the high-level composition remains fixed.

| Example | Final synthesis path |
|---|---|
| Stable Audio 3 | Continuous SAME latent → SAME waveform decoder |
| ACE-Step 1.5 | Continuous latent → waveform VAE decoder |
| ACE Music V1 Flash | Continuous latent → spectral decoder → inverse STFT |
| MMAudio | Latent → mel spectrogram → separate vocoder |
| Qwen3-TTS 12Hz | Discrete multi-codebook frames → causal waveform decoder |

Sources: [SA3 autoencoder interface](https://github.com/Stability-AI/stable-audio-3/blob/main/docs/workflows/autoencoder.md), [ACE-Step transformer/pipeline documentation](https://huggingface.co/docs/diffusers/api/pipelines/ace_step), [Flash architecture](https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/HOW_IT_WORKS.md), [MMAudio runner](https://github.com/hkchengrex/MMAudio/blob/main/mmaudio/runner.py), [Qwen3-TTS report](https://arxiv.org/html/2601.15621v1).

### A representative hybrid architecture

This diagram describes a family of systems. Direct latent models omit the explicit planning/token stages; unified models can combine boxes.

```mermaid
flowchart TD
    T["Style, lyrics and instructions"] --> C["Text conditioning"]
    R["Audio, score or video reference"] --> E["Reference encoders"]
    C --> P["Musical plan or semantic tokens"]
    E --> P
    C --> A["Acoustic flow or diffusion model"]
    E --> A
    P --> A
    A --> L["Continuous audio latents"]
    L --> D["Waveform or spectral decoder"]
    D --> W["Audio samples"]
```

### 1.6 What happens inside a neural layer?

Pipeline stages should be distinguished from network layers. A transformer block updates hidden feature vectors using attention, a feed-forward network, normalization and residual connections. Self-attention connects positions within the audio/text sequence. Cross-attention lets audio positions consult lyrics or style features. A diffusion transformer additionally uses the noise/flow timestep to modulate its computation. Position embeddings tell it where frames lie in time.

For example, ACE-Step's documented acoustic transformer has 24 layers and produces a latent velocity prediction. It does not emit raw speaker amplitudes from every transformer block. YuE2's released 28-layer implementation uses distinct projections and feed-forward branches for token prediction and acoustic flow, with shared attention and an asymmetric mask. These are concrete examples, not disclosed Suno specifications.

Sources: [ACE-Step transformer](https://huggingface.co/docs/diffusers/v0.43.0/en/api/models/ace_step_transformer), [YuE2 implementation](https://huggingface.co/m-a-p/YuE2-3B/blob/main/modeling_yue2.py).

## 2. Actual model architectures

| Model | Documented generation stack | Why it matters |
|---|---|---|
| MusicGen | Text/melody conditioning → one autoregressive transformer predicting interleaved EnCodec codebooks → codec decoder | A clear, relatively simple discrete-token reference; no separate semantic planning LM is required |
| MusiCoT research system | CLAP-based musical plan → semantic audio tokens → acoustic diffusion → VAE-GAN decoding | Separates a slow structural representation from denser performance and acoustic representations |
| ACE-Step 1.5 | Planner emits metadata and 5Hz discrete codes; acoustic DiT generates 25Hz, 64-dimensional latents; waveform VAE decodes 48kHz stereo | Planning and rendering are separately inspectable, with efficient distilled checkpoints and editing masks |
| ACE Music V1 Flash | Looped Qwen-style LM → optional ABC and 25Hz tokens → separate flow DiT producing 128-dimensional latents → spectral decoder/iSTFT | A different architecture from ACE-Step, despite the related branding; overlapping windows support staged execution |
| YuE2 | ABC plan and 25Hz semantic tokens plus acoustic flow in one mixture-of-transformers; 64-dimensional latents → 48kHz VAE | Joint training connects symbolic composition and acoustic performance; saved intermediate states expose control points |
| MiniMax Music 3 | Global temporal LM predicts first RVQ codebook; small local LM predicts residual codebooks; fused hidden states condition flow renderer → VAE decoder | The renderer receives more than integer token IDs, preserving additional information across the bottleneck |
| Stable Audio 3 | T5Gemma text features and optional audio masks → latent flow/diffusion transformer → SAME waveform decoder | Does not require a separate autoregressive audio-token stage; useful for instrumentals, editing and SFX |

Sources: [MusicGen paper](https://arxiv.org/html/2306.05284v3), [MusiCoT paper](https://arxiv.org/html/2503.19611v1), [ACE-Step paper](https://arxiv.org/html/2602.00744v3), [Flash documentation](https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/HOW_IT_WORKS.md), [YuE2 generation API](https://github.com/multimodal-art-projection/YuE/blob/main/docs/generation.md), [MiniMax model card](https://huggingface.co/MiniMaxAI/MiniMax-Music3), [SA3 paper](https://arxiv.org/html/2605.17991v1).

### Details that change the interpretation

**The cover path can differ from the generation path.** Flash uses transcription to produce an ABC plan from reference audio. ACE-Step can encode the reference directly into its 5Hz representation and bypass its planner. Those interfaces preserve different aspects of the source. YuE2's native ABC has vocal and instrumental melody voices plus chords, not a dedicated control channel for every instrument. Its timing annotations remain conditioning rather than hard waveform constraints.

Sources: [Flash cover workflow](https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/COVER.md), [ACE-Step tutorial](https://github.com/ACE-Music/ACE-Step-1.5/blob/main/docs/en/Tutorial.md), [YuE2 generation documentation](https://github.com/multimodal-art-projection/YuE/blob/main/docs/generation.md).

**The output contract can differ from native decoding.** MiniMax's renderer is documented as natively producing 44.1kHz stereo, while the reference server exports 32kHz. Compare the same output path when evaluating models. [Diffusers MiniMax pipeline](https://huggingface.co/docs/diffusers/v0.43.0/api/pipelines/minimax_music3).

**Stem separation and native generation are different operations.** A product can generate a mixed waveform, then estimate vocal/drum/bass tracks from it. Separate exported files are not proof of separately composed and rendered instruments. Conversely, LeVo 2 does predict vocal and accompaniment representations separately, but its documented joint renderer combines them. [LeVo 2 paper](https://arxiv.org/html/2606.30642v1).

**Training modules need not run during generation.** Vocal separators, lyric transcribers, pitch extractors and evaluators may construct the training data. Discriminators may teach a decoder or accelerated generator. Those components do not all have to be loaded to synthesize a new song.

## 3. Training, acceleration and adaptation

A useful way to audit a model is to ask what each component learned and which loss trained it.

| Component | Typical training signal | What the signal encourages |
|---|---|---|
| Codec/autoencoder | Waveform/spectral reconstruction, perceptual and adversarial objectives | Compressed representations that preserve audible detail |
| Semantic tokenizer | Masked prediction, recognition or musical annotation targets | Representations useful for content, melody or linguistic structure |
| Autoregressive generator | Cross-entropy on the next target token | Predictable sequential composition/performance codes |
| Acoustic flow model | Regression to the target velocity along a noise-to-data path | Reconstruction/generation of continuous audio features |
| Preference adaptation | Ranked candidate pairs or evaluator rewards | Outputs judged more useful, musical or faithful to instructions |
| LoRA adapter | Additional low-rank trainable weights on a frozen backbone | Reusable changes associated with a personal training collection |

These objectives are complementary rather than interchangeable. Good reconstruction does not guarantee good composition; correct lyrics do not guarantee convincing delivery; a high preference score does not imply exact notes.

For a concrete acceleration lineage, **ARC** trains a realism-and-alignment discriminator to improve few-step audio generation. Its original paper does not use teacher distillation. **Stable Audio 3** combines a later recipe of flow pretraining, distillation warmup and adversarial post-training. “Distilled” describes how the weights were trained; the teacher usually is not required for inference. Current SA3 post-trained models use an eight-step sampler, whereas base models have a different sampling/guidance workflow.

Sources: [ARC](https://arxiv.org/html/2505.08175v3), [SA3](https://arxiv.org/html/2605.17991v1), [SA3 inference guide](https://github.com/Stability-AI/stable-audio-3/blob/main/docs/workflows/inference.md).

LoRA training is different from an audio reference, a voice embedding or a cached prompt. The adapter changes reusable parameters. SA3's guide documents adapters for Small and Medium. An adapter's licence, base-model requirements and tested runtime should travel with it if exposed through a provider registry. [SA3 LoRA documentation](https://github.com/Stability-AI/stable-audio-3/blob/main/docs/workflows/lora.md).

## 4. Following citations to the latest research

### 4.1 The useful citation trails

These are intellectual/citation connections, not a claim that every downstream model is a direct software fork.

| Trail | What the progression reveals |
|---|---|
| SoundStream → AudioLM → MusicLM | Learned audio compression makes hierarchical semantic/acoustic generation practical; text/audio embeddings add conditioning |
| MusicGen → JASCO and MusicFlow → current hybrid systems | Discrete autoregression, temporal symbolic controls and continuous flow offer different tradeoffs |
| ACE-Step 1.0 → SongEcho → MPEcho | Melody conditioning becomes more useful when explicit phoneme timing is added |
| Stable Audio/Open → ARC → SAME and Stable Audio 3 | Better latent geometry and post-training can improve both speed and fidelity |
| Qwen-Music / LeVo 2 → YuE2's related work and comparisons | Separate planners/renderers can be compared with unified token-and-flow training |
| FullDiT → MiguMusic's related work | Renderers need to tolerate generated-code errors; additional refinement can improve the resulting performance |
| MMAudio and offline video-audio models → LiveFoley / LiveAudio | Low-latency generation needs causal conditioning and efficient local synthesis, not just a faster offline run |

Foundational records: [AudioLM, 2209.03143](https://arxiv.org/abs/2209.03143), [MusicLM, 2301.11325](https://arxiv.org/html/2301.11325v1), [MusicGen, 2306.05284](https://arxiv.org/abs/2306.05284), [JASCO, 2406.10970](https://arxiv.org/abs/2406.10970), [MusicFlow, ICML 2024](https://proceedings.mlr.press/v235/prajwal24a.html).

### 4.2 Recent full-song and music-control papers

| Paper and verified date/version | Contribution worth reading | Release/evidence boundary |
|---|---|---|
| [MiguMusic V1.0, 2612.01638](https://arxiv.org/html/2612.01638v1), 1 Dec 2026 | Two aligned semantic/residual streams; first DiT renders, second DiT refines acoustics; iterative ABC-guided rearrangement | Paper verified; no official downloadable checkpoint located. Its leaderboard snapshot is dated 1 December |
| [Mureka-Synth, 2612.01613](https://arxiv.org/html/2612.01613v1), 1 Dec 2026 | Unified singing/instrument performance synthesis from score or pitch, with timbre reference conditioning | A single-part performance synthesizer, not a disclosed blueprint for Mureka V9.6 full songs; no official weights located |
| [YuE2, 2609.33757](https://arxiv.org/html/2609.33757v1), 27 Sep 2026 | Explicit symbolic plan plus unified autoregressive/non-autoregressive generation | Official weights and intermediate-stage APIs; author benchmark results require candidate-budget and decoder qualifications |
| [StepAudio 3 Music, 2609.16034](https://arxiv.org/abs/2609.16034), 11 Sep 2026 | ABC arrangement planning, MoE autoregression, 50Hz single-codebook tokens, flow renderer and 48kHz VAE | Hosted API verified; no public checkpoint located. External ABC input is still marked coming soon in the current API guide |
| [FullDiT, 2608.08787](https://arxiv.org/html/2608.08787v2), v2 11 Aug 2026 | Trains acoustic rendering to handle incorrect upstream codec tokens; separate guidance for lyrics, caption and audio codes | Controlled renderer ablations plus complete-system comparisons; paper/demos, no official weights verified |
| [Qwen-Music, 2607.11699](https://arxiv.org/html/2607.11699v3), initial 13 Jul; v3 16 Sep 2026 | Melody-CoT, semantic token generation, flow rendering and spectral refinement | Technical report verified; independent Open-Qwen-Music reproduction is not an official checkpoint or a reproduction of every feature |
| [MPEcho, 2607.26698](https://arxiv.org/abs/2607.26698), 29 Jul; ISMIR 2026 | Adds a phoneme encoder and length regulator to melody-conditioned cover generation | Code/weights available; narrow linguistic evaluation and ambiguous checkpoint licence prevent broad production recommendations |
| [LeVo 2, 2606.30642](https://arxiv.org/html/2606.30642v1), 29 Jun 2026 | Mixed semantic planning plus vocal/accompaniment representations and staged preference adaptation | Released research model; comparisons use older commercial versions, and licence restricts production use |
| [ACE-Step 1.5, 2602.00744](https://arxiv.org/html/2602.00744v3), initial 31 Jan; v3 6 Feb 2026 | Low-rate planning, waveform latents, masked audio tasks and distilled flow generation | Official code/weights; strong practical consumer-hardware reference |
| [Muse, ACL Findings 2026](https://aclanthology.org/2026.findings-acl.1129/), July proceedings; arXiv 2601.03973 | Reproducible training, global/segment style conditioning, released synthetic corpus and multiple model sizes | Useful reproducibility contribution; its smaller evaluation and unequal control interfaces do not establish December leadership |

The December papers should be read for their specific contribution. MiguMusic's additional rendering pass is not proof of superior composition. Mureka-Synth directly models controllable performance, a different task from inventing an entire arrangement. Latest publication date alone is not a quality ranking.

### 4.3 Recent representation and general-audio papers

| Paper | Why it matters | What is available |
|---|---|---|
| [MuseCodec/MuseGen, 2612.20515](https://arxiv.org/html/2612.20515v1), 13 Dec 2026 | Frequency-dependent spectrogram capacity, alias-controlled, structure-preserving sampling and structured token prediction across frequency/time/codebooks | Primary paper verified; no official code/weights located. Mono continuation experiments do not establish full stereo-song superiority |
| [SkyAudio-V1, 2612.11830](https://arxiv.org/abs/2612.11830), 5 Dec 2026 | Unified understanding, generation and instruction editing using a Transfusion-style backbone | Paper plus [official hosted API/benchmark repository](https://github.com/SkyworkAI/SkyAudio-V1); no verified downloadable core model |
| [LiveAudio, 2611.30714](https://arxiv.org/abs/2611.30714), 23 Nov 2026 | Converts bidirectional video-audio generation to causal blocks, then distils sampling | [Official code](https://github.com/streamaudio/LiveAudio), [weights](https://huggingface.co/YuXuAN0622/LiveAudio), CC BY-NC 4.0 |
| [LiveFoley, 2611.05988](https://arxiv.org/abs/2611.05988), 4 Nov 2026 | Trailing visual windows plus autoregressive local diffusion improve streaming synchronization | [Code/weights](https://github.com/dalision/livefoley); [model documentation](https://github.com/dalision/livefoley/blob/main/docs/MODEL.md) limits the released implementation to 9.92 seconds, not indefinite streaming |
| [SAME, 2605.18613](https://arxiv.org/abs/2605.18613), 18 May 2026 | High temporal compression with semantic alignment and phase-aware reconstruction | Open-weight SAME-S/SAME-L components |
| [Stable Audio 3, 2605.17991](https://arxiv.org/html/2605.17991v1), 18 May 2026 | Variable-length latent generation/editing, SAME representation and accelerated sampling | Small/Medium public weights; Large not publicly downloadable |

LiveAudio's card documents 48kHz stereo in 0.1-second blocks with four sampling steps. Its repository's approximate 6GB VRAM figure is based on A100 testing, not Dragon. Real-time speed on an A100 cannot be transferred to a 4060 Ti. It is nevertheless a newer downloadable video-audio candidate than stopping at MMAudio's 2025 publication.

### 4.4 How to assess “state of the art” claims

Read the evaluation protocol before the headline score. Check the commercial model version, generation duration, whether a system received additional reference audio, whether results select the best of two/eight candidates, which decoder was used, and whether the evaluator was used during preference training.

SongBench assesses seven dimensions: vocal, instrument, melody, structure, arrangement, mixing and musicality. It is more diagnostic than one aggregate quality number, but its learned scores are not a substitute for a matched listening study. FAD measures distributional embedding distance, not exact lyric accuracy. A phoneme error rate measures one linguistic aspect, not timbre or emotional delivery. Prompt similarity does not establish precise notes or beat timing.

Sources: [SongBench, 2604.25937](https://arxiv.org/abs/2604.25937), [YuE2 evaluation protocol](https://arxiv.org/html/2609.33757v1), [ACE Flash evaluation details](https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/RESULTS.md).

For Kieran's use, a matched set should include UK rap pronunciation, female choruses, low-frequency clarity, exact lyric retention, repeated motifs, changes between UKG and liquid DnB, and a small edit that preserves the surrounding performance. This is a proposed evaluation design, not an experiment already performed.

## 5. Patent records that explain the layers

These records were read for their technical disclosure. Publication, grant and indexed legal status are separate facts. A patent application does not establish that a company deployed a method, and a patent description can include alternatives beyond the granted claims. The status labels below reflect the retrieved records, not an independent legal-status determination.

| Record | Assignee; dates; type | Relevant disclosed mechanism |
|---|---|---|
| [US12020138B2 — Generating audio using auto-regressive generative neural networks](https://patents.google.com/patent/US12020138B2/en) | Google LLC; priority 7 Sep 2022; granted/published 25 Jun 2024; listed active | Claim 1 separates semantic tokens, conditioned acoustic tokens and a neural decoder. This is a particularly clear legal-record description of the AudioLM-style hierarchy |
| [WO2025116912A1 — Generating music using machine learning models](https://patents.google.com/patent/WO2025116912A1/en) | Google LLC; priority/filing 30 Nov 2023; published 5 Jun 2025; PCT application | Melody-conditioned accompaniment, music continuation, lyrics, reference voice and explicit timing/alignment tokens |
| [US20250349276A1 — Generating music from images using generative neural networks](https://patents.google.com/patent/US20250349276A1/en) | DeepMind Technologies Ltd; priority/filing 13 May 2024; published 13 Nov 2025; pending application | Image → musical caption → audio generation. Demonstrates that a multimodal product can route a modality through a text-planning stage |
| [US12475869B2 — Audio generation using generative artificial intelligence model](https://patents.google.com/patent/US12475869B2/en) | Stability AI Ltd; priority 11 Apr 2024; granted/published 18 Nov 2025; listed active | Prompt-conditioned low-rate latents decoded to high-rate audio; independent claim specifies latent rate below 40Hz, output at least 40kHz and duration above 90 seconds |
| [US20260350390A1 — Adversarial acceleration of rectified flows](https://patents.google.com/patent/US20260350390A1/en) | Stability AI Ltd; filed 1 May 2026; published 5 Nov 2026; pending application | Generator/discriminator training for accelerated flow generation; explicitly incorporates Novack et al.'s ARC paper, arXiv:2505.08175v3 |

The final row is the strongest direct patent-to-paper connection found: the record identifies a specific scientific publication, whose method can then be compared with later Stable Audio research. The Google music/voice application is especially useful for understanding how lyrics and their timing can be represented independently of voice and accompaniment.

Targeted company/inventor searches did **not** locate a confidently attributable published music-synthesis patent family for Suno, Udio/Uncharted Labs, ElevenLabs or Mureka/Kunlun. This is a limited search result, not proof that no applications exist. Numerous results merely mention those products, or belong to unrelated companies with similar names.

## 6. What can actually be said about closed platforms?

| Platform | Supported technical statement | Boundary |
|---|---|---|
| Suno | A January 2025 first-person founder interview discusses autoregression, transformers and audio tokenization | Does not disclose v6.1's current complete architecture, codec, latent rate or renderer |
| Lyria 4 | Current model card explicitly states latent diffusion over temporal audio latents | Exact representation, model sizes and renderer internals remain undisclosed |
| Mureka | MusiCoT provides a published research lineage; Mureka-Synth adds a December performance-synthesis paper | Neither is a verified full specification of V9.6 |
| Eleven Music | Detailed composition plans, reference conditioning and selective replacement interfaces | The inspected official sources do not establish AR versus diffusion or its codec |
| Udio | Official docs describe prompt expansion and a manual bypass | Prompt processing and seed controls do not identify the acoustic architecture |
| StepAudio 3 Music | Technical report plus a current deployed API | Internal ABC-CoT does not mean the API already accepts external ABC input |

Sources: [Suno founder interview](https://www.amplifypartners.com/barrchives/how-suno-builds-ai-models-for-musicians), [Lyria 4 model card](https://deepmind.google/models/model-cards/lyria-4/), [Mureka MusiCoT explanation](https://platform.mureka.ai/docs/en/ai-music-o1-moment.html), [Eleven inpainting](https://elevenlabs.io/docs/eleven-api/guides/how-to/music/inpainting), [Udio prompt processing](https://help.udio.com/en/articles/10756068-model-updates), [StepAudio current API guide](https://platform.stepfun.ai/docs/en/guides/models/stepaudio-3-music).

Eleven's interface makes a useful distinction: a generation chunk synthesizes audio, while an audio-reference chunk inserts an existing slice unchanged. A successful local edit can therefore involve both neural synthesis and ordinary audio assembly. Similarly, MIDI export can be transcription after generation rather than evidence that the original song was internally rendered from MIDI.

## 7. Practical conclusions for local experimentation

For full songs on Dragon, start with **ACE Flash** or **ACE-Step 1.5 standard 2B**; for instrumentals and sound design, use **Stable Audio 3 Small/Medium**. These are evidence-based candidates, not measured Dragon performance. Keep **YuE2** for inspecting explicit composition and intermediate representations, recognizing its less-established 8GB execution path. Add **LiveAudio** as a research option for video synchronization, subject to its noncommercial weight terms.

The reason these multi-model pipelines can fit a small GPU is that stages can run sequentially: load the planner, cache tokens, unload it, load the renderer, cache latents, then decode in chunks. Quantization and CPU offload reduce resident memory further, with latency and host-RAM costs. The headline LM parameter count alone does not predict the pipeline's memory requirement.

Sources: [Flash install/memory modes](https://github.com/ACE-Music/ACE-Music-V1-Flash/blob/main/docs/INSTALL.md), [ACE-Step GPU matrix](https://github.com/ACE-Music/ACE-Step-1.5/blob/main/docs/en/GPU_COMPATIBILITY.md), [YuE2 hardware notes](https://github.com/multimodal-art-projection/YuE/blob/main/docs/hardware.md), [Stable Audio 3 repository](https://github.com/Stability-AI/stable-audio-3).

Downloadable weights do not necessarily grant permission to offer a commercial inference service. ACE-Step uses MIT terms; Flash has custom commercial restrictions, including a separate permission requirement for services primarily generating music; SA3 uses Stability/Gemma terms; YuE2 has its own creator-versus-company distinction. The companion platform report contains the fuller licence matrix. MPEcho's model-card label is merely “cc”, so the specific checkpoint rights remain unclear despite MIT code.

For FlowProviders, an implementation should expose the actual control boundary: text-to-song, score-to-performance, reference-audio transformation, vocal synthesis or video-to-audio. Preserve model version, adapter identity, seed, generated score, semantic codes and decoder version in provenance where the implementation supports them. This proposed design would let Stemlab/DanceRudiments retain composition and timing information while allowing later acoustic re-rendering. It would also prevent a provider's “MIDI support” from confusing direct symbolic conditioning with post-generation transcription.

## 8. Documentation discrepancies and unresolved points

The research deliberately leaves several values unspecified:

- Flash documents its sampler as both “16 evaluations” and “16 midpoint steps”; those are not automatically the same count.
- SA3 documentation contains a latent-frame example inconsistent with its sample rate and 4096× temporal compression; use the tensor interface and ratio rather than that example.
- MiguMusic describes its production representation and a YuE2 decoder used for a controlled experiment; those should not be silently conflated.
- MPEcho's checkpoint licence requires clarification before assuming commercial permissions.
- Current commercial features and benchmarks are newer than many papers' evaluated product versions.

These gaps do not prevent understanding the architectures. They do limit claims about exact runtime cost, reproduction and commercial deployment. The strongest evidence is a paper whose stated method can be checked against released code and weights; a model card is useful but narrower, and an attractive demo alone supplies little architectural evidence.
