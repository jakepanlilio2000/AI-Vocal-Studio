# Optional development runtime license inventory

Original application MIT terms do not license these runtime dependencies, drivers or model weights. Runtime redistribution remains blocked by the existing [root review](../THIRD_PARTY_NOTICES.md), including diffq-fixed's noncommercial restriction and native/model/FFmpeg obligations.

| Profile addition/replacement | Exact source/version | License evidence / remaining review |
|---|---|---|
| DirectML ORT | `onnxruntime-directml==1.24.4`, official PyPI CPython 3.11 Windows x64 wheel; SHA256 `96642a787e5a6f33bf043521c0f06eb1eb663f6b830e5862a2026d03f9c90543` | Installed package LICENSE is MIT (Microsoft); its full supplied [license and third-party notices](upstream/onnxruntime-directml-1.24.4.txt) are retained. Native DirectML/Windows components and the exact bundled files still require distribution review. |
| CUDA ORT | `onnxruntime-gpu==1.23.2`, official PyPI Windows x64 wheel; SHA256 `054282614c2fc9a4a27d74242afbae706a410f1f63cc35bc72f99709029a5ba4` | ORT source license is MIT; this GPU wheel has not been installed/audited here. Review its exact shipped native notices and dependencies before redistribution. |
| CUDA PyTorch | `torch==2.8.0+cu128`; official PyTorch wheel-index SHA256 `34c55443aafd31046a7963b63d30bc3b628ee4a704f826796c865fdfd05bb596` | PyTorch code license does not cover all bundled CUDA/cuDNN libraries. Wheel/native/NVIDIA EULA review and real hardware validation are pending. |
| CUDA torchvision | `torchvision==0.23.0+cu128`; official PyTorch wheel-index SHA256 `70b3d8bfe04438006ec880c162b0e3aaac90c48b759aa41638dd714c732b182c` | Review the CUDA wheel's exact binary/license bundle; not installed here. |

Versioned sources: [DirectML PyPI](https://pypi.org/project/onnxruntime-directml/1.24.4/), [ORT GPU PyPI](https://pypi.org/project/onnxruntime-gpu/1.23.2/), [official torch CUDA index](https://download.pytorch.org/whl/cu128/torch/), [official torchvision CUDA index](https://download.pytorch.org/whl/cu128/torchvision/).

The other 61 DirectML-profile packages retain the CPU graph's exact pins/hashes; no `torch-directml` package is installed. The CUDA profile also swaps the two PyTorch wheels. The CPU lock was not changed. Installation uses `--require-hashes --only-binary=:all:` and the separate environments reject conflicting ORT distributions. These recipes are development setup, not redistribution authorization or a complete GPU binary SBOM. Existing model-weight review is unchanged.
