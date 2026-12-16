"""Reads the result tabs of the UG tracker (uploaded .xlsx or Google Sheet) into the results table.
Each exam (IPM BBA, IPM Indore) lives on its own tab. Columns are found by header text, so column order
does not matter. Text is trimmed so 'Pune ' and 'Pune' are one centre."""
import io
import json
import os
import re
from datetime import datetime, timezone

import openpyxl

from models import Meta, Result, db


def _exam_sheets():
    """EXAM_SHEETS = 'IPM BBA=Other SimTest;IPM Indore=IPMAT Indore'  ->  [(exam label, tab name), ...]"""
    raw = os.environ.get("EXAM_SHEETS") or "IPM BBA=Other SimTest;IPM Indore=IPMAT Indore"
    out = []
    for part in re.split(r"[;\n]", raw):
        if "=" in part:
            label, tab = part.split("=", 1)
            if label.strip() and tab.strip():
                out.append((label.strip(), tab.strip()))
    return out


EXAM_SHEETS = _exam_sheets()
EXAMS = [e for e, _ in EXAM_SHEETS]

NOTES = []        # what the last import had to guess; shown to the admin after an upload
NOT_SECTIONS = {"total", "overall", "air", "center", "centre"}


def _label_key(label):
    """'QA (MCQ)' and 'QA(MCQ)' are the same section."""
    return re.sub(r"\s+", "", label.lower())


def _norm(v):
    return re.sub(r"\s+", " ", str(v if v is not None else "")).strip().lower()


def _txt(v):
    return re.sub(r"\s+", " ", str(v)).strip() if v is not None else ""


def _num(v):
    if v is None or v == "":
        return None
    try:
        return float(str(v).replace(",", "").strip())
    except ValueError:
        return None


def _int(v):
    n = _num(v)
    return int(round(n)) if n is not None else None


def _rank(values):
    """Competition ranking (1,2,2,4) of a list of scores, highest first. None stays None."""
    order = sorted((v for v in values if v is not None), reverse=True)
    return [None if v is None else order.index(v) + 1 for v in values]


