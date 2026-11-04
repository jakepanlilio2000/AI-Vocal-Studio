# Open-Unmix UMX-HQ — exact weight and implementation admission

Reviewed 2026-11-02. The model is **UMX-HQ**, Zenodo record **3370489**, version **1.0.1**, by Fabian-Robert Stöter and Antoine Liutkus, Inria. The [author-published deposit](https://zenodo.org/records/3370489) explicitly describes model weights; its [official metadata](https://zenodo.org/api/records/3370489) declares `license.id: mit-license`. A public metadata snapshot is retained in [umxhq-deposit.json](umxhq-deposit.json). This is weight-specific evidence; it is independent of the implementation repository's license. UMX-L/UMXL, record 5069601, has different noncommercial/ShareAlike terms and is not substituted.

Credit **Inria, Fabian-Robert Stöter and Antoine Liutkus**, *Open-Unmix — A Reference Implementation for Music Source Separation*. DOI: [10.5281/zenodo.3370489](https://doi.org/10.5281/zenodo.3370489). Retain the full [MIT notice](../engine/ai_vocal_engine/vendor/umx/LICENSE), including its copyright/permission/disclaimer, with substantial copies. The exact MIT deposit supports local use and redistribution under those conditions; it does not grant rights to user recordings or training datasets. The application's `redistribution_approved` flag remains false pending distribution-level dependency/native/notice closure; it does not assert that the weight deposit prohibits redistribution.

The four canonical source URLs are the deposit's exact API content links under `https://zenodo.org/api/records/3370489/files/`, with no redirects permitted by the reviewed downloader:

| File | Actual bytes | Calculated SHA256 |
|---|---:|---|
| `bass-8d85a5bd.pth` | 35,637,796 | `8d85a5bd3f996a8867fca0e8442e077e5a3f5ec747a6112742452a8f347b39c8` |
| `drums-9619578f.pth` | 35,637,796 | `9619578f885c54737cb0234f9f9a4a679ee4f31438fd77fd1dbe02bb16c2da0a` |
| `other-b52fbbf7.pth` | 35,637,796 | `b52fbbf76479e752bd72e02304c602ac7802aa5bfbfb9cd12054b2695d5093ab` |
| `vocals-b62c91ce.pth` | 35,637,796 | `b62c91cedbc7a066f1778ead5b5cecb377aa3a46a31af1cce7c5c8769339d083` |

Total payload: **142,551,184 bytes**. Full hashes were independently calculated and depositor MD5 values also matched; short filename prefixes are not treated as complete checksums. Each file was loaded with `torch.load(..., map_location="cpu", weights_only=True)` without custom safe globals or an unsafe fallback. Each contained 49 finite tensors matching the reviewed exact keys/shapes/dtypes, including three explicitly validated legacy buffers. No source code/class is loaded from weights.

The reviewed [implementation](https://github.com/sigsep/open-unmix-pytorch/tree/fb672c9584997c2b05e148eeaa65b4c23ed4693b) is MIT, copyright (c) 2019 Inria (Fabian-Robert Stöter, Antoine Liutkus). It is retained with its license and limited Torch-only transform adaptation. No new pip dependency was added: the existing pinned torch 2.8.0+cpu, NumPy 2.2.6 and SoundFile/media pipeline supply inference and I/O. Existing runtime/native restrictions in [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md), including diffq-fixed, remain. Demucs admission remains unchanged.
