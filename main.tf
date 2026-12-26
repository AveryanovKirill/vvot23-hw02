variable "cloud_id" {
  type        = string
  description = "Target Yandex Cloud ID"
  validation {
    condition     = can(regex("^[a-z0-9]+$", var.cloud_id))
    error_message = "Set cloud_id to your cloud ID in terraform.tfvars."
  }
}
variable "folder_id" {
  type        = string
  description = "Target folder ID for resources, SpeechKit and AI Studio"
  validation {
    condition     = can(regex("^[a-z0-9]+$", var.folder_id))
    error_message = "Set folder_id to your folder ID in terraform.tfvars."
  }
}

variable "prefix" {
  type    = string
  default = "vvot23"
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{0,14}[a-z0-9]$", var.prefix))
    error_message = "Use 2 to 16 lowercase characters, digits and internal hyphens."
  }
}
provider "yandex" {
  cloud_id  = var.cloud_id
  folder_id = var.folder_id
}

resource "yandex_storage_bucket" "notes" {
  bucket        = "${var.prefix}-notes-${var.folder_id}"
  folder_id     = var.folder_id
  force_destroy = true
  anonymous_access_flags {
    read        = false
    list        = false
    config_read = false
  }
  lifecycle_rule {
    id      = "${var.prefix}-remove-temp"
    enabled = true
    filter { prefix = "tmp/" }
    expiration { days = 1 }
  }
}

resource "yandex_message_queue" "failed" {
  name                      = "${var.prefix}-notes-failed"
  access_key                = sensitive(yandex_iam_service_account_static_access_key.keys["admin"].access_key)
  secret_key                = yandex_iam_service_account_static_access_key.keys["admin"].secret_key
  message_retention_seconds = 86400
}

resource "yandex_message_queue" "jobs" {
  name                       = "${var.prefix}-notes-jobs"
  access_key                 = sensitive(yandex_iam_service_account_static_access_key.keys["admin"].access_key)
  secret_key                 = yandex_iam_service_account_static_access_key.keys["admin"].secret_key
  visibility_timeout_seconds = 630
  message_retention_seconds  = 86400
  receive_wait_time_seconds  = 10
  redrive_policy = jsonencode({
    deadLetterTargetArn = yandex_message_queue.failed.arn
    maxReceiveCount     = 3
  })
}

data "archive_file" "code" {
  type        = "zip"
  source_dir  = "${path.module}/app"
  excludes    = ["__pycache__", "app/__pycache__"]
  output_path = "${path.module}/.terraform/notes.zip"
}

resource "yandex_function" "app" {
  for_each           = toset(["web", "worker"])
  name               = "${var.prefix}-notes-${each.key}"
  runtime            = "python312"
  entrypoint         = "${each.key}.handler"
  memory             = each.key == "web" ? 256 : 2048
  execution_timeout  = each.key == "web" ? 30 : 600
  concurrency        = 1
  service_account_id = yandex_iam_service_account.sa[each.key].id
  user_hash          = data.archive_file.code.output_sha256
  content { zip_filename = data.archive_file.code.output_path }
  environment = merge(
    { BUCKET = yandex_storage_bucket.notes.bucket, QUEUE = yandex_message_queue.jobs.id },
    each.key == "worker" ? { MODEL_URI = "gpt://${var.folder_id}/yandexgpt-lite/latest" } : {}
  )
  dynamic "secrets" {
    for_each = each.key == "web" ? toset(["ACCESS", "SECRET"]) : toset([])
    content {
      id                   = yandex_lockbox_secret.queue.id
      version_id           = yandex_lockbox_secret_version.queue.id
      key                  = secrets.key
      environment_variable = secrets.key
    }
  }
  depends_on = [yandex_lockbox_secret_iam_member.read, yandex_resourcemanager_folder_iam_member.roles]
}

resource "yandex_function_trigger" "jobs" {
  name = "${var.prefix}-notes-trigger"
  message_queue {
    queue_id           = yandex_message_queue.jobs.arn
    service_account_id = yandex_iam_service_account.sa["invoke"].id
    batch_size         = 1
    batch_cutoff       = 0
  }
  function {
    id                 = yandex_function.app["worker"].id
    service_account_id = yandex_iam_service_account.sa["invoke"].id
  }
}

resource "yandex_api_gateway" "notes" {
  name = "${var.prefix}-notes-api"
  spec = jsonencode({
    openapi = "3.0.0"
    info    = { title = "${var.prefix}-notes", version = "1.0" }
    paths = { for route, method in { "/" = "get", "/jobs" = "get", "/create" = "post", "/pdf" = "get" } :
      route => {
        (method) = {
          responses = { "default" = { description = "Application response" } }
          "x-yc-apigateway-integration" = {
            type               = "cloud_functions"
            function_id        = yandex_function.app["web"].id
            service_account_id = yandex_iam_service_account.sa["invoke"].id
          }
        }
      }
    }
  })
}
output "url" { value = "https://${yandex_api_gateway.notes.domain}/" }
output "bucket" { value = yandex_storage_bucket.notes.bucket }
