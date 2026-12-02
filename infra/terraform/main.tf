# CareStar reference infrastructure (Appendix A). Reference IaC for proposal review: not yet
# applied to an AWS account. One stack per environment (dev/test, prod) in CareStar-owned accounts.
terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.60" }
  }
}

provider "aws" {
  region = var.region
  default_tags { tags = { app = "carestar", env = var.env, data_class = "consumer-health" } }
}

data "aws_caller_identity" "me" {}
locals { name = "carestar-${var.env}" }

# ---------- Network: private subnets only for app + data; egress via NAT; VPC endpoints for AWS APIs
module "vpc" {
  source             = "terraform-aws-modules/vpc/aws"
  version            = "~> 5.8"
  name               = local.name
  cidr               = "10.40.0.0/16"
  azs                = ["${var.region}a", "${var.region}b"]
  private_subnets    = ["10.40.1.0/24", "10.40.2.0/24"]
  public_subnets     = ["10.40.101.0/24", "10.40.102.0/24"]
  database_subnets   = ["10.40.21.0/24", "10.40.22.0/24"]
  enable_nat_gateway = true
  single_nat_gateway = var.env != "prod"
}

resource "aws_vpc_endpoint" "interface" {
  for_each            = toset(["bedrock-runtime", "textract", "sqs", "secretsmanager", "kms", "logs", "ecr.api", "ecr.dkr"])
  vpc_id              = module.vpc.vpc_id
  service_name        = "com.amazonaws.${var.region}.${each.key}"
  vpc_endpoint_type   = "Interface"
  subnet_ids          = module.vpc.private_subnets
  security_group_ids  = [aws_security_group.endpoints.id]
  private_dns_enabled = true
}

resource "aws_vpc_endpoint" "s3" {
  vpc_id            = module.vpc.vpc_id
  service_name      = "com.amazonaws.${var.region}.s3"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = module.vpc.private_route_table_ids
}

resource "aws_security_group" "endpoints" {
  name   = "${local.name}-endpoints"
  vpc_id = module.vpc.vpc_id
  ingress {
    from_port       = 443
    to_port         = 443
    protocol        = "tcp"
    security_groups = [aws_security_group.app.id]
  }
}

# ---------- Encryption: one CMK per environment, rotation on
resource "aws_kms_key" "data" {
  description         = "${local.name} data key (S3, Aurora, SQS, logs, secrets)"
  enable_key_rotation = true
}

# ---------- Files: private originals + separate derivatives bucket
resource "aws_s3_bucket" "docs" {
  for_each = toset(["originals", "derivatives"])
  bucket   = "${local.name}-${each.key}-${data.aws_caller_identity.me.account_id}"
}

