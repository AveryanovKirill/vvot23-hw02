locals {
  roles = {
    admin  = ["ymq.admin"]
    writer = ["ymq.writer"]
    invoke = ["ymq.reader", "functions.functionInvoker"]
    web    = ["storage.uploader"]
    worker = ["storage.editor", "ai.speechkit-stt.user", "ai.languageModels.user"]
  }
}
resource "yandex_iam_service_account" "sa" {
  for_each = local.roles
  name     = "${var.prefix}-notes-${each.key}"
}
resource "yandex_resourcemanager_folder_iam_member" "roles" {
  for_each = merge([for user, roles in local.roles : {
    for role in roles : "${user}-${role}" => { user = user, role = role }
  }]...)
  folder_id   = var.folder_id
  member      = "serviceAccount:${yandex_iam_service_account.sa[each.value.user].id}"
  role        = each.value.role
  sleep_after = each.value.user == "admin" ? 30 : 5
}
resource "yandex_iam_service_account_static_access_key" "keys" {
  for_each           = toset(["admin", "writer"])
  service_account_id = yandex_iam_service_account.sa[each.key].id
  description        = "${var.prefix}-notes-${each.key}"
  depends_on         = [yandex_resourcemanager_folder_iam_member.roles]
}
resource "yandex_lockbox_secret" "queue" {
  name = "${var.prefix}-notes-writer"
}
resource "yandex_lockbox_secret_version" "queue" {
  secret_id = yandex_lockbox_secret.queue.id
  entries {
    key        = "ACCESS"
    text_value = sensitive(yandex_iam_service_account_static_access_key.keys["writer"].access_key)
  }
  entries {
    key        = "SECRET"
    text_value = yandex_iam_service_account_static_access_key.keys["writer"].secret_key
  }
}
resource "yandex_lockbox_secret_iam_member" "read" {
  secret_id   = yandex_lockbox_secret.queue.id
  role        = "lockbox.payloadViewer"
  member      = "serviceAccount:${yandex_iam_service_account.sa["web"].id}"
  sleep_after = 10
}
