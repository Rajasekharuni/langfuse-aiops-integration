#!/usr/bin/env bash
# ==============================================================================
# Deployment Script: Langfuse Integration with AIOps
# ==============================================================================
set -euo pipefail

AWS_REGION="${AWS_REGION:-us-east-1}"
AWS_ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)

TABLE_NAME="${TABLE_NAME:-Table_Transactions}"
DATABASE_NAME="${DATABASE_NAME:-analytics_db}"
TIMESTAMP_COLUMN="${TIMESTAMP_COLUMN:-created_at}"
ATHENA_WORKGROUP="${ATHENA_WORKGROUP:-primary}"

FUNCTION_NAME="aiops-${TABLE_NAME,,}-langfuse-monitor"
ROLE_NAME="${FUNCTION_NAME}-role"
POLICY_NAME="${FUNCTION_NAME}-policy"

SNS_ALERT_TOPIC_NAME="aiops-${TABLE_NAME,,}-alerts"
SNS_ESCALATE_TOPIC_NAME="aiops-${TABLE_NAME,,}-escalations"
SCHEDULE_NAME="aiops-${TABLE_NAME,,}-hourly-trigger"

SSM_STATE_PARAM="/aiops/${TABLE_NAME,,}/state"
SSM_API_KEY_PARAM="/aiops/anthropic-api-key"
SSM_LANGFUSE_SECRET_PARAM="/aiops/langfuse-secret-key"

echo "=========================================================================="
echo "Deploying Langfuse AIOps Monitor for: ${TABLE_NAME}"
echo "Region: ${AWS_REGION} | Account: ${AWS_ACCOUNT_ID}"
echo "=========================================================================="

# 1. Create S3 Bucket for Athena Results
S3_BUCKET_NAME="aiops-table-monitor-athena-${AWS_ACCOUNT_ID}-${AWS_REGION}"
if ! aws s3api head-bucket --bucket "${S3_BUCKET_NAME}" 2>/dev/null; then
    echo "Creating S3 bucket: ${S3_BUCKET_NAME}..."
    if [ "${AWS_REGION}" = "us-east-1" ]; then
        aws s3api create-bucket --bucket "${S3_BUCKET_NAME}" --region "${AWS_REGION}"
    else
        aws s3api create-bucket --bucket "${S3_BUCKET_NAME}" --region "${AWS_REGION}" \
            --create-bucket-configuration LocationConstraint="${AWS_REGION}"
    fi
fi

# 2. Create SNS Topics
SNS_ALERT_ARN=$(aws sns create-topic --name "${SNS_ALERT_TOPIC_NAME}" --region "${AWS_REGION}" --query TopicArn --output text)
SNS_ESCALATE_ARN=$(aws sns create-topic --name "${SNS_ESCALATE_TOPIC_NAME}" --region "${AWS_REGION}" --query TopicArn --output text)

# 3. State & Secrets in SSM
if ! aws ssm get-parameter --name "${SSM_STATE_PARAM}" --region "${AWS_REGION}" 2>/dev/null; then
    aws ssm put-parameter --name "${SSM_STATE_PARAM}" --value '{"status": "OK", "consecutive_breaches": 0}' --type "String" --region "${AWS_REGION}"
fi

if [ -n "${LANGFUSE_SECRET_KEY:-}" ]; then
    echo "Saving LANGFUSE_SECRET_KEY to SSM (${SSM_LANGFUSE_SECRET_PARAM})..."
    aws ssm put-parameter --name "${SSM_LANGFUSE_SECRET_PARAM}" --value "${LANGFUSE_SECRET_KEY}" --type "SecureString" --overwrite --region "${AWS_REGION}"
fi

# 4. Package Lambda
BUILD_DIR=$(mktemp -d)
trap 'rm -rf "${BUILD_DIR}"' EXIT

cp src/monitor.py "${BUILD_DIR}/"
cp src/claude_analyzer.py "${BUILD_DIR}/"
cp src/sanitizer.py "${BUILD_DIR}/"
cp src/langfuse_tracer.py "${BUILD_DIR}/"

