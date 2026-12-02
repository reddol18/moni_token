"""Runs inside Mnemento's own interpreter, never imported by moni_token (issue #19, ADR-0010).

    <mnemento python> -I -X utf8 mnemento_writer.py   < {"mode": "write", "db": ..., "by": ..., "source": ...,
                                                         "batches": [{"type": ..., "rows": [...]}]}

Uses only Mnemento's deterministic series API (`mnemento.series.ingest` / `revert_batch`); nothing here reaches an
LLM. Prints one JSON line. Rules:
  - the DB file must already exist (a missing path is refused, so a typo cannot create a new database);
  - every type must already be registered as a series (Mnemento ADR-0016: the user approves new types) -> else
    nothing is written;
  - a type whose rows would change nothing gets no batch at all (a second run the same day adds no empty batches);
  - all or nothing over the run: if a later type is rejected, the batches already written by this run are reverted.
"""
import json
import sys
from pathlib import Path


def main() -> int:
    try:
        req = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
    except ValueError:
        return _out(ok=False, code="BadInput")
    try:
        from mnemento import Ledger
        from mnemento.series import ingest, point_key, point_time, revert_batch, series_schema
    except ImportError:
        return _out(ok=False, code="MnementoNotInstalled")
    if req.get("mode") == "probe":
        return _out(ok=True)
    db = req.get("db")
    if not isinstance(db, str) or not Path(db).is_file():
        return _out(ok=False, code="DbNotFound")
    led = Ledger.open(db)
    try:
        batches = req.get("batches") or []
        missing = []
        for b in batches:
            try:
                series_schema(led, b["type"])
            except Exception:
                missing.append(b["type"])
        if missing:
            return _out(ok=False, code="NotRegistered", detail=missing)
        results, done = [], []
        for b in batches:
            t, rows = b["type"], b["rows"]
            if _all_unchanged(led, t, rows, series_schema, point_key, point_time):
                results.append(dict(type=t, batch_id=None, inserted=0, updated=0, unchanged=len(rows)))
                continue
            rep = ingest(led, t, rows, by=req.get("by") or "moni_token", source=req.get("source") or "moni_token")
            if rep.batch_id is None:
                for bid in reversed(done):
                    revert_batch(led, bid)
                return _out(ok=False, code="Rejected", detail=dict(type=t, rejected=rep.rejected[:5]))
            done.append(rep.batch_id)
            results.append(dict(type=t, **rep.to_dict()))
        return _out(ok=True, results=[{k: v for k, v in r.items() if k != "rejected"} for r in results])
    finally:
        led.close()


def _all_unchanged(led, t, rows, series_schema, point_key, point_time) -> bool:
    """True when every row equals the stored point (the same test `ingest` uses for `unchanged`)."""
    schema = series_schema(led, t)
    for row in rows:
        try:
            cur = led.storage.get_series_point(t, point_key(schema, row), point_time(schema, row[schema.time_field]))
        except Exception:
            return False
        if cur is None or cur["doc"] != {k: v for k, v in row.items() if v is not None}:
            return False
    return True


def _out(**kw) -> int:
    sys.stdout.write(json.dumps(kw, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
