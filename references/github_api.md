# GitHub API Integration Guide

How to fetch review comments from GitHub and integrate with the autofix pipeline.

---

## Overview

The autofix pipeline needs review comments from GitHub PRs. This guide shows how to:
1. Fetch comments using GitHub API
2. Transform them into fixer-compatible format
3. Handle pagination and rate limits
4. Cache results for offline processing

---

## Prerequisites

```bash
# GitHub CLI (recommended)
gh --version  # Should be installed

# Or use Python requests
pip install requests

# Set GitHub token
export GH_TOKEN=<your_token>  # Or use githubapi variable
```

---

## Fetch Comments with GitHub CLI

### Basic Usage

```bash
# Get all review comments for a PR
gh api repos/flagos-ai/FlagGems/pulls/2383/comments \
  --jq '.[] | {id, path, body, line, diff_hunk}'
```

### Complete Script

```bash
#!/bin/bash
# fetch_comments.sh - Fetch all review comments for a PR

set -e

PR_NUMBER=$1
REPO="flagos-ai/FlagGems"
OUTPUT="pr-${PR_NUMBER}-comments.json"

if [ -z "$PR_NUMBER" ]; then
    echo "Usage: $0 <PR_NUMBER>"
    exit 1
fi

echo "Fetching comments for PR #${PR_NUMBER}..."

# Fetch with pagination
gh api \
  --paginate \
  "repos/${REPO}/pulls/${PR_NUMBER}/comments" \
  > "$OUTPUT"

# Count comments
COUNT=$(jq 'length' "$OUTPUT")
echo "Fetched ${COUNT} comments → ${OUTPUT}"
```

Usage:
```bash
./fetch_comments.sh 2383
# Output: pr-2383-comments.json
```

---

## Transform to Fixer Format

### Python Converter

```python
#!/usr/bin/env python3
"""Convert GitHub review comments to fixer format."""

import json
import sys
from pathlib import Path

def transform_comment(gh_comment):
    """Transform GitHub comment to fixer case format."""
    return {
        "case_id": f"pr{gh_comment['pull_request_review_id']}_r{gh_comment['id']}",
        "pr": extract_pr_number(gh_comment['pull_request_url']),
        "path": gh_comment['path'],
        "body": gh_comment['body'],
        "line": gh_comment.get('line'),
        "diff_hunk": gh_comment.get('diff_hunk'),
        "suggestion": extract_suggestion(gh_comment['body']),
        # These need classification (see next section)
        "l2": None,
        "subpattern": None
    }

def extract_pr_number(url):
    """Extract PR number from URL."""
    # https://api.github.com/repos/flagos-ai/FlagGems/pulls/2383
    return int(url.rstrip('/').split('/')[-1])

def extract_suggestion(body):
    """Extract GitHub suggestion block if present."""
    import re
    match = re.search(r'```suggestion\n(.*?)\n```', body, re.DOTALL)
    return match.group(1) if match else None

def main(input_file, output_file):
    """Convert GitHub comments file to fixer cases."""
    with open(input_file) as f:
        gh_comments = json.load(f)
    
    cases = [transform_comment(c) for c in gh_comments]
    
    with open(output_file, 'w') as f:
        for case in cases:
            f.write(json.dumps(case) + '\n')
    
    print(f"Converted {len(cases)} comments → {output_file}")

if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("Usage: transform_comments.py <input.json> <output.jsonl>")
        sys.exit(1)
    
    main(sys.argv[1], sys.argv[2])
```

Usage:
```bash
python transform_comments.py pr-2383-comments.json pr-2383-cases.jsonl
```

---

## Classify Comments (L2 Assignment)

Comments need L2 classification to route to correct fixer.

### Simple Keyword Classifier

```python
def classify_comment(body):
    """Simple keyword-based L2 classification."""
    body_lower = body.lower()
    
    # Mark alignment
    if any(kw in body_lower for kw in ['mark should be', 'kernel name', '@pytest.mark']):
        return 'mark_alignment'
    
    # Registration
    if any(kw in body_lower for kw in ['add to __all__', 'register', 'missing from']):
        return 'operator_registration_discovery'
    
    # Dead code
    if any(kw in body_lower for kw in ['remove unused', 'delete', 'dead code']):
        return 'dead_code_debug_artifact'
    
    # Logger
    if 'logger' in body_lower and any(kw in body_lower for kw in ['prefix', 'gems']):
        return 'naming_style_format'
    
    # Device API
    if any(kw in body_lower for kw in ['torch.cuda', 'is_cuda', 'flag_gems.device']):
        return 'dispatch_backend_chip'
    
    # GitHub suggestion
    if '```suggestion' in body:
        return 'github_suggestion'
    
    # Default: needs manual classification
    return 'unknown'

