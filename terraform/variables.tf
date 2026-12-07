variable "aws_region" {
  type        = string
  description = "AWS region"
  default     = "us-east-1"
}

variable "table_name" {
  type        = string
  description = "Table name to monitor"
  default     = "Table_Transactions"
}

variable "database_name" {
  type        = string
  description = "Athena database"
  default     = "analytics_db"
}

variable "timestamp_column" {
  type        = string
  description = "Timestamp column"
  default     = "created_at"
}

variable "anthropic_api_key" {
  type        = string
  description = "Anthropic API key"
  sensitive   = true
  default     = ""
}

variable "langfuse_secret_key" {
  type        = string
  description = "Langfuse Secret Key"
  sensitive   = true
  default     = ""
}

variable "langfuse_public_key" {
  type        = string
  description = "Langfuse Public Key"
  default     = ""
}

variable "langfuse_base_url" {
  type        = string
  description = "Langfuse API host"
  default     = "https://us.cloud.langfuse.com"
}