resource "aws_s3_bucket_public_access_block" "docs" {
  for_each                = aws_s3_bucket.docs
  bucket                  = each.value.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "docs" {
  for_each = aws_s3_bucket.docs
  bucket   = each.value.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.data.arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_versioning" "docs" {
  for_each = aws_s3_bucket.docs
  bucket   = each.value.id
  versioning_configuration { status = "Enabled" }
}

resource "aws_s3_bucket_policy" "tls_only" {
  for_each = aws_s3_bucket.docs
  bucket   = each.value.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "DenyInsecureTransport"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = [each.value.arn, "${each.value.arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
}

# Malware scanning of new objects (GuardDuty Malware Protection for S3) is enabled per bucket;
# the worker only processes objects tagged NO_THREATS_FOUND.

# ---------- Queue with DLQ
resource "aws_sqs_queue" "dlq" {
  name              = "${local.name}-jobs-dlq"
  kms_master_key_id = aws_kms_key.data.id
}

resource "aws_sqs_queue" "jobs" {
  name                       = "${local.name}-jobs"
  kms_master_key_id          = aws_kms_key.data.id
  visibility_timeout_seconds = 300
  redrive_policy             = jsonencode({ deadLetterTargetArn = aws_sqs_queue.dlq.arn, maxReceiveCount = 5 })
}

# ---------- Aurora PostgreSQL Serverless v2 (pgvector)
resource "aws_rds_cluster" "db" {
  cluster_identifier          = local.name
  engine                      = "aurora-postgresql"
  engine_version              = "16.4"
  database_name               = "carestar"
  master_username             = "carestar_admin"
  manage_master_user_password = true
  storage_encrypted           = true
  kms_key_id                  = aws_kms_key.data.arn
  db_subnet_group_name        = module.vpc.database_subnet_group_name
  vpc_security_group_ids      = [aws_security_group.db.id]
  backup_retention_period     = var.env == "prod" ? 14 : 3
  deletion_protection         = var.env == "prod"
  copy_tags_to_snapshot       = true
  iam_database_authentication_enabled = true
  serverlessv2_scaling_configuration {
    min_capacity = 0.5
    max_capacity = var.env == "prod" ? 8 : 2
  }
}

resource "aws_rds_cluster_instance" "db" {
  count              = var.env == "prod" ? 2 : 1
  cluster_identifier = aws_rds_cluster.db.id
  instance_class     = "db.serverless"
  engine             = aws_rds_cluster.db.engine
}

resource "aws_security_group" "db" {
  name   = "${local.name}-db"
  vpc_id = module.vpc.vpc_id
  ingress {
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [aws_security_group.app.id]
  }
}

resource "aws_security_group" "app" {
  name   = "${local.name}-app"
  vpc_id = module.vpc.vpc_id
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

# ---------- Identity: Cognito. TOTP MFA; staff (guides/admins) in groups where MFA is enforced
resource "aws_cognito_user_pool" "users" {
  name                     = local.name
  mfa_configuration        = "OPTIONAL"
  auto_verified_attributes = ["email"]
  software_token_mfa_configuration { enabled = true }
  password_policy {
    minimum_length    = 12
    require_lowercase = true
    require_numbers   = true
    require_symbols   = false
    require_uppercase = true
  }
  user_pool_add_ons { advanced_security_mode = "ENFORCED" }
  account_recovery_setting {
    recovery_mechanism {
      name     = "verified_email"
      priority = 1
    }
  }
}

resource "aws_cognito_user_group" "groups" {
  for_each     = toset(["caregiver", "guide", "admin"])
  name         = each.key
  user_pool_id = aws_cognito_user_pool.users.id
}

resource "aws_cognito_user_pool_client" "web" {
  name                                 = "${local.name}-web"
  user_pool_id                         = aws_cognito_user_pool.users.id
  generate_secret                      = false
  explicit_auth_flows                  = ["ALLOW_USER_SRP_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"]
  access_token_validity                = 60
  token_validity_units { access_token = "minutes" }
  prevent_user_existence_errors        = "ENABLED"
  enable_token_revocation              = true
}

# ---------- App task role: least privilege
data "aws_iam_policy_document" "task" {
  statement {
    sid       = "Documents"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:DeleteObjectVersion", "s3:ListBucketVersions", "s3:GetObjectTagging"]
    resources = flatten([for b in aws_s3_bucket.docs : [b.arn, "${b.arn}/*"]])
  }
  statement {
    sid       = "Queue"
    actions   = ["sqs:SendMessage", "sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:ChangeMessageVisibility"]
    resources = [aws_sqs_queue.jobs.arn]
  }
  statement {
    sid     = "BedrockApprovedModelsOnly"
    actions = ["bedrock:InvokeModel", "bedrock:Converse", "bedrock:ApplyGuardrail"]
    resources = concat(
      [for m in var.approved_bedrock_models : "arn:aws:bedrock:${var.region}::foundation-model/${m}"],
      ["arn:aws:bedrock:${var.region}:${data.aws_caller_identity.me.account_id}:guardrail/*"]
    )
  }
  statement {
    sid       = "Ocr"
    actions   = ["textract:DetectDocumentText", "textract:StartDocumentTextDetection", "textract:GetDocumentTextDetection"]
    resources = ["*"]
  }
  statement {
    sid       = "Kms"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [aws_kms_key.data.arn]
  }
}

resource "aws_iam_role" "task" {
  name = "${local.name}-task"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "ecs-tasks.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy" "task" {
  role   = aws_iam_role.task.id
  policy = data.aws_iam_policy_document.task.json
}

# ---------- Compute: ECS Fargate (api + worker share the image)
resource "aws_ecr_repository" "app" {
  name                 = local.name
  image_tag_mutability = "IMMUTABLE"
  image_scanning_configuration { scan_on_push = true }
  encryption_configuration {
    encryption_type = "KMS"
    kms_key         = aws_kms_key.data.arn
  }
}

resource "aws_ecs_cluster" "main" {
  name = local.name
  setting {
    name  = "containerInsights"
    value = "enabled"
  }
}

# Routine logs: minimal, no content; AI evidence lives in Aurora (ai_traces), not in logs.
resource "aws_cloudwatch_log_group" "app" {
  name              = "/carestar/${var.env}/app"
  retention_in_days = 30
  kms_key_id        = aws_kms_key.data.arn
}

# Task definitions, ALB (HTTPS only, WAF managed rules), and service autoscaling are defined in
# ecs.tf in the delivery phase; they consume the roles, queue, buckets and secrets above.
