# Repository Configuration & Branch Protection

To meet the requirements of the exam assignment (§7a) and establish a Secure Software Development Life Cycle (SSDLC), administrative safeguards and policies have been implemented in the `jankrus/doctorholiday` repository.

---

## 1. Branch Rulesets (`protect-main`)

The default branch, `main`, serves as the reference for release-ready code. To prevent uncontrolled changes and data loss, the `protect-main` ruleset (Ruleset ID: `25552098`) has been configured with the following rules:

| Rule | Configuration | Rationale / SSDLC Relevance |
| :--- | :--- | :--- |
| **Target Branch** | `~DEFAULT_BRANCH` (`main`) | Protects the production codebase. |
| **Pull Request Requirement** | Required (`required_approving_review_count: 1`) | Enforces the four-eyes principle. No code can enter `main` without peer review. |
| **Review Hygiene** | `dismiss_stale_reviews_on_push: true`<br>`required_review_thread_resolution: true` | New pushes invalidate existing approvals; all review comments must be explicitly resolved before merging. |
| **Block Force Pushes** | Enabled (`type: non_fast_forward`) | Prevents the Git history from being overwritten or destroyed. |
| **Restrict Deletions** | Enabled (`type: deletion`) | Protects against accidental or malicious deletion of the main branch. |
| **Status Checks** | **Not configured yet** (planned) | The ruleset currently contains only the rules `pull_request`, `non_fast_forward` and `deletion`. No required status checks exist because no pipeline exists yet. Once the pipeline lands (#31, #36), add its checks (tests, lint, Gitleaks, scans) as required status checks. |

---

## 2. Code Security & Analysis

The following native GitHub security features have been enabled in the repository settings:

* **Secret Scanning & Push Protection:** Prevents API keys, tokens, or private certificates from being accidentally committed before a Git push is completed.
* **Dependabot Alerts & Security Updates:** Automatically monitors third-party libraries (React/Node.js, Python/FastAPI) for known CVEs and suggests security patches. Regular version updates (weekly, all ecosystems) are configured in `.github/dependabot.yml` ([#46](https://github.com/jankrus/doctorholiday/issues/46)).

---

## 3. Lecturer Access (§7a)

The brief asks for the repository "am besten privat mit mir als Maintainer". The repository stays public (section 4, D-14). The lecturer is already a collaborator with the role **Write** and can read the code, the CI/CD pipelines, the test reports and the evidence. On a repository of a personal GitHub account the collaborator roles are only Read, Write and Admin; GitHub refuses Maintain (HTTP 422), which exists only for organisation repositories. Write is the closest role; it is recorded as a deviation in D-14.

---

## 4. Visibility, CI/CD Implications & Deviation

### A. The repository and the packages stay public (D-14)

The exam brief (§7a) says "Repository am besten privat": a recommendation, not a requirement. **Decided on 17 December 2026: repository and GHCR packages stay public** ([deviations.md](deviations.md), D-14). The reasons and the residual risk are written there; in short:

* **Actions minutes:** the pipeline needs about 13 job-minutes per run and ran about 370 times in 30 days. A private repository on the Free plan has 2,000 minutes a month, public repositories have no limit.
* **Protection of `main`:** the ruleset `protect-main` is enforced by GitHub for a public repository. For a private repository on a personal account on the Free plan it would not be (section B); secret scanning with push protection is on for the public repository too.
* **Pulls:** the images in GHCR are readable without a login; a local `make up IMAGE_SOURCE=registry` and the signature verification need no token. The deploy job still logs in with `GITHUB_TOKEN` and creates the pull secrets (`ci-cd.yml`), which is harmless for public packages.
* **Residual risk:** code, threat model, evidence and issues are readable by everybody and can be copied by other groups. There is no secret in the repository (Gitleaks scans the whole history in every run; the image layers are not scanned for secrets) and no patient data. TH-61 is accepted.

### B. If the repository is switched to private later

The path is prepared but was not run with a private package (#196):

* **Image pull secrets:** images can no longer be pulled anonymously. An `imagePullSecret` with `read:packages` (a personal access token) is required in the cluster (`GHCR_USER`, `GHCR_TOKEN`, [deployment.md](deployment.md)).
* **Admission check (Kyverno, #45/#196):** Kyverno reads image and signature from GHCR itself, in its own namespace, so the pull secret of the application namespace does not help. `make up IMAGE_SOURCE=registry` with `GHCR_USER` and `GHCR_TOKEN` set creates the secret `ghcr-pull` in the namespace `kyverno` and the signature policy references it (`scripts/k8s-admission.sh`). **Order:** this must be in place before the packages are switched to private, otherwise the policy (`failurePolicy: Fail`) refuses every pod of the release. In the `deploy` job the token is `secrets.GITHUB_TOKEN`; its job already has `packages: read`. `make verify-admission` uses the same variables for the registry request of case 2.
* **Packages:** the visibility of a package is changed separately from the repository.
* **Evidence commits:** automated commits by the pipeline (`github-actions[bot]`) go to the `evidence` branch (D-09).
* **Rulesets:** for private repositories under personal GitHub user accounts, enforcing rulesets requires a GitHub Team or Enterprise plan. The ruleset `protect-main` would stay configured but GitHub would not enforce it on the Free tier; the team's process (pull request, one review, no direct pushes) would have to carry it. The Actions minutes (section A) would be the more urgent limit.
