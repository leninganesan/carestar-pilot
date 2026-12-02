variable "region" {
  type    = string
  default = "us-east-1"
}

variable "env" {
  type        = string
  description = "dev | test | prod"
}

variable "approved_bedrock_models" {
  type        = list(string)
  description = "Only these Bedrock model ids can be invoked (model allow-list = AI change control)."
  default     = ["qwen.qwen3-32b-v1:0", "amazon.titan-embed-text-v2:0"]
}
