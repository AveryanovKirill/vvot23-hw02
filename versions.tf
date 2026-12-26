terraform {
  backend "local" {}
  required_version = ">= 1.5.0"
  required_providers {
    archive = {
      source  = "hashicorp/archive"
      version = "2.8.1"
    }
    yandex = {
      source  = "yandex-cloud/yandex"
      version = "0.250.0"
    }
  }
}
