# Reviewed Open-Unmix inference implementation

Source: [sigsep/open-unmix-pytorch](https://github.com/sigsep/open-unmix-pytorch/tree/fb672c9584997c2b05e148eeaa65b4c23ed4693b), commit `fb672c9584997c2b05e148eeaa65b4c23ed4693b`. Copyright (c) 2019 Inria (Fabian-Robert Stöter, Antoine Liutkus), [MIT](LICENSE).

`model.py` and `filtering.py` are byte-for-byte copies of the pinned implementation. `transforms.py` retains the upstream Torch STFT/ISTFT and complex-norm code; only the unused TorchAudio import and optional Asteroid imports/classes/branch were removed. Only the fixed `torch` filterbank is supported. No TorchAudio/Asteroid package, hub loader, command-line provider, model downloader or remote executable plugin is imported.

The app constructs all four 512-hidden-unit UMX-HQ target models explicitly, uses the upstream `Separator` with one Wiener EM iteration, 300-frame Wiener windows, `softmask=False`, `residual=False`, centered 4096-point FFT and 1024 hop at 44.1 kHz. The exact legacy rate/Hann buffers in the 2019 weights are checked before their documented removal from the core state dictionary. Every current constructor key is then loaded strictly.

Waveform processing in the app adapter is bounded to ten-second chunks with two-second complementary raised-cosine overlap-add. The upstream reconstruction inside each chunk is unchanged. LSTM context resets and local Wiener windows can affect quality at boundaries compared with a whole-recording forward pass; this is an explicit memory/quality choice, not a claim of whole-song equivalence. Short single-chunk parity and multichunk frame/finite/continuity checks are recorded in the implementation report.

The original and retained-source hashes are recorded in `upstream.json`. Model weights and their separately reviewed MIT deposit are not vendored here; see the public [weight notice](../../../../licenses/OPEN-UNMIX-NOTICES.md).
