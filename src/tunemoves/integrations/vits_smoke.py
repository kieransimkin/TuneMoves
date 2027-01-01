"""Pinned VITS synthetic-only qualification worker (no corpus or weight inputs)."""
import argparse
import hashlib
import importlib
import json
import math
import platform
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

from .vits_frontend import HOP, N_FFT, SAMPLE_RATE, SEGMENT, VOCAB_SIZE, encode_text
from ..platform.temporary import TemporaryDirectory

REVISION = "2e561ba58618d021b5b8323d3765880f7e0ecfdb"
SOURCE_BLOBS = {
    "models.py": "f5acdeb2bedd47897348407c0ae55c9a160da881",
    "losses.py": "fb22a0e834dd87edaa37bb8190eee2c3c7abe0d5",
    "commons.py": "9ad0444b61cbadaa388619986c2889c707d873ce",
    "modules.py": "9c7fd9cd6eb8b7e0ec0e08957e970744a374a924",
    "attentions.py": "4e0b0c1fd48c962e21e1fbe60b23fc574927435c",
    "transforms.py": "4793d67ca5a5630e0ffe0f9fb29445c949e64dae",
    "monotonic_align/__init__.py": "3d7009c40fea3a98168e3e3bc9ae061e91327422",
    "monotonic_align/core.pyx": "bfaabd4d21c2299cdd978f0cc0caefa20ad186e5",
    "monotonic_align/setup.py": "30c224807a70faa9df9c9eb75f8e80c8c867b16b",
    "LICENSE": "6a6c3181fcdc4e20901a6ecbee5a406b78a5b560",
}
GIB = 1024**3
MAX_INFER_HOPS = 128
STEPS = 2
SEED = 42


def _check(ok, message):
    if not ok:
        raise RuntimeError(message)


def _blob(path):
    data = path.read_bytes()
    return hashlib.sha1(f"blob {len(data)}\0".encode()+data).hexdigest()


def _sha_file(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024**2), b""):
            result.update(chunk)
    return result.hexdigest()


def _load_backend(root):
    root = Path(root).resolve(strict=True)
    revision = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"],
                                       text=True, timeout=10).strip()
    _check(revision == REVISION, "VITS checkout revision differs from pin")
    for name, pin in SOURCE_BLOBS.items():
        path = root / name
        _check(path.resolve(strict=True) == path and _blob(path) == pin,
               "Pinned VITS source differs: "+name)
    names = ("models", "losses", "commons", "modules", "attentions", "transforms", "monotonic_align")
    _check(not any(n in sys.modules for n in names), "Use a fresh isolated VITS worker")
    sys.path.insert(0, str(root))
    try:
        models = importlib.import_module("models")
        losses = importlib.import_module("losses")
        commons = importlib.import_module("commons")
        core = importlib.import_module("monotonic_align.monotonic_align.core")
        for name in names:
            expected = root / ("monotonic_align/__init__.py" if name == "monotonic_align" else name+".py")
            _check(Path(sys.modules[name].__file__).resolve() == expected,
                   "VITS module loaded outside pinned checkout")
        native = Path(core.__file__).resolve(strict=True)
        _check(native.parent == root / "monotonic_align/monotonic_align",
               "MAS native extension loaded outside pinned checkout")
        native_sha = _sha_file(native)
    finally:
        sys.path.remove(str(root))
    return models, losses, commons, native_sha


def configuration():
    return dict(n_vocab=VOCAB_SIZE, spec_channels=N_FFT//2+1, segment_size=SEGMENT//HOP,
                inter_channels=128, hidden_channels=128, filter_channels=512,
                n_heads=2, n_layers=4, kernel_size=3, p_dropout=0.1, resblock="1",
                resblock_kernel_sizes=[3,7,11], resblock_dilation_sizes=[[1,3,5]]*3,
                upsample_rates=[8,8,2,2], upsample_initial_channel=256,
                upsample_kernel_sizes=[16,16,4,4], n_speakers=0, gin_channels=0,
                use_sdp=False)