def parse(rows, exam):
    hdr = next((i for i, r in enumerate(rows[:15]) if any(_norm(c) in ("imspin", "ims pin") for c in r)), None)
    if hdr is None:
        raise ValueError(f"[{exam}] Could not find a header row with 'IMS PIN'")
    heads = [_norm(c) for c in rows[hdr]]

    def col(pred):
        return next((i for i, h in enumerate(heads) if h and pred(h)), None)

    c = {
        "imspin": col(lambda h: h in ("imspin", "ims pin")),
        "air_rank": col(lambda h: h in ("air rank", "air")),
        "test_id": col(lambda h: h in ("testid", "test id")),
        "name": col(lambda h: h in ("name", "student name")),
        "branch": col(lambda h: h == "branch"),
        "variant": col(lambda h: h == "variant"),
        "total_score": col(lambda h: h == "total score"),
        "overall": col(lambda h: h in ("overall marks", "overall score", "overall")),
        "overall_att": col(lambda h: h.startswith("overall") and "attempt" in h),
        "test_name": col(lambda h: h in ("simtest name", "sim test name", "test name", "simtest", "sim test")),
        "center": col(lambda h: h.startswith("service center") or h.startswith("service centre")
                      or h in ("center name", "centre name", "center", "centre")),
        "test_no": col(lambda h: h in ("simtest number", "simtest no", "simtest no.")),
        "center_rank": col(lambda h: h in ("center rank", "centre rank")),
    }
    if c["center"] is None and c["branch"] is not None:        # no separate centre column: the Branch column is the centre
        c["center"] = c["branch"]
        NOTES.append(f"[{exam}] No 'Service Center Name' column found, so the Branch column is used as the centre.")
    # Sections come straight from the headers:  "<name> Questions Attempted"  and  "<name> Score"  (or just "<name>").
    raw = [_txt(h) for h in rows[hdr]]
    sections = {}                                           # key -> {"label", "att", "score"}  (column indexes)
    for i, t in enumerate(raw):
        m = re.match(r"^(.*?)\s*questions?\s*attempted$", t, re.I)
        if m and m.group(1).strip() and _label_key(m.group(1)) not in NOT_SECTIONS:
            sections.setdefault(_label_key(m.group(1)), {"label": m.group(1).strip(), "att": None, "score": None})["att"] = i
    for key, sec in sections.items():                       # the score column of each section
        sec["score"] = next((i for i, t in enumerate(raw) if i != sec["att"] and _label_key(t) in
                             (key, key + "score", key + "marks", key + "marksobtained", key + "marksobatined")), None)
    for i, t in enumerate(raw):                             # sections that only have a score column
        m = re.match(r"^(.*?)\s+(score|marks)$", t, re.I)
        if m and _label_key(m.group(1)) not in NOT_SECTIONS and _label_key(m.group(1)) not in sections \
                and not any(s_["score"] == i for s_ in sections.values()):
            sections[_label_key(m.group(1))] = {"label": m.group(1).strip(), "att": None, "score": i}
    sections = {k: v for k, v in sections.items() if v["score"] is not None or v["att"] is not None}
    missing = [k for k in ("imspin", "center", "overall") if c[k] is None]
    if c["test_id"] is None and c["test_name"] is None:
        missing.append("testId or SimTest Name")
    if missing:
        raise ValueError(f"[{exam}] Missing columns in the sheet: " + ", ".join(missing))

    out, skipped, no_name, na_variant = {}, 0, 0, 0
    for r in rows[hdr + 1:]:
        r = list(r) + [None] * (len(heads) - len(r))
        pin = _txt(r[c["imspin"]]).upper().replace(" ", "")
        tname = _txt(r[c["test_name"]]) if c["test_name"] is not None else ""
        if not tname and c["test_no"] is not None and _txt(r[c["test_no"]]):
            tname = f"SimTest {_txt(r[c['test_no']])}"
        tid = (_txt(r[c["test_id"]]) if c["test_id"] is not None else "") or tname     # testId can be blank
        if not pin or not tid:
            skipped += 1
            continue
        name = _txt(r[c["name"]]) if c["name"] is not None else ""
        if not name:
            no_name += 1
            name = pin
        variant = _txt(r[c["variant"]]) if c["variant"] is not None else ""
        if variant.upper() in ("#N/A", "N/A"):               # the sheet's lookup did not find the student's course
            variant, na_variant = "", na_variant + 1
        rec = {"exam": exam, "imspin": pin, "test_id": tid, "test_name": tname or tid, "name": name,
               "branch": _txt(r[c["branch"]]) if c["branch"] is not None else "",
               "variant": variant,
               "center": _txt(r[c["center"]]),
               "air_rank": _int(r[c["air_rank"]]) if c["air_rank"] is not None else None,
               "center_rank": _int(r[c["center_rank"]]) if c["center_rank"] is not None else None,
               "total_score": _num(r[c["total_score"]]) if c["total_score"] is not None else None,
               "overall": _num(r[c["overall"]]),
               "overall_att": _num(r[c["overall_att"]]) if c["overall_att"] is not None else None}
        rec["secs"] = {key: {"att": _num(r[sec["att"]]) if sec["att"] is not None else None,
                             "score": _num(r[sec["score"]]) if sec["score"] is not None else None}
                       for key, sec in sections.items()}
        out[(pin, tid)] = rec
    recs = list(out.values())

    used = {k for k in sections for rec in recs if any(v is not None for v in rec["secs"][k].values())}
    keep = [k for k in sections if k in used]
    dropped = [sections[k]["label"] for k in sections if k not in used]
    layout = {"sections": [{"key": k, "label": sections[k]["label"], "att": any(rec["secs"][k]["att"] is not None for rec in recs)} for k in keep],
              "overall_att": any(x["overall_att"] is not None for x in recs), "total": any(x["total_score"] is not None for x in recs)}
    for rec in recs:
        rec["secs"] = json.dumps({k: rec["secs"][k] for k in keep})
    NOTES.append(f"[{exam}] Sections shown: " + (", ".join(sections[k]["label"] for k in keep) or "none found") + "."
                 + (f" Empty and hidden: {', '.join(dropped)}." if dropped else ""))

    # AIR / centre rank are only calculated here when the sheet has none at all for that test (or centre).
    by_test = {}
    for rec in recs:
        by_test.setdefault(rec["test_name"], []).append(rec)
    filled_air = filled_centre = 0
    for t_recs in by_test.values():
        if not any(x["air_rank"] is not None for x in t_recs):
            for x, rk in zip(t_recs, _rank([x["overall"] for x in t_recs])):
                x["air_rank"] = rk
            filled_air += 1
        by_centre = {}
        for x in t_recs:
            by_centre.setdefault(x["center"], []).append(x)
        for centre, cr in by_centre.items():
            if centre and not any(x["center_rank"] is not None for x in cr):
                for x, rk in zip(cr, _rank([x["overall"] for x in cr])):
                    x["center_rank"] = rk
                filled_centre += 1
    if filled_air:
        NOTES.append(f"[{exam}] AIR rank was empty for {filled_air} test(s): it was calculated from the overall marks.")
    if filled_centre:
        NOTES.append(f"[{exam}] Centre rank was empty for {filled_centre} test/centre group(s): it was calculated from the overall marks.")
    if c["center"] == c["branch"] and recs and len({x["center"] for x in recs}) > max(60, len(recs) // 5):
        NOTES.append(f"[{exam}] The Branch column (used as centre) has {len({x['center'] for x in recs})} different values for {len(recs)} rows. "
                     "It may hold student names: check that the header row lines up with the data, or add a 'Service Center Name' column.")
    if no_name:
        NOTES.append(f"[{exam}] {no_name} row(s) have no Name; the IMS PIN is shown instead.")
    if na_variant:
        NOTES.append(f"[{exam}] {na_variant} row(s) have #N/A as Variant; the variant is left blank.")
    return recs, skipped, layout


def rows_from_xlsx(fileobj):
    """-> {exam: rows} for every configured tab that exists in the workbook."""
    wb = openpyxl.load_workbook(io.BytesIO(fileobj.read()), data_only=True, read_only=True)
    tabs = {w.title.strip().lower(): w for w in wb.worksheets}
    out = {}
    for exam, tab in EXAM_SHEETS:
        ws = tabs.get(tab.lower())
        if ws is not None:
            out[exam] = [list(r) for r in ws.iter_rows(values_only=True)]
    if not out:
        raise ValueError("None of the tabs " + ", ".join(f"'{t}'" for _, t in EXAM_SHEETS)
                         + f" were found. Tabs in the file: {[w.title for w in wb.worksheets]}")
    return out


def gsheet_configured():
    return bool(os.environ.get("RESULTS_GSHEET_ID") and os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON"))


def rows_from_gsheet():
    """-> {exam: rows}, read with the service account (the sheet must be shared with its email as Viewer)."""
    import requests
    from google.auth.transport.requests import Request
    from google.oauth2 import service_account

    sheet_id, sa = os.environ.get("RESULTS_GSHEET_ID"), os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
    if not sheet_id or not sa:
        raise ValueError("RESULTS_GSHEET_ID / GOOGLE_SERVICE_ACCOUNT_JSON are not configured")
    creds = service_account.Credentials.from_service_account_info(
        json.loads(sa), scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"])
    creds.refresh(Request())
    out = {}
    for exam, tab in EXAM_SHEETS:
        rng = "'" + tab.replace("'", "''") + "'"            # 'Other SimTest' works, Other SimTest may not
        url = f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values/{requests.utils.quote(rng, safe='')}"
        r = requests.get(url, headers={"Authorization": f"Bearer {creds.token}"},
                         params={"valueRenderOption": "UNFORMATTED_VALUE"}, timeout=90)
        if r.status_code >= 400:
            try:
                detail = r.json().get("error", {}).get("message", "")
            except ValueError:
                detail = r.text[:200]
            raise ValueError(f"Google Sheets said {r.status_code} for tab '{tab}': {detail}")
        out[exam] = r.json().get("values", [])
    return out


def store(sheets, source):
    NOTES.clear()
    recs, skipped, layouts = [], 0, {}
    for exam, rows in sheets.items():
        r, s, lay = parse(rows, exam)
        recs += r
        skipped += s
        layouts["layout:" + exam] = json.dumps(lay)
    Result.query.delete()
    Meta.query.filter(Meta.key.like("layout:%")).delete(synchronize_session=False)
    for i in range(0, len(recs), 500):
        db.session.bulk_insert_mappings(Result, recs[i:i + 500])
    stamp = datetime.now(timezone.utc).strftime("%d %b %Y %H:%M UTC")
    for k, v in (("last_updated", stamp), ("last_source", source), *layouts.items()):
        m = db.session.get(Meta, k) or Meta(key=k)
        m.value = v
        db.session.add(m)
    db.session.commit()
    return len(recs), skipped
