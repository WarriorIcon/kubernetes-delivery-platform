terraform {
  backend "gcs" {
    prefix = "dev/platform"
  }
}
