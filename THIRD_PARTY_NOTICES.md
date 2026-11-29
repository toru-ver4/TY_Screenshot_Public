# サードパーティーのライセンス

TY Screenshot 本体は [BSD 3-Clause](LICENSE) です。以下のコンポーネントには各著作権者のライセンスが適用されます。バイナリ ZIP 内の `THIRD_PARTY_LICENSES` にライセンス本文と著作権表示を収録しています。

## Qt、PySide6、Shiboken6

Qt 6.12.0 の Qt Core、Qt GUI、Qt Widgets、Windows プラットフォームプラグイン、PySide6 Essentials および Shiboken6 を GNU LGPL v3 の条件で使用しています。ライセンス本文は `THIRD_PARTY_LICENSES/Qt` 内の `LICENSES` にあり、関連するコードの著作権・ライセンス情報も同じフォルダーにあります。 [Qt のライセンス情報](https://doc.qt.io/qt-6.12/licensing.html) · [Qt のサードパーティー情報](https://doc.qt.io/qt-6.12/licenses-used-in-qt.html) · [Qt for Python](https://doc.qt.io/qtforpython-6/)

対応するソースは、バイナリを入手したリリースページの `TY_Screenshot_<version>_Qt_sources.zip` から無償で入手できます。ZIP 内の Qt Base と PySide セットアップのソースアーカイブは、Qt が提供する 6.12.0 の公式アーカイブです。このアプリは Qt の DLL や PySide6／Shiboken6 の拡張モジュールへ動的にリンクします。

改変したライブラリを使う場合は、配布フォルダーを複製し、互換性のある Windows x64 ビルドで対象ファイルを置き換えてから、複製側の `TY_Screenshot.exe` を起動してください。Qt の DLL、`pyside6.abi3.dll` と `shiboken6.abi3.dll` は実行ファイルの横、Python の拡張は `PySide6` と `shiboken6`、Qt の Windows プラグインは `PySide6/qt-plugins/platforms/qwindows.dll` にあります。Qt と PySide の ABI をそろえてください。実行ファイルに組み込まれた Python 側のコードも変更する場合は、バイナリ ZIP の `source` から、差し替えたライブラリを使ってアプリを再ビルドできます。ライブラリの改変や、その改変をデバッグするためのリバースエンジニアリングを許可します。 [Qt for Python のソースビルド](https://doc.qt.io/qtforpython-6/building_from_source/index.html)

## その他のコンポーネント

| コンポーネント | 配布内容とライセンス表示 |
| --- | --- |
| CPython 3.13 | CPython の Windows ランタイムと使用する標準ライブラリ。PSF 等のライセンスを `CPython` に収録。 |
| OpenSSL | CPython が使用する暗号ライブラリ。Apache 2.0 の本文と著作権表示を `OpenSSL-*` に収録。 |
| NumPy 2.5.5 | BSD 3-Clause。Windows wheel のライセンスには OpenBLAS、LAPACK、GCC ランタイム例外等の表示を含みます。配布時、NumPy 拡張モジュールの DLL 参照名を Windows にインストールされた Visual C++ ランタイムの名前に変更しています。 |
| Pillow 13.0.0 | HPND。Windows wheel に付属する、静的リンク先のライブラリ等の表示も収録。 |
| PyWinRT、typing_extensions | Windows Runtime の Python バインディングと実行時補助。ライセンスは各 wheel の表示を参照。 |
| Nuitka 4.3.5 | 生成コードに組み込まれるランタイムは AGPL v3 と Nuitka Runtime Library Exception の対象です。 |
| libavif v1.4.1 | 公式 Windows 版 `avifenc.exe`。libavif、libaom、dav1d、libyuv、libsharpyuv、libpng、zlib、libjpeg-turbo の表示を収録。版と由来は公式ビルドワークフローと `THIRD_PARTY_LICENSES/libavif` を参照。 |

Microsoft Visual C++ ランタイムは、Microsoft の配布元から個別に導入してください。 [Microsoft Visual C++ 再頒布可能パッケージ](https://learn.microsoft.com/ja-jp/cpp/windows/latest-supported-vc-redist) · [libavif の Windows リリースビルド](https://github.com/AOMediaCodec/libavif/blob/v1.4.1/.github/workflows/ci-windows-artifacts.yml)
