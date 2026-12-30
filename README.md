# NDK Pack List Org

Upload WooCommerce packing list + optional TNT → download sorted pack PDF.

## What this build includes
- Greenhouse sort (D→G→X→B→A→T→AR→N→E→Q)
- C4APRS and short product SKUs kept as pond/pack items
- Size ranges (8-10\", 10-12\") preserved on the sheet
- Missing line items → exceptions (page 1 of PDF + web Ready page)
- Multi-box when over XL; no auto-cooler unless TNT/pack says cooler
- Downloadable sorted PDF for Dropbox / pullers

## Render
- Root Directory: leave blank
- Build: `pip install -r requirements.txt`
- Start: `gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 2 --timeout 300`
