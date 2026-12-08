from app.cache import POLICIES
from app.errors import BusinessError, Missing
from app.jsoncodec import digest, dump, integer, load, object_value


def stage(db, document, actor):
    policy = object_value(document, "policy")
    raw = dump(policy)
    if len(raw.encode("utf-8")) > 64_000:
        raise BusinessError("Policy is larger than 64 KiB")
    row = db.execute("SELECT revision FROM policies WHERE body=? ORDER BY revision DESC LIMIT 1", (raw,)).fetchone()
    if row:
        revision = row["revision"]
    else:
        revision = db.execute("INSERT INTO policies(body,author) VALUES (?,?)", (raw, actor)).lastrowid
    return {"revision": revision, "checksum": digest(policy)}


def get(db, revision):
    integer(revision, "revision", 1)

    def load_policy():
        row = db.execute("SELECT body FROM policies WHERE revision=?", (revision,)).fetchone()
        if row is None:
            raise Missing("Policy revision does not exist")
        return row["body"]

    def verify(raw):
        row = db.execute("SELECT body FROM policies WHERE revision=?", (revision,)).fetchone()
        if row is None or row["body"] != raw:
            raise Missing("Policy revision does not exist")

    origin = db.execute("PRAGMA database_list").fetchone()["file"]
    raw = POLICIES.get_or_load((origin or str(db), revision), load_policy,
                               verifier=verify, ttl=0.0)
    return load(raw)


def inventory(db):
    return [{"revision": row["revision"], "author": row["author"], "checksum": digest(load(row["body"]))}
            for row in db.execute("SELECT * FROM policies ORDER BY revision DESC LIMIT 100")]
