output "originals_bucket" { value = aws_s3_bucket.docs["originals"].bucket }
output "jobs_queue_url" { value = aws_sqs_queue.jobs.url }
output "db_endpoint" { value = aws_rds_cluster.db.endpoint }
output "cognito_user_pool_id" { value = aws_cognito_user_pool.users.id }
output "cognito_app_client_id" { value = aws_cognito_user_pool_client.web.id }
output "kms_key_arn" { value = aws_kms_key.data.arn }
