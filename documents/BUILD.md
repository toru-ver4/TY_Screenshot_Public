# TY Screenshot を Windows x64 でビルドする

ソースから配布 ZIP を作り、展開したアプリの動作を確認する手順です。

- [ビルド前の準備](#ビルド前の準備)
- [環境を整えてテストする](#環境を整えてテストする)
- [配布 ZIP を作る](#配布-zip-を作る)
- [展開したアプリを検証する](#展開したアプリを検証する)
- [GitHub Releases に公開する](#github-releases-に公開する)

## ビルド前の準備

- Windows 11 x64
- [CPython 3.13 x64](https://www.python.org/downloads/windows/)。配布版のビルドでは 3.13.17 を使用しました。
- [Microsoft Visual C++ 再頒布可能パッケージ（x64）](https://learn.microsoft.com/ja-jp/cpp/windows/latest-supported-vc-redist)
- 依存パッケージやビルド用ツールを取得するためのインターネット接続

表示とキャプチャーを検証するときは、HDR 対応ディスプレイを使い、Windows の HDR を有効にします。

## 環境を整えてテストする

リポジトリのルート、または配布 ZIP 内の `source` フォルダーで PowerShell を開きます。仮想環境を作った後は、その環境の Python を直接指定するので、有効化は不要です。

1. 仮想環境を作成します。

   ```powershell
   py -3.13 -m venv .venv
   ```

2. 依存パッケージをインストールします。

   ```powershell
   .\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
   ```

   この手順で Nuitka と Zig も入ります。

3. libavif のツールを準備します。

   ```powershell
   .\.venv\Scripts\python.exe tools\setup_codecs.py
   ```

   このスクリプトは libavif の公式 Windows アーカイブを取得し、その SHA-256 をあらかじめ指定された値と照合します。アプリは AVIF のエンコーダーを使い、テストはデコーダーを使います。

4. テストを実行します。

   ```powershell
   .\.venv\Scripts\python.exe -m pytest -q
   ```

   FFmpeg が `PATH` にあれば、AVIF の画素値を独立に検証するテストも実行できます。

5. ソースからアプリを起動します。

   ```powershell
   .\.venv\Scripts\python.exe run.py
   ```

## 配布 ZIP を作る

セットアップと同じフォルダーで、ビルドコマンドを実行します。

```powershell
.\.venv\Scripts\python.exe tools\build.py
```

ビルドすると、`dist` に次のファイルができ、各 ZIP の SHA-256 が表示されます。Windows x64 版 ZIP 内のアプリは未署名です。

| ファイル | 内容 |
| --- | --- |
| `TY_Screenshot_<version>_Windows_x64.zip` | アプリ、必要な DLL、エンコーダー、文書、アプリのソースとライセンス |
| `TY_Screenshot_<version>_Qt_sources.zip` | 同梱する Qt Base、PySide6、Shiboken6 に対応する Qt 公式ソースアーカイブ |

初回ビルドでは、Nuitka が必要とする DLL 調査ツールを取得します。配布 ZIP を作るときは、同梱する Qt に対応するソースと、追加のライセンス文を取得します。

### 再圧縮する

再圧縮だけを行う場合は、次のコマンドを実行します。

```powershell
.\.venv\Scripts\python.exe tools\package.py
```

## 展開したアプリを検証する

Windows x64 版 ZIP のトップフォルダーを一時フォルダーに展開します。展開したトップフォルダーで PowerShell を開きます。

### HDR の書き出しと履歴を確認する

`--smoke-test` を実行して終了コードを確認します。このテストでは、アプリが画面に低輝度の画像を表示し、HDR の PNG／AVIF 出力と、履歴ファイルの保存・読み戻しを確認します。

```powershell
$smoke = Start-Process .\TY_Screenshot.exe -ArgumentList '--smoke-test --diagnostics-dir smoke' -Wait -PassThru
$smoke.ExitCode
```

### HDR と SDR のキャプチャーを検証する

`--verify-capture` を実行して終了コードと `capture-check.json` を確認します。アプリは最大 1,000 nits の合成パッチを短時間表示し、自分のウィンドウを HDR と SDR でキャプチャーします。その後、ウィンドウを隠し、画素値、画像の保存、クリップボードへのコピーを検証します。

> **実行前の注意**
>
> 検証中はアプリのウィンドウを他のウィンドウで覆わないでください。この検証で、クリップボードは合成画像で上書きされます。

```powershell
$hdr = Start-Process .\TY_Screenshot.exe -ArgumentList '--verify-capture --diagnostics-dir hdr-check' -Wait -PassThru
$hdr.ExitCode
Get-Content .\hdr-check\capture-check.json
```

## GitHub Releases に公開する

公開する場合は、[配布 ZIP の一覧](#配布-zip-を作る)にある**両方の ZIP** を同じリリースに添付します。

診断出力と Nuitka レポートには、実行環境の情報が含まれることがあります。
