# Supply the bucket name privately after the initial local bootstrap.
terraform {
  backend "gcs" {
    prefix = "dev/bootstrap"
  }
}
