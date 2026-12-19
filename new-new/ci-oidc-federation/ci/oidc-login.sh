#!/usr/bin/env bash
# oidc-login.sh <aws|azure|gcp> - trade a CI OIDC token for short-lived cloud credentials.
#
# Vendor CLIs only (aws / az / gcloud); no marketplace actions, no SDKs, no stored secrets.
# Token source, in order:
#   OIDC_TOKEN_FILE      a file holding the JWT (GitLab id_tokens, Azure DevOps OIDC request)
#   GitHub Actions       ACTIONS_ID_TOKEN_REQUEST_URL / _TOKEN (needs `permissions: id-token: write`)
# The token and the credentials are never echoed. Point the CLI config dirs at the job temp folder
# (the workflows do: AWS_SHARED_CREDENTIALS_FILE, AZURE_CONFIG_DIR, CLOUDSDK_CONFIG) so nothing
# outlives the job on a persistent runner.
#
# Env per vendor (identifiers, not secrets):
#   aws    AWS_ROLE_ARN, [AWS_REGION], [OIDC_AUDIENCE=sts.amazonaws.com]
#   azure  AZURE_CLIENT_ID, AZURE_TENANT_ID, [AZURE_SUBSCRIPTION_ID], [OIDC_AUDIENCE=api://AzureADTokenExchange]
#   gcp    GCP_WIF_PROVIDER (projects/<n>/locations/global/workloadIdentityPools/<p>/providers/<id>),
#          GCP_SERVICE_ACCOUNT, [OIDC_AUDIENCE=https://iam.googleapis.com/$GCP_WIF_PROVIDER]
set -euo pipefail
umask 077

vendor="${1:?usage: oidc-login.sh aws|azure|gcp}"
tmp="${RUNNER_TEMP:-${CI_BUILDS_DIR:-${AGENT_TEMPDIRECTORY:-/tmp}}}"
token_file="${OIDC_TOKEN_FILE:-$tmp/oidc.jwt}"

case "$vendor" in
  aws)   audience="${OIDC_AUDIENCE:-sts.amazonaws.com}" ;;
  azure) audience="${OIDC_AUDIENCE:-api://AzureADTokenExchange}" ;;
  gcp)   audience="${OIDC_AUDIENCE:-https://iam.googleapis.com/${GCP_WIF_PROVIDER:?GCP_WIF_PROVIDER is required}}" ;;
  *)     echo "unknown vendor: $vendor" >&2; exit 2 ;;
esac

if [ ! -s "$token_file" ]; then
  : "${ACTIONS_ID_TOKEN_REQUEST_URL:?no OIDC_TOKEN_FILE, and no GitHub OIDC endpoint (is id-token: write set?)}"
  curl -sSf --get --data-urlencode "audience=$audience" \
       -H "Authorization: bearer $ACTIONS_ID_TOKEN_REQUEST_TOKEN" "$ACTIONS_ID_TOKEN_REQUEST_URL" \
    | python3 -c 'import json,sys; sys.stdout.write(json.load(sys.stdin)["value"])' > "$token_file"
fi
[ -s "$token_file" ] || { echo "empty OIDC token" >&2; exit 1; }

case "$vendor" in
  aws)
    : "${AWS_ROLE_ARN:?AWS_ROLE_ARN is required}"
    creds="$(aws sts assume-role-with-web-identity \
              --role-arn "$AWS_ROLE_ARN" \
              --role-session-name "ci-${GITHUB_RUN_ID:-${CI_JOB_ID:-${BUILD_BUILDID:-local}}}" \
              --web-identity-token "file://$token_file" \
              --duration-seconds 3600 \
              --query 'Credentials.[AccessKeyId,SecretAccessKey,SessionToken]' --output text)"
    read -r akid secret session <<<"$creds"
    aws configure set aws_access_key_id "$akid" --profile ci
    aws configure set aws_secret_access_key "$secret" --profile ci
    aws configure set aws_session_token "$session" --profile ci
    [ -n "${AWS_REGION:-}" ] && aws configure set region "$AWS_REGION" --profile ci
    unset creds akid secret session
    AWS_PROFILE=ci aws sts get-caller-identity --query Arn --output text
    [ -n "${GITHUB_ENV:-}" ] && echo "AWS_PROFILE=ci" >> "$GITHUB_ENV"
    ;;
  azure)
    : "${AZURE_CLIENT_ID:?}" "${AZURE_TENANT_ID:?}"
    az login --service-principal --username "$AZURE_CLIENT_ID" --tenant "$AZURE_TENANT_ID" \
             --federated-token "$(cat "$token_file")" --allow-no-subscriptions --output none
    [ -n "${AZURE_SUBSCRIPTION_ID:-}" ] && az account set --subscription "$AZURE_SUBSCRIPTION_ID"
    az account show --query user.name --output tsv
    # Terraform azurerm reads the same token file: ARM_USE_OIDC=true ARM_OIDC_TOKEN_FILE_PATH=<file>
    if [ -n "${GITHUB_ENV:-}" ]; then
      { echo "ARM_USE_OIDC=true"; echo "ARM_OIDC_TOKEN_FILE_PATH=$token_file"
        echo "ARM_CLIENT_ID=$AZURE_CLIENT_ID"; echo "ARM_TENANT_ID=$AZURE_TENANT_ID"; } >> "$GITHUB_ENV"
    fi
    ;;
  gcp)
    : "${GCP_SERVICE_ACCOUNT:?GCP_SERVICE_ACCOUNT is required}"
    cred="$tmp/gcp-external-account.json"
    gcloud iam workload-identity-pools create-cred-config "$GCP_WIF_PROVIDER" \
      --service-account="$GCP_SERVICE_ACCOUNT" --credential-source-file="$token_file" \
      --output-file="$cred"
    gcloud auth login --cred-file="$cred" --quiet
    gcloud auth list --filter=status:ACTIVE --format='value(account)'
    [ -n "${GITHUB_ENV:-}" ] && echo "GOOGLE_APPLICATION_CREDENTIALS=$cred" >> "$GITHUB_ENV"
    ;;
esac
