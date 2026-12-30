variable "region" {
  type    = string
  default = "eu-north-1"
}

variable "ssm_param_name" {
  description = "SecureString with the Anthropic API key; created by the owner, never by Terraform"
  type        = string
  default     = "/arcelik-agent/anthropic-key"
}

variable "model" {
  type    = string
  default = "claude-haiku-5-5"
}

variable "allowed_origin" {
  type    = string
  default = "https://alykhan34.github.io"
}

variable "reserved_concurrency" {
  description = "-1 = unreserved. The design's 2 is impossible here: the account's Lambda concurrency quota is 10 and AWS keeps 10 unreserved"
  type        = number
  default     = -1
}

variable "auth_user" {
  description = "chat username (secrets.auto.tfvars, gitignored)"
  type        = string
}

variable "auth_hash" {
  description = "SHA-256 hex of the chat password (secrets.auto.tfvars, gitignored); the password itself is only in .env"
  type        = string
  sensitive   = true
}

variable "alert_email" {
  description = "AWS Budget alert address (secrets.auto.tfvars, gitignored)"
  type        = string
}
