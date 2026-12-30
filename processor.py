#!/usr/bin/env python3
"""NDK Pack List Org — processor for web app.
Features: greenhouse sort, C4APRS/short SKUs, size ranges (8-10"), missing-line
exceptions on page 1, multi-box (no auto-cooler), TNT combines, photo lock.
"""
import pdfplumber
import re
import os
import subprocess
import tempfile
import json
from collections import OrderedDict, defaultdict, Counter
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import (
    SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer,
    PageBreak, Image as RLImage, Flowable
)

def parse_tnt_pdf(tnt_path):
    tnt = {}
    text = ""
    try:
        text = subprocess.check_output(
            ["pdftotext", "-layout", tnt_path, "-"],
            stderr=subprocess.DEVNULL, text=True, errors="replace",
        )
    except Exception:
        try:
            with pdfplumber.open(tnt_path) as pdf:
                text = "\n".join((p.extract_text() or "") for p in pdf.pages)
        except Exception:
            return tnt
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = re.search(r"\b(3[56]\d{5})\b", line)
        if not m:
            continue
        oid = m.group(1)
        before = line[: m.start()].strip()
        if not before and i > 0:
            before = lines[i - 1].strip()
        name = re.sub(r"\s+", " ", before).strip()
        if (not name or "TRANSIT" in name.upper() or name.upper() in
                ("CUSTOMER NAME", "ORDER ID", "NOTES", "TIME", "TEMP")):
            name = ""
            for j in range(max(0, i - 2), min(len(lines), i + 3)):
                cand = lines[j].strip()
                if re.match(r"^[A-Z][a-zA-Z'.-]+(?:\s+[A-Z][a-zA-Z'.-]+)+$", cand):
                    if "TRANSIT" not in cand.upper() and "TOTAL" not in cand.upper():
                        name = cand
                        break
        nearby = " ".join(lines[max(0, i - 2): i]) + " " + line[m.end():]
        u = nearby.upper()
        notes = []
        if "SUPER LINER" in u:
            notes.append("SUPER LINER")
        if re.search(r"\bCOOLER\b", u):
            notes.append("COOLER")
        m2 = re.search(r"(\d+)\s*ORDERS?", u)
        if m2:
            notes.append(f"{m2.group(1)} ORDERS")
        if oid and name:
            tnt[oid] = {"name": name, "notes": " - ".join(notes)}
    return tnt


GREENHOUSE_PRIORITY = {'D':1,'G':2,'X':3,'B':4,'A':5,'T':6,'AR':7,'N':8,'E':9,'Q':10,'POND':99}
CAPACITY = {
    (3, 4): {"SMALL": 8, "MED_LINER": 25, "MED_NOLINER": 35, "LRG_LINER": 50, "LRG_NOLINER": 75, "XL": 100},
    (4, 5): {"SMALL": 4, "MED_LINER": 15, "MED_NOLINER": 25, "LRG_LINER": 30, "LRG_NOLINER": 40, "XL": 60},
    (5, 6): {"SMALL": 1, "MED_LINER": 12, "MED_NOLINER": 15, "LRG_LINER": 20, "LRG_NOLINER": 25, "XL": 35},
    (6, 7): {"SMALL": 0, "MED_LINER": 8, "MED_NOLINER": 10, "LRG_LINER": 15, "LRG_NOLINER": 20, "XL": 25},
    (8, 10): {"SMALL": 0, "MED_LINER": 3, "MED_NOLINER": 4, "LRG_LINER": 7, "LRG_NOLINER": 8, "XL": 10},
    (10, 12): {"SMALL": 0, "MED_LINER": 2, "MED_NOLINER": 3, "LRG_LINER": 5, "LRG_NOLINER": 6, "XL": 8},
    (12, 14): {"SMALL": 0, "MED_LINER": 1, "MED_NOLINER": 2, "LRG_LINER": 3, "LRG_NOLINER": 4, "XL": 5},
}
BOX_DISPLAY = {
    "SMALL": "SMALL", "MED_LINER": "MEDIUM SL", "MED_NOLINER": "MEDIUM",
    "LRG_LINER": "LARGE SL", "LRG_NOLINER": "LARGE", "XL": "XL", "COOLER": "COOLER",
}
TNT = {}  # set in process_pack_list
def size_to_category(inches):
    """Map fish length to chart row. Under 8" stays on 6-7 row (not 8-10)."""
    if inches is None:
        return None
    if inches <= 4:
        return (3, 4)
    if inches <= 5:
        return (4, 5)
    if inches <= 6:
        return (5, 6)
    if inches < 8:  # 6.5, 7, 7.5 → 6-7 row (not 8-10)
        return (6, 7)
    if inches <= 10:
        return (8, 10)
    if inches <= 12:
        return (10, 12)
    return (12, 14)

def parse_fish_size(text, sku=""):
    """Return max inches (float) for box sizing. Use parse_size_display for printed range."""
    combined = f"{text or ''} {sku or ''}"
    m2 = re.search(r"\b(?:K|BF|C|SH|FLG)(\d{1,2})", sku or "", re.I)
    if m2:
        return float(m2.group(1))
    m = re.search(r"(\d+(?:\.\d+)?)\s*[-–to]+\s*(\d+(?:\.\d+)?)\s*[\"”']?", combined)
    if m:
        return max(float(m.group(1)), float(m.group(2)))
    m = re.search(r"(\d+(?:\.\d+)?)\s*[\"”']", combined)
    if m:
        return float(m.group(1))
    return None

def parse_size_display(text, sku=""):
    """Human size string for pack sheet — keeps ranges like 8-10\" or 10-12\"."""
    combined = f"{text or ''} {sku or ''}"
    # Prefer explicit range near Imported / Fish Size
    m = re.search(
        r"(?:Fish Size[:\s]*)?(\d+(?:\.\d+)?)\s*[-–to]+\s*(\d+(?:\.\d+)?)\s*[\"”']?",
        combined,
        re.I,
    )
    if m:
        a, b = m.group(1), m.group(2)
        return f'{a}-{b}"'
    m2 = re.search(r"\b(?:K|BF|C|SH|FLG)(\d{1,2})", sku or "", re.I)
    if m2:
        return f'{m2.group(1)}"'
    m = re.search(r"(\d+(?:\.\d+)?)\s*[\"”']", combined)
    if m:
        return f'{m.group(1)}"'
    return None

