#!/usr/bin/env bash
# Build + deploy backend (SAM), then upload the website to S3 and refresh CloudFront.
# First run asks a few questions (sam deploy --guided). Keep the stack name below.
set -euo pipefail
cd "$(dirname "$0")"

STACK="${STACK:-xmas-exchange}"
REGION="${AWS_REGION:-ap-northeast-1}"

sam build
if [ ! -f samconfig.toml ]; then
  sam deploy --guided --stack-name "$STACK" --region "$REGION" --capabilities CAPABILITY_IAM
else
  sam deploy --no-fail-on-empty-changeset   # page-only updates have no backend changes
fi

out() {
  aws cloudformation describe-stacks --stack-name "$STACK" --region "$REGION" \
    --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text
}
API="$(out ApiUrl)"; BUCKET="$(out SiteBucketName)"; DIST="$(out DistributionId)"; SITE="$(out SiteUrl)"

printf 'window.API_URL = "%s";\n' "$API" > web/config.js
aws s3 sync web/ "s3://$BUCKET/" --delete --region "$REGION"
aws cloudfront create-invalidation --distribution-id "$DIST" --paths '/*' >/dev/null

echo
echo "🎄 分享給朋友： $SITE"
echo "🎅 主辦人頁面： $SITE/#host"
