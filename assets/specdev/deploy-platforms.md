# Deployment Platform Selection Guide

Choosing where to run is an **architecture decision**, not something to inherit
from whatever infra happens to exist. Record the choice as an ADR
(`adr/ADR-deployment-platform.md`), then lock it in `deploy.profile.json`.

## Default bias: simplest thing that meets the requirements

Pick the lightest option that satisfies the spec's real needs (traffic,
statefulness, compliance, existing infra, team ops capacity). Complexity is a
cost paid every day, not a one-time setup. **Kubernetes is rarely the right
first choice** — only adopt it when you genuinely need it (see below).

## Options, lightest → heaviest

| Platform | `target` | Choose when | Avoid when |
|----------|----------|-------------|------------|
| Static host (Pages/S3/CDN) | `static`* | Pure frontend / SSG, no server | You need server-side logic |
| Vercel / Netlify | `vercel` / `netlify` | Frontend + light serverless, preview URLs | Heavy backend, long jobs |
| PaaS (Fly.io, Render, Railway) | `fly` / `script` | Small-to-mid web service, one container, minimal ops | Complex multi-service topology |
| Serverless (Lambda/SAM, Cloud Functions) | `serverless` / `sam` | Event-driven, spiky/low traffic, pay-per-use | Long-running, heavy CPU, stateful |
| Managed containers (Cloud Run, Azure Container Apps, App Runner, ECS) | `cloudrun` / `containerapps` / `script` | Containerized service, autoscale-to-zero, no cluster to run | You need fine-grained orchestration |
| Kubernetes / Helm | `kubernetes` / `helm` | Many interdependent services, you ALREADY run a cluster, a platform team owns it, or specific scheduling/scale needs | A single service, a small team, or "because it's standard" |

\* `static` and any platform without a built-in recipe run through the **`script`**
target: provide `.specdev/deploy/deploy.sh` (and optionally `rollback.sh`). This
is the universal adapter — the kit is never tied to a fixed platform list.

## Decision questions (answer these in the ADR)

1. Is there server-side logic, or is it static/frontend only?
2. One service or several interdependent ones?
3. Traffic shape: steady, spiky, or near-zero most of the time?
4. Stateful (DB/queues/sessions) or stateless?
5. Existing infra/accounts the org already operates?
6. Team's ops capacity — who runs this at 2am?
7. Compliance/residency constraints on where it can run?

## After deciding

1. Write `adr/ADR-deployment-platform.md` (options, decision, rationale).
2. Set `deploy.profile.json` `target`, fill `params`, set `"locked": true` so
   detection won't override the decision.
3. If the platform needs config files (Dockerfile, fly.toml, k8s manifests,
   serverless.yml…), scaffold them so the build/deploy steps have what they need.
4. Run `deploy.py preflight --env staging` / `--env production` until green.

## Azure Container Apps without a stored key

The `containerapps` target builds the unit's `Dockerfile`, pushes the image,
signs it, and updates an existing container app to that exact image digest.
GitHub proves which environment a job runs in and Azure answers with a
short-lived token, so there is no Azure secret to leak or rotate.

**1. Profile.** In `.specdev/deploy.profile.json` set `target` to
`containerapps`, `rollback` to `redeploy-previous-tag`, and:

```json
"params": { "app": "my-app", "resource_group": "rg-my-app-staging",
            "image": "ghcr.io/my-org/my-app" }
```

`image` is lower case with no tag. Anything that differs in production goes in
`environments.production.params`. All environments share the one `image`.

**2. One identity per environment**, limited to that environment's resource
group, so staging cannot change production:

```bash
az identity create --name gh-my-app-staging --resource-group rg-my-app-staging
az role assignment create --role "Container Apps Contributor" \
  --assignee-object-id <the identity's principalId> \
  --assignee-principal-type ServicePrincipal \
  --scope <the resource group's id>
az identity federated-credential create --name github \
  --identity-name gh-my-app-staging --resource-group rg-my-app-staging \
  --issuer https://token.actions.githubusercontent.com \
  --audiences api://AzureADTokenExchange \
  --subject "repo:OWNER/REPO:environment:staging"
```

**The subject must match exactly, and there are two formats.** Repositories
created, renamed or transferred after July 15, 2026 include numeric ids:
`repo:OWNER@OWNER-ID/REPO@REPO-ID:environment:staging`. Get the ids from
`gh api repos/OWNER/REPO --jq '.owner.id, .id'`. If sign-in fails, the Azure
error quotes the subject GitHub sent; copy that one.

**3. GitHub.** On each Environment add the *variables* (not secrets)
`AZURE_CLIENT_ID`, `AZURE_TENANT_ID` and `AZURE_SUBSCRIPTION_ID`, and restrict
the Environment to the `main` branch. Otherwise a workflow on any branch could
claim it.

**4. Registry.** GitHub's registry works with no setup for a public image. For a
private one, give the container app its own pull credential
(`az containerapp registry set`). For any other registry, add a login step above
"Build and push the container image" in `deploy-unit.yml`, and one before
"Verify the release before deploying it".

Create the container app itself once, by hand or with Bicep. The pipeline only
updates it. Rollback redeploys the image tagged with the unit's previous release.
