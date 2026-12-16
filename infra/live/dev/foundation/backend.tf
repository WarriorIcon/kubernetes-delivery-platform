terraform {
  backend "gcs" {
    prefix = "dev/foundation"
  }
}
