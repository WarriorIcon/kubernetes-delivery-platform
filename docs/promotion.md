# Promote a URL shortener image

A release can sit in GitHub Container Registry until the team is ready. The
[platform workflow](../.github/workflows/promote-image.yml) proposes one image
digest at a time. It needs no Google Cloud credentials. Automation starts disabled.

| Action | Result |
| --- | --- |
| Publish in [go-url-shortener](https://github.com/WarriorIcon/go-url-shortener/actions/workflows/release.yml) | GHCR stores a tested image. |
| Run **verify-public** there with its digest | A successful anonymous pull, acceptance test and scan make the image eligible. |
| Merge the platform dev PR | [dev/image.yaml](../deploy/applications/url-shortener/dev/image.yaml) changes. A tracking cluster rolls out the new image through Argo CD. |
| Request promotion to production | A separate PR proposes the tested dev digest in [prod/image.yaml](../deploy/applications/url-shortener/prod/image.yaml). The starter kit provisions no production cluster. |

> **Upgrading an existing tracker?** Before merging this layout, check the live ApplicationSet’s Git file path. If it still watches `dev-image.yaml` on `main`, migrate it to `dev/image.yaml` under the same app directory in a staged change, or retire that dev environment from its installation checkout first. Removing the old path while it is watched can stop image updates.

## Enable the bot

1. Protect `main` in both repositories. Require PRs, passing validation and an up-to-date branch. Block force pushes and deletion. Protect workflow changes. Do not grant the bot a bypass.
2. Install a [GitHub App](https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/registering-a-github-app) only on the platform repository. Grant **Contents** and **Pull requests** read/write. Those permissions cover the repository, so protect the App key.
3. Under **Settings → Environments**, create `image-promotion` and restrict deployments to the `main` branch. Add environment secret `PROMOTION_APP_PRIVATE_KEY` and variable `PROMOTION_APP_CLIENT_ID`. Keep the key out of Git and the app repository.
4. Under **Settings → Secrets and variables → Actions → Variables**, set `IMAGE_PROMOTION=enabled`. The workflow runs hourly or from **Actions → Promote shortener image → Run workflow → dev**. Leave the digest blank for dev. Review the first PR manually.

The tracking profile enables the ApplicationSet controller with its [create-update policy](https://argo-cd.readthedocs.io/en/stable/operator-manual/applicationset/Controlling-Resource-Modification/). The [generator](../deploy/helm/charts/app-of-apps/templates/dev-image-applicationset.yaml) reads `deploy/applications/url-shortener/dev/image.yaml` on `main`. The [image validation helper](../deploy/helm/charts/app-of-apps/templates/_helpers.tpl) accepts a digest from the original image repository and fixes every other deployment input. All users able to merge that file can change the running code and access its mounted application credentials. Review repository permissions accordingly.

The workflow reads successful `release.yml` runs on the app's `main` branch and
checks the exact verification job. Merge the app workflow change first, then run
`verify-public` to put the digest in its run name. This trusts the app's protected
workflow and its operators. It does not verify a cryptographic signature. Both repository names and the GHCR path are fixed for
this example. Forks must explicitly adapt the workflow and [promotion script](../scripts/promote_image.py).

## Choose when to deploy

- **Dev** — Start with `make dev-up WORKLOAD=url-shortener TRACK_DEV=true` to follow the dev image through the ApplicationSet. The default deployment uses the digest from [dev/values.yaml](../deploy/applications/url-shortener/dev/values.yaml) at the installation commit. Keep your local checkout at the installation commit until teardown. The generator reads only the image field from main. To automate merging, enable squash merges and set `AUTO_MERGE_DEV=enabled`. Enable automatic merging only for images compatible with the existing database schema. The migration Job runs at initial bootstrap using the pinned image. The bot waits for platform validation on the exact PR commit. If checks fail or the PR or main changes during validation, inspect the PR manually.
- **Production** — Set `PRODUCTION_PROMOTION=enabled` only when ready to propose a release. Select **production** on the dispatch form and enter the exact `sha256:…` tested in dev. The bot opens a PR for human review and never merges it. Confirm the rollout window, database compatibility and recovery plan before merging.

## Verify the running image

Run `make dev-status` from the installation checkout. Check the generator controller, ApplicationSet conditions, generated Application image, Deployment template and pods. Compare the digest with the merged dev PR. A healthy Deployment can keep serving an older release while reconciliation is stalled.

## Roll back a tracked image

1. Set `IMAGE_PROMOTION=disabled`, cancel any running promotion and close any pending promotion PRs.
2. Open the merged image PR, click **Revert**, review and merge. Check Argo CD health and test a request. A Git revert leaves database changes intact.
3. Resume automation after a fixed image passes verification. The bot skips digests with an existing promotion PR, including rejected or reverted ones.

`make rollback` belongs to the pinned A/B exercise. It restores release A configuration.
