"""Smoke orchestration tests with tiny Torch stand-ins, not upstream VITS."""
from types import SimpleNamespace
import hashlib

import pytest

from tunemoves.integrations import vits_smoke as smoke


def test_source_pin_and_profile(tmp_path):
    path=tmp_path/"source.py"
    path.write_bytes(b"abc\n")
    assert smoke._blob(path)==hashlib.sha1(b"blob 4\0abc\n").hexdigest()
    assert smoke.configuration()["n_vocab"]==259
    assert smoke.configuration()["segment_size"]==32
    assert smoke.configuration()["n_speakers"]==0
    assert smoke.configuration()["use_sdp"] is False
    assert smoke.STEPS==2


def test_wrong_checkout_fails_before_import(tmp_path,monkeypatch):
    monkeypatch.setattr(smoke.subprocess,"check_output",lambda *a,**k:"wrong")
    with pytest.raises(RuntimeError,match="revision differs"):
        smoke._load_backend(tmp_path)


def test_changed_source_fails_before_import(tmp_path,monkeypatch):
    monkeypatch.setattr(smoke.subprocess,"check_output",lambda *a,**k:smoke.REVISION)
    (tmp_path/"models.py").write_text("raise AssertionError('must not import')")
    with pytest.raises(RuntimeError,match="source differs"):
        smoke._load_backend(tmp_path)


@pytest.fixture
def backend():
    torch=pytest.importorskip("torch")
    nn=torch.nn
    class G(nn.Module):
        def __init__(self,**kwargs):
            super().__init__()
            self.weight=nn.Parameter(torch.tensor(.15))
        def forward(self,x,xl,spec,sl):
            out=self.weight.expand(1,1,smoke.SEGMENT)
            attn=torch.zeros(1,1,spec.shape[-1],x.shape[-1])
            for i in range(spec.shape[-1]):
                attn[0,0,i,min(i//8,x.shape[-1]-1)]=1
            mask=torch.ones(1,1,spec.shape[-1])
            latent=(self.weight.expand(1,1,spec.shape[-1]),)*6
            return out,self.weight.square(),attn,torch.tensor([0]),None,mask,latent
        def enc_p(self,x,xl):
            mask=torch.ones(1,1,x.shape[-1])
            return mask,None,None,mask
        def dp(self,x,mask):
            return torch.zeros_like(mask)
        def infer(self,x,xl,**kwargs):
            return (self.weight.expand(1,1,x.shape[-1]*smoke.HOP),)
    class D(nn.Module):
        def __init__(self,**kwargs):
            super().__init__()
            self.weight=nn.Parameter(torch.tensor(.2))
        def forward(self,y,yhat):
            a,b=self.weight*y,self.weight*yhat
            return [a],[b],[[a]],[[b]]
    losses=SimpleNamespace(discriminator_loss=lambda r,g:(((1-r[0]).square()+g[0].square()).mean(),),
        generator_loss=lambda g:((1-g[0]).square().mean(),),
        feature_loss=lambda r,g:(r[0][0].detach()-g[0][0]).abs().mean(),
        kl_loss=lambda z,l,m,p,mask:z.square().mean())
    commons=SimpleNamespace(slice_segments=lambda x,ids,n:x[:,:,int(ids[0]):int(ids[0])+n])
    return torch,SimpleNamespace(SynthesizerTrn=G,MultiPeriodDiscriminator=D),losses,commons


def test_actual_torch_orchestration_on_standins(backend,tmp_path):
    torch,models,losses,commons=backend
    torch.set_num_threads(1)
    phases=[]
    mel=torch.eye(80,513)
    out=smoke._run(torch,models,losses,commons,mel,"cpu",tmp_path,phases.append)
    assert out["parameters"]=={"generator":1,"discriminator":1}
    assert out["optimizer_steps"]=={"generator":2,"discriminator":2}
    assert out["checkpoint_reloaded"] is True
    assert out["checkpoint_sha256"]==smoke._sha_file(tmp_path/"synthetic.pt")
    assert out["inference_frames"]==6*smoke.HOP and out["cuda_peak"] is None
    assert len(out["history"])==2
    assert all(row["generator_grad_norm"]>0 and row["discriminator_grad_norm"]>0 for row in out["history"])
    assert phases[-1]=="Checking inference and checkpoint roundtrip"


def test_invalid_alignment_is_rejected(backend):
    torch,*_=backend
    x,_,spec,_,_=smoke._fixture(torch,"cpu")
    with pytest.raises(RuntimeError,match="coverage"):
        smoke._alignment(torch,torch.zeros(1,1,48,6),x,spec)


def test_inference_budget_before_upstream_allocation(backend):
    torch,models,*_=backend
    g=models.SynthesizerTrn()
    g.dp=lambda x,mask:torch.full_like(mask,100.)
    def forbidden(*a,**k):
        pytest.fail("unbounded inference entered")
    g.infer=forbidden
    with pytest.raises(RuntimeError,match="length outside"):
        smoke._infer(torch,g,smoke._fixture(torch,"cpu"))


def test_nonfinite_loss_is_rejected(backend):
    torch,models,*_=backend
    g=models.SynthesizerTrn()
    optim=torch.optim.AdamW(g.parameters())
    with pytest.raises(RuntimeError,match="Nonfinite"):
        smoke._update(torch,g,optim,g.weight*float("nan"))
    assert not optim.state


def test_cuda_never_falls_back(backend,monkeypatch):
    torch,*_=backend
    monkeypatch.setattr(torch.cuda,"is_available",lambda:False)
    with pytest.raises(RuntimeError,match="no fallback"):
        smoke._device(torch,"cuda:0")
