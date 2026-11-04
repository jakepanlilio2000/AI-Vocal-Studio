"""Family-neutral contracts for reviewed MDX and UMX-HQ providers."""
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Callable, Literal, Protocol, TypedDict

Device = Literal["cpu", "directml", "cuda", "auto"]
Family = Literal["bs_roformer", "melband_roformer", "mdx_net", "demucs", "vr", "ensemble", "open_unmix"]


class StemDeclaration(TypedDict):
    id: str
    display_name: str
    channels: int
    export_basename: str


class StemAlignment(TypedDict):
    reference: Literal["normalized_input"]
    start_frame: int
    max_frame_delta: int


class OutputContract(TypedDict):
    schema_version: int
    output_count: int
    sample_rate: int
    alignment: StemAlignment
    stems: list[StemDeclaration]


@dataclass(frozen=True)
class ModelAsset:
    relative_path: str
    source_url: str
    sha256: str
    size_bytes: int
    format: str


@dataclass(frozen=True)
class DeviceEvidence:
    device: Device
    status: Literal["unverified", "validated", "verified", "available_but_untested", "experimental", "unsupported", "unavailable"]
    environment_fingerprint: str
    report_path: str


@dataclass(frozen=True)
class ModelManifest:
    model_id: str
    revision_id: str
    family: Family
    adapter_id: str
    adapter_version: str
    assets: tuple[ModelAsset, ...]
    runtime_requirements: tuple[str, ...]
    output_contract: OutputContract
    estimated_ram_mb: int | None
    estimated_vram_mb: int | None
    license_url: str
    license_review_id: str
    redistribution_approved: bool
    device_evidence: tuple[DeviceEvidence, ...]


@dataclass(frozen=True)
class SeparationJob:
    job_id: str
    model: ModelManifest
    input_path: Path
    output_directory: Path
    requested_device: Device
    allow_cpu_fallback: bool
    preset_id: str


@dataclass(frozen=True)
class SeparationResult:
    model_id: str
    requested_device: Device
    effective_device: Device
    fallback_reason: str | None
    stems: dict[str, Path]


class ModelAdapter(Protocol):
    adapter_id: str
    adapter_version: str
    supported_families: tuple[Family, ...]

    def validate(self, model: ModelManifest, model_directory: Path) -> None:
        """Raise before loading if provenance, license, integrity or runtime is invalid."""
        ...

    def separate(
        self, job: SeparationJob, cancelled: Event, progress: Callable[[dict], None]
    ) -> SeparationResult:
        """Run real local inference; never fetch assets or substitute a model."""
        ...


class ModelProvider(Protocol):
    """Inference child boundary; errors are InferenceError(code, message).

    descriptor exposes identity, family, source/license, local path, stems/devices,
    availability/verification, memory estimates and fixed model-specific settings.
    Cancellation is enforced by the process supervisor, including native calls.
    load resolves an exact sealed revision, verifies every checkpoint and reports
    actual runtime/provider evidence. separate uses reviewed input preprocessing,
    validates finite decoded audio against descriptor.output_contract, and returns
    normalized input frame metadata plus exactly the declared exports. Resource
    requirements, formats and settings remain explicit reviewed manifest policy;
    this contract does not enable an architecture or deserialize new formats.
    """
    descriptor: dict
    adapter_id: str
    adapter_version: str
    supported_families: tuple[Family, ...]

    def load(self, model_id: str, directory: Path, requested_device: str, scratch: Path | None = None,
             processing_settings: dict | None = None, revision_id: str | None = None) -> dict: ...

    def unload(self) -> None: ...

    def separate(self, input_path: Path, staging: Path, progress: Callable[[dict], None], options: dict | None = None) -> dict: ...

