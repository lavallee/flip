# Synthetic collections handoff exercise

From the Flip checkout, with the development environment and system OpenSSL
available, run the exercise against a fresh output directory.

```sh
uv sync --locked
uv run python scripts/collections_drill.py run ./collections-receipt
```

The exercise applies the NJSD offline restoration pattern to an accession with
a public record, a public stub with sealed audio and a sealed drawing record.
Flip's existing exporter bags the sender's prepared files. The receiver checks
each payload hash and the separately supplied manifest pin before reading
the terms. It rebuilds the finding aid and public files after migrating the
JSON catalog to a normalized SQLite schema. The access matrix also exercises
absent roles, an absent key, a different custodian and corrupted package bytes.

Publish only the generated finding aid, public files and public index if
adapting this exercise. The transport contains restricted inventory paths.
The receipt includes privileged read-back and belongs with the restricted
test material. This fixture simulates an authenticated out-of-band manifest
pin and approved local role mapping. The temporary key is for synthetic data.

Before real deposits, qualify authenticated pin and grant delivery, durable
key custody, and separate authorization at serving and export boundaries.
The drill carries a pending release trigger through migration. Approval
and execution of an actual release are outside this exercise.
