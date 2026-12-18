# Promote a URL shortener image

A build publishes an image. A promotion PR selects its digest in [dev/image.yaml](../applications/url-shortener/dev/image.yaml). The [platform workflow](../.github/workflows/promote-image.yml) can open that PR without any Google Cloud credentials. Automation starts disabled.

Choose `make dev-up WORKLOAD=url-shortener TRACK_DEV=true` to follow the image on `main`. The default installation pins the image and [settings](../applications/url-shortener/dev/values.yaml) to one commit. Keep that checkout at the installation commit through teardown.

| Action | Result |
| --- | --- |
| Publish in [go-url-shortener](https://github.com/WarriorIcon/go-url-shortener/actions/workflows/release.yml) | GHCR stores a tested image. |
| Run **verify-public** there with its digest | A successful anonymous pull, acceptance test and scan make the image eligible. |
| Merge the platform dev PR | [dev/image.yaml](../applications/url-shortener/dev/image.yaml) changes. A tracking cluster rolls out the new image through Argo CD. |
| Request promotion to production | A separate PR proposes the tested dev digest in [prod/image.yaml](../applications/url-shortener/prod/image.yaml). The starter kit provisions no production cluster. |

> **Existing trackers** · Check the live ApplicationSet’s Git file path before merging this layout. Older installations watch `deploy/applications/url-shortener/dev/image.yaml` or `deploy/applications/url-shortener/dev-image.yaml` on `main`. Retire them from the original checkout before removing those paths, or preserve both paths during a staged migration. Verify the replacement tracker reads `applications/url-shortener/dev/image.yaml` before removing the legacy file.

## Enable the bot

1. Protect `main` in both repositories. Require PRs, passing validation and an up-to-date branch. Block force pushes and deletion. Protect workflow changes. Do not grant the bot a bypass.
2. Install a [GitHub App](https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/registering-a-github-app) only on the platform repository. Grant **Contents** and **Pull requests** read/write. Those permissions cover the repository, so protect the App key.
3. Under **Settings → Environments**, create `image-promotion` and restrict deployments to the `main` branch. Add environment secret `PROMOTION_APP_PRIVATE_KEY` and variable `PROMOTION_APP_CLIENT_ID`. Keep the key out of Git and the app repository.
4. Under **Settings → Secrets and variables → Actions → Variables**, set `IMAGE_PROMOTION=enabled`. The workflow runs hourly or from **Actions → Promote shortener image → Run workflow → dev**. Leave the digest blank for dev. Review the first PR manually.

The [generator](../helm/charts/app-of-apps/templates/dev-image-applicationset.yaml) reads only the image from `main`. The [validation helper](../helm/charts/app-of-apps/templates/_helpers.tpl) limits the override to a SHA-256 digest in the original image repository. The controller uses [create-update](https://argo-cd.readthedocs.io/en/stable/operator-manual/applicationset/Controlling-Resource-Modification/). Anyone able to merge an image change can run code with the app’s mounted credentials.

The workflow checks successful `release.yml` runs on the app's `main` branch and the exact `verify-public` job. It trusts that workflow and its operators. It does not verify an image signature. Forks must adapt both repository names and the GHCR path in the workflow and [promotion script](../scripts/promote_image.py).

## Choose when to deploy

- **Dev** — Merge the PR when the release is ready. To automate merging, enable squash merges and set `AUTO_MERGE_DEV=enabled`. The bot waits for platform validation on the exact PR commit. If checks fail or the PR or `main` changes, inspect the PR manually.
- **Database compatibility** — Approve the installation digest carefully. The migration Job runs that image with database administrator access at bootstrap. Image promotion never reruns that Job. Check compatibility with the running schema before promoting or rolling back.
- **Production** — Set `PRODUCTION_PROMOTION=enabled` to propose a release. Select **production** on the dispatch form and enter the exact `sha256:…` tested in dev. The bot opens a PR for human review and never merges it. Confirm the rollout window and recovery plan before merging.

## Verify the running image

Run `make dev-status` from the installation checkout. Check the generator controller, ApplicationSet conditions, generated Application image, Deployment template and pods. Compare the digest with the merged dev PR. A healthy Deployment can keep serving an older release while reconciliation is stalled.

## Roll back a tracked image

1. Set `IMAGE_PROMOTION=disabled`, cancel any running promotion and close any pending promotion PRs.
2. Open the merged image PR, click **Revert**, review and merge. Check Argo CD health and test a request. A Git revert leaves database changes intact.
3. Resume automation after a fixed image passes verification. The bot skips digests with an existing promotion PR, including rejected or reverted ones.

`make rollback` belongs to the [pinned A/B exercise](delivery.md#optional-ab-exercise). It restores release A configuration.
