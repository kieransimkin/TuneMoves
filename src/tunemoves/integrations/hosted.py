"""The sole hosted-inference boundary: FlowProviders 0.2 UniversalProviderClient.

No vendor SDKs or HTTP clients belong in this application. A caller supplies
its configured FlowProviders client; account entitlement and model capability
must be established there. Journal files may contain prompts and signed output
URLs and should live in the user's private application data directory.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Mapping

from tunemoves.platform.files import write_json_atomic

if TYPE_CHECKING:
    from flowproviders import InferenceRequest, InferenceResult, UniversalProviderClient


class HostedJobs:
    """Persist handles immediately; resume existing jobs without resubmission."""

    def __init__(self, client: UniversalProviderClient, journal: str | Path,
                 *, artifact_hosts: tuple[str, ...] = ()) -> None:
        self.client = client
        self.journal = Path(journal)
        self.artifact_hosts = artifact_hosts

    def _persist(self, result: InferenceResult) -> None:
        write_json_atomic(self.journal, {
            "schema_version": 1, "flowproviders_result": result.to_dict(include_data=True),
        })

    def submit(self, request: InferenceRequest) -> InferenceResult:
        # Existing or uncertain submissions are never silently retried. A new
        # generation is an explicit new journal; duplicate-job reconciliation
        # after a crash between remote acceptance and this save remains a
        # provider-specific future capability, not an exactly-once guarantee.
        if self.journal.exists():
            raise FileExistsError("A job journal already exists; resume it or choose a new path.")
        result = self.client.submit(request)
        self._persist(result)
        return result

    def read_result(self) -> InferenceResult:
        from flowproviders import InferenceResult
        value = json.loads(self.journal.read_text(encoding="utf-8"))
        if value.get("schema_version") != 1:
            raise ValueError("Unsupported hosted-job journal version")
        return InferenceResult.from_dict(value["flowproviders_result"])

    def resume(self, *, timeout: float = 600,
               cancelled: Callable[[], bool] | None = None) -> InferenceResult:
        result = self.read_result()
        try:
            result = self.client.wait(result, timeout=timeout, cancelled=cancelled,
                                      on_update=self._persist)
        except Exception as error:
            latest = getattr(error, "result", None)
            if latest is not None:
                self._persist(latest)
            # An update callback may already have persisted a newer handle.
            # Preserve it when a generic transport failure has no .result.
            raise
        self._persist(result)
        return result

    def cancel(self) -> InferenceResult:
        result = self.client.cancel(self.read_result())
        self._persist(result)
        return result

    def save_artifact(self, destination: str | Path, *, index: int = 0) -> Path:
        result = self.read_result()
        if result.status != "succeeded" or not 0 <= index < len(result.artifacts):
            raise ValueError("Select an artifact from a successful job")
        target = Path(destination)
        if target.exists():
            raise FileExistsError(target)
        return self.client.download(result.artifacts[index], target,
                                    allowed_hosts=self.artifact_hosts)


def inference_request(provider: str, operation: str, model: str, *,
                      inputs: Mapping[str, Any], parameters: Mapping[str, Any] | None = None):
    """Keep the exact native input schema; no invented universal music controls."""
    from flowproviders import InferenceRequest
    return InferenceRequest(provider, operation, model, inputs=inputs,
                            parameters=parameters or {})
