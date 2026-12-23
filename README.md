# rtcm-broadcaster

Quectel LC29H-BS の USB シリアル出力から RTCM 3.x を受け取り、CRC を検証して NTRIP Rev1 / Rev2 で配信します。基地局側に ROS 2 は不要です。

```text
LC29H-BS → USB シリアル → rtcm-broadcaster → LAN / Tailscale → ローバー
```

## セットアップと起動

Ubuntu 24.04、macOS、Windows で [uv](https://docs.astral.sh/uv/getting-started/installation/) をインストールし、リポジトリのルートで実行します。

```sh
uv python install 3.12
uv sync
uv run rtcm-broadcaster --list-ports
```

`config.example.toml` を `config.toml` にコピーします。Ubuntu / macOS では `cp`、Windows PowerShell では `Copy-Item` を使えます。`serial.port` に一覧に出たポートを指定します。例は Ubuntu の `/dev/ttyUSB0`、macOS の `/dev/cu.usbserial-…`、Windows の `COM3` です。

```sh
uv run rtcm-broadcaster --config config.toml
```

停止は Ctrl+C です。Ubuntu でポートの所有グループが `dialout` でアクセス権がない場合は、`sudo usermod -aG dialout "$USER"` を実行して再ログインしてください。

## Survey-in の初期検証

アンテナを空の見通しが良い場所に固定し、Caster と QGNSS を閉じてから実行します。通常の Caster 起動では受信機の設定を変更しません。必要な RTCM 出力は QGNSS などで事前に設定してください。

```sh
uv run rtcm-broadcaster status
uv run rtcm-broadcaster survey-in --duration 300 --accuracy 15
uv run rtcm-broadcaster status-output --rate 1
uv run rtcm-broadcaster save
```

`survey-in` は最低観測時間を 300 秒、3D 精度上限を 15 m に設定します。`status-output` は進捗通知を有効にし、`save` は PQTM 設定を受信機に永続化します。

保存成功後にボードの RST ボタンか、ボード指定の電源再投入手順で受信機をリセットします。再度 `status` を実行し、設定値と進捗を確認します。`Valid=1` は観測中、`Valid=2` は完了です。照会がタイムアウトする場合は `uv run rtcm-broadcaster firmware` で受信機の応答を確認できます。

コマンドの出典は [Quectel LC29H (BS) GNSS Protocol Specification V1.1](https://manuals.plus/m/9b299af8297405e4ca861908ea520172b3f0434b00593aa8795fff881e3843af) です。

## 既知の基地局座標を設定

Caster と QGNSS を閉じて、固定したアンテナの基準点を **WGS84 ECEF X・Y・Z（m）** で指定します。下の数値は書式例です。実際のアンテナ座標に置き換えてください。

```sh
uv run rtcm-broadcaster fixed --x=-2472446.4619 --y=4828304.1363 --z=3343730.2653
uv run rtcm-broadcaster save
```

保存成功後にボードを手動でリセットし、`uv run rtcm-broadcaster status` で `mode=2` と `configured_ecef_m` を確認します。Fixed モードでは Survey-in の待機は不要です。

## NTRIP 接続

既定は `127.0.0.1:2101/BASE` です。LAN / Tailscale 経由で使う場合は、`config.toml` の `ntrip.host` を基地局の LAN または Tailscale IP に変更し、ローバー側にその IP、ポート `2101`、マウントポイント `BASE` を設定します。

`ntrip.auth = true` を使う場合は、環境変数 `RTCM_BROADCASTER_USERNAME` と `RTCM_BROADCASTER_PASSWORD` を設定します。Basic 認証の通信には信頼できる LAN または Tailscale を使ってください。`config.toml` は Git の対象外です。

```sh
curl -i -H "Ntrip-Version: Ntrip/2.0" http://127.0.0.1:2101/
curl -D - --max-time 5 -H "Ntrip-Version: Ntrip/2.0" -o capture.rtcm3 http://127.0.0.1:2101/BASE
```

1 行目で Sourcetable、2 行目で配信を確認できます。配信は継続するため、5 秒後に curl がタイムアウトを報告するのは想定どおりです。Caster のログで `rtcm_B/s`、`rtcm_ID_Hz`、CRC エラー数を確認できます。Survey-in の完了とローバーの RTK Fixed は受信機側で確認してください。

## テスト

```sh
uv run pytest
uv run ruff check .
```