def parse_actual_fish_count(sku, product_text, line_qty="1"):
    text = product_text or ""
    try:
        qty = int(str(line_qty).strip())
    except Exception:
        qty = 1
    m = re.search(r"group\s+of\s+(\d+)", text, re.I)
    if m:
        return qty * int(m.group(1))
    m = re.match(r"^(\d+)\s+([A-Z].+)$", (sku or "").strip())
    if m:
        g = int(m.group(1))
        return g if qty == g else qty * g
    return qty


def extract_product_description(raw, sku=""):
    """Full product text from original pack list Product column.
    Preserves size RANGES (8-10\", 10-12\") exactly as printed.
    """
    if not raw:
        return "See original pack list"
    text = re.sub(r"\s+", " ", raw)
    if sku:
        text = text.replace(sku, " ")
    for noise in (
        "Image SKU Product Quantity", "Choose Your Quantity:", "Totals:",
        "Koi >", "Goldfish For Sale >", "Pond Pack Koi", "Your Fish Size:",
    ):
        text = text.replace(noise, " ")
    text = re.sub(r"\s+", " ", text).strip()
    # Range size + Imported ... e.g. 8-10" Imported ...
    m = re.search(
        r"((?:\d+(?:\.\d+)?)\s*[-–to]+\s*(?:\d+(?:\.\d+)?)\s*[\"”']?\s*Imported[\w\s\-/',]{2,120})",
        text,
        re.I,
    )
    if m:
        return m.group(1).strip()[:180]
    # Single size + Imported
    m = re.search(
        r"((?:\d+(?:\.\d+)?)\s*[\"”']?\s*Imported[\w\s\-/',]{2,120})",
        text,
        re.I,
    )
    if m:
        return m.group(1).strip()[:180]
    # Range then name without Imported
    m = re.search(
        r"((?:\d+(?:\.\d+)?)\s*[-–to]+\s*(?:\d+(?:\.\d+)?)\s*[\"”']?\s+[A-Za-z][\w\s\-/',]{3,120})",
        text,
    )
    if m:
        return m.group(1).strip()[:180]
    # Single size quote + name
    m = re.search(
        r"((?:\d+(?:\.\d+)?)\s*[\"”']\s+[A-Za-z][\w\s\-/',]{4,120})",
        text,
    )
    if m:
        return m.group(1).strip()[:180]
    text = re.sub(r"\b\d{1,2}\s*$", "", text).strip()
    if len(text) > 12:
        return text[:180]
    return "See original pack list"

def has_liner_from_method(method_text):
    if not method_text:
        return False
    t = method_text.lower()
    return any(x in t for x in ["nature safe", "biodegradable", "insulating liner", "insulation liner"])


def choose_box(items_with_size_qty, use_liner, force_cooler=False):
    """Box size from chart:
    1) Largest fish picks the chart row
    2) TOTAL fish count must fit that row's capacity
    3) Liner / SUPER LINER: never SMALL (min MEDIUM SL)
    4) NEVER auto-assign COOLER — only if TNT/pack list forces it
    5) If over XL capacity: fill XL(s) then size the leftover fish as another box
       e.g. "XL + MEDIUM SL" (multiple boxes per order allowed)
    """
    if force_cooler:
        return "COOLER"
    if not items_with_size_qty:
        return "MEDIUM SL" if use_liner else "MEDIUM"
    largest = max((sz or 0) for sz, qty in items_with_size_qty) or 4.0
    total_fish = sum(qty for sz, qty in items_with_size_qty)
    largest_cat = size_to_category(largest)

    def fit_one(n_fish):
        if use_liner:
            box_order = ["MED_LINER", "LRG_LINER", "XL"]
        else:
            box_order = ["SMALL", "MED_NOLINER", "LRG_NOLINER", "XL"]
        for box in box_order:
            capacity = CAPACITY.get(largest_cat, {}).get(box, 0)
            if capacity >= n_fish:
                return BOX_DISPLAY[box]
        return None

    single = fit_one(total_fish)
    if single:
        return single

    # Over XL capacity: pack full XL boxes, then size the remainder
    xl_cap = CAPACITY.get(largest_cat, {}).get("XL", 0)
    if xl_cap <= 0:
        # no XL on this row — use largest available repeatedly
        if use_liner:
            label = BOX_DISPLAY.get("LRG_LINER", "LARGE SL")
            cap = CAPACITY.get(largest_cat, {}).get("LRG_LINER", 1) or 1
        else:
            label = BOX_DISPLAY.get("LRG_NOLINER", "LARGE")
            cap = CAPACITY.get(largest_cat, {}).get("LRG_NOLINER", 1) or 1
        n_full = total_fish // cap
        rem = total_fish % cap
        parts = [label] * n_full
        if rem:
            parts.append(fit_one(rem) or label)
        return " + ".join(parts)

    n_xl = total_fish // xl_cap
    rem = total_fish % xl_cap
    parts = ["XL"] * n_xl
    if rem:
        rem_box = fit_one(rem)
        if rem_box:
            parts.append(rem_box)
        else:
            # remainder still > XL (shouldn't happen) — another XL
            parts.append("XL")
    return " + ".join(parts)

def extract_location(sku):
    if not sku:
        return None, 9999
    # True pond-pack SKUs: "10 K5", "5 K8P", "10 RANCMD"
    if re.match(r"^\d{1,2}\s+[A-Z]", sku or ""):
        return "POND", 9999
    # Short product codes (C4APRS, K6P, BF6P, etc.) — pond/pack, end of route
    if re.match(r"^[A-Z]{1,6}\d{0,4}[A-Z]{0,6}$", sku or "") and len(sku) <= 12:
        if not re.search(r"\d{3,}[A-Z0-9]{3,}", sku):  # not a long location SKU
            return "POND", 9999
    m = re.search(r"\dG(\d{3})\d", sku)
    if m:
        return "G", int(m.group(1))
    m = re.search(r"\d([DXBATNEQ])(\d{2})\d", sku)
    if m:
        return m.group(1), int(m.group(2))
    # AR special / outdoor tanks e.g. HS1117AR031006 -> AR03
    m = re.search(r"AR(\d{2})", sku or "", re.I)
    if m:
        return "AR", int(m.group(1))
    return None, 9999

