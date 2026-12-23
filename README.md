# rtcm-broadcaster — RTK-GNSS 基地局 NTRIP Caster

Quectel LC29HBSMD（LC29H-BS）の USB シリアル出力から RTCM 3.x を取り込み、CRC-24Q を通過した元のフレームを NTRIP Rev1 / Rev2 で配信します。Python 3.12 で動作し、基地局に ROS 2 は不要です。

```text
LC29H-BS → USB シリアル → RTCM フレーム抽出・CRC 検証
         → NTRIP Caster → LAN / Tailscale → ローバーの NTRIP クライアント → LC29H-EA
```

## GNSS の事前設定

QGNSS などで基地局の固定座標または Survey-in と、ローバーに必要な RTCM メッセージの出力を事前に設定してください。ローバー側の LC29HEAMD（LC29H-EA）には、NTRIP クライアントが受信した RTCM を入力します。

このアプリはシリアルからの読み取り専用です。Survey-in の操作や GNSS 設定コマンドの送信は行いません。Survey-in の進捗、基地局座標の妥当性、ローバーの RTK Float / Fixed は、QGNSS や受信機の測位出力で個別に確認してください。

## セットアップと起動

[uv の公式インストール手順](https://docs.astral.sh/uv/getting-started/installation/)に沿って uv を導入し、リポジトリのルートで操作します。

Ubuntu 24.04 / macOS の場合

```sh
uv python install 3.12
uv sync
uv run rtcm-broadcaster --list-ports
cp config.example.toml config.toml
# config.toml の serial.port を実際のポート名に変更
uv run rtcm-broadcaster --config config.toml
```

Ubuntu では `/dev/ttyUSB0` や `/dev/ttyACM0` が一般的です。USB アダプターに安定した `/dev/serial/by-id/` のパスがある場合は、再接続時の名前変更を避けるために使えます。ポートの所有グループが `dialout` でアクセス権がない場合は、次の実行後にログアウトして再ログインします。

```sh
sudo usermod -aG dialout "$USER"
```

macOS では一覧の `/dev/cu.usbserial-…` や `/dev/cu.usbmodem…` を指定します。

Windows PowerShell の場合

```powershell
uv python install 3.12
uv sync
uv run rtcm-broadcaster --list-ports
Copy-Item config.example.toml config.toml
# config.toml の serial.port を COM3 など実際のポート名に変更
uv run rtcm-broadcaster --config config.toml
```

Windows ではデバイス マネージャーの「ポート (COM と LPT)」でも確認できます。いずれの OS でも QGNSS などで設定を終えたらポートを解放し、Caster を起動します。停止は Ctrl+C です。

## TOML 設定

```toml
[serial]
port = "/dev/ttyUSB0"
baudrate = 115200

[ntrip]
host = "127.0.0.1"
port = 2101
mountpoint = "BASE"
auth = false

[logging]
level = "INFO"
interval = 5.0
```

- `serial.port` にはポート一覧で確認した名前を指定します。ボーレートは受信機と合わせます。
- `ntrip.mountpoint` は大文字と小文字を区別します。既定のストリームのパスは `/BASE` です。
- `logging.interval` は秒です。既定の INFO ログに接続・切断と定期統計が出ます。
- `auth = true` を使う場合は、起動プロセスに環境変数 `RTCM_BROADCASTER_USERNAME` と `RTCM_BROADCASTER_PASSWORD` を設定します。Bash では `export`、PowerShell では `$env:` で環境変数を設定できます。認証情報は ASCII の印字可能文字を使い、ユーザー名のコロンは避けます。認証はストリームに適用され、Sourcetable は公開されます。ローカルの `config.toml` は Git の対象外です。

## LAN / Tailscale からの接続

既定の `127.0.0.1` は基地局内での確認用です。LAN の場合は `ntrip.host` に基地局の LAN IP、Tailscale の場合は基地局の Tailscale IP を指定して再起動します。両方のインターフェースで受ける場合は `0.0.0.0` を指定し、OS のファイアウォールや Tailscale のアクセス制御で許可範囲を限定してください。

ローバーには到達先の基地局 IP、TCP ポート `2101`、マウントポイント `BASE` を設定します。Basic 認証の認証情報は HTTP 自体では暗号化されないため、信頼できる LAN または Tailscale 内で使用します。

## NTRIP クライアントで確認

基地局内で確認する場合の例です。別端末ではホストを基地局の IP に置き換えます。PowerShell では `curl.exe` として実行できます。

```sh
curl -i -H "Ntrip-Version: Ntrip/2.0" http://127.0.0.1:2101/
curl -D - --max-time 5 -H "Ntrip-Version: Ntrip/2.0" -o capture.rtcm3 http://127.0.0.1:2101/BASE
```

最初の応答に `STR;BASE;` と `ENDSOURCETABLE` があることを確認します。配信確認では `HTTP/1.1 200 OK` と `Content-Type: gnss/data` が返り、基地局が RTCM を出力していれば保存ファイルが増えます。ストリームは継続するため、5 秒で打ち切ると curl はタイムアウトを報告します。認証有効時は配信確認に `--user rover`（ユーザー名は適宜変更）を追加するとパスワード入力が求められます。

Rev1 は `ICY 200 OK` を解釈できる NTRIP クライアントで確認してください。Rev2 は接続終了で境界を示す HTTP ストリームです。どちらもクライアントの接続後に受信したフレームを送信します。送信待ちがアプリのバッファ上限または書き込みタイムアウトに達したクライアントは切断します。

## ログとトラブルシューティング

- **ポートが見つからない、開けない**。一覧、USB ケーブル、ポートのアクセス権、他アプリによる占有を確認します。切断後は約 2 秒ごとに同じポート名で再試行します。OS が別のポート名を割り当てた場合は設定を変更して再起動します。
- **シリアル受信量はあるが RTCM 受信量がゼロ**。`serial_B/s` は全入力、`rtcm_B/s` は CRC を通過したフレームのバイト数です。基地局の RTCM 出力設定とボーレートを確認します。`crc_errors_total` が増え続ける場合は USB ケーブルや接続も確認します。
- **配信中に補正が途切れる**。`last_rtcm_age` と `rtcm_ID_Hz` で基地局からの受信間隔と ID 別の出現頻度を確認します。低速クライアントの切断が記録されていれば、ローバー側の読み取り速度とネットワークを確認します。
- **ローバーから接続できない**。bind アドレス、TCP ポート、ファイアウォール、Tailscale のアクセス制御、マウントポイントと認証情報を確認します。
- **補正は届くが Fixed にならない**。基地局座標と Survey-in の状態、ローバー側の RTCM 入力、出力メッセージ ID、両受信機の衛星観測状態を確認します。運用前に LAN / Tailscale の使用経路で、想定する最大距離約 1 km における補正の受信と測位状態を実測してください。

## テストと Lint

```sh
uv sync
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

テストは RTCM バイト列、モックシリアル、ループバック TCP を使います。ROS 2 の環境を読み込んだシェルで外部の pytest プラグインが自動検出される場合、Ubuntu では `env -u PYTHONPATH uv run pytest` で実行できます。
