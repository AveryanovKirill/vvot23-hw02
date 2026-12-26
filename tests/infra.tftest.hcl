mock_provider "yandex" {}

variables {
  prefix    = "test23"
  folder_id = "b1g00000000000000000"
  cloud_id  = "b1g00000000000000001"
}

run "topology" {
  command = plan
  assert {
    condition     = yandex_function.app["worker"].environment["MODEL_URI"] == "gpt://b1g00000000000000000/yandexgpt-lite/latest" && !contains(keys(yandex_function.app["web"].environment), "MODEL_URI")
    error_message = "Only the worker must receive the folder-specific YandexGPT Lite URI."
  }
  assert {
    condition     = length(yandex_function.app) == 2 && yandex_function.app["worker"].execution_timeout < yandex_message_queue.jobs.visibility_timeout_seconds
    error_message = "Worker timeout must fit within the message visibility timeout."
  }
  assert {
    condition     = startswith(yandex_storage_bucket.notes.bucket, "test23-") && alltrue([for f in yandex_function.app : startswith(f.name, "test23-")])
    error_message = "Resource names must follow the configured prefix."
  }
  assert {
    condition     = alltrue([for a in yandex_storage_bucket.notes.anonymous_access_flags : !a.read && !a.list && !a.config_read])
    error_message = "The bucket must be private."
  }
  assert {
    condition     = length(yandex_function.app["web"].secrets) == 2 && length(yandex_function.app["worker"].secrets) == 0
    error_message = "Only the sender can access the writer credentials."
  }
}

run "other_folder" {
  command = plan
  variables {
    folder_id = "b1g00000000000000002"
    prefix    = "demo99"
  }
  assert {
    condition     = yandex_function.app["worker"].environment["MODEL_URI"] == "gpt://b1g00000000000000002/yandexgpt-lite/latest" && yandex_storage_bucket.notes.bucket == "demo99-notes-b1g00000000000000002"
    error_message = "The model and bucket must follow the target folder."
  }
}