# Add to transform
def transform_comment(gh_comment):
    body = gh_comment['body']
    l2 = classify_comment(body)
    
    return {
        # ... other fields
        "l2": l2,
        "subpattern": l2 if l2 != 'unknown' else None
    }
```

### ML-Based Classifier (Future)

For better accuracy, use the taxonomy classifier from `flaggems-review-analysis`:

```python
from taxonomy_classifier import classify_l2

def transform_comment(gh_comment):
    body = gh_comment['body']
    l2, confidence = classify_l2(body)
    
    if confidence < 0.7:
        l2 = 'unknown'  # Manual review needed
    
    return {
        # ... other fields
        "l2": l2,
        "subpattern": l2,
        "confidence": confidence
    }
```

---

## Handle Pagination

GitHub API returns max 100 items per page. Use `--paginate`:

```bash
# Automatic pagination with gh CLI
gh api --paginate repos/flagos-ai/FlagGems/pulls/comments

# Manual pagination with curl
page=1
while true; do
    response=$(curl -H "Authorization: token $GH_TOKEN" \
        "https://api.github.com/repos/flagos-ai/FlagGems/pulls/comments?page=$page&per_page=100")
    
    # Check if empty
    if [ "$(echo "$response" | jq 'length')" -eq 0 ]; then
        break
    fi
    
    echo "$response" >> all_comments.json
    ((page++))
done
```

---

## Rate Limiting

GitHub API has rate limits:
- **Authenticated:** 5,000 requests/hour
- **Unauthenticated:** 60 requests/hour

### Check Rate Limit

```bash
gh api rate_limit | jq '.rate'
```

Output:
```json
{
  "limit": 5000,
  "used": 42,
  "remaining": 4958,
  "reset": 1673500800
}
```

### Handle Rate Limit

```python
import time
import requests

def fetch_with_retry(url, token, max_retries=3):
    """Fetch with automatic retry on rate limit."""
    headers = {"Authorization": f"token {token}"}
    
    for attempt in range(max_retries):
        response = requests.get(url, headers=headers)
        
        if response.status_code == 200:
            return response.json()
        
        elif response.status_code == 403:  # Rate limited
            reset_time = int(response.headers.get('X-RateLimit-Reset', 0))
            wait_seconds = reset_time - time.time() + 10
            
            if wait_seconds > 0:
                print(f"Rate limited. Waiting {wait_seconds:.0f}s...")
                time.sleep(wait_seconds)
            else:
                time.sleep(60)  # Default wait
        
        else:
            raise Exception(f"API error: {response.status_code}")
    
    raise Exception("Max retries exceeded")
```

---

## Caching Strategy

Cache fetched comments to avoid repeated API calls:

```python
import json
from pathlib import Path
import time

class CommentCache:
    """Cache GitHub comments locally."""
    
    def __init__(self, cache_dir=".cache/comments"):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
    
    def get(self, pr_number, max_age_hours=24):
        """Get cached comments if fresh enough."""
        cache_file = self.cache_dir / f"pr-{pr_number}.json"
        
        if not cache_file.exists():
            return None
        
        # Check age
        age_seconds = time.time() - cache_file.stat().st_mtime
        age_hours = age_seconds / 3600
        
        if age_hours > max_age_hours:
            return None
        
        with open(cache_file) as f:
            return json.load(f)
    
    def set(self, pr_number, comments):
        """Save comments to cache."""
        cache_file = self.cache_dir / f"pr-{pr_number}.json"
        with open(cache_file, 'w') as f:
            json.dump(comments, f, indent=2)

# Usage
cache = CommentCache()

comments = cache.get(2383)
if comments is None:
    # Fetch from API
    comments = fetch_comments(2383)
    cache.set(2383, comments)
```

---

## Complete Integration Example

```python
#!/usr/bin/env python3
"""Fetch and process review comments for a PR."""

import json
import subprocess
from pathlib import Path

def fetch_pr_comments(pr_number, repo="flagos-ai/FlagGems"):
    """Fetch all review comments using gh CLI."""
    cmd = [
        "gh", "api", "--paginate",
        f"repos/{repo}/pulls/{pr_number}/comments"
    ]
    
    result = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return json.loads(result.stdout)

