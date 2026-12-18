# GitHub Issues Comment Convention (Optional, Non-Normative)

The core [Trip Repository Specification](./SPEC.md) is host- and transport-agnostic. This document describes an **optional** convention for attaching line-level comments and general planning threads to a trip stored on GitHub using **plain GitHub Issues** — with no custom metadata blocks, hidden HTML comments, or string-matching anchors.

## 1. Scoping threads to a trip

- **Multi-trip repositories (`<trip-id>/trip.yaml`):** label each issue `trip:<trip-id>` (e.g. `trip:kansai`). Keep `<trip-id>` to 45 characters or fewer so the label fits GitHub's 50-character limit.
- **Single-trip repositories (root `trip.yaml`):** no `trip:*` label is needed; clients list issues without any `trip:*` label.
- **Pull requests:** ignore pull requests returned by the GitHub Issues API (entries with a `pull_request` field).
- **Thread state & identity:** `open` means unresolved; `closed` means resolved. Replies are standard issue comments. Author identity is the GitHub user (`user.login`); when an AI assistant posts under a human's account, repositories may optionally ask it to start the post with a visible tag such as `*(Alex's agent)*`.

## 2. Anchoring to an exact versioned line

Like code review, an anchored comment points to an immutable **`(commit SHA, path, line range)`** using a standard GitHub blob permalink:

- **YAML and other non-Markdown files:**
  `https://github.com/<owner>/<repo>/blob/<sha>/<path>#L<start>` (or `#L<start>-L<end>`)
- **Markdown files (`.md`):** include `?plain=1` so GitHub opens the line-numbered source view:
  `https://github.com/<owner>/<repo>/blob/<sha>/<path>?plain=1#L<start>` (or `#L<start>-L<end>`)

Rules for anchors:

- `<sha>` is a hex commit SHA (7–40 characters; prefer the full 40-character SHA when creating links). Branch or tag names such as `main` are **not** versioned anchors because lines move.
- `<path>` is normalized and relative to the repository root (no `.`, `..`, empty segments, or encoded slashes), in the same `<owner>/<repo>`.
- Line numbers are 1-indexed positive integers. Prefer YAML `|` literal block scalars in trip files so each prose line maps 1:1 to a source line.

## 3. Issue body layout

Place the anchor at the top of the issue body (optionally after a visible agent tag line), either inside a leading blockquote with an optional human-readable excerpt:

```markdown
> Guided matcha tasting in Uji
>
> — [`days/2027-04-11.yaml:18` @ `0123456`](https://github.com/owner/repo/blob/0123456789abcdef0123456789abcdef01234567/kansai/days/2027-04-11.yaml#L18)

Can we move this to the afternoon?
```

or as a standalone leading permalink line (with no quote):

```markdown
https://github.com/owner/repo/blob/0123456789abcdef0123456789abcdef01234567/kansai/days/2027-04-11.yaml#L18

Can we move this to the afternoon?
```

- The `> quote` is **strictly for human readers** (for example, in email notifications and on GitHub). Clients should **never** pin comments by searching for the quote text.
- Issues without a leading same-repository permalink (including freeform discussions and batched multi-question issues with links inside a list) are treated as **general** (unanchored) threads.
- Permalinks pointing to files outside the trip's spec files (such as `AGENTS.md`, `research/*.md`, or a deleted file) stay valid, clickable links without pinning inline.

## 4. Mapping anchors onto a newer commit

When displaying a trip at `head_sha` while an issue is anchored at `base_sha`:

1. If `base_sha` matches `head_sha` (exact or unambiguous prefix of at least 7 hex chars), use the line range directly.
2. Otherwise, compute the line diff of the anchored file from `base_sha` to `head_sha` (e.g. via GitHub's compare endpoint or a line diff between the two file blobs):
   - **Untouched lines** shift by the net line delta of preceding edits.
   - **Modified or deleted lines** (or insertions strictly inside a multi-line range, or a deleted/out-of-range file) are marked **outdated**, keeping the original permalink so readers can inspect the exact commented version.
