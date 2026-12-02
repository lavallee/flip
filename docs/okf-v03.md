# OKF v0.3 compatibility in Flip

New Flip notebooks and beats declare OKF v0.3 in the root index. The format
is still Markdown with YAML frontmatter, and a typed page is still a concept.
The November 18 release makes two existing values read differently. It also
defines how to handle optional fields, adds bundle metadata and a replacement
path, and reserves the `x-` prefix for extensions. The assessment below uses
the upstream specification at commit `527e81aff55992be21507e97004286789126f88c`.
[Specification §13](https://github.com/open-knowledge-format/open-knowledge-format/blob/527e81aff55992be21507e97004286789126f88c/SPEC.md#13-changes-from-v02) · [Release announcement](https://cloud.google.com/blog/products/data-analytics/introducing-okf-v0-3)

| Upstream change | Flip behavior |
| --- | --- |
| **Path fields and links (§6).** A leading slash starts at the bundle root. Other paths start beside the document. | Claim citations already used the bundle-root form. Migration makes a successful legacy root fallback explicit, after trying the document-relative path first. Rename updates both forms, including source, computation, executor, attester and replacement fields. It keeps URI queries and fragments. |
| **Current verification (§5.2–5.3).** Review events only contribute to trust if they cover the latest meaningful change. | `flip export json --render-version 2` derives `okf.trust_tier` for sources and claims. Citation and derivation edits on a claim advance `generated.at`, and the old checks remain in `verified`. Status rulings and link repairs retain the generation record. When editing concept prose by hand, update `generated.by` and `generated.at` for meaningful changes. |
| **Freshness (§5.5).** A date means midnight UTC. An offset date-time names an instant. | The second JSON render contract reports `okf.staleness` when a deadline was supplied. A malformed deadline is reported as malformed and `flip doctor` warns on entity pages. Flip’s source freshness judgment is a separate field. |
| **Lifecycle (§5.4).** Standard `superseded_by` is a path for a deprecated concept. | Flip claim supersession records the successor ID in `x-flip-superseded-by`. Readers still recognize historical claim IDs. Flip retains its existing workflow statuses. A generic OKF reader filtering for stable concepts excludes status values it does not recognize. |
| **Metadata and extensions (§4.1, §8.1).** Bundle roots may carry `title`, `description` and `license`. Unknown fields can occur inside standard mappings. | Root metadata survives regeneration. Claim citation refresh preserves extensions inside retained source entries and keeps entries with no ID, such as scope descriptors. |
| **Optional computation contracts (§10).** OKF can describe a computation, executor and independent attester. | Flip preserves those declarations in Markdown and handles their path fields. Computation execution and attestation are outside Flip’s notebook workflow. |

OKF trust is an advisory signal about review of a concept. Flip’s claim
`verified` status still has its own evidence and attribution rules, and the
original `flip-render/1` projection retains its existing contract.

## Keep using an existing notebook

An OKF version upgrade is optional for existing notebooks. Open, edit, and
export a notebook as usual. Flip keeps its declaration and supports the
historical root fallback for paths. Existing v1 JSON consumers keep the
same fields. Readers that display the v0.3 trust tier may display an older
review as historical if the concept changed after it was reviewed. Review
the current content again only when it needs a fresh sign-off.

Claim supersession continues to write the original successor ID field in
legacy notebooks, so older Flip clients can follow newly recorded successors.
Legacy `yes`/`no` and `on`/`off` publishing flags keep their
meaning, and ordinary saves write them back as booleans.

## Upgrade an existing notebook

`flip show` displays the version stored in the notebook. Older notebooks
show how to preview the optional upgrade. `flip show --json`
exposes the stored version as `okf_version`.

Run `flip migrate --dry-run` to see the version change, a count of existing
pages with OKF path or successor updates, and any older Flip profile work.
The preview makes no writes. For very old notebooks with `notebook.toml`, it
summarizes the ledger conversion.

When ready, run `flip migrate` in the notebook, then `flip doctor` and
review the Git diff. Migration changes the declaration after processing the notebook’s
authored pages. Migrate independently nested notebooks from their own roots.
Existing exports retain their original version until
regenerated from an upgraded notebook. Ordinary saves preserve the declared
version. Flip accepts old and unfamiliar declarations. The root fallback applies
to older or undeclared bundles. Flip imports bundles that carry its notebook
manifest, including its own OKF exports and BagIt bags.

The specification allows an external OKF tool to browse a Flip notebook and
understand the standard fields. The Flip profile supplies custody, source
judgment and claim policy for readers that understand those fields. The same
generic reader can keep that metadata when it updates the notebook.
