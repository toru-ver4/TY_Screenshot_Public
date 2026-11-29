# TY Screenshot

TY Screenshot は、Windows 11 向けの HDR スクリーンショットアプリです。このガイドでは、起動からスクリーンショットの撮影、編集、保存までの基本操作を説明します。

[Windows Graphics Capture](https://learn.microsoft.com/ja-jp/windows/apps/develop/media-authoring-processing/screen-capture) で、画面全体、ウィンドウ、指定した範囲を取得できます。編集から表示まで、色を浮動小数点で扱い、精度を保ちます。

## 起動前の確認

動作の前提は Windows 11 x64 と HDR 対応ディスプレイです。Windows の設定で「HDR を使用する」をオンにします。

[Microsoft Visual C++ 再頒布可能パッケージ（x64）](https://learn.microsoft.com/ja-jp/cpp/windows/latest-supported-vc-redist)も必要です。

マルチモニター環境での動作は実機で検証済みです。HDR がオフの環境と、複数 GPU を含む組み合わせは、実機での検証範囲外です。

> **実行ファイルは未署名です。**
>
> Microsoft Defender SmartScreen が警告を表示することがあります。Smart App Control などの設定によっては、起動がブロックされます。お使いの端末のポリシーに従ってください。

## 起動してスクリーンショットを撮る

1. リリースの Windows x64 ZIP を展開します。DLL やプラグインは、ZIP 内と同じフォルダー構成のままにします。
2. 展開したフォルダー内の `TY_Screenshot.exe` を開きます。
3. **PrintScreen** を押します。撮影が始まり、画面が静止します。予備キーは **Ctrl+Shift+F11** です。
4. 静止した画面で範囲を指定します。矢印キーで範囲を調整できます。

トレイだけで起動するには、`--tray` を指定します。

## 編集・保存・コピー

- 矢印、矩形、番号、ぼかし、テキスト、吹き出し、外枠を追加できます。
- 操作を元に戻したり、やり直したりできます（Undo／Redo）。カラーピッカーも使えます。
- 編集モードを HDR と SDR の間で切り替えられます。
- 保存形式は 16 ビット PNG または可逆 10 ビット AVIF です。クリップボードにコピーすると、画像は sRGB になります。

各機能の詳しい操作と色処理については、[操作マニュアルと色処理の仕様](documents/manual.html)を参照してください。

## 過去のスクリーンショットを再編集する

過去のスクリーンショットを開き直すと、撮影時の画像と最新の編集状態が読み込まれ、編集を続けられます。

「最近のキャプチャを表示」ボタンを押し、一覧から再編集したいスクリーンショットを選びます。

履歴はダウンロードフォルダー内の `TY Screenshot\Recent` に `.tycapture` ファイルとして保存されます。履歴を管理するときは、**履歴フォルダーを開く** を選びます。

スクリーンショットの取得と履歴の処理は、ローカルで行います。

## トレイに格納する・終了する

- トレイに格納するには、ウィンドウの閉じるボタンを押します。
- アプリを終了するには、トレイメニューの **終了** を選びます。

## ビルドとライセンス

- [ビルドと動作検証](documents/BUILD.md)
- [同梱コンポーネント、Qt のソース入手・差し替え手順](THIRD_PARTY_NOTICES.md)
- [アプリ本体の BSD 3-Clause ライセンス](LICENSE)

配布版では、Qt Core／Gui／Widgets、PySide6、Shiboken6 を使っています。これらのコンポーネントは GNU LGPL v3 の条件で提供します。ライセンス本文は配布 ZIP 内の `THIRD_PARTY_LICENSES`、対応するソースは同じリリースの `*_Qt_sources.zip` に収録しています。

## ドキュメントの編集

このリポジトリのドキュメントを作成・更新するときは、構成や手順の整理に `technical-documentation` を、日本語の表現を整えるために `natural-japanese` を使います。詳しくは [ドキュメント編集の方針](AGENTS.md) を参照してください。
