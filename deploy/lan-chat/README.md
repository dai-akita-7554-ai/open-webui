# LAN Chat 1.4 運用メモ

対象は既存の Open WebUI と llama.cpp b12844 のユーザーサービスです。チャットは Qwen3.5-122B-A10B のみ、文書検索は従来の Qwen3-Embedding-0.6B を使用します。利用方法は [画像について質問する](../../docs/vault-features.md#画像について質問する) を参照してください。

## 既存サーバーでの更新

リポジトリのルートで次を実行します。開発用Python環境、Node.js 22、インストール済みの node_modules と static/pyodide、Playwright・httpx・Chromiumを使います。開発環境の位置が異なる場合は LAN_CHAT_PYTHON、LAN_CHAT_BROWSER_PYTHON、LAN_CHAT_CHROMIUM に実行ファイルの絶対パスを指定してください。Node.js は PATH から参照できます。

1. 開発中は `bash scripts/test-lan-chat.sh` を実行します。空の一時DBでバックエンドを検証し、Vitestを実行します。LAN_CHAT_BASE で比較元を指定できます。省略時は親コミットから直近のリリースタグを探します。画面だけの変更は警告、テストがないガイド記事や判定の不一致は失敗です。
2. 変更をコミットしたら `bash scripts/release-lan-chat.sh --check` でリリース候補を検証します。作業ツリーに未コミットの変更があると停止します。候補を一時ディレクトリに展開し、一括テスト、オフラインビルド、配信バージョンの照合、通常・暗号化アカウントのブラウザー試験を行います。モデルはローカルの模擬応答、アカウントと資料は試験専用です。失敗した場合は修正して再実行します。
3. 合格した同一コミットを lan-chat に統合し、注釈付きの lan-chat-vMAJOR.MINOR.PATCH タグを付けます。利用がないことを確認して `bash scripts/release-lan-chat.sh --deploy` を実行します。再検証が完了すると、サーバー固有の切り替え処理に検証済みのディレクトリと完全なコミットIDを渡します。途中の失敗では切り替えを呼び出しません。
4. サーバー固有のインストーラーは `~/lan-chat/install-tested-release` に保管し、単独で実行しません。旧版とバックアップを保持し、サービス停止中にデータを退避して復元を検証します。切り替え後は配信版、DB、既存データと起動検査の結果を確認します。旧版への復帰はリリースごとに保存した設定とチェック対象のコミットIDを使用します。運用データを古いDBで上書きしないでください。

開発中のテストは手動で開始します。更新コマンドでは必ず自動実行します。ファイルを直接上書きした場合は検査されません。

## サービス名とアイコン

- 通常・暗号化チャットのサイドバーは同じ名称と画像を使います。名称は `lan-chat-web.service` のローカル環境変数 `WEBUI_NAME` で設定します。未設定なら「Open WebUI」、例えば `WEBUI_NAME=LAN Chat` なら標準の処理で「LAN Chat (Open WebUI)」になります。設定を反映するには Web サービスの再起動が必要です。画像の変更は不要です。
- 画像の指定がなければ標準の画像を使います。独自画像はリポジトリ外の `~/lan-chat/branding/icon.png` に置きます。任意で起動画面専用の `splash.png` と `splash-dark.png` を同じ場所に置けます。各画像は正方形の静止 PNG（512 × 512 推奨、最大 4096 × 4096）を使用してください。指定したディレクトリで icon.png が見つからない場合や画像の形式が違う場合はビルドを中止します。
- `--check` と `--deploy` は開発用 Python 環境の Pillow を使い、ビルド用の一時コピーでタブ、サイドバー、起動画面、ホーム画面用の画像を生成します。別のディレクトリを使う場合は両方で同じ `LAN_CHAT_BRANDING_DIR` を指定します。変更は次のリリースから反映されます。標準に戻すにはディレクトリを退避して環境変数を解除し、次のリリースを作成します。
- 独自の名称や画像を使う前に [LICENSE 第4項](../../LICENSE) の条件を確認してください。ブラウザーに配信される画像には公開可能な素材を使います。

## 初回導入

1. 稼働版のコミット、モデル設定、ユーザーサービス、秘密情報、TLS、静的ファイル、アップロード、SQLite とベクトル索引をサービス停止中に保護された場所へ退避します。SQLite の整合性、外部キーと復元したファイルのハッシュを確認します。運用データはコミットしません。
2. このディレクトリから `bash prepare-model` を実行します。既存の分割ファイルを再利用し、不足分を指定リビジョンから取得して SHA-256 を検証します。保存先は `~/lan-chat/models/Qwen3.5-122B-A10B` です。通常運用はオフラインで行えます。
3. 推論が空いているときに旧ルーターの `trial-router.conf` を退避し、同梱の `lan-chat-model.service` をユーザーサービスに配置します。Web UI を停止して `python3 default-model.py ~/lan-chat` で既定値のみ更新します。環境変数と SQLite が一致することを確認してください。既存の会話は書き換えません。
4. リリースの Git コミットからフロントエンドをビルドします。対応する backend と build を同じリリースに置き、Web サービスの PYTHONPATH、FRONTEND_BUILD_DIR、WEBUI_BUILD_HASH を同時に切り替えます。既存の PDF キューと索引管理の起動スクリプトを維持します。
5. `probe.py` を `~/lan-chat/check.py` に置き、`~/lan-chat/check.env` には `EXPECTED_REVISION=` に続けて配信する完全なコミット ID を記載します。チェック用サービスを配置し、下記を実行します。ネットワークが遅れて起動する環境では HTTPS サービスの失敗時再起動も有効にします。

```sh
loginctl enable-linger "$USER"
systemctl --user daemon-reload
systemctl --user add-wants default.target lan-chat-{embedding,model,web,https,check}.service
systemctl --user restart lan-chat-embedding lan-chat-model lan-chat-web lan-chat-https
systemctl --user restart lan-chat-check
tail ~/lan-chat/startup-check.log
```

起動ログの PASS 行はブート ID と配信コミットを含みます。GPU ドライバー、GPU 上の両プロセス、モデル一覧、画像認識、埋め込み、HTTPS、DB、暗号化 API の未認証拒否を確認します。GPU ドライバー更新後に NVML 不整合があれば、インストール済みの次回起動カーネル用モジュールを確認し、作業を保存して保守時間に再起動します。

## 画像の文字認識

通常・暗号化チャットはループバック上の 122B に送る直前に画像を自動解析します。既存の rapidocr と onnxruntime を使い、CPU で処理します。rapidocr パッケージの models に PP-OCRv6_det_small.onnx と PP-OCRv6_rec_small.onnx を用意してください。実行時にモデルをダウンロードしません。認識に失敗したときは画像解析を継続します。プレビューから「画像内の文字を表示」を選び、画像と認識結果を照合できます。

## 負荷と復旧

- 65,536 トークン、同時推論1件。4枚の画像だけで約16,400トークンを使う場合があります。応答が遅いときは生成待ちと GPU 空き容量を確認します。容量が足りない場合はまず 32,768 トークンで再検証します。
- Web UI の切り戻しでは Web サービス停止後に直前のリリース設定と検証用コミット ID を復元し、データは保持して再起動します。今回の変更に DB スキーマ移行はありません。画像機能だけに問題がある場合はプロジェクターの指定を外し、`--no-mmproj` でテキスト推論を維持します。その間、画像の起動検査は失敗します。
- 旧ルーターまで戻す場合は、退避したモデル設定と32Bの重みを用意してから Web サービス停止中に `python3 default-model.py ~/lan-chat --rollback` を実行します。32B廃止後は Web UI だけの切り戻しが最短です。DB を過去のコピーで上書きすると新しい会話が失われるため、別の場所で検証してから必要なデータのみ復旧します。

## 旧モデルの登録解除

本番での検証後、データベースの新しいバックアップを保管し、Web UI 停止中に `python3 retire-model.py ~/lan-chat/web-data/webui.db` を実行します。旧モデルの登録と対応する利用権限のみを削除します。過去の回答のモデル名は保持します。Web UI を再起動し、通常ユーザーでも 122B のみ利用できることを確認してから旧ルーター設定と 32B ファイルを撤去します。旧構成に戻す場合、登録と権限は削除前のバックアップから該当行だけ復元します。
