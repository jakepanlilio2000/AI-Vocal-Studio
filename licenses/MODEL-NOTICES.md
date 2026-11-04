# UVR MDX-Net Inst HQ 3 — development use review

Checkpoint: `UVR-MDX-NET-Inst_HQ_3.onnx`, distributed by the UVR project through TRvlvr/model_repo. Credit **Ultimate Vocal Remover**, its developers **Anjok07 and aufr33**, and the original MDX implementation by **Kuielab / Woosung Choi**. Audio Separator integration is by **Nomad Karaoke / beveradb and contributors**.

The [UVR author's model-use statement](https://github.com/Anjok07/ultimatevocalremovergui/blob/a5f88453bfb2b38b05a965bcf67727243e0cbf19/README.md#license) directs third-party model users to honor MIT and credit the project/developers. That statement was the basis of the local development review; it is not a complete checkpoint-specific license package or automatic proof that weights inherit the application's/source project's license. The README was reviewed at commit `a5f88453bfb2b38b05a965bcf67727243e0cbf19`; its SHA256 is `393f5bc0c5152607b1b21b518309a8844cc9c7c1bb6c35d17797315e04dd3834`.

**Redistribution is not yet approved.** At review time the repository's LICENSE download endpoint returned 404. Before bundling the checkpoint, obtain/preserve the complete applicable license and copyright notice, confirm model-specific terms and attribution, and record explicit distribution clearance. Do not infer dataset/training-data clearance from the code license. The manifest records `redistribution_approved: false`.

Source and integrity:

- [Original release asset](https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/UVR-MDX-NET-Inst_HQ_3.onnx), 66,759,214 bytes.
- SHA256 `317554b07fe1ea5279a77f2b1520a41ea4b93432560c4ffd08792c30fddf9adc`, published in Audio Separator 0.48.0's `model-checksums.json` and independently matched to the downloaded original asset.
- Trusted wheel SHA256 `c97b3bedcd54b401c22df7d518284a9ed143f66071496347e9f8da9d32ca7aec` from PyPI release metadata.
- Model configuration comes from [pinned UVR parameter registry](https://raw.githubusercontent.com/TRvlvr/application_data/3826b05b570dbd4fbedbc807758803b35348ba1b/mdx_model_data/model_data_new.json), file SHA256 `1aca8f9bcc57233bc714029663a9ec2345d9c7721f91e5e08f46392a879c6a9a`, parameter key `55657dd70583b0fedfba5f67df11d711`. The UVR MD5 key identifies configuration only; SHA256 verifies the complete checkpoint.

No weights are committed or distributed with the repository. Installation is explicit and uses only this source, format, size and hash.

# Acceptance recording

**Let's Go Fishin' — Karissa Hobbs**, from *Age of Flowers*, supplied by the [Free Music Archive](https://freemusicarchive.org/music/Karissa_Hobbs/Age_of_Flowers/09_Lets_Go_Fishin), under [Creative Commons Attribution 3.0](https://creativecommons.org/licenses/by/3.0/).

The [librosa test-data copy](https://librosa.org/data/audio/Karissa_Hobbs_-_Lets_Go_Fishin.hq.ogg) and its [license notice](https://librosa.org/data/audio/Karissa_Hobbs_-_Lets_Go_Fishin.txt) were verified against upstream registry SHA256 values `85901bde0bc5f2cad28acb83487ccf99bd6908d7359f1a449fd799d8bebb3319` and `199bf3408b98916cd9d28a22b2b43c1935ab70072b46fa05c0b9f40e7882802e`, respectively. Local acceptance outputs are adaptations: a 12-second excerpt (40–52 seconds), converted to stereo PCM WAV, then separated into vocal/instrumental stems. Attribution applies to both outputs. Audio/results/fixture scripts remain local and excluded from public Git; public validation uses no private recording. This notice preserves attribution for retained local copies without distributing that audio.
