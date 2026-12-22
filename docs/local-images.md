# ローカル画像生成

通常・暗号化のどちらのチャットでも、写真添付の隣の星のボタンで開きます。日本語などで描きたいものを2,000文字以内で説明し、モデルと正方形の一辺（512、768、1024ピクセル）を選びます。1回につきPNG画像が1枚できます。再生成では前の画像を残し、説明を変えると新しい分岐ができます。

- 「おまかせ」は利用できるZ-Image-Turbo（写真向け）とFLUX.2 Klein 4B（汎用）から選びます。
- Anima Turboは管理者本人が趣味・個人的な試用のために明示的に選んだ場合だけ使用します。第三者へのサービス提供や業務には使いません。[ライセンス](https://huggingface.co/circlestone-labs/Anima/blob/main/LICENSE.md)を確認し、配布元のライセンスとNOTICEをモデルに添えて保管してください。
- [魔界ブログ](makai.md)の挿絵にはZ-Image-Turboを使います。チャットや添付の内容をブログには渡しません。

## 権限・処理・保存

- 管理者以外は「画像生成」と「ファイル添付」の両方の権限が必要です。暗号化アカウントは解除後に使えます。外部の画像生成サービスを有効にする必要はありません。
- 生成用の説明だけをローカルの言語モデルが英語の描写に整え、画像生成に使います。スレッド履歴や添付ファイルは渡しません。生成時に説明と画像はサーバーで平文処理されます。プロンプトや生成画像は生成コマンドの引数、画像のメタデータ、作業用の永続ファイルには残しません。
- 生成後、通常チャットでは通常の会話・ファイルとして保存します。一時チャットではメモリ上に保持します。暗号化チャットではブラウザーで暗号化して保存します。ダウンロードした画像は平文です。保存後の画像や説明は元のチャットと同じ共有・削除・バックアップの対象です。
- 利用者からの生成依頼はチャットと同じ順番待ちに入ります。生成中は全枠を確保し、1枚ごとに画像モデルを解放します。空きVRAMが6 GiB未満、空きRAMが9 GiB未満、または測定できないときは開始しません。混雑時の待ち時間は含めず、画像処理は150秒、指示の変換を含めて210秒で中断します。

## 実行環境

Linuxの単一ワーカーとNVIDIA Vulkan、BBSと同じローカルQwen構成で、`LAN_CHAT_LOCAL_GPU=true`、`LAN_CHAT_QUEUE_SLOTS` は実際の並列数に合わせます。実行ファイルと重みはGitと公開ディレクトリの外に置き、運用者のみ変更可能にします。配置先はデータディレクトリと同じ親の下の `illustration` です。`LAN_CHAT_IMAGE_DIR` で変更できます。

- `bin/` に [stable-diffusion.cpp のVulkan版](https://github.com/leejet/stable-diffusion.cpp/releases/tag/master-1282-96eeca1)の `sd-cli` と共有ライブラリを配置します。ドライバーは `/usr/share/vulkan/icd.d/nvidia_icd.json` を使用します。
- `weights/` に以下のファイルを配置します。検証した3組の重みは計約14.4 GiBです。取得時にはリビジョン、ファイルサイズ、配布元のSHA-256を照合してください。3点そろわないモデルは一覧から外れます。廃止時は生成が終わってから対象を退避します。過去の画像はそのまま読めます。

| 配置名 | 検証した配布元とリビジョン | 配布ファイル |
| --- | --- | --- |
| `z.gguf` | [leejet/Z-Image-Turbo-GGUF @ c61c0e42](https://huggingface.co/leejet/Z-Image-Turbo-GGUF/tree/c61c0e422dc8b541b7548cf33a4ef8302b0f8085) | `z_image_turbo-Q4_K.gguf` |
| `z-encoder.gguf` | [unsloth/Qwen3-4B-Instruct-2507-GGUF @ a06e946b](https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/tree/a06e946bb6b655725eafa393f4a9745d460374c9) | `Qwen3-4B-Instruct-2507-Q4_K_M.gguf` |
| `z-vae.safetensors` | [Comfy-Org/Z-Image-Turbo @ 6fc90a3b](https://huggingface.co/Comfy-Org/Z-Image-Turbo/tree/6fc90a3b1b653e935a0d175e260736de25b84df5) | `split_files/vae/ae.safetensors` |
| `flux.gguf` | [manishdashsharma/flux2-klein-4b-gguf @ 37899b12](https://huggingface.co/manishdashsharma/flux2-klein-4b-gguf/tree/37899b123f28719962abcbd2a259eef6fd28c787) | `flux-2-klein-4b-q4_0.gguf` |
| `flux-encoder.gguf` | [manishdashsharma/flux2-klein-4b-gguf @ 37899b12](https://huggingface.co/manishdashsharma/flux2-klein-4b-gguf/tree/37899b123f28719962abcbd2a259eef6fd28c787) | `Qwen3-4B-Q4_K_S.gguf` |
| `flux-vae.safetensors` | [manishdashsharma/flux2-klein-4b-gguf @ 37899b12](https://huggingface.co/manishdashsharma/flux2-klein-4b-gguf/tree/37899b123f28719962abcbd2a259eef6fd28c787) | `flux2-vae.safetensors` |
| `anima.gguf` | [Pentium95/Anima-Turbo-v1.2-GGUF @ 3fa3bdb6](https://huggingface.co/Pentium95/Anima-Turbo-v1.2-GGUF/tree/3fa3bdb6c237cd3abcdc0087e163ed4effe10db1) | `anima-turbo-v1.2-Q8_0.gguf` |
| `Anima-LICENSE.md` | [Pentium95/Anima-Turbo-v1.2-GGUF @ 3fa3bdb6](https://huggingface.co/Pentium95/Anima-Turbo-v1.2-GGUF/tree/3fa3bdb6c237cd3abcdc0087e163ed4effe10db1) | `LICENSE.md` |
| `Anima-NOTICE` | [Pentium95/Anima-Turbo-v1.2-GGUF @ 3fa3bdb6](https://huggingface.co/Pentium95/Anima-Turbo-v1.2-GGUF/tree/3fa3bdb6c237cd3abcdc0087e163ed4effe10db1) | `NOTICE` |
| `anima-encoder.safetensors` | [circlestone-labs/Anima @ 1bb9a04f](https://huggingface.co/circlestone-labs/Anima/tree/1bb9a04f43992ebb2ad28bcdb79bf14fc6ddf101) | `split_files/text_encoders/qwen_3_06b_base.safetensors` |
| `anima-vae.safetensors` | [circlestone-labs/Anima @ 1bb9a04f](https://huggingface.co/circlestone-labs/Anima/tree/1bb9a04f43992ebb2ad28bcdb79bf14fc6ddf101) | `split_files/vae/qwen_image_vae.safetensors` |
