output "bucket_name" {
  description = "Bucket where the scraper stores results"
  value       = aws_s3_bucket.results.bucket
}

output "queue_url" {
  description = "URL of the jobs queue"
  value       = aws_sqs_queue.jobs.url
}