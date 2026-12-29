# AWS deployment runbook (not deployed)

RelayFlow uses four independently controlled Fargate services and one
on-demand index setup task. Both CloudFormation documents are source
controlled and checked in CI without AWS credentials.

```mermaid
flowchart LR
    P[Trusted client] -->|HTTPS 443| ALB[Public ALB / ACM]
    ALB -->|8000 / private IP| API[Private API tasks]
    API -->|transaction| DB[(MongoDB Atlas)]
    DB --> O[Outbox publisher tasks]
    O --> Q[SQS standard queue]
    Q --> C[Consumer tasks]
    Q --> DLQ[SQS dead-letter queue]
    C -->|durable jobs| DB
    DB --> D[Delivery tasks]
    D -->|signed HTTPS 443| W[Registered receiver]
    O -.-> CW[CloudWatch Logs / EMF]
    C -.-> CW
    D -.-> CW
```

The foundation stack creates queues, private ECR and a bounded-retention
log group. The runtime stack imports those resources, creates the ECS
cluster, task definitions, least-privilege roles, service security groups,
TLS ALB and three CloudWatch alarms. Desired counts default to zero.
There is no implicit deployment from CI.

## Cost and approval gate

**Do not execute resource-creating commands until the account owner has
approved the region, budget and cleanup plan.** Local tests remain free of
managed AWS resources. A runtime stack with zero desired tasks still has an
ALB and alarms that cost money; an existing NAT gateway also has hourly cost.

Illustrative on-demand Linux/x86 estimate for us-east-1, 730 hours, one
0.25-vCPU/0.5-GB task per service, one two-AZ ALB, one zonal NAT with one
public IPv4 address and two SecretString secrets. No free credits assumed.

| Component | Calculation | USD/month |
| --- | --- | ---: |
| Four Fargate tasks | 4 × 730 × (0.25 × 0.04048 + 0.5 × 0.004445) | 36.04 |
| ALB fixed hourly charge | 730 × 0.0225 | 16.43 |
| ALB public IPv4 (assume two) | 2 × 730 × 0.005 | 7.30 |
| One zonal NAT (example rate) | 730 × 0.045 | 32.85 |
| NAT public IPv4 | 730 × 0.005 | 3.65 |
| Two Secrets Manager secrets | 2 × 0.40 | 0.80 |
| **Illustrative fixed subtotal** | before variable costs | **97.07** |

The subtotal excludes ALB LCUs ($0.008/LCU-hour example), NAT data, ECR
storage, logs, custom EMF metrics, alarms, SQS requests, Atlas, DNS/domain,
taxes, data transfer and additional tasks/IPs during deployments. Recalculate
with the AWS Pricing Calculator for your actual region and network. A
second NAT improves availability but substantially increases cost. Reusing
existing infrastructure changes incremental cost, not the account's bill.
Even one idle consumer polling every three seconds can generate about
876,000 receive requests in 730 hours, before other SQS traffic. Do not
assume Free Tier eligibility. For a timed 2-hour demo, the hourly fixed
components above are about $0.26 before prorated secrets, other usage and
provisioning/cleanup time. This is not a cost ceiling.

Official pricing references reviewed 29 December 2026:
https://aws.amazon.com/fargate/pricing/
https://aws.amazon.com/elasticloadbalancing/pricing/
https://aws.amazon.com/vpc/pricing/
https://aws.amazon.com/secrets-manager/pricing/
https://aws.amazon.com/sqs/pricing/
https://aws.amazon.com/cloudwatch/pricing/
https://aws.amazon.com/ecr/pricing/
https://calculator.aws/

## Prerequisites for an approved deployment

- AWS CLI v2 with an authorized, short-lived operator identity (e.g. SSO).
  Confirm the intended account and region using STS. The operator needs
  CloudFormation stack permissions and the required service/PassRole
  permissions. Do not give the application operator-wide privileges.
- Existing VPC with DNS enabled, at least two public subnets in distinct AZs
  (ALB routed via internet gateway), and private subnets with outbound NAT
  and no public task IPs. The template does not create networking or Atlas.
  Ensure network ACLs permit return traffic, DNS and the required ports.
- MongoDB Atlas replica set capable of transactions, TLS-enabled SRV URI,
  database-scoped read/write credentials that can create the required indexes.
  Allowlist only the static NAT egress IP(s); never allowlist 0.0.0.0/0.
  This template assumes Atlas standard TCP 27017 connections plus HTTPS 443
  to AWS and webhook destinations; adjust deliberately for another topology.
- Two existing Secrets Manager secrets in the same region/account,
  using the AWS-managed Secrets Manager key: a plain SecretString with the
  MongoDB URI and a plain SecretString with a persistent random signing key
  at least 32 bytes. Create via the AWS Console or approved secure process;
  never embed values in source, templates, CLI arguments or CI. Treat the
  signing key as persistent: changing it invalidates derived endpoint keys.
