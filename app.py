#!/usr/bin/env python3
"""NDK Pack List Org — upload, process, download PDF, packing issues, CS report."""
import os
import json
import uuid
from datetime import datetime
from flask import (
    Flask, request, render_template, redirect, url_for,
    flash, send_file, session, jsonify,
)
from processor import process_pack_list

BASE = os.path.dirname(os.path.abspath(__file__))
UPLOAD = os.path.join(BASE, "uploads")
OUTPUT = os.path.join(BASE, "output")
os.makedirs(UPLOAD, exist_ok=True)
os.makedirs(OUTPUT, exist_ok=True)

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "ndk-pack-list-org-secret")
app.config["MAX_CONTENT_LENGTH"] = 80 * 1024 * 1024


def _load_session_data(path):
    if not path or not os.path.isfile(path):
        return None
    try:
        return json.load(open(path))
    except Exception:
        return None


def _save_session_data(path, data):
    json.dump(data, open(path, "w"), indent=2)


def _pdf_path(sid):
    return os.path.join(OUTPUT, f"PACK_LIST_SORTED_{sid}.pdf")


def _session_path(sid):
    return _pdf_path(sid) + ".session.json"


@app.route("/", methods=["GET"])
def index():
    return render_template("index.html")


@app.route("/process", methods=["POST"])
def process():
    pack = request.files.get("pack_list")
    tnt = request.files.get("tnt_sheet")
    if not pack or not pack.filename:
        flash("Please choose a packing list PDF.")
        return redirect(url_for("index"))
    if not pack.filename.lower().endswith(".pdf"):
        flash("Packing list must be a PDF.")
        return redirect(url_for("index"))

    sid = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
    pack_path = os.path.join(UPLOAD, f"{sid}_pack.pdf")
    pack.save(pack_path)

    tnt_path = None
    if tnt and tnt.filename and tnt.filename.lower().endswith(".pdf"):
        tnt_path = os.path.join(UPLOAD, f"{sid}_tnt.pdf")
        tnt.save(tnt_path)

    out_path = _pdf_path(sid)
    img_dir = os.path.join(OUTPUT, f"imgs_{sid}")
    os.makedirs(img_dir, exist_ok=True)

    try:
        result = process_pack_list(pack_path, out_path, tnt_pdf=tnt_path, img_dir=img_dir)
    except Exception as e:
        flash(f"Processing error: {e}")
        return redirect(url_for("index"))

    if not result.get("ok") or not os.path.isfile(out_path):
        flash(
            "Processing finished but the sorted PDF was not created. "
            "Upload a WooCommerce packing list (not pick list) and try again."
        )
        return redirect(url_for("index"))

    session["sid"] = sid
    session["last_result"] = {
        "orders": result.get("orders", 0),
        "exceptions": result.get("exceptions", []),
        "box_summary": result.get("box_summary", {}),
        "tnt_count": result.get("tnt_count", 0),
        "filename": os.path.basename(out_path),
        "sid": sid,
        "pdf_bytes": os.path.getsize(out_path),
        "pdf_ready": True,
    }
    return redirect(url_for("done", sid=sid))


@app.route("/done")
@app.route("/done/<sid>")
def done(sid=None):
    sid = sid or session.get("sid")
    if not sid:
        flash("No job found. Please process a packing list first.")
        return redirect(url_for("index"))
    result = dict(session.get("last_result") or {})
    result["sid"] = sid
    result["filename"] = result.get("filename") or f"PACK_LIST_SORTED_{sid}.pdf"
    path = _pdf_path(sid)
    result["pdf_ready"] = os.path.isfile(path)
    if result["pdf_ready"]:
        result["pdf_bytes"] = os.path.getsize(path)
    return render_template("done.html", result=result, sid=sid)


@app.route("/download")
@app.route("/download/<sid>")
def download(sid=None):
    sid = sid or session.get("sid")
    if not sid:
        flash("No file ready. Please process a packing list first.")
        return redirect(url_for("index"))
    path = _pdf_path(sid)
    if not os.path.isfile(path):
        flash("Sorted PDF not found. Please process the list again.")
        return redirect(url_for("index"))
    return send_file(
        path,
        as_attachment=True,
        download_name=f"PACK_LIST_SORTED_{sid}.pdf",
        mimetype="application/pdf",
    )


@app.route("/packing")
@app.route("/packing/<sid>")
def packing(sid=None):
    sid = sid or session.get("sid")
    path = _session_path(sid) if sid else None
    data = _load_session_data(path)
    if not data:
        flash("No packing session. Process a list first.")
        return redirect(url_for("index"))
    return render_template("packing.html", orders=data.get("orders", []), sid=sid)


@app.route("/api/issue", methods=["POST"])
def api_issue():
    sid = session.get("sid") or (request.get_json(silent=True) or {}).get("sid")
    path = _session_path(sid) if sid else None
    data = _load_session_data(path)
    if not data:
        return jsonify({"ok": False, "error": "no session"}), 400
    body = request.get_json(force=True, silent=True) or {}
    oid = str(body.get("order_id", ""))
    sku = str(body.get("sku", ""))
    issue = str(body.get("issue", "Good to ship"))
    if issue not in ("Good to ship", "NIT", "Color Change", "Sores"):
        issue = "Good to ship"
    for order in data.get("orders", []):
        if order.get("order_id") == oid:
            for it in order.get("items", []):
                if it.get("sku") == sku:
                    it["issue"] = issue
                    _save_session_data(path, data)
                    return jsonify({"ok": True, "issue": issue})
    return jsonify({"ok": False, "error": "not found"}), 404


@app.route("/report")
@app.route("/report/<sid>")
def report(sid=None):
    sid = sid or session.get("sid")
    path = _session_path(sid) if sid else None
    data = _load_session_data(path)
    if not data:
        flash("No session. Process a list first.")
        return redirect(url_for("index"))
    issues = []
    for order in data.get("orders", []):
        for it in order.get("items", []):
            if it.get("issue") and it["issue"] != "Good to ship":
                issues.append({
                    "order_id": order.get("order_id"),
                    "customer": order.get("customer"),
                    "sku": it.get("sku"),
                    "product": it.get("product"),
                    "issue": it.get("issue"),
                })
    return render_template("report.html", issues=issues, orders=data.get("orders", []), sid=sid)


@app.route("/report/download")
@app.route("/report/download/<sid>")
def report_download(sid=None):
    sid = sid or session.get("sid")
    path = _session_path(sid) if sid else None
    data = _load_session_data(path)
    if not data:
        flash("No session.")
        return redirect(url_for("index"))
    lines = [
        "NDK Pack List Org — Customer Service Issue Report",
        f"Generated: {datetime.now().isoformat()}",
        "",
    ]
    count = 0
    for order in data.get("orders", []):
        for it in order.get("items", []):
            if it.get("issue") and it["issue"] != "Good to ship":
                count += 1
                lines.append(
                    f"Order {order.get('order_id')} | {order.get('customer')} | "
                    f"{it.get('sku')} | {it.get('product')} | ISSUE: {it.get('issue')}"
                )
    if count == 0:
        lines.append("No issues recorded (all Good to ship).")
    report_path = os.path.join(OUTPUT, f"CS_REPORT_{sid or 'report'}.txt")
    open(report_path, "w").write("\n".join(lines))
    return send_file(report_path, as_attachment=True, download_name=os.path.basename(report_path))


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
