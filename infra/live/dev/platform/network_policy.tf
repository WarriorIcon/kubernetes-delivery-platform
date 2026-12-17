locals {
  ingress_paths = {
    probe-to-api = {
      source_namespace = "lab-dev"
      source_pod       = "probe"
      target_namespace = "lab-dev"
      target_pod       = "url-shortener"
      target_port      = "8080"
    }
    # The HTTP starter's named targetPort can map to a custom container port.
    client-to-http = {
      source_namespace = "lab-dev"
      source_pod       = "http-client"
      target_namespace = "lab-dev"
      target_pod       = "http-service"
      target_port      = "http"
    }
    api-to-database = {
      source_namespace = "lab-dev"
      source_pod       = "url-shortener"
      target_namespace = "lab-dev-db"
      target_pod       = "postgres"
      target_port      = "5432"
    }
    migrate-to-database = {
      source_namespace = "lab-dev-db"
      source_pod       = "migrate"
      target_namespace = "lab-dev-db"
      target_pod       = "postgres"
      target_port      = "5432"
    }
  }
}

# Open only the listed TCP paths through the namespace's default ingress deny.
resource "kubernetes_network_policy_v1" "allow" {
  for_each = local.ingress_paths

  metadata {
    name      = each.key
    namespace = each.value.target_namespace
  }

  spec {
    policy_types = ["Ingress"]
    pod_selector {
      match_labels = { "app.kubernetes.io/name" = each.value.target_pod }
    }

    ingress {
      # Keep both selectors in one peer so the source must match both.
      from {
        namespace_selector {
          match_labels = { "kubernetes.io/metadata.name" = each.value.source_namespace }
        }
        pod_selector {
          match_labels = { "app.kubernetes.io/name" = each.value.source_pod }
        }
      }

      ports {
        protocol = "TCP"
        port     = each.value.target_port
      }
    }
  }

  depends_on = [module.baseline]
}
