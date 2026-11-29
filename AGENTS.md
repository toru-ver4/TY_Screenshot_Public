# AGENTS.md

## ドキュメントの編集

このリポジトリ内でドキュメントを作成・更新するときは、作業前に該当するスキルの `SKILL.md` を読み、その指示に従ってください。

- `$technical-documentation` を使い、読者が目的の情報を見つけ、手順を理解できるように文書の構成を整えてください。定義ファイルは `.agents/skills/technical-documentation/SKILL.md` です。
- 日本語で書くときは `$natural-japanese` も使い、事実や意味を保ちながら表現を整えてください。定義ファイルは `.agents/skills/natural-japanese/SKILL.md` です。

各スキルの入手元とバージョンは [skills-lock.json](skills-lock.json) を参照してください。

### スキルを準備する

初めてドキュメントを編集するときは、Node.js と npm を用意し、リポジトリのルートで次のコマンドを実行してください。

```powershell
npx skills install --frozen-lockfile
```

実行後、`.agents/skills/` 内に両方の `SKILL.md` があることを確認してください。詳しくは [skills CLI の復元手順](https://github.com/vercel-labs/skills/blob/main/docs/commands.md#restore-skills-from-the-project-lock-file) を参照してください。
