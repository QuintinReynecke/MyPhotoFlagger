#!/usr/bin/env bash
# Make this repository discoverable and lock `main` to owner-reviewed merges.
#
# Run it once, from the repository, with a token that has admin rights:
#
#   gh auth login          # or: export GH_TOKEN=<your admin token>
#   ./scripts/protect-main.sh
#
# Everything here is idempotent: run it again after changing the rules.
# The agent tokens used in CI cannot change repository settings, which is why
# this is a script you run rather than something the app does for you.
set -euo pipefail

REPO="${REPO:-QuintinReynecke/MyPhotoFlagger}"
OWNER="${OWNER:-QuintinReynecke}"
RULESET="main is owner-reviewed only"

say() { printf '\033[1;36m%s\033[0m\n' "$*"; }

say "Repository: $REPO"

# ---------------------------------------------------------------- discoverable
say "Setting description, topics and homepage…"
gh api -X PATCH "repos/$REPO" \
  -f description="Local-only detection of a child's photos reposted in public — no cloud, no account, no upload of the original." \
  -f homepage="https://github.com/$REPO#readme" \
  -f has_issues=true \
  -f has_wiki=false \
  -f allow_squash_merge=true \
  -f allow_merge_commit=true \
  -f allow_rebase_merge=false \
  -f delete_branch_on_merge=true \
  -f squash_merge_commit_title=PR_TITLE \
  -f squash_merge_commit_message=PR_BODY \
  >/dev/null

gh api -X PUT "repos/$REPO/topics" \
  -H "Accept: application/vnd.github+json" \
  -f names[]=child-safety \
  -f names[]=privacy \
  -f names[]=local-first \
  -f names[]=perceptual-hashing \
  -f names[]=reverse-image-search \
  -f names[]=insightface \
  -f names[]=fastapi \
  -f names[]=react \
  -f names[]=playwright \
  -f names[]=offline \
  -f names[]=open-source \
  -f names[]=sqlite \
  >/dev/null

# ------------------------------------------------------------------- ruleset
# One approving review from a code owner, stale approvals dismissed, threads
# resolved, no force push, no branch deletion, and no direct pushes to main.
say "Writing the ruleset for the default branch…"

existing="$(gh api "repos/$REPO/rulesets" --jq ".[] | select(.name==\"$RULESET\") | .id" || true)"
if [ -n "$existing" ]; then
  gh api -X DELETE "repos/$REPO/rulesets/$existing" >/dev/null || true
fi

body="$(mktemp)"
trap 'rm -f "$body"' EXIT
cat >"$body" <<JSON
{
  "name": "$RULESET",
  "target": "branch",
  "enforcement": "active",
  "conditions": { "ref_name": { "include": ["~DEFAULT_BRANCH"], "exclude": [] } },
  "bypass_actors": [
    { "actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "always" }
  ],
  "rules": [
    { "type": "deletion" },
    { "type": "non_fast_forward" },
    { "type": "required_linear_history" },
    {
      "type": "pull_request",
      "parameters": {
        "required_approving_review_count": 1,
        "dismiss_stale_reviews_on_push": true,
        "require_code_owner_review": true,
        "require_last_push_approval": true,
        "required_review_thread_resolution": true,
        "allowed_merge_methods": ["squash", "merge"]
      }
    }
  ]
}
JSON

gh api -X POST "repos/$REPO/rulesets" --input "$body" >/dev/null

say "Done. Verify with:"
cat <<EOF

  gh api repos/$REPO/rulesets --jq '.[] | {name, enforcement}'
  gh api repos/$REPO | jq '{description, topics}'

What this gives you
  * contributors can only reach main through a pull request
  * that pull request needs an approval from a code owner ($OWNER)
  * a later push dismisses the approval, so it always refers to the final code
  * force pushes and branch deletion on main are rejected
  * only repository admins can bypass, which is you

Turn on private vulnerability reports once, in the browser:
  Settings → Code security → Private vulnerability reporting → Enable
EOF