- Validated ACM certificate in the same region for your domain, plus DNS
  alias to ALB. Restrict ALB ClientCidr to the demo client's trusted network
  (e.g. its public /32). No HTTP listener; application credentials travel
  over TLS from clients; ALB-to-task HTTP remains private.
- Dedicated names; no existing conflicting exports/queues/repository.

## Validate and deploy only after approval

```powershell
uvx --from cfn-lint==1.64.0 cfn-lint -r us-east-1 --non-zero-exit-code error -t infra/aws/foundation.json infra/aws/runtime.json
aws sts get-caller-identity
```

The linter uses AWS resource schemas offline. STS only identifies the signed
in operator; neither command provisions infrastructure. The following
sections are an operator runbook, not commands for routine local development.
Verify every exit code and stop on any failed command.

### 1. Foundation and image

Choose names and region. Use an approved CloudFormation change set in the
console (or preview with `aws cloudformation deploy --no-execute-changeset`),
then execute only after reviewing resources. Example direct deploy:

```powershell
$Region = "us-east-1"
$Foundation = "relayflow-foundation"
$Runtime = "relayflow-runtime"
$Prefix = "relayflow-demo"

aws cloudformation deploy --region $Region --stack-name $Foundation --template-file infra/aws/foundation.json --parameter-overrides "NamePrefix=$Prefix"
if ($LASTEXITCODE) { throw "Foundation deployment failed" }

function Get-StackOutput($Stack, $Key) {
    $value = aws cloudformation describe-stacks --region $Region --stack-name $Stack --query "Stacks[0].Outputs[?OutputKey=='$Key'].OutputValue | [0]" --output text
    if ($LASTEXITCODE -or !$value -or $value -eq "None") { throw "Missing output $Key" }
    return $value
}

$Repository = Get-StackOutput $Foundation "RepositoryUri"
$Registry = ($Repository -split "/")[0]
$Tag = (git rev-parse HEAD).Trim()
aws ecr get-login-password --region $Region | docker login --username AWS --password-stdin $Registry
if ($LASTEXITCODE) { throw "ECR login failed" }
docker build --platform linux/amd64 -t "${Repository}:${Tag}" .
if ($LASTEXITCODE) { throw "Build failed" }
docker push "${Repository}:${Tag}"
if ($LASTEXITCODE) { throw "Push failed; immutable tags cannot be overwritten" }
$Digest = aws ecr describe-images --region $Region --repository-name $Prefix --image-ids "imageTag=$Tag" --query "imageDetails[0].imageDigest" --output text
if ($LASTEXITCODE -or $Digest -notmatch '^sha256:[0-9a-f]{64}$') { throw "Digest lookup failed" }
```

Review ECR scan findings. Reuse an already-pushed commit tag by resolving
its digest rather than pushing the same immutable tag again.

### 2. Runtime with all replicas stopped

Set the following variables to your existing approved resource identifiers
(not secrets). Abort if any is blank or still a placeholder.

```powershell
$Vpc = Read-Host "VPC ID"
$PublicSubnets = (Read-Host "Two public subnet IDs (comma separated)") -split ","
$PrivateSubnets = (Read-Host "Private subnet IDs (comma separated)") -split ","
$ClientCidr = Read-Host "Trusted client IPv4 CIDR"
$CertificateArn = Read-Host "ACM certificate ARN"
$MongoArn = Read-Host "Mongo URI secret ARN (not secret value)"
$KeyArn = Read-Host "Webhook master-key secret ARN (not secret value)"

$Params = @(
    "FoundationStackName=$Foundation"
    "VpcId=$Vpc"
    "PublicSubnets=$($PublicSubnets -join ',')"
    "PrivateSubnets=$($PrivateSubnets -join ',')"
    "ClientCidr=$ClientCidr"
    "CertificateArn=$CertificateArn"
    "MongoUriSecretArn=$MongoArn"
    "WebhookKeySecretArn=$KeyArn"
    "ImageDigest=$Digest"
    "ApiCount=0"
    "OutboxCount=0"
    "ConsumerCount=0"
    "DeliveryCount=0"
)
aws cloudformation deploy --region $Region --stack-name $Runtime --template-file infra/aws/runtime.json --capabilities CAPABILITY_IAM --parameter-overrides @Params
if ($LASTEXITCODE) { throw "Runtime deploy failed" }
```

### 3. Initialize database indexes before serving traffic

The dedicated one-off task uses the same digest, only the Mongo secret,
and no queue task role. It runs `python -m relayflow.indexes`. Wait for
STOPPED and verify the container exit code, not just task creation.

