#!/usr/bin/env bash
# Make this repository discoverable and lock `main` to owner-reviewed merges.
#
# Run it once, from the repository, with a token that can administer it:
#
#   gh auth login                       # your own account
#   ./scripts/protect-main.sh
#   # or, with a classic token that has the `repo` scope:
#   GH_TOKEN=<token> ./scripts/protect-main.sh
#
# Everything here is idempotent: run it again after changing the rules.
# Automated agent tokens can read this repository but cannot change its
# settings, which is exactly why this is a script you run yourself.
set -euo pipefail

REPO="${REPO:-QuintinReynecke/MyPhotoFlagger}"
OWNER="${OWNER:-QuintinReynecke}"
RULESET="main is owner-reviewed only"

say() { printf '\033[1;36m%s\033[0m\n' "$*"; }

# A write that explains the one failure that actually happens here: a token
# belonging to an app that cannot administer the repository.
api_write() {
  local err
  err="$(mktemp)"
  if ! gh api "$@" >/dev/null 2>"$err"; then
    if grep -q "Resource not accessible" "$err"; then
      cat >&2 <<'MSG'
This token cannot change repository settings.

Being an admin of the repository is not enough: the token itself needs the
`repo` scope (classic) or "Administration: write" (fine-grained). Agent tokens
are deliberately limited to code, so run this with your own:

  gh auth login
  ./scripts/protect-main.sh

or

  GH_TOKEN=<your classic token> ./scripts/protect-main.sh
MSG
      rm -f "$err"
      return 1
    fi
    cat "$err" >&2
    rm -f "$err"
    return 1
  fi
  rm -f "$err"
}

say "Repository: $REPO"

# ---------------------------------------------------------------- discoverable
say "Setting the description, topics and merge options…"
api_write -X PATCH "repos/$REPO" \
  -f description="Local-only detection of a child's photos reposted in public — no cloud, no account, no upload of the original." \
  -f homepage="https://github.com/$REPO#readme" \
  -F has_issues=true \
  -F has_wiki=false \
  -F allow_squash_merge=true \
  -F allow_merge_commit=true \
  -F allow_rebase_merge=false \
  -F delete_branch_on_merge=true

api_write -X PUT "repos/$REPO/topics" \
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
  -f names[]=sqlite \
  -f names[]=open-source

# ------------------------------------------------------------------- ruleset
# One approving review from a code owner, stale approvals dismissed, threads
# resolved, no force push, no deletion, no direct push. Only the owner account
# may bypass, because GitHub does not let anyone approve their own pull request
# and a single-owner repository would otherwise be unable to merge anything.
say "Writing the ruleset for the default branch…"
OWNER_ID="$(gh api "users/$OWNER" --jq '.id')"

existing="$(gh api "repos/$REPO/rulesets" --jq ".[] | select(.name==\"$RULESET\") | .id" || true)"
if [ -n "$existing" ]; then
  api_write -X DELETE "repos/$REPO/rulesets/$existing"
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
    { "actor_id": $OWNER_ID, "actor_type": "User", "bypass_mode": "always" }
  ],
  "rules": [
    { "type": "deletion" },
    { "type": "non_fast_forward" },
    {
      "type": "required_status_checks",
      "parameters": {
        "strict_required_status_checks_policy": false,
        "required_status_checks": [
          { "context": "backend" },
          { "context": "frontend" }
        ]
      }
    },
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

api_write -X POST "repos/$REPO/rulesets" --input "$body"

say "Done."
cat <<EOF

Verify:
  gh api repos/$REPO/rulesets --jq '.[] | {name, enforcement}'
  gh api repos/$REPO --jq '{description, topics}'

What this gives you
  * contributors can only reach main through a pull request
  * that pull request needs an approval from a code owner ($OWNER)
  * a later push dismisses the approval, so it always refers to the final code
  * force pushes and branch deletion on main are rejected
  * only $OWNER can bypass, which is what makes a single-owner repo mergeable

Two things only the browser can do:
  * Settings → Code security → Private vulnerability reporting → Enable
  * Settings → General → Features → Discussions, if you want a Q&A space

A pull request now also has to be green: the "backend" and "frontend" jobs from
.github/workflows/ci.yml are required checks.
EOF
