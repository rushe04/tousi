# 株指標 説明画像メーカー

日本株の銘柄コードと指標を入力し、APIで取得した数値を参照画像の上に正確に合成してPNG保存するローカルアプリです。画像内の数値や説明文はCanvasで後から描くため、画像生成AIの文字崩れを避けます。アプリ用の参照画像は `static/assets/character.jpg` です。

## 使い方

1. `.env.example` を `.env` にコピーし、使うAPIキーを設定します。
2. 依存パッケージを入れます。

```powershell
python -m pip install -r requirements.txt
```

3. サーバーを起動します。

```powershell
python app.py
```

または、Windows Explorerから `start_app.cmd` を開きます。

4. ブラウザで `http://127.0.0.1:8765` を開きます。

## データ取得

- J-Quants API V2: 株価、出来高を取得します。環境変数は `JQUANTS_API_KEY` です。
- EDINET DB API: 企業検索、EPS、BPS、ROE、売上・利益などを取得します。環境変数は `EDINETDB_API_KEY` です。
- APIキーが未設定、対象指標が欠損、または契約プランで取得できない場合は、画像と画面に「取得不可」として表示します。

## 出力

`outputs/` にPNGと確認用JSONを保存します。

```text
outputs/{銘柄コード}_{指標}_{YYYYMMDD}.png
outputs/{銘柄コード}_{指標}_{YYYYMMDD}.json
```

このアプリの表示内容は学習用の情報整理であり、投資助言・売買推奨ではありません。
