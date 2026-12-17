# All scenarios plan against the mock provider. No service is deployed.
mock_provider "google" {
  mock_resource "google_service_account" {
    override_during = plan
    defaults = {
      email = "kdp-dev-run@example-dev-000001.iam.gserviceaccount.com"
    }
  }
}

variables {
  project_id = "example-dev-000001"
  phase      = "stable"
}

run "initial_deployment" {
  command = plan

  assert {
    condition = (
      google_project_service.run.service == "run.googleapis.com" &&
      google_project_service.run.project == var.project_id &&
      !google_project_service.run.disable_on_destroy &&
      output.service_name == "kdp-dev-hello" &&
      output.region == "us-central1" &&
      module.service.image == var.stable_image &&
      var.stable_image != var.candidate_image &&
      length(output.traffic) == 1 && output.traffic["LATEST"] == 100
    )
    error_message = "Create the authenticated dev service on the stable image with one initial route."
  }
}

run "stage_without_traffic" {
  command = plan

  variables {
    phase           = "stage"
    stable_revision = "kdp-dev-hello-00001-abc"
  }

  assert {
    condition = (
      module.service.image == var.candidate_image &&
      length(output.traffic) == 1 &&
      output.traffic[var.stable_revision] == 100
    )
    error_message = "The candidate template must leave all requests on the recorded stable revision."
  }
}

run "canary" {
  command = plan

  variables {
    phase              = "canary"
    stable_revision    = "kdp-dev-hello-00001-abc"
    candidate_revision = "kdp-dev-hello-00002-def"
  }

  assert {
    condition = (
      module.service.image == var.candidate_image &&
      output.traffic[var.stable_revision] == 90 &&
      output.traffic[var.candidate_revision] == 10
    )
    error_message = "The first split must direct 10 percent to the recorded candidate."
  }
}

run "equal_split" {
  command = plan

  variables {
    phase              = "half"
    stable_revision    = "kdp-dev-hello-00001-abc"
    candidate_revision = "kdp-dev-hello-00002-def"
  }

  assert {
    condition = (
      module.service.image == var.candidate_image &&
      output.traffic[var.stable_revision] == 50 &&
      output.traffic[var.candidate_revision] == 50
    )
    error_message = "Both named revisions should receive half the traffic."
  }
}

run "promote_candidate" {
  command = plan

  variables {
    phase              = "promote"
    stable_revision    = "kdp-dev-hello-00001-abc"
    candidate_revision = "kdp-dev-hello-00002-def"
  }

  assert {
    condition = (
      module.service.image == var.candidate_image &&
      length(output.traffic) == 1 &&
      output.traffic[var.candidate_revision] == 100
    )
    error_message = "Promotion should send all requests to B by name."
  }
}

run "rollback_traffic_only" {
  command = plan

  variables {
    phase              = "rollback"
    stable_revision    = "kdp-dev-hello-00001-abc"
    candidate_revision = "kdp-dev-hello-00002-def"
  }

  assert {
    condition = (
      module.service.image == var.candidate_image &&
      length(output.traffic) == 1 &&
      output.traffic[var.stable_revision] == 100
    )
    error_message = "Rollback should route to A while retaining the template for B."
  }
}

run "sample_pair_with_custom_identity" {
  command = plan

  variables {
    service_name = "preview"
    account_id   = "preview-runtime"
    region       = "us-east1"
  }

  assert {
    condition = (
      output.service_name == "preview" && output.region == "us-east1" &&
      module.service.image == var.stable_image &&
      startswith(var.stable_image, "us-docker.pkg.dev/google-samples/") &&
      startswith(var.candidate_image, "us-docker.pkg.dev/google-samples/")
    )
    error_message = "Operators can choose their own deployment identity and region with the sample pair."
  }
}

run "custom_service" {
  command = plan
  variables {
    service_name    = "orders"
    account_id      = "orders-runtime"
    region          = "us-east1"
    stable_image    = "example.invalid/orders@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    candidate_image = "example.invalid/orders@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  }
  assert {
    condition     = output.service_name == "orders" && output.region == "us-east1" && module.service.image == var.stable_image
    error_message = "The initial release must use the configured service, region and stable digest."
  }
}

