variable "aws_region" {
  description = "Region for the local cloud"
  type        = string
  default     = "us-east-1"
}

variable "endpoint_url" {
  description = "Floci endpoint. Makefile overrides it with http://floci:4566 for container runs"
  type        = string
  default     = "http://localhost:4566"
}

variable "bucket_name" {
  description = "S3 bucket for scraper results"
  type        = string
  default     = "quotes-results"
}

variable "queue_name" {
  description = "SQS queue for scrape jobs"
  type        = string
  default     = "quotes-jobs"
}