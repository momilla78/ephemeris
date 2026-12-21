terraform {
  required_version = ">= 1.5.7"
  required_providers {
    # 6.x also applies default_tags to CloudFront Functions: on an upgrade from 5.x the
    # first plan adds the tags to the auth function, with its code unchanged.
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.4"
    }
  }

  # Partial configuration: bucket, key, region and lock table come from
  # backend.hcl (see backend.hcl.example), so no account id lives in code.
  #   terraform init -backend-config=backend.hcl
  backend "s3" {}
}

# Runs with whatever AWS credentials are active: use an SSO session with an
# admin permission set on the automation account before `terraform apply`.
provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project     = "cost-ledger"
      Environment = "shared"
      Owner       = var.owner
      ManagedBy   = "terraform"
    }
  }
}
