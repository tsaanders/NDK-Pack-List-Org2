# NDK Pack List Org

Upload packing list + TNT → download sorted PDF.

## Render
- Root Directory: **blank**
- Build: `pip install -r requirements.txt`
- Start: `gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 2 --timeout 300`