```powershell
$Cluster = Get-StackOutput $Runtime "ClusterName"
$IndexTask = Get-StackOutput $Runtime "IndexTaskDefinitionArn"
$WorkerSg = Get-StackOutput $Runtime "WorkerSecurityGroupId"
$Network = "awsvpcConfiguration={subnets=[$($PrivateSubnets -join ',')],securityGroups=[$WorkerSg],assignPublicIp=DISABLED}"

$Task = aws ecs run-task --region $Region --cluster $Cluster --task-definition $IndexTask --launch-type FARGATE --platform-version 1.4.0 --network-configuration $Network --query "tasks[0].taskArn" --output text
if ($LASTEXITCODE -or !$Task -or $Task -eq "None") { throw "Index task failed to launch" }
aws ecs wait tasks-stopped --region $Region --cluster $Cluster --tasks $Task
if ($LASTEXITCODE) { throw "Index task wait failed" }
$Exit = aws ecs describe-tasks --region $Region --cluster $Cluster --tasks $Task --query "tasks[0].containers[0].exitCode" --output text
if ($LASTEXITCODE -or $Exit -ne "0") { throw "Index task failed; inspect CloudWatch logs" }
```

Do not run the tenant provisioning CLI on an awslogs-enabled ECS task:
it prints the newly generated API key to stdout. Run it only in a trusted
operator terminal with authorized Atlas access and no transcript, using
the same Mongo database. Supply the URI through secure environment setup
(not a literal shell command), securely capture the key, then clear the
environment. Remove any temporary Atlas operator IP allowlist entry.

### 4. Start the four services

Update the stack with the same parameters except desired counts. The same
CloudFormation template is authoritative for deploys and scale-down.

```powershell
$RunningParams = @($Params | ForEach-Object {
    if ($_ -match '^(Api|Outbox|Consumer|Delivery)Count=0$') {
        $_ -replace '=0$', '=1'
    } else { $_ }
})
aws cloudformation deploy --region $Region --stack-name $Runtime --template-file infra/aws/runtime.json --capabilities CAPABILITY_IAM --parameter-overrides @RunningParams
if ($LASTEXITCODE) { throw "Service update failed" }
aws ecs list-services --region $Region --cluster $Cluster
```

Create/confirm the DNS alias to the ALB DNS output. Access only the
certificate's hostname with TLS validation enabled. Test `/health` and
`/ready`, provision an isolated tenant, then send one controlled event to
a receiver you own. Confirm committed state and attempts, use logs for
diagnostics, check queue metrics and DLQ/terminal-failure alarm state.
Never send production webhooks from a demonstration stack.

### 5. Operations and rollback

- CloudWatch Logs groups have a 14-day retention; EMF metrics are best-effort.
  The three alarms (visible DLQ, source age, terminal delivery failures)
  have no SNS actions by default; inspect alarm state or attach an approved
  notification target. Missing data is non-breaching, not proof of health.
- Inspect ECS service events, stopped reasons, ALB target health, queue
  backlog, MongoDB connectivity and task logs. `/ready` includes MongoDB;
  its failure may lead ECS to replace API tasks during a database outage.
- For a new deployment, push a new immutable commit tag, update ImageDigest
  in stack parameters, and review the change set. Rolling deployments can
  temporarily run twice the configured tasks. Re-run index setup before a
  feature relying on new indexes. ECS circuit breaker rolls back failed
  deployments when a prior completed deployment exists; it cannot roll back
  MongoDB data or external effects. Choose prior known-good digest for a
  manual rollback.
- Secrets Manager environment injection is a startup snapshot. Redeploy tasks
  after secrets rotate; changing the master key itself requires coordination
  with endpoint secret lifecycle. Do not log secret values.

## Cleanup after the approved demonstration

Set all four desired counts back to zero using the original Params. This
stops task compute but **does not stop ALB, NAT, IP or other ongoing costs**.
Inspect queue/ledger state and preserve required history/images. Delete the
runtime stack and wait for deletion (only your dedicated demo stack).
Then empty the dedicated ECR repository only after preserving needed images,
and delete the foundation stack and wait. The foundation deletes source/DLQ
messages and logs. Delete any separately-created demo secrets, Atlas artifacts,
DNS entries, NAT and Elastic IPs that are no longer needed, never shared
resources. Verify CloudFormation, ECS, ECR, EC2 NAT/IP, Secrets Manager, Atlas
and Billing consoles. Budget alarms notify; they do not stop resources.

## Limitations

This is a deployment-ready configuration candidate, not a verified deployed
service. The user must provide networking, DNS, secrets and Atlas; no
internet-wide API ingress or automatic scaling is enabled. Four small tasks
are a starting estimate, not a capacity guarantee. One NAT and one replica
each are not highly available. Durable delivery backlog lives in MongoDB,
not solely in SQS. This architecture has no WAF, multi-region failover or
managed data backup configured. Keep those out of the portfolio MVP.

Official implementation references:
https://docs.aws.amazon.com/AmazonECS/latest/developerguide/ecs-iam-role-overview.html
https://docs.aws.amazon.com/AmazonECS/latest/developerguide/secrets-envvar-secrets-manager.html
https://docs.aws.amazon.com/AmazonECS/latest/developerguide/fargate-tasks-services.html
https://docs.aws.amazon.com/AmazonECS/latest/developerguide/working-with-templates.html
https://docs.aws.amazon.com/AmazonECS/latest/developerguide/deployment-circuit-breaker.html
https://www.mongodb.com/docs/atlas/security/ip-access-list/
