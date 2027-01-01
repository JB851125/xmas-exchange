# 🎄 ㄅㄆㄇ 注音交換禮物 — Serverless gift-exchange game on AWS

A no-signup party game: everyone writes a zhuyin riddle for a gift (e.g. ㄇㄎㄅ = 馬克杯) with an optional
hint and secret answer. After the host draws, each person anonymously gets someone else's riddle,
guesses what it means and buys it (their guess is saved too).

On the day, gifts go into a pool, tagged only with their riddle. The host draws one at a time from the
host page (`#host`) while a TV shows `#party`. Whoever is drawing can redraw if it's their own riddle or
the gift they bought. "Reveal" then shows who wrote it, who bought it, the buyer's guess and the answer.

## 中文簡介

為朋友聚會做的注音交換禮物網站，不用註冊就能玩：每個人用注音出一題禮物謎語，抽籤後匿名拿到別人的題目，
猜猜是什麼再去買，聚會當天由主辦人揭曉。

- **架構**：S3 + CloudFront、API Gateway、Lambda（Python）、DynamoDB，用 AWS SAM 一次部署
- **抽籤**：洗牌後串成一圈，不會抽到自己，也不會兩人剛好互抽
- **隱私**：個人代碼只存 SHA-256 雜湊，揭曉前 API 不會回傳出題者和答案
- **測試**：用 moto 模擬 DynamoDB，不需要 AWS 帳號就能跑

## Architecture

```
 Browser ──HTTPS──▶ CloudFront ──OAC──▶ S3 (index.html, config.js)
    │
    └────HTTPS──▶ API Gateway (HTTP API, throttled) ──▶ Lambda (Python 3.12, arm64) ──▶ DynamoDB (on-demand)
```

| Service | Why |
|---|---|
| S3 + CloudFront (OAC) | Private bucket; only CloudFront can read it. HTTPS link to share |
| API Gateway HTTP API | Cheaper/simpler than REST API; CORS + throttling (10 rps, burst 20) |
| Lambda | One function, small router (`src/app.py`) |
| DynamoDB | Single-table design, `pk` = `META` or `P#<id>` |
| SAM / CloudFormation | Whole stack is Infrastructure as Code |

**How "no account" works:** on joining, each person gets a random personal code. Only its SHA-256 hash is stored.
The code (kept in their browser) lets them edit their entry or see their match from another device.
The host uses a password set at deploy time (`AdminKey`, stored as a Lambda env var — fine for a party,
use Secrets Manager / SSM for anything real).

**Draw algorithm:** shuffle everyone, then each person draws the riddle of the next one in the shuffled loop:
nobody draws their own, and no two people simply swap. The API never returns a riddle's writer or answer
until the host reveals.

## Deploy

Needs: AWS CLI (configured), SAM CLI, Python 3.12.

```bash
chmod +x deploy.sh
./deploy.sh          # first run: answer the guided questions, set AdminKey (8+ chars)
```

It prints the share link and the host link (`.../#host`). The first CloudFront deploy takes ~5–10 min.
Re-run `./deploy.sh` after any change.
`samconfig.toml` and `web/config.js` are generated on deploy and are not committed.

## Run locally (no AWS)

```bash
pip install "moto[dynamodb]" boto3
python3 local_server.py        # http://localhost:8000  — host password: local-host
python3 tests/test_app.py      # backend tests
```

## Cost

Within the AWS Free Tier for a party-sized group (a few hundred requests). DynamoDB on-demand + Lambda + HTTP API
cost fractions of a cent beyond that.

## Tear down

```bash
aws s3 rm "s3://$(aws cloudformation describe-stacks --stack-name xmas-exchange \
  --query "Stacks[0].Outputs[?OutputKey=='SiteBucketName'].OutputValue" --output text)" --recursive
sam delete --stack-name xmas-exchange
```

## Ideas for v2
- Multiple events (`pk = EVENT#<id>#P#<id>`) so anyone can host their own
- Exclusions (couples can't draw each other)
- Email/LINE notification after the draw (SES / LINE Messaging API)
- Custom domain with Route 53 + ACM
- CI/CD with GitHub Actions + OIDC role