def _spectrum(torch, wave):
    window = torch.hann_window(N_FFT, device=wave.device, dtype=wave.dtype)
    wave = torch.nn.functional.pad(wave, ((N_FFT-HOP)//2,)*2, mode="reflect").squeeze(1)
    spec = torch.stft(wave, N_FFT, hop_length=HOP, win_length=N_FFT,
                      window=window, center=False, return_complex=True)
    return (spec.real.square()+spec.imag.square()+1e-6).sqrt()


def _fixture(torch, device):
    # Analytic tones, not a recording of speech or a participant.
    t = torch.arange(48*HOP, device=device, dtype=torch.float32)/SAMPLE_RATE
    y = (.15*torch.sin(2*math.pi*220*t)+.05*torch.sin(2*math.pi*440*t))[None,None,:]
    x = torch.tensor([encode_text("test")], device=device, dtype=torch.long)
    return x, torch.tensor([x.shape[1]], device=device), _spectrum(torch,y), torch.tensor([48], device=device), y


def _finite(torch, value):
    return bool(torch.isfinite(value).all())


def _update(torch, module, optimizer, loss):
    _check(loss.ndim == 0 and _finite(torch, loss), "Nonfinite or nonscalar loss")
    optimizer.zero_grad(set_to_none=True)
    loss.backward()
    params = [p for p in module.parameters() if p.grad is not None]
    _check(bool(params), "No gradients")
    norm = torch.nn.utils.clip_grad_norm_(params, 10.0, error_if_nonfinite=True)
    _check(float(norm)>0, "Zero gradient norm")
    probe = next(p for p in params if bool(torch.count_nonzero(p.grad)))
    before = probe.detach().clone()
    optimizer.step()
    _check(not torch.equal(before, probe.detach()), "Optimizer did not update probe")
    _check(all(_finite(torch,p) for p in module.parameters()), "Nonfinite parameter")
    return float(norm)


def _alignment(torch, attn, x, spec):
    _check(attn.shape == (1,1,spec.shape[-1],x.shape[-1]) and _finite(torch,attn),
           "Unexpected alignment geometry")
    a = attn[0,0]
    _check(bool(((a==0)|(a==1)).all()) and bool((a.sum(1)==1).all())
           and bool((a.sum(0)>0).all()), "Invalid monotonic alignment coverage")
    path = a.argmax(1)
    delta = path[1:]-path[:-1]
    _check(bool(((delta==0)|(delta==1)).all()), "Nonmonotonic alignment")


def _step(torch, generator, discriminator, optim_g, optim_d, losses, commons, data, mel):
    x, xl, spec, sl, y = data
    output, dur, attn, ids, _, mask, latent = generator(x,xl,spec,sl)
    _alignment(torch,attn,x,spec)
    _check(output.shape == (1,1,SEGMENT) and _finite(torch,output), "Invalid generator segment")
    target = commons.slice_segments(y,ids*HOP,SEGMENT)
    real, fake, _, _ = discriminator(target,output.detach())
    dloss = losses.discriminator_loss(real,fake)[0]
    dnorm = _update(torch,discriminator,optim_d,dloss)
    discriminator.requires_grad_(False)
    try:
        _, fake, fr, fg = discriminator(target,output)
        z, zp, mp, lp, mq, lq = latent
        target_spec = commons.slice_segments(spec,ids,SEGMENT//HOP)
        def logmel(value):
            return (mel @ value).clamp_min(1e-5).log()
        components = dict(adversarial=losses.generator_loss(fake)[0],
                          feature=losses.feature_loss(fr,fg),
                          mel=45*torch.nn.functional.l1_loss(logmel(_spectrum(torch,output)),logmel(target_spec)),
                          duration=dur.sum(), kl=losses.kl_loss(zp,lq,mp,lp,mask))
        _check(all(_finite(torch,v) for v in components.values()), "Nonfinite generator component")
        gloss = sum(components.values())
        gnorm = _update(torch,generator,optim_g,gloss)
    finally:
        discriminator.requires_grad_(True)
    return dict(generator_loss=float(gloss.detach()), discriminator_loss=float(dloss.detach()),
                generator_grad_norm=gnorm, discriminator_grad_norm=dnorm,
                components={k:float(v.detach()) for k,v in components.items()})


def _infer(torch, generator, data):
    generator.eval()
    x, xl = data[:2]
    with torch.no_grad():
        # The upstream max_len only truncates after allocating alignment/latents.
        # Preflight deterministic predictor durations before entering infer.
        encoded, _, _, mask = generator.enc_p(x,xl)
        durations = (generator.dp(encoded,mask).exp()*mask).ceil()
        _check(_finite(torch,durations) and 1 <= float(durations.sum()) <= MAX_INFER_HOPS,
               "Predicted inference length outside smoke budget")
        wave = generator.infer(x,xl,noise_scale=0.,length_scale=1.,max_len=MAX_INFER_HOPS)[0]
        _check(wave.ndim==3 and wave.shape[:2]==(1,1) and 0 < wave.shape[-1] <= MAX_INFER_HOPS*HOP
               and _finite(torch,wave), "Invalid inference waveform")
        return wave.detach().cpu()


def _device(torch, device):
    _check(device in ("cpu","cuda:0"), "Select explicit cpu or cuda:0")
    if device == "cuda:0":
        _check(torch.cuda.is_available(), "CUDA unavailable; no fallback")
        free,total = torch.cuda.mem_get_info(0)
        budget = min(7*GIB, free-GIB)
        _check(budget >= GIB, "Insufficient CUDA headroom")
        torch.cuda.set_per_process_memory_fraction(budget/total,0)
        torch.cuda.reset_peak_memory_stats(0)
        return budget
    return None


def _models(torch, models, device):
    g = models.SynthesizerTrn(**configuration()).to(device)
    d = models.MultiPeriodDiscriminator(use_spectral_norm=False).to(device)
    return g,d,torch.optim.AdamW(g.parameters(),lr=2e-4,betas=(.8,.99),eps=1e-9),torch.optim.AdamW(d.parameters(),lr=2e-4,betas=(.8,.99),eps=1e-9)


def _state(g,d,og,od):
    return dict(generator=g.state_dict(),discriminator=d.state_dict(),
                optim_g=og.state_dict(),optim_d=od.state_dict())


def _run(torch, models, losses, commons, mel, device, scratch, report):
    budget = _device(torch,device)
    torch.manual_seed(SEED)
    if device=="cuda:0":
        torch.cuda.manual_seed_all(SEED)
    report("Constructing VITS generator, discriminator and optimizers")
    g,d,og,od = _models(torch,models,device)
    counts = dict(generator=sum(p.numel() for p in g.parameters()),
                  discriminator=sum(p.numel() for p in d.parameters()))
    data = _fixture(torch,device)
    history=[]
    for i in range(STEPS):
        report(f"Synthetic VITS batch {i+1}/{STEPS}: forward/backward")
        started=time.monotonic()
        metrics = _step(torch,g,d,og,od,losses,commons,data,mel.to(device))
        metrics.update(batch=i+1,seconds=time.monotonic()-started)
        history.append(metrics)
        report(f"Completed synthetic batch {i+1}/{STEPS}")
    report("Checking inference and checkpoint roundtrip")
    first = _infer(torch,g,data)
    path = scratch / "synthetic.pt"
    torch.save(_state(g,d,og,od),path)
    pin = _sha_file(path)
    # Free original accelerator objects before reconstructing the networks.
    del g,d,og,od
    if device=="cuda:0":
        torch.cuda.empty_cache()
    g,d,og,od = _models(torch,models,device)
    _check(_sha_file(path)==pin,"Checkpoint changed before reload")
    state = torch.load(path,map_location="cpu",weights_only=True)
    for obj,key in ((g,"generator"),(d,"discriminator"),(og,"optim_g"),(od,"optim_d")):
        obj.load_state_dict(state[key])
    for optimizer in (og,od):
        steps = [int(v["step"]) for v in optimizer.state.values() if "step" in v]
        _check(bool(steps) and all(s==STEPS for s in steps),"Optimizer state did not reload")
    second = _infer(torch,g,data)
    _check(first.shape==second.shape and torch.allclose(first,second,rtol=1e-5,atol=1e-6),
           "Inference differs after checkpoint reload")
    peak=None
    if device=="cuda:0":
        torch.cuda.synchronize(0)
        peak=dict(allocated=torch.cuda.max_memory_allocated(0),reserved=torch.cuda.max_memory_reserved(0),
                  budget=budget)
        _check(peak["reserved"]<=budget,"CUDA reserved memory exceeds budget")
    return dict(parameters=counts,history=history,optimizer_steps={"generator":STEPS,"discriminator":STEPS},
                checkpoint_sha256=pin,checkpoint_bytes=path.stat().st_size,
                checkpoint_reloaded=True,inference_frames=second.shape[-1],cuda_peak=peak)


def run_smoke(upstream, *, device="cpu", scratch_root=None, progress=None):
    """Run only the fixed analytic fixture in a fresh model worker."""
    report=progress if progress is not None else lambda _:None
    report("Verifying pinned VITS source and native MAS extension")
    models,losses,commons,native_sha=_load_backend(upstream)
    report("Loading local Torch and mel-filter runtime")
    import torch
    import librosa
    import numpy
    import scipy
    torch.set_num_threads(1)
    mel=torch.from_numpy(librosa.filters.mel(sr=SAMPLE_RATE,n_fft=N_FFT,n_mels=80,
                                            fmin=0.0,fmax=None)).to(torch.float32)
    with TemporaryDirectory(dir=scratch_root) as name:
        scratch=Path(name)
        _check(shutil.disk_usage(scratch).free>=2*GIB,"Insufficient checkpoint scratch space")
        result=_run(torch,models,losses,commons,mel,device,scratch,report)
    return dict(schema="tunemoves.vits-synthetic-smoke.v1",upstream_revision=REVISION,
                upstream_blobs=SOURCE_BLOBS,mas_sha256=native_sha,torch_version=str(torch.__version__),
                librosa_version=str(librosa.__version__),numpy_version=str(numpy.__version__),
                scipy_version=str(scipy.__version__),python_version=platform.python_version(),
                platform=platform.platform(),device=device,seed=SEED,model=configuration(),
                cuda_version=torch.version.cuda,device_name=torch.cuda.get_device_name(0) if device=="cuda:0" else None,
                synthetic_only=True,real_training_authorized=False,**result)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream",required=True,type=Path)
    parser.add_argument("--device",choices=("cpu","cuda:0"),default="cpu")
    parser.add_argument("--scratch-root",type=Path)
    args=parser.parse_args()
    stopped=threading.Event()
    started=time.monotonic()
    def heartbeat():
        while not stopped.wait(10):
            print(f"VITS smoke running; elapsed {time.monotonic()-started:.1f}s",
                  file=sys.stderr,flush=True)
    timer=threading.Thread(target=heartbeat,daemon=True)
    timer.start()
    try:
        result=run_smoke(args.upstream,device=args.device,scratch_root=args.scratch_root,
                         progress=lambda phase: print(phase,file=sys.stderr,flush=True))
    finally:
        stopped.set()
        timer.join()
    print(json.dumps(result,sort_keys=True,allow_nan=False))


if __name__=="__main__":
    main()