def sort_key(item):
    letter, lot = extract_location(item.get("sku", ""))
    if letter is None:
        return (99, 9999, item.get("sku") or "")
    return (GREENHOUSE_PRIORITY.get(letter, 99), lot, item.get("sku") or "")

def loc_label(sku):
    letter, lot = extract_location(sku)
    if letter == "G":
        return f"G{lot:03d}"
    if letter == "POND":
        return "POND / PACK"
    if letter == "AR":
        return f"AR{lot:02d}"
    if letter:
        return f"{letter}{lot:02d}"
    return "OTHER"

def norm_name(n):
    return re.sub(r"\s+", " ", (n or "").strip().lower())


def process_pack_list(pack_pdf, out_pdf, tnt_pdf=None, img_dir=None):
    global PACK_PDF, OUT_PDF, IMG_DIR, TNT, PACK_TXT
    pack_pdf = os.path.abspath(pack_pdf)
    out_pdf = os.path.abspath(out_pdf)
    if img_dir is None:
        img_dir = tempfile.mkdtemp(prefix="ndk_imgs_")
    os.makedirs(img_dir, exist_ok=True)
    for f in list(os.listdir(img_dir)):
        try:
            os.remove(os.path.join(img_dir, f))
        except Exception:
            pass
    pack_txt = out_pdf + ".pack.txt"
    try:
        subprocess.check_call(["pdftotext", "-layout", pack_pdf, pack_txt], stderr=subprocess.DEVNULL)
    except Exception:
        try:
            parts = []
            with pdfplumber.open(pack_pdf) as pdf:
                for page in pdf.pages:
                    parts.append(page.extract_text() or "")
            open(pack_txt, "w").write("\n".join(parts))
        except Exception:
            open(pack_txt, "w").write("")
    tnt = {}
    if tnt_pdf and os.path.isfile(tnt_pdf):
        tnt = parse_tnt_pdf(tnt_pdf)
    PACK_PDF = pack_pdf
    OUT_PDF = out_pdf
    IMG_DIR = img_dir
    PACK_TXT = pack_txt
    TNT = tnt

    orders = OrderedDict()
    img_counter = 0

    print("Parsing with position-based image-SKU pairing...")
    with pdfplumber.open(PACK_PDF) as pdf:
        current_order_id = None
        for page_num, page in enumerate(pdf.pages):
            text = page.extract_text() or ""
            order_match = re.search(r"Packing List for order (\d+)", text)
            if order_match:
                current_order_id = order_match.group(1)
                if current_order_id not in orders:
                    customer = TNT.get(current_order_id, {}).get("name", "")
                    method = ""
                    addr = customer
                    lines = [l.strip() for l in text.splitlines() if l.strip()]
                    for j, line in enumerate(lines[:25]):
                        # Name often shares the line with shipping method
                        if not customer:
                            # "Sarah Allen                     UPS Next Day Air -"
                            mname = re.match(
                                r"^([A-Z][a-zA-Z'.-]+(?:\s+[A-Z][a-zA-Z'.-]+)+)\s{2,}(?:UPS|Free|Standard|Nature)",
                                line,
                            )
                            if mname:
                                customer = mname.group(1).strip()
                            elif (
                                re.match(r"^[A-Z][a-zA-Z'.-]+(?:\s+[A-Z][a-zA-Z'.-]+)+$", line)
                                and "UPS" not in line
                                and "Packing" not in line
                                and "Next Day" not in line
                                and "Shipping" not in line
                            ):
                                customer = line.strip()
                        if "UPS" in line or "Nature Safe" in line or "Standard Packaging" in line:
                            # strip leading name from method line if present
                            method = re.sub(
                                r"^[A-Z][a-zA-Z'.-]+(?:\s+[A-Z][a-zA-Z'.-]+)+\s{2,}",
                                "",
                                line,
                            ).strip() or line
                            if j + 1 < len(lines) and any(
                                x in lines[j + 1] for x in ["Liner", "Insulation", "Packaging", "Biodegradable"]
                            ):
                                method += " " + lines[j + 1]
                            # do not break immediately — still collect address lines
                        if re.search(r"\d{5}", line) and not re.search(r"order \d+", line, re.I):
                            street = line
                            # prefer previous line if it looks like street without zip
                            if j > 0 and not re.search(r"\d{5}", lines[j - 1]) and re.search(r"\d", lines[j - 1]):
                                street = lines[j - 1] + "\n" + line
                            if customer:
                                addr = customer + "\n" + street
                            else:
                                addr = street
                    if not customer:
                        customer = TNT.get(current_order_id, {}).get("name", "Unknown")
                    if not addr or addr == customer:
                        addr = customer
                    orders[current_order_id] = {
                        "order_id": current_order_id,
                        "customer": customer,
                        "address": addr or customer,
                        "method": method or "See original",
                        "items": [],
                    }

            if not current_order_id or current_order_id not in orders:
                continue

            words = page.extract_words() or []
            sku_cands = []
            seen_skus_page = set()
            for w in words:
                txt = w["text"]
                # Long location SKUs: H1204G1071403, HS1215G0911407
                if re.match(r"^[A-Z]{1,4}\d{3,}[A-Z0-9]{3,}$", txt) and len(txt) >= 8:
                    sku_cands.append({"sku": txt, "top": w["top"], "x0": w["x0"], "qty": "1"})
                    seen_skus_page.add(txt)
                # Short product SKUs: C4APRS, K6P, BF6P, C6LT, etc.
                elif re.match(r"^[A-Z]\d[A-Z0-9]{2,10}$", txt) or re.match(r"^[A-Z]{2,6}\d{1,4}[A-Z]{0,4}$", txt):
                    if 4 <= len(txt) <= 12 and txt not in seen_skus_page:
                        # skip pure address/state noise
                        if txt in ("UPS", "NEXT", "DAY", "AIR", "USA"):
                            continue
                        sku_cands.append({"sku": txt, "top": w["top"], "x0": w["x0"], "qty": "1"})
                        seen_skus_page.add(txt)
            page_text_lower = text.lower()
            for line in text.splitlines():
                # Skip address-like lines (street names must not become pond-pack SKUs)
                if re.search(r"\b(?:RD|ROAD|ST|STREET|AVE|AVENUE|BLVD|LN|LANE|CT|COURT|DR|DRIVE|WAY|HWY|BOX|PO)\b", line, re.I):
                    continue
                if re.search(r"\b[A-Z]{2}\s+\d{5}\b", line):  # state + zip
                    continue
                # Pond pack: "10 K5" / "5 C6LT"
                m = re.search(r"\b(\d{1,2})\s+([A-Z]{1,10}\d{0,3}[A-Z0-9]{0,8})\b", line)
                if m and len(m.group(2)) >= 2 and not re.match(r"^[A-Z]{1,4}\d{3,}", m.group(2)):
                    code = m.group(2)
                    is_pond_page = any(x in page_text_lower for x in [
                        "group of", "pond pack", "choose your quantity", "mixed ranchu",
                        "mixed pearlscale", "butterfly tail goldfish", "fancy goldfish pond"
                    ])
                    if not re.search(r"\d", code) and code not in ("FLG",) and not is_pond_page:
                        continue
                    if not re.search(r"\d", code) and not is_pond_page:
                        continue
                    full = f"{m.group(1)} {m.group(2)}"
                    if full not in seen_skus_page:
                        top_est = 400
                        for w in words:
                            if m.group(2) in w["text"] or m.group(1) == w["text"]:
                                top_est = w["top"]
                                break
                        sku_cands.append(
                            {"sku": full, "top": top_est, "x0": 50, "qty": m.group(1)}
                        )
                        seen_skus_page.add(full)
                # Short SKU on line with quantity in last column: "C4APRS ... 10"
                m2 = re.search(r"\b([A-Z]\d[A-Z0-9]{2,10}|[A-Z]{2,6}\d{1,4}[A-Z]{0,4})\b.*?(\d{1,3})\s*$", line)
                if m2:
                    code, qty = m2.group(1), m2.group(2)
                    if code in seen_skus_page:
                        # update qty on existing candidate
                        for s in sku_cands:
                            if s["sku"] == code:
                                s["qty"] = qty
                                break
                    elif 4 <= len(code) <= 12 and code not in ("UPS", "NEXT"):
                        top_est = 400
                        for w in words:
                            if code in w["text"]:
                                top_est = w["top"]
                                break
                        sku_cands.append({"sku": code, "top": top_est, "x0": 50, "qty": qty})
                        seen_skus_page.add(code)

            desc_map = {}
            lines = text.splitlines()
            for i, line in enumerate(lines):
                for s in sku_cands:
                    if s["sku"] in line:
                        chunk = re.sub(r"\s+", " ", " ".join(lines[i : i + 6]))
                        desc_map[s["sku"]] = chunk
                        break

            images_info = []
            for img in page.images:
                if img.get("width", 0) > 50 and img.get("height", 0) > 50:
                    try:
                        cropped = page.crop(
                            (
                                max(0, img["x0"] - 1),
                                max(0, img["top"] - 1),
                                min(page.width, img["x1"] + 1),
                                min(page.height, img["bottom"] + 1),
                            )
                        )
                        im = cropped.to_image(resolution=200)
                        fpath = os.path.join(IMG_DIR, f"f{img_counter:03d}.png")
                        im.save(fpath, format="PNG")
                        images_info.append({"path": fpath, "top": img["top"]})
                        img_counter += 1
                    except Exception:
                        pass

            # PAIR by vertical position FIRST — image stays with its SKU forever
            sku_cands_sorted = sorted(sku_cands, key=lambda x: x["top"])
            images_info.sort(key=lambda x: x["top"])
            used_skus = set()

            for img_info in images_info:
                best = None
                best_dist = 250
                for s in sku_cands_sorted:
                    if s["sku"] in used_skus:
                        continue
                    dist = abs(img_info["top"] - s["top"])
                    if dist < best_dist:
                        best_dist = dist
                        best = s
                if best:
                    used_skus.add(best["sku"])
                    raw = desc_map.get(best["sku"], "")
                    size_in = parse_fish_size(raw, best["sku"])
                    actual = parse_actual_fish_count(best["sku"], raw, best.get("qty", "1"))
                    product = extract_product_description(raw, best["sku"])
                    orders[current_order_id]["items"].append(
                        {
                            "sku": best["sku"],
                            "product": product,
                            "qty": best.get("qty", "1"),
                            "actual_fish": actual,
                            "size_inches": size_in,
                            "size_display": parse_size_display(raw, best["sku"]) or (f'{size_in}"' if size_in else None),
                            "img_path": img_info["path"],
                            "location": loc_label(best["sku"]),
                        }
                    )

            for s in sku_cands_sorted:
                if s["sku"] not in used_skus:
                    raw = desc_map.get(s["sku"], "")
                    size_in = parse_fish_size(raw, s["sku"])
                    actual = parse_actual_fish_count(s["sku"], raw, s.get("qty", "1"))
                    product = extract_product_description(raw, s["sku"])
                    orders[current_order_id]["items"].append(
                        {
                            "sku": s["sku"],
                            "product": product,
                            "qty": s.get("qty", "1"),
                            "actual_fish": actual,
                            "size_inches": size_in,
                            "size_display": parse_size_display(raw, s["sku"]) or (f'{size_in}"' if size_in else None),
                            "img_path": None,
                            "location": loc_label(s["sku"]),
                        }
                    )

    for oid, data in orders.items():
        seen = {}
        for it in data["items"]:
            key = it["sku"]
            if key not in seen:
                seen[key] = it
            elif it.get("img_path") and not seen[key].get("img_path"):
                seen[key] = it
        # Sort COMPLETE line items (photo travels with the row)
        data["items"] = sorted(seen.values(), key=sort_key)

    print(f"Orders: {len(orders)}, Images: {img_counter}")
    if "3547790" in orders:
        print("3547790 (Biao Wang) after pair-then-sort:")
        for it in orders["3547790"]["items"]:
            print(
                f"  {it['location']:8} {it['sku'][:20]:20} img={'Y' if it.get('img_path') else 'N'} | {it['product'][:40]}"
            )


    # --- Fix customer/address; link 2-ORDERS via pack-text name search ---
    _BAD_NAME_WORDS = {
        "shipping", "address", "method", "packing", "standard", "nature", "next", "day",
        "koi", "goldfish", "imported", "ups", "free", "order", "list", "insulation",
        "biodegradable", "liner", "quantity", "product", "image", "totals",
    }

    def _is_clean_name(n):
        if not n or len(n) < 3:
            return False
        parts = n.strip().split()
        if len(parts) < 2 or len(parts) > 4:
            return False
        for p in parts:
            if p.lower().strip(".,") in _BAD_NAME_WORDS:
                return False
            if not re.match(r"^[A-Z][a-zA-Z'.-]*$", p):
                return False
        return True

    _pack_txt = ""
    try:
        _pack_txt = open(PACK_TXT).read()
    except Exception:
        pass

    for oid, data in list(orders.items()):
        m = re.search(
            rf"Packing List for order {oid}\s*(.*?)(?=Packing List for order|\Z)",
            _pack_txt,
            re.S,
        )
        if not m:
            continue
        block = m.group(1)
        cust = None
        m2 = re.search(
            r"^([A-Z][a-zA-Z'.-]+(?:\s+[A-Z][a-zA-Z'.-]+)+)\s{2,}(?:UPS|Free)",
            block,
            re.M,
        )
        if m2 and _is_clean_name(m2.group(1).strip()):
            cust = m2.group(1).strip()
        if not cust:
            # fallback: any clean two-word name near top of block
            for line in block.splitlines()[:12]:
                line = line.strip()
                if _is_clean_name(line):
                    cust = line
                    break
                m3 = re.match(r"^([A-Z][a-zA-Z'.-]+\s+[A-Z][a-zA-Z'.-]+)\s{2,}", line)
                if m3 and _is_clean_name(m3.group(1)):
                    cust = m3.group(1)
                    break
        if cust:
            data["customer"] = cust
            m4 = re.search(
                r"(?:UPS|Free|Standard|Nature)[^\n]*\n\s*([^\n]*\d[^\n]*)\n\s*([^\n]*\d{5}[^\n]*)",
                block,
            )
            if m4:
                data["address"] = f"{cust}\n{m4.group(1).strip()}\n{m4.group(2).strip()}"
            else:
                data["address"] = cust
        elif not _is_clean_name(data.get("customer") or ""):
            # keep TNT name if available
            if oid in TNT and TNT[oid].get("name"):
                data["customer"] = TNT[oid]["name"]
                data["address"] = data.get("address") or data["customer"]

    # Ensure TNT names win when present and clean
    for oid, data in orders.items():
        if oid in TNT and TNT[oid].get("name") and _is_clean_name(TNT[oid]["name"]):
            data["customer"] = TNT[oid]["name"]
            if data.get("address") and "\n" in data["address"]:
                rest = "\n".join(data["address"].split("\n")[1:])
                data["address"] = data["customer"] + ("\n" + rest if rest else "")

    name_to_oids = defaultdict(list)
    for oid, data in orders.items():
        name_to_oids[norm_name(data["customer"])].append(oid)
    combine_groups = []
    used_in_group = set()
    oid_to_combine_n = {}
    exceptions = []
    force_super_liner = set()
    force_cooler = set()
    for oid, t in TNT.items():
        notes = (t["notes"] or "").upper()
        name = norm_name(t["name"])
        if "SUPER LINER" in notes:
            force_super_liner.add(oid)
            for o in name_to_oids.get(name, []):
                force_super_liner.add(o)
        if "COOLER" in notes:
            force_cooler.add(oid)
            for o in name_to_oids.get(name, []):
                force_cooler.add(o)
        m = re.search(r"(\d+)\s*ORDERS?", notes)
        if m:
            expected = int(m.group(1))
            found = list(dict.fromkeys(name_to_oids.get(name, [])))
            if len(found) < expected:
                exceptions.append(
                    f"TNT '{t['name']}' expects {expected} orders but found {len(found)}: {found}"
                )
            if len(found) >= 2:
                combine_groups.append(set(found))
                used_in_group.update(found)
                for o in found:
                    oid_to_combine_n[o] = expected  # e.g. 2, 3, 4 from TNT
                print(f"COMBINE: {t['name']} -> {found} ({expected} ORDERS per TNT)")

    # --- Validate: no line items silently dropped ---
    # Scan original pack text for SKU-like tokens per order; compare to parsed items.
    _pack_full = open(PACK_TXT).read() if os.path.isfile(PACK_TXT) else ""

    _sku_token = re.compile(
        r"\b("
        r"[A-Z]{1,4}\d{3,}[A-Z0-9]{3,}"  # long location SKUs
        r"|[A-Z]\d[A-Z0-9]{2,10}"         # C4APRS style
        r"|[A-Z]{2,6}\d{1,4}[A-Z]{0,4}"  # K6P / BF6P style
        r")\b"
    )
    for _m in re.finditer(r"Packing List for order (\d+)\n(.*?)(?=Packing List for order|\Z)", _pack_full, re.S):
        _oid, _block = _m.group(1), _m.group(2)
        _found_skus = []
        for _sm in _sku_token.finditer(_block):
            _tok = _sm.group(1)
            # skip header noise
            if _tok in ("UPS", "NEXT", "DAY"):
                continue
            if _tok not in _found_skus:
                _found_skus.append(_tok)
        if _oid not in orders:
            exceptions.append(f"Order {_oid}: present on packing list but not parsed into any order")
            continue
        _parsed = [it.get("sku") or "" for it in orders[_oid].get("items", [])]
        _parsed_set = set(_parsed)
        for _tok in _found_skus:
            # match long or short; pond "10 K5" may be stored with space
            if _tok in _parsed_set:
                continue
            if any(_tok in p or p.endswith(_tok) or _tok in p.replace(" ", "") for p in _parsed):
                continue
            exceptions.append(
                f"Order {_oid} ({orders[_oid].get('customer','')}): line item '{_tok}' found on original pack list but missing after sort"
            )
        if len(orders[_oid].get("items", [])) == 0 and _found_skus:
            exceptions.append(f"Order {_oid}: zero items after sort but original had SKUs {_found_skus}")

    def compute_box_for_oids(oid_list):
        all_items = []
        use_liner = False
        force_c = False
        for oid in oid_list:
            if oid not in orders:
                continue
            if has_liner_from_method(orders[oid]["method"]) or oid in force_super_liner:
                use_liner = True
            if oid in force_cooler:
                force_c = True
            for it in orders[oid]["items"]:
                all_items.append((it.get("size_inches"), it.get("actual_fish", 1)))
        return choose_box(all_items, use_liner, force_c), use_liner

    oid_to_box = {}
    oid_to_liner = {}
    for oid in orders:
        if oid in used_in_group:
            continue
        box, liner = compute_box_for_oids([oid])
        oid_to_box[oid] = box
        oid_to_liner[oid] = liner
    for group in combine_groups:
        box, liner = compute_box_for_oids(list(group))
        for oid in group:
            oid_to_box[oid] = box
            oid_to_liner[oid] = liner
    for oid in list(oid_to_box.keys()):
        if oid in force_super_liner and "SL" not in oid_to_box[oid] and oid_to_box[oid] != "COOLER":
            b = oid_to_box[oid]
            oid_to_box[oid] = {
                "MEDIUM": "MEDIUM SL",
                "LARGE": "LARGE SL",
                "SMALL": "SMALL SL",
            }.get(b, b + " SL")

    class CheckBoxBlock(Flowable):
        def __init__(self, width=175, height=95):
            Flowable.__init__(self)
            self.width = width
            self.height = height

        def draw(self):
            c = self.canv
            box = 17
            labels = ["NIT", "Color Change", "Sores"]
            y_start = self.height - 22
            c.setFont("Helvetica-Bold", 9)
            c.setFillColor(colors.HexColor("#742a2a"))
            c.drawString(4, y_start + 4, "Mark if issue:")
            for i, label in enumerate(labels):
                y = y_start - 22 - (i * 24)
                c.setStrokeColor(colors.HexColor("#1a202c"))
                c.setLineWidth(1.8)
                c.setFillColor(colors.white)
                c.rect(4, y, box, box, stroke=1, fill=1)
                c.setFillColor(colors.HexColor("#1a202c"))
                c.setFont("Helvetica-Bold", 10)
                c.drawString(4 + box + 7, y + 4, label)

    PHOTO_SIZE = 2.0 * inch
    doc = SimpleDocTemplate(
        OUT_PDF,
        pagesize=letter,
        rightMargin=0.35 * inch,
        leftMargin=0.35 * inch,
        topMargin=0.3 * inch,
        bottomMargin=0.3 * inch,
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "T", parent=styles["Heading1"], fontSize=12, textColor=colors.HexColor("#1a365d"), spaceAfter=1
    )
    order_style = ParagraphStyle(
        "O",
        parent=styles["Heading2"],
        fontSize=11,
        textColor=colors.HexColor("#2b6cb0"),
        spaceBefore=1,
        spaceAfter=3,
    )
    normal = ParagraphStyle("N", parent=styles["Normal"], fontSize=9, leading=12)
    small = ParagraphStyle("S", parent=styles["Normal"], fontSize=8, leading=10)
    box_style = ParagraphStyle(
        "B",
        parent=styles["Normal"],
        fontSize=13,
        textColor=colors.HexColor("#c53030"),
        fontName="Helvetica-Bold",
        alignment=1,
    )
    story = []
    printed = set()

    def add_order(oid, data, combined_with=None, combine_count=None, show_box=True):
        """Primary combined order: show box. Secondary: combine note only, no box."""
        box = oid_to_box.get(oid, "—")
        notes = []
        if oid in force_super_liner:
            notes.append("SUPER LINER")
        if oid in force_cooler:
            box = "COOLER"
            notes.append("COOLER")
        story.append(Paragraph("Next Day Koi — NDK Pack List Org", title_style))
        if combined_with:
            n = oid_to_combine_n.get(oid) or combine_count or (len(combined_with) + 1)
            others = ", ".join(combined_with)
            if show_box:
                banner = (
                    f"<font color='#c53030' size='13'><b>{n} ORDERS — COMBINE</b></font><br/>"
                    f"Pack with order(s): <b>{others}</b><br/>"
                    f"Box size below is for <b>all {n} orders together</b>."
                )
            else:
                banner = (
                    f"<font color='#c53030' size='13'><b>{n} ORDERS — COMBINE</b></font><br/>"
                    f"Pack with order(s): <b>{others}</b><br/>"
                    f"<b>No separate box</b> — use the box size listed on the other combined order."
                )
            story.append(Paragraph(banner, ParagraphStyle(
                "CombineBanner", parent=normal, fontSize=11, leading=14,
                backColor=colors.HexColor("#fff5f5"), borderPadding=6,
                textColor=colors.HexColor("#742a2a"), spaceBefore=4, spaceAfter=6,
            )))
        story.append(
            Paragraph(
                f"Order <b>{oid}</b> — {data['customer']} &nbsp;<font color='#38a169' size='9'>SORTED</font>",
                order_style,
            )
        )

        addr = data["address"].replace("\n", "<br/>")
        notes_html = "<br/>".join(notes)
        box_display = "" if not show_box else f"<font color='#c53030' size='14'><b>{box}</b></font>"
        if not show_box:
            box_display = "<font color='#742a2a' size='11'><b>SEE COMBINED ORDER</b></font>"
        ht = Table(
            [
                [
                    Paragraph(f"<b>Address</b><br/>{addr}", normal),
                    Paragraph(
                        box_display
                        + (f"<br/><font size='8'>{notes_html}</font>" if notes_html else ""),
                        box_style,
                    ),
                    Paragraph(f"<b>Method</b><br/>{data['method']}", normal),
                ]
            ],
            colWidths=[3.1 * inch, 1.9 * inch, 2.8 * inch],
        )
        ht.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#edf2f7")),
                    ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#a0aec0")),
                    ("BACKGROUND", (1, 0), (1, 0), colors.HexColor("#fff5f5")),
                    ("BOX", (1, 0), (1, 0), 1.5, colors.HexColor("#c53030")),
                    ("TOPPADDING", (0, 0), (-1, -1), 5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                    ("LEFTPADDING", (0, 0), (-1, -1), 5),
                    ("ALIGN", (1, 0), (1, 0), "CENTER"),
                ]
            )
        )
        story.append(ht)
        story.append(Spacer(1, 6))
        for idx, item in enumerate(data["items"]):
            if item.get("img_path") and os.path.exists(item["img_path"]):
                try:
                    img = RLImage(item["img_path"], width=PHOTO_SIZE, height=PHOTO_SIZE)
                except Exception:
                    img = Paragraph("[No photo]", small)
            else:
                img = Paragraph("[No photo]", small)
            size_txt = item.get("size_display") or (f'{item.get("size_inches")}"' if item.get("size_inches") else "?")
            info = Paragraph(
                f"<font size='14' color='#c53030'><b>{item.get('location','')}</b></font><br/>"
                f"<b>SKU:</b> {item['sku']}<br/><b>Size:</b> {size_txt}<br/><b>Product:</b> {item['product']}<br/>"
                f"<b>Size:</b> {size_txt} &nbsp; <b>Fish:</b> {item.get('actual_fish',1)}",
                normal,
            )
            checks = CheckBoxBlock(width=1.85 * inch, height=100)
            row = Table(
                [[img, info, checks]],
                colWidths=[PHOTO_SIZE + 0.08 * inch, 3.5 * inch, 1.95 * inch],
            )
            row.setStyle(
                TableStyle(
                    [
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("LEFTPADDING", (0, 0), (-1, -1), 3),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                        ("TOPPADDING", (0, 0), (-1, -1), 4),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                        ("BOX", (0, 0), (-1, -1), 0.7, colors.HexColor("#4a5568")),
                        (
                            "BACKGROUND",
                            (0, 0),
                            (1, 0),
                            colors.HexColor("#f7fafc") if idx % 2 == 0 else colors.white,
                        ),
                        ("BACKGROUND", (2, 0), (2, 0), colors.HexColor("#fff5f5")),
                        ("BOX", (2, 0), (2, 0), 1.2, colors.HexColor("#e53e3e")),
                    ]
                )
            )
            story.append(row)
            story.append(Spacer(1, 5))
        total_fish = sum(it.get("actual_fish", 1) for it in data["items"])
        story.append(
            Paragraph(
                f"<b>Line items:</b> {len(data['items'])} &nbsp; <b>Total fish:</b> {total_fish}",
                normal,
            )
        )
        story.append(PageBreak())

    # --- Order sequence: largest qty first; combined groups back-to-back at END ---
    def order_fish_total(oid):
        return sum(it.get("actual_fish", 1) for it in orders.get(oid, {}).get("items", []))

    # Build list of single orders (not in any combine group), sorted by fish count DESC
    combined_oids = set()
    for g in combine_groups:
        combined_oids |= set(g)

    single_oids = [oid for oid in orders if oid not in combined_oids]
    single_oids.sort(key=lambda oid: (-order_fish_total(oid), oid))

    # Combined groups: sort groups by total fish of group DESC; within group keep oids sorted
    combine_groups_sorted = sorted(
        combine_groups,
        key=lambda g: -sum(order_fish_total(o) for o in g),
    )

    # Box size summary (count of orders per box label)
    from collections import Counter
    box_counts = Counter()
    for oid in orders:
        box_counts[oid_to_box.get(oid, "—")] += 1

    # --- Summary page first ---
    story.append(Paragraph("Next Day Koi — NDK Pack List Org", title_style))

    # EXCEPTIONS BANNER — must be impossible to miss on page 1
    if exceptions:
        alert_style = ParagraphStyle(
            "AlertBanner",
            parent=styles["Normal"],
            fontSize=16,
            textColor=colors.HexColor("#9b1c1c"),
            fontName="Helvetica-Bold",
            spaceAfter=6,
            alignment=1,  # center
            leading=20,
        )
        alert_body = ParagraphStyle(
            "AlertBody",
            parent=styles["Normal"],
            fontSize=11,
            textColor=colors.HexColor("#9b1c1c"),
            fontName="Helvetica-Bold",
            spaceAfter=3,
            leading=14,
            leftIndent=6,
            rightIndent=6,
        )
        story.append(Spacer(1, 6))
        story.append(Paragraph("⚠ EXCEPTIONS — REVIEW BEFORE PACKING ⚠", alert_style))
        story.append(Paragraph(
            f"{len(exceptions)} issue(s) found. Missing or unparsed line items are listed below. "
            "Do not pack until these are corrected or confirmed.",
            alert_body,
        ))
        # Red box table of exceptions
        exc_rows = [["#", "Exception"]]
        for i, e in enumerate(exceptions, 1):
            exc_rows.append([str(i), e[:180]])
        exc_table = Table(exc_rows, colWidths=[0.4*inch, 6.8*inch])
        exc_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#9b1c1c")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTNAME", (0, 1), (-1, -1), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("TEXTCOLOR", (0, 1), (-1, -1), colors.HexColor("#9b1c1c")),
            ("BACKGROUND", (0, 1), (-1, -1), colors.HexColor("#fff5f5")),
            ("GRID", (0, 0), (-1, -1), 0.7, colors.HexColor("#c53030")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ]))
        story.append(exc_table)
        story.append(Spacer(1, 14))
    else:
        ok_style = ParagraphStyle(
            "OkBanner", parent=styles["Normal"], fontSize=11,
            textColor=colors.HexColor("#276749"), fontName="Helvetica-Bold",
            spaceAfter=10, alignment=1,
        )
        story.append(Paragraph("No exceptions — all line items matched.", ok_style))

    story.append(Paragraph("<b>DAILY BOX SIZE SUMMARY</b>", order_style))
    story.append(Spacer(1, 10))
    story.append(Paragraph("Totals = number of <b>orders</b> (or combined shipments) needing each box size.", normal))
    story.append(Spacer(1, 12))

    # Preferred display order for box types
    box_order_display = [
        "SMALL", "MEDIUM", "MEDIUM SL", "LARGE", "LARGE SL", "XL", "COOLER",
    ]
    # include any unexpected labels
    for b in sorted(box_counts.keys()):
        if b not in box_order_display:
            box_order_display.append(b)

    summary_rows = [["Box Size", "Orders"]]
    for b in box_order_display:
        if box_counts.get(b):
            summary_rows.append([b, str(box_counts[b])])
    summary_rows.append(["TOTAL ORDERS", str(len(orders))])

    sum_table = Table(summary_rows, colWidths=[3.5*inch, 2*inch])
    sum_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1a365d")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 14),
        ("ALIGN", (1, 0), (1, -1), "CENTER"),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#edf2f7")),
        ("GRID", (0, 0), (-1, -1), 0.8, colors.HexColor("#4a5568")),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("LEFTPADDING", (0, 0), (-1, -1), 12),
    ]))
    story.append(sum_table)
    story.append(Spacer(1, 16))
    story.append(Paragraph(
        "Pack order: <b>largest quantity first</b> → smallest last. "
        "Combined multi-orders are grouped <b>back-to-back at the end</b>.",
        normal,
    ))
    story.append(PageBreak())

    # --- Page 2: Box size by order in ORIGINAL WooCommerce packing-list order ---
    story.append(Paragraph("Next Day Koi — NDK Pack List Org", title_style))
    story.append(Paragraph("<b>BOX SIZE BY ORDER</b> <font size='9'>(original packing list order)</font>", order_style))
    story.append(Spacer(1, 6))
    story.append(Paragraph(
        "Use this page when printing labels — order matches the WooCommerce Pick/Pack folder sequence.",
        normal,
    ))
    story.append(Spacer(1, 10))

    overview_rows = [["#", "Order #", "Customer", "Box Size", "Notes"]]
    # orders is OrderedDict — insertion order = original pack list order
    seq = 0
    for oid, data in orders.items():
        seq += 1
        box = oid_to_box.get(oid, "—")
        # Secondary combined orders: show SEE COMBINED / primary box note
        note_bits = []
        if oid in oid_to_combine_n:
            n = oid_to_combine_n[oid]
            note_bits.append(f"{n} ORDERS — COMBINE")
            # if not primary of its group, clarify
            for g in combine_groups:
                if oid in g:
                    primary = sorted(g, key=lambda o: -sum(it.get("actual_fish",1) for it in orders.get(o,{}).get("items",[])))[0]
                    if oid != primary:
                        box = f"(see {primary})"
                        note_bits.append("no separate box")
                    break
        if oid in force_super_liner:
            note_bits.append("SUPER LINER")
        if oid in force_cooler:
            note_bits.append("COOLER")
        overview_rows.append([
            str(seq),
            oid,
            (data.get("customer") or "")[:28],
            box,
            ", ".join(note_bits),
        ])

    ov = Table(overview_rows, colWidths=[0.4*inch, 1.0*inch, 2.4*inch, 1.3*inch, 2.2*inch])
    ov.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1a365d")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("FONTNAME", (3, 1), (3, -1), "Helvetica-Bold"),
        ("TEXTCOLOR", (3, 1), (3, -1), colors.HexColor("#c53030")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#a0aec0")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f7fafc")]),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    story.append(ov)
    story.append(PageBreak())

    # Print singles largest → smallest
    for oid in single_oids:
        if oid not in printed:
            add_order(oid, orders[oid])
            printed.add(oid)

    # Then combined groups at the end, each group consecutive
    for group in combine_groups_sorted:
        oids = sorted(group, key=lambda o: -order_fish_total(o))
        for oid in oids:
            if oid in orders and oid not in printed:
                others = [o for o in oids if o != oid]
                # Only the first (largest fish count) order in the group shows the box size
                is_primary = (oid == oids[0])
                add_order(
                    oid, orders[oid],
                    combined_with=others,
                    combine_count=oid_to_combine_n.get(oid) or len(oids),
                    show_box=is_primary,
                )
                printed.add(oid)

    if exceptions:
        story.append(Paragraph("EXCEPTIONS / NEEDS REVIEW", title_style))
        story.append(Spacer(1, 8))
        for e in exceptions:
            story.append(Paragraph(f"• {e}", normal))
            story.append(Spacer(1, 4))

    doc.build(story)
    print(f"DONE: {OUT_PDF}")
    print("Order sequence: largest qty first; combined groups at end.")
    print("Box summary:", dict(box_counts))
    print("Each photo is locked to its SKU before sorting.")

    session_orders = []
    try:
        for oid, data in orders.items():
            items_out = []
            for it in data.get("items", []):
                items_out.append({
                    "sku": it.get("sku") or "",
                    "product": (it.get("product") or "")[:160],
                    "location": it.get("location") or "",
                    "qty": it.get("qty") or "1",
                    "size_display": it.get("size_display") or "",
                    "issue": "Good to ship",
                })
            session_orders.append({
                "order_id": oid,
                "customer": data.get("customer") or "",
                "box": oid_to_box.get(oid, "—") if "oid_to_box" in locals() else "—",
                "items": items_out,
            })
    except Exception:
        pass
    session_path = OUT_PDF + ".session.json"
    try:
        json.dump({
            "orders": session_orders,
            "exceptions": list(exceptions) if "exceptions" in locals() else [],
        }, open(session_path, "w"), indent=2)
    except Exception:
        session_path = None
    return {
        "ok": os.path.isfile(OUT_PDF),
        "out_pdf": OUT_PDF,
        "session_path": session_path,
        "orders": len(orders) if "orders" in locals() else 0,
        "exceptions": list(exceptions) if "exceptions" in locals() else [],
        "box_summary": dict(Counter(oid_to_box.values())) if "oid_to_box" in locals() else {},
        "tnt_count": len(TNT),
    }