def classify_comment(body):
    """Classify comment into L2 category."""
    # Use keyword classifier or ML model
    # ... (see above)
    pass

def transform_to_case(gh_comment):
    """Transform GitHub comment to fixer case."""
    return {
        "case_id": f"pr{gh_comment['pull_request_review_id']}_r{gh_comment['id']}",
        "pr": int(gh_comment['pull_request_url'].rstrip('/').split('/')[-1]),
        "path": gh_comment['path'],
        "body": gh_comment['body'],
        "line": gh_comment.get('line'),
        "diff_hunk": gh_comment.get('diff_hunk'),
        "l2": classify_comment(gh_comment['body']),
        "subpattern": classify_comment(gh_comment['body'])
    }

def main(pr_number):
    """Fetch, transform, and save review comments."""
    print(f"Fetching comments for PR #{pr_number}...")
    
    # Fetch from GitHub
    gh_comments = fetch_pr_comments(pr_number)
    print(f"Fetched {len(gh_comments)} comments")
    
    # Transform to fixer format
    cases = [transform_to_case(c) for c in gh_comments]
    
    # Save as JSONL
    output = Path(f"pr-{pr_number}-cases.jsonl")
    with open(output, 'w') as f:
        for case in cases:
            f.write(json.dumps(case) + '\n')
    
    print(f"Saved {len(cases)} cases → {output}")
    
    # Statistics
    classified = sum(1 for c in cases if c['l2'] != 'unknown')
    print(f"Classified: {classified}/{len(cases)} ({classified/len(cases)*100:.1f}%)")
    
    return output

if __name__ == "__main__":
    import sys
    if len(sys.argv) != 2:
        print("Usage: fetch_and_process.py <PR_NUMBER>")
        sys.exit(1)
    
    pr = int(sys.argv[1])
    output_file = main(pr)
    
    print(f"\nNext steps:")
    print(f"1. Review classifications: cat {output_file}")
    print(f"2. Run autofix: python -m scripts.review_pipeline fix --pr {pr}") --repo-dir <worktree>
```

---

## Incremental Updates

Fetch only new comments since last run:

```python
def fetch_new_comments(pr_number, since_timestamp):
    """Fetch comments created after a timestamp."""
    cmd = [
        "gh", "api", "--paginate",
        f"repos/flagos-ai/FlagGems/pulls/{pr_number}/comments",
        "-f", f"since={since_timestamp}"
    ]
    
    result = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return json.loads(result.stdout)

# Example: Fetch comments from last 24 hours
from datetime import datetime, timedelta

yesterday = (datetime.now() - timedelta(days=1)).isoformat()
new_comments = fetch_new_comments(2383, yesterday)
```

---

## Webhook Integration

For real-time processing, use GitHub webhooks:

```python
from flask import Flask, request
import hmac
import hashlib

app = Flask(__name__)
WEBHOOK_SECRET = "your_secret"

@app.route('/webhook', methods=['POST'])
def handle_webhook():
    """Handle GitHub webhook events."""
    
    # Verify signature
    signature = request.headers.get('X-Hub-Signature-256')
    if not verify_signature(request.data, signature):
        return "Invalid signature", 403
    
    event = request.headers.get('X-GitHub-Event')
    
    if event == 'pull_request_review_comment':
        payload = request.json
        comment = payload['comment']
        pr_number = payload['pull_request']['number']
        
        # Transform and process
        case = transform_to_case(comment)
        result = process_comment(case)
        
        if result.applied:
            # Optionally commit fix and push
            commit_and_push(case, result)
        
        return "OK", 200
    
    return "Ignored", 200

def verify_signature(payload, signature_header):
    """Verify GitHub webhook signature."""
    expected = 'sha256=' + hmac.new(
        WEBHOOK_SECRET.encode(),
        payload,
        hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, signature_header)
```

---

## Best Practices

1. **Cache aggressively**: API calls are expensive
2. **Classify before processing**: Save time on non-fixable comments
3. **Handle rate limits**: Implement exponential backoff
4. **Validate data**: GitHub API can return unexpected formats
5. **Use pagination**: Don't miss comments in large PRs
6. **Store raw responses**: Keep original data for debugging

---

## Related Documentation

- GitHub REST API: https://docs.github.com/en/rest
- GitHub CLI: https://cli.github.com/manual/
- Fixer Catalog: `references/fixer_catalog.md`
- Quick Start: `examples/quickstart.md`
