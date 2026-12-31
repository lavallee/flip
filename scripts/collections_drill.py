"""Offline synthetic successor exercise using Flip's cold BagIt exporter."""
import argparse
import hashlib
import io
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

from flip.export import export_bag

PUBLIC = "public"
SEALED = "sealed"
ROLE = "collection-reader"
CUSTODIAN = "successor-archive"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def save(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def openssl(*args, data=None):
    return subprocess.run(
        ["openssl", *map(str, args)], input=data, capture_output=True, check=True
    ).stdout


def tone():
    output = io.BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setparams((1, 1, 8000, 0, "NONE", "not compressed"))
        stream.writeframes(bytes([128, 192, 128, 64]) * 200)
    return output.getvalue()


def pack(root, certificate):
    notebook = root / "accession"
    notebook.mkdir()
    (notebook / "index.md").write_text("---\nflip: '0.4'\n---\n", encoding="utf-8")
    media = {
        "open": ("notes.txt", b"Synthetic field notes\n"),
        "stub": ("tone.wav", tone()),
        "dark": ("drawing.ppm", b"P3\n2 1\n255\n255 0 0 0 0 255\n"),
    }
    records = [
        dict(id="open", title="Field notes", record=PUBLIC, media=PUBLIC, thumb=PUBLIC),
        dict(id="stub", title="Sound deposit", record=PUBLIC, media=SEALED, thumb=SEALED),
        dict(id="dark", title="Drawing deposit", record=SEALED, media=SEALED, thumb=SEALED),
    ]
    originals = {}
    for record in records:
        item = record["id"]
        name, original = media[item]
        for surface, filename, content in (
            ("media", name, original),
            ("thumb", "preview.ppm", b"P3\n1 1\n255\n0 0 255\n"),
        ):
            path = f"{item}-{filename}"
            originals[path] = digest(content)
            if record[surface] == SEALED:
                path += ".cms"
                content = openssl("cms", "-encrypt", "-binary", "-outform", "DER",
                                  "-aes-256-gcm", certificate, data=content)
            (notebook / path).write_bytes(content)
            record[f"{surface}_path"] = path
    # Dark description travels in the sealed inventory, separate from public metadata.
    dark = records.pop()
    (notebook / "dark-record.cms").write_bytes(
        openssl("cms", "-encrypt", "-binary", "-outform", "DER", "-aes-256-gcm",
                certificate, data=json.dumps(dark).encode())
    )
    save(notebook / "accession.json", {
        "schema": "synthetic-accession/1",
        "provenance": "Synthetic creator deposit. Original formats retained in transfer.",
        "terms": {
            "custodian": CUSTODIAN, "reader_role": ROLE, "release_authority": "donor-board",
            "release_trigger": "written donor approval", "trigger_observed": False,
        },
        "records": records,
    })
    bag = export_bag(notebook, root / "transport")
    return bag, originals, digest((bag / "manifest-sha256.txt").read_bytes())


def validate(bag, expected_manifest):
    manifest = (bag / "manifest-sha256.txt").read_bytes()
    if digest(manifest) != expected_manifest:
        raise ValueError("out-of-band manifest pin mismatch")
    paths = {}
    for line in manifest.decode().splitlines():
        checksum, name = line.split("  ", 1)
        path = bag / name
        if path.parent != bag / "data" or name in paths or path.is_symlink():
            raise ValueError("unexpected manifest path")
        if digest(path.read_bytes()) != checksum:
            raise ValueError(f"payload fixity mismatch: {name}")
        paths[name] = checksum
    if (bag / "data").is_symlink() or set(paths) != {
        path.relative_to(bag).as_posix() for path in (bag / "data").iterdir()
    }:
        raise ValueError("manifest does not cover the complete payload")
    return len(paths)


def migrate(output, catalog, records):
    """Move the JSON finding aid to normalized SQLite tables in memory."""
    with sqlite3.connect(":memory:") as db:
        db.executescript("""
            CREATE TABLE records (id TEXT PRIMARY KEY, title TEXT, visibility TEXT);
            CREATE TABLE files (id TEXT REFERENCES records, surface TEXT,
                                visibility TEXT, path TEXT, PRIMARY KEY (id, surface));
            CREATE TABLE context (key TEXT PRIMARY KEY, value TEXT);
        """)
        db.executemany("INSERT INTO context VALUES (?, ?)", [
            (key, json.dumps(catalog[key])) for key in ("provenance", "terms")
        ])
        for r in records:
            db.execute("INSERT INTO records VALUES (?, ?, ?)", (r["id"], r["title"], r["record"]))
            db.executemany("INSERT INTO files VALUES (?, ?, ?, ?)", [
                (r["id"], surface, r[surface], r[f"{surface}_path"])
                for surface in ("media", "thumb")
            ])
        restored = {
            item: dict(id=item, title=title, record=visibility)
            for item, title, visibility in db.execute("SELECT * FROM records ORDER BY rowid")
        }
        for item, surface, visibility, path in db.execute("SELECT * FROM files"):
            restored[item].update({surface: visibility, f"{surface}_path": path})
        context = {key: json.loads(value) for key, value in db.execute("SELECT * FROM context")}
        # Persist only the public finding aid. Private records stay in memory.
        with sqlite3.connect(output / "public-index.sqlite") as public:
            public.execute("CREATE TABLE finding_aid (id TEXT PRIMARY KEY, title TEXT)")
            public.executemany("INSERT INTO finding_aid VALUES (?, ?)", [
                (r["id"], r["title"]) for r in restored.values() if r["record"] == PUBLIC
            ])
            indexed = [row[0] for row in public.execute("SELECT id FROM finding_aid ORDER BY id")]
    return list(restored.values()), context, indexed


def views(records, data, certificate, key, privileged, files=None):
    visible = {}
    direct = {}
    for r in records:
        item = r["id"]
        if r["record"] != PUBLIC and not privileged:
            continue
        visible[item] = r["title"]
        for surface in ("media", "thumb"):
            visibility = r[surface]
            if visibility != PUBLIC and not privileged:
                continue
            path = data / r[f"{surface}_path"]
            content = path.read_bytes()
            if visibility == SEALED:
                content = openssl("cms", "-decrypt", "-binary", "-inform", "DER",
                                  "-recip", certificate, "-inkey", key, data=content)
            name = path.name.removesuffix(".cms")
            direct[name] = digest(content)
            if files is not None:
                (files / name).write_bytes(content)
    return {"discovery": visible, "direct": direct, "export": {
        "records": visible, "files": direct,
    }}


def receive(output, bag, pin, grant, certificate, key):
    count = validate(bag, pin)
    data = bag / "data"
    catalog = read(data / "accession.json")
    if catalog["schema"] != "synthetic-accession/1":
        raise ValueError("unsupported accession schema")
    terms = catalog["terms"]
    records = catalog["records"]
    privileged = key is not None and grant == {
        "custodian": terms["custodian"], "roles": {"local-curator": terms["reader_role"]},
    }
    exception = None
    if privileged:
        try:
            dark = json.loads(openssl("cms", "-decrypt", "-binary", "-inform", "DER",
                                     "-recip", certificate, "-inkey", key,
                                     data=(data / "dark-record.cms").read_bytes()))
            records = [*records, dark]
            before_curator = views(records, data, certificate, key, True)
        except subprocess.CalledProcessError:
            privileged = False
            records = catalog["records"]
            exception = "sealed inventory or payload could not be opened"
    if not privileged:
        exception = exception or "approved custodian, role mapping or key missing"
        before_curator = views(records, data, None, None, False)
    before_public = views(records, data, None, None, False)
    output.mkdir()
    restored, context, indexed = migrate(output, catalog, records)
    public_files = output / "public-files"
    public_files.mkdir()
    after_public = views(restored, data, None, None, False, public_files)
    after_curator = views(restored, data, certificate, key, privileged)
    if before_public != after_public or before_curator != after_curator:
        raise ValueError("migration changed an access outcome")
    save(output / "finding-aid.json", after_public)
    save(output / "receipt.json", {
        "verified_payload_files": count, "manifest_pin": pin,
        "before": {"public": before_public, "curator": before_curator},
        "after": {"public": after_public, "curator": after_curator},
        "public_index": indexed, "context": context, "exception": exception,
    })


def run(output):
    output.mkdir()
    with tempfile.TemporaryDirectory(dir=output) as staging:
        sender = Path(staging)
        key = sender / "fixture-key.pem"
        cert = sender / "fixture-cert.pem"
        openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj",
                "/CN=Synthetic Collection", "-days", "1", "-keyout", key, "-out", cert)
        bag, originals, pin = pack(sender, cert)
        baseline = sender / "baseline"
        baseline.mkdir()
        shutil.copyfile(bag / "data" / "index.md", baseline / "index.md")
        (baseline / "restricted.wav").write_bytes(tone())
        baseline_bag = export_bag(baseline, sender / "baseline-bag")
        clear = (baseline_bag / "data" / "restricted.wav").read_bytes()
        assert clear == tone()
        save(output / "baseline.json", {
            "clear_restricted_media_sha256": digest(clear),
            "accession_terms_present": (baseline_bag / "data" / "accession.json").exists(),
        })
        print("PASS baseline observation: raw BagIt preserved restricted audio in clear")
        for name, grant, has_key in (
            ("approved", {"custodian": CUSTODIAN, "roles": {"local-curator": ROLE}}, True),
            ("no-role-map", {"custodian": CUSTODIAN, "roles": {}}, True),
            ("no-key", {"custodian": CUSTODIAN, "roles": {"local-curator": ROLE}}, False),
            ("wrong-custodian", {"custodian": "other", "roles": {"local-curator": ROLE}}, True),
        ):
            receiver = output / name
            receiver.mkdir()
            shutil.copytree(bag, receiver / "bag")
            inputs = receiver / "inputs.json"
            save(inputs, {"grant": grant, "pin": pin})
            command = [sys.executable, str(Path(__file__).resolve()), "receive"]
            if has_key:
                shutil.copyfile(key, receiver / "key.pem")
                shutil.copyfile(cert, receiver / "cert.pem")
            try:
                subprocess.run(command, cwd=receiver, check=True)
            finally:
                (receiver / "key.pem").unlink(missing_ok=True)
                (receiver / "cert.pem").unlink(missing_ok=True)
            receipt = read(receiver / "restored" / "receipt.json")
            for phase in ("before", "after"):
                public = receipt[phase]["public"]
                curator = receipt[phase]["curator"]
                assert public["discovery"] == {"open": "Field notes", "stub": "Sound deposit"}
                assert public["direct"] == {
                    file: originals[file] for file in ("open-notes.txt", "open-preview.ppm")
                }
                assert public["export"] == {"records": public["discovery"], "files": public["direct"]}
                if name == "approved":
                    assert curator["discovery"] == {**public["discovery"], "dark": "Drawing deposit"}
                    assert curator["direct"] == originals
                    assert receipt["exception"] is None
                else:
                    assert curator == public
                    assert receipt["exception"]
            public_dir = receiver / "restored" / "public-files"
            assert {p.name: digest(p.read_bytes()) for p in public_dir.iterdir()} == public["direct"]
            assert receipt["public_index"] == ["open", "stub"]
            assert receipt["context"]["terms"]["trigger_observed"] is False
            print(f"PASS {name}: pre/post access matrix, export and rebuilt index")
        rejected = output / "tampered"
        rejected.mkdir()
        shutil.copytree(bag, rejected / "bag")
        shutil.copyfile(output / "approved" / "inputs.json", rejected / "inputs.json")
        (rejected / "bag" / "data" / "accession.json").write_text("{}")
        attempt = subprocess.run(command, cwd=rejected, capture_output=True, text=True)
        assert attempt.returncode != 0 and "payload fixity mismatch" in attempt.stderr
        assert not (rejected / "restored").exists()
        (rejected / "rejection.txt").write_text(attempt.stderr, encoding="utf-8")
        print("PASS tampered: payload rejected before catalog restore")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("run", "receive"))
    parser.add_argument("output", type=Path, nargs="?")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O so the drill checks execute")
    if args.mode == "run":
        if args.output is None:
            parser.error("run requires a fresh output path")
        run(args.output.resolve())
    else:
        inputs = read(Path("inputs.json"))
        key = Path("key.pem")
        receive(Path("restored"), Path("bag"), inputs["pin"], inputs["grant"],
                Path("cert.pem"), key if key.is_file() else None)


if __name__ == "__main__":
    main()
