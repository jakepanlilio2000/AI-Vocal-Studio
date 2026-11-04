# Contributing

Start with the [manual developer instructions](README.md#manual-developer-build), [engine contracts](docs/ENGINE_CONTRACTS.md) and [third-party terms](THIRD_PARTY_NOTICES.md). Use the pinned SDK, locked NuGet graph and exact isolated Python profiles. Keep CPU usable without a GPU environment.

## Validation

Use standard toolchain commands from the repository root:

```powershell
& .tools/python/python.exe -I -B scripts/validate-repository.py
dotnet restore AI-Vocal-Studio.slnx --locked-mode
dotnet build AI-Vocal-Studio.slnx -c Debug --no-restore
dotnet build AI-Vocal-Studio.slnx -c Release --no-restore
```

The source validator uses the Python 3.11 standard library; a qualified CPU environment additionally exercises its runtime-readiness probe. It checks public paths, limited credential patterns, local documentation/images, Python syntax, sealed metadata, operational media hashes, disposable migration/backups and protocol-v2 worker startup. It neither installs dependencies nor compiles the application.

Dedicated maintainer regression suites and recordings are intentionally excluded from Git. The public build does not need them; their absence is NOT RUN, never PASS. For behavior changes report actual startup/navigation, error/recovery, audio and hardware checks. Use authorized or original generated audio. Real inference must report the exact model/revision, backend, output/source integrity and cancellation behavior. Playback and GPU execution require actual device evidence; a provider list is insufficient.

## Changes and reviews

Keep changes focused and follow surrounding C#/Python/XAML style. Do not block the WPF dispatcher with DSP, hashes or subprocess waits. Preserve protocol v2, immutable identities, additive migrations, dynamic stem declarations, saved settings and no-replace publication. Do not silently change locks, trusted URLs, license approvals or processing defaults.

Discuss new models/backends and architecture changes first. Identify checkpoint-specific permission, original sources, exact hashes, output contracts, safe loading and CPU/device evidence. A proposal is not admission to execution.

Describe the concrete problem and resulting behavior in a pull request, with commands actually run and remaining limits. Include privacy-reviewed actual screenshots for UI changes. Never commit models, runtimes, generated stems, databases, secrets or private test data. Report security issues through [SECURITY.md](SECURITY.md).

Contribute only material you can license under MIT for original code/artwork. Preserve all third-party headers and notices, identify imported material and review weights separately. The application MIT license does not clear the restricted runtime or a complete commercial bundle. Project identity is addressed separately in [TRADEMARKS.md](TRADEMARKS.md).
