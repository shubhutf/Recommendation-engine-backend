#!/bin/bash
# Run in AWS CloudShell from the repository root:  bash infra/deploy.sh [branch]
set -euo pipefail
BRANCH=${1:-main}; STACK=restock
if ! aws ssm get-parameter --name /restock/MONGODB_URI >/dev/null 2>&1; then
  read -rsp "MongoDB connection string (hidden while you type): " URI; echo
  aws ssm put-parameter --name /restock/MONGODB_URI --type SecureString --value "$URI" >/dev/null
fi
VPC=$(aws ec2 describe-vpcs --filters Name=is-default,Values=true --query 'Vpcs[0].VpcId' --output text)
TYPE=${INSTANCE_TYPE:-t3.micro}
ZONES=$(aws ec2 describe-instance-type-offerings --location-type availability-zone --filters "Name=instance-type,Values=$TYPE" --query 'InstanceTypeOfferings[].Location' --output text | tr '\t' ',')
SUBNET=$(aws ec2 describe-subnets --filters "Name=vpc-id,Values=$VPC" "Name=availability-zone,Values=$ZONES" --query 'Subnets[0].SubnetId' --output text)
aws cloudformation deploy --stack-name $STACK --template-file infra/cloudformation.yaml --capabilities CAPABILITY_IAM \
  --parameter-overrides VpcId="$VPC" SubnetId="$SUBNET" Branch="$BRANCH" InstanceType="$TYPE" --no-fail-on-empty-changeset
out() { aws cloudformation describe-stacks --stack-name $STACK --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text; }
for f in ranker.ubj metadata.json; do aws s3 cp "ml-service/artifacts/$f" "s3://$(out ModelBucket)/models/current/$f"; done
URL="https://$(out Ip | tr . -).sslip.io/api/v1"
echo; echo "ACTION: in MongoDB Atlas > Network Access, allow this IP address now: $(out Ip)"; echo
echo "Server is installing itself. Waiting for $URL/health (up to 15 minutes)..."
for _ in $(seq 90); do curl -fsS -m 8 "$URL/health" 2>/dev/null && break; sleep 10; done
curl -fsS "$URL/health" >/dev/null || { echo; echo "Not up yet. Read the log: aws ssm start-session --target $(out InstanceId), then: sudo tail -50 /var/log/cloud-init-output.log"; exit 1; }
# The server may have started before the model reached S3, so reload the ranker once.
aws ssm send-command --instance-ids "$(out InstanceId)" --document-name AWS-RunShellScript --parameters 'commands=["docker restart restock-ranker-1"]' >/dev/null
echo; echo "Live: $URL"; echo "Set VITE_API_BASE_URL=$URL in Vercel and redeploy the frontend."