run "custom_canary" {
  command = plan
  variables {
    service_name       = "orders"
    account_id         = "orders-runtime"
    region             = "us-east1"
    stable_image       = "example.invalid/orders@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    candidate_image    = "example.invalid/orders@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    phase              = "canary"
    stable_revision    = "orders-00001-abc"
    candidate_revision = "orders-00002-def"
  }
  assert {
    condition = (
      module.service.image == var.candidate_image &&
      output.traffic[var.stable_revision] == 90 &&
      output.traffic[var.candidate_revision] == 10
    )
    error_message = "Split traffic between the selected service's own revisions."
  }
}

run "reject_foreign_revision" {
  command = plan
  variables {
    service_name    = "orders"
    phase           = "stage"
    stable_revision = "kdp-dev-hello-00001-abc"
  }
  expect_failures = [var.stable_revision]
}

run "reject_stable_without_candidate" {
  command = plan
  variables {
    stable_image = "example.invalid/orders@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  }
  expect_failures = [var.candidate_image]
}

run "reject_candidate_without_stable" {
  command = plan
  variables {
    candidate_image = "example.invalid/orders@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  }
  expect_failures = [var.candidate_image]
}

run "reject_same_content" {
  command = plan
  variables {
    stable_image    = "example.invalid/orders@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    candidate_image = "mirror.invalid/orders@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
  }
  expect_failures = [var.candidate_image]
}

run "reject_unpinned_candidate_before_deployment" {
  command = plan
  variables {
    stable_image    = "example.invalid/orders@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    candidate_image = "example.invalid/orders:latest"
  }
  expect_failures = [var.candidate_image]
}

run "reject_missing_original" {
  command = plan
  variables {
    phase = "stage"
  }
  expect_failures = [var.stable_revision]
}

run "reject_missing_candidate" {
  command = plan
  variables {
    phase           = "canary"
    stable_revision = "kdp-dev-hello-00001-abc"
  }
  expect_failures = [var.candidate_revision]
}

run "reject_duplicate_revision" {
  command = plan
  variables {
    phase              = "promote"
    stable_revision    = "kdp-dev-hello-00001-abc"
    candidate_revision = "kdp-dev-hello-00001-abc"
  }
  expect_failures = [var.candidate_revision]
}

run "reject_unknown_phase" {
  command = plan
  variables {
    phase           = "other"
    stable_revision = "kdp-dev-hello-00001-abc"
  }
  expect_failures = [var.phase]
}

run "authenticated_runtime" {
  command = plan

  module {
    source = "../../../modules/cloud-run"
  }

  variables {
    name       = "kdp-dev-hello"
    account_id = "kdp-dev-run"
    region     = "us-central1"
    image      = "example.invalid/hello@sha256:0000000000000000000000000000000000000000000000000000000000000000"
  }

  assert {
    condition = (
      google_cloud_run_v2_service.this.deletion_protection &&
      !google_cloud_run_v2_service.this.invoker_iam_disabled &&
      google_cloud_run_v2_service.this.ingress == "INGRESS_TRAFFIC_ALL" &&
      google_cloud_run_v2_service.this.template[0].service_account == google_service_account.runtime.email &&
      google_cloud_run_v2_service.this.template[0].containers[0].ports[0].container_port == 8080 &&
      google_cloud_run_v2_service.this.template[0].containers[0].resources[0].cpu_idle &&
      google_cloud_run_v2_service.this.scaling[0].min_instance_count == 0 &&
      google_cloud_run_v2_service.this.scaling[0].max_instance_count == 2
    )
    error_message = "Keep invoker IAM enabled, use the dedicated identity and restrict scaling across revisions."
  }
}

run "reject_mutable_image" {
  command = plan
  module {
    source = "../../../modules/cloud-run"
  }
  variables {
    name       = "kdp-dev-hello"
    account_id = "kdp-dev-run"
    region     = "us-central1"
    image      = "example.invalid/hello:latest"
  }
  expect_failures = [var.image]
}

run "reject_incomplete_traffic" {
  command = plan
  module {
    source = "../../../modules/cloud-run"
  }
  variables {
    name       = "kdp-dev-hello"
    account_id = "kdp-dev-run"
    region     = "us-central1"
    image      = "example.invalid/hello@sha256:0000000000000000000000000000000000000000000000000000000000000000"
    routes     = [{ revision = "kdp-dev-hello-00001-abc", percent = 90 }]
  }
  expect_failures = [var.routes]
}