pip install -r src/requirements.txt -t "${BUILD_DIR}" --platform manylinux2014_x86_64 --only-binary=:all: --quiet || \
pip install -r src/requirements.txt -t "${BUILD_DIR}" --quiet

(cd "${BUILD_DIR}" && zip -r -q "${OLDPWD}/function.zip" .)

# 5. Create IAM Role
TRUST_POLICY='{
  "Version": "2012-10-17",
  "Statement": [{"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"}, "Action": "sts:AssumeRole"}]
}'

if ! aws iam get-role --role-name "${ROLE_NAME}" 2>/dev/null; then
    aws iam create-role --role-name "${ROLE_NAME}" --assume-role-policy-document "${TRUST_POLICY}"
    sleep 5
fi

POLICY_DOC=$(cat <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {"Effect": "Allow", "Action": ["logs:*", "athena:*", "glue:*"], "Resource": "*"},
    {"Effect": "Allow", "Action": ["ssm:GetParameter", "ssm:PutParameter"], "Resource": "arn:aws:ssm:${AWS_REGION}:${AWS_ACCOUNT_ID}:parameter/aiops/*"},
    {"Effect": "Allow", "Action": ["sns:Publish"], "Resource": ["${SNS_ALERT_ARN}", "${SNS_ESCALATE_ARN}"]},
    {"Effect": "Allow", "Action": ["s3:*"], "Resource": ["arn:aws:s3:::${S3_BUCKET_NAME}", "arn:aws:s3:::${S3_BUCKET_NAME}/*"]}
  ]
}
EOF
)

aws iam put-role-policy --role-name "${ROLE_NAME}" --policy-name "${POLICY_NAME}" --policy-document "${POLICY_DOC}"
ROLE_ARN="arn:aws:iam::${AWS_ACCOUNT_ID}:role/${ROLE_NAME}"
sleep 5

# 6. Create / Update Lambda
ENV_VARS="Variables={TABLE_NAME=${TABLE_NAME},DATABASE_NAME=${DATABASE_NAME},TIMESTAMP_COLUMN=${TIMESTAMP_COLUMN},ATHENA_WORKGROUP=${ATHENA_WORKGROUP},ATHENA_OUTPUT_S3=s3://${S3_BUCKET_NAME}/,SSM_STATE_PARAM=${SSM_STATE_PARAM},SSM_API_KEY_PARAM=${SSM_API_KEY_PARAM},SSM_LANGFUSE_SECRET_PARAM=${SSM_LANGFUSE_SECRET_PARAM},LANGFUSE_PUBLIC_KEY=${LANGFUSE_PUBLIC_KEY:-},LANGFUSE_BASE_URL=${LANGFUSE_BASE_URL:-https://us.cloud.langfuse.com},SNS_ALERT_TOPIC_ARN=${SNS_ALERT_ARN},SNS_ESCALATE_TOPIC_ARN=${SNS_ESCALATE_ARN},THRESHOLD_MIN_RECORDS=0,ESCALATION_HOURS=2}"

if aws lambda get-function --function-name "${FUNCTION_NAME}" --region "${AWS_REGION}" 2>/dev/null; then
    aws lambda update-function-code --function-name "${FUNCTION_NAME}" --zip-file "fileb://function.zip" --region "${AWS_REGION}"
    aws lambda update-function-configuration --function-name "${FUNCTION_NAME}" --timeout 120 --memory-size 256 --environment "${ENV_VARS}" --region "${AWS_REGION}"
else
    aws lambda create-function --function-name "${FUNCTION_NAME}" --runtime python3.11 --role "${ROLE_ARN}" --handler monitor.lambda_handler --timeout 120 --memory-size 256 --zip-file "fileb://function.zip" --environment "${ENV_VARS}" --region "${AWS_REGION}"
fi

rm -f function.zip
echo "Deployment Complete for ${FUNCTION_NAME}!"
