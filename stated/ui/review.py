"""Saved observations for the local feature review. No interpolated dates or model calls."""

from dataclasses import asdict
import json


def breakdowns(store, feature, subjects):
    """Attach the lines standing at each subject's last reading, including unchanged ones."""
    by_id = {row["subject_id"]: row for row in subjects}
    for row in subjects:
        row["breakdown"] = {}
    changes = store.member_table(feature)
    # member_table is ordered by subject, member and date, with same-day revisions last.
    for change in changes.rows:
        item = dict(zip(changes.columns, change, strict=True))
        row = by_id.get(item["subject_id"])
        if row is None or item["date"] > row["checked"]:
            continue
        if item["ended"]:
            row["breakdown"].pop(item["member"], None)
        else:
            row["breakdown"][item["member"]] = item["value"]


def readings(store, feature, selection=None):
    """Join each confirmation to the exact value it checked, even if that value predates the selection."""
    definition = store.read_feature(feature)
    scope = selection[1] if selection and selection[0] == definition.id else None
    rows, dates = {}, set()
    # A value written later on the same day supersedes an earlier check of the previous value.
    for identity, name, cik, record, day, attrs, checked in store._db.execute(
            f"""SELECT e.id, e.text, json_extract(e.attributes, '$.cik'), v.id, v.as_of, v.attributes, c.as_of
               FROM records v JOIN links a ON v.record_key = a.from_key AND a.relation = 'about'
               JOIN records e ON e.record_key = a.to_key AND e.kind = 'Entity'
               LEFT JOIN feature_checks c ON c.value_key = v.record_key
               WHERE v.kind = 'Variable' AND json_extract(v.attributes, '$.feature') = ?
                 AND {store._seen('v')} AND {store._seen('a', link=True)}
               ORDER BY v.as_of, v.record_key""", (definition.id,)):
        if scope is not None and identity not in scope:
            continue
        if checked and store.as_of and checked > store.as_of:
            checked = None
        cell = [json.loads(attrs).get("value"), record, day]
        for cutoff in (day, checked):
            if cutoff is None or (scope is not None and cutoff not in scope[identity]):
                continue
            row = rows.setdefault(identity, dict(id=identity, name=name, cik=str(cik or ""), cells={}))
            row["cells"][cutoff] = cell
            dates.add(cutoff)
    return {"definition": asdict(definition), "dates": sorted(dates), "scoped": scope is not None,
            "rows": sorted(rows.values(), key=lambda r: (r["name"].casefold(), r["id"]))}
