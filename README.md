# NFCReader

NFCタグの情報を読み取って表示する、読み取り専用のAndroidアプリです。

## インストール

1. [GitHub Releases](https://github.com/Atsumi3/NFCReader/releases/latest)からAPKをダウンロードします。
2. NFC対応のAndroid端末でAPKを開き、画面の案内に沿ってインストールします。インストールがブロックされた場合は、APKを開いたアプリからのインストールを許可してください。

新しい署名付きAPKは、`develop` ブランチへの更新時にパッチバージョンを上げて GitHub Releases に自動公開されます。公開バージョンは、既存の SemVer タグと `gradle.properties` のバージョンの高い方を基準に決まります。更新した `gradle.properties` は Release タグが指す専用コミットに記録され、`develop` にはバージョン更新コミットを追加しません。
