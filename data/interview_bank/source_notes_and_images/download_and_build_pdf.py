import os
import re
import sys
import html as html_lib
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from PIL import Image
from reportlab.pdfgen import canvas

sys.stdout.reconfigure(encoding="utf-8")

out_dir = r"C:\Users\GIGABYTE\.gemini\antigravity\scratch\ai-engineer-interview-notes"
img_dir = os.path.join(out_dir, "images")
os.makedirs(img_dir, exist_ok=True)

HEADERS = {
    "User-Agent": "facebookexternalhit/1.1",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
}

def fetch_text(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="ignore")

# Step 1: Get ordered photo IDs from mediaset
set_url = "https://www.facebook.com/media/set/?set=pcb.1714785499617251"
print("Fetching media set:", set_url)
mediaset_html = fetch_text(set_url)

matches = re.findall(
    r'\{"node":\{"__typename":"Photo","__isMedia":"Photo","image":\{"height":(\d+),"width":(\d+),"uri":"([^"]+)"\},"id":"(\d+)"',
    mediaset_html,
)

photo_ids = []
seen = set()
for h, w, uri, pid in matches:
    if pid not in seen:
        seen.add(pid)
        photo_ids.append((pid, uri.replace("\\/", "/")))

print(f"Found {len(photo_ids)} photos in set.")

def fetch_highres_photo(idx_pid_fallback):
    idx, (pid, fallback_uri) = idx_pid_fallback
    photo_page_url = f"https://www.facebook.com/photo/?fbid={pid}&set=pcb.1714785499617251"
    phtml = fetch_text(photo_page_url)
    
    # Extract filename stem from fallback_uri (e.g. 864828537_1844268589941338_4470543289546780448_n.png)
    fname_match = re.search(r'/(\d+_\d+_\d+_n\.[a-zA-Z0-9]+)', fallback_uri)
    fname_token = fname_match.group(1) if fname_match else ""
    
    best_url = None
    # Look for viewer_image or s1241x1754 matching this photo
    all_scontent = re.findall(r'https?:\\?/\\?/scontent[^"\'\s<>]+', phtml)
    candidates = []
    for raw_u in all_scontent:
        u = html_lib.unescape(raw_u.replace("\\/", "/"))
        if fname_token and fname_token in u:
            candidates.append(u)
    
    # Prefer 1241x1754 or viewer_image
    for u in candidates:
        if "1241x1754" in u and "s1241x1754" in u:
            best_url = u
            break
    if not best_url and candidates:
        best_url = candidates[0]
    if not best_url:
        best_url = html_lib.unescape(fallback_uri)
        
    img_path = os.path.join(img_dir, f"page_{idx:02d}_{pid}.jpg")
    req = urllib.request.Request(best_url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = resp.read()
    with open(img_path, "wb") as f:
        f.write(data)
        
    with Image.open(img_path) as im:
        w, h = im.size
        fmt = im.format
    print(f"Downloaded [{idx:02d}/{len(photo_ids)}] id={pid} -> {w}x{h} ({fmt}, {len(data)//1024} KB)")
    return idx, img_path, w, h

with ThreadPoolExecutor(max_workers=6) as ex:
    results = list(ex.map(fetch_highres_photo, enumerate(photo_ids, start=1)))

results.sort(key=lambda x: x[0])

# Step 3: Build high-resolution PDF using ReportLab (embeds JPEG directly without re-encoding)
pdf_path = os.path.join(out_dir, "AI_Engineer_Interview_Notes.pdf")
c = canvas.Canvas(pdf_path)
c.setTitle("AI Engineer Interview Notes — All in One Place")
c.setAuthor("Koteswara (shared by Việt Nguyễn AI)")
c.setSubject("AI Engineer Interview Notes (LLM, Prompt Engineering, RAG, AI Agents, Fine-tuning, Evaluation & System Design)")

bookmarks_by_page = {
    1: ["Table of Contents", "1. LLM Fundamentals"],
    3: ["2. Prompt Engineering"],
    5: ["3. RAG Systems"],
    7: ["4. AI Agents"],
    9: ["5. Fine-tuning vs RAG vs Prompting"],
    11: ["6. Evaluation & Production"],
    13: ["7. AI System Design"],
    15: ["8. The Meta Pattern", "9. 30-Day Prep Checklist", "10. A-Z Quick Glossary"],
}

for idx, img_path, w, h in results:
    page_w = w * 72.0 / 150.0
    page_h = h * 72.0 / 150.0
    c.setPageSize((page_w, page_h))
    c.drawImage(img_path, 0, 0, width=page_w, height=page_h)
    if idx in bookmarks_by_page:
        for bm_idx, title in enumerate(bookmarks_by_page[idx]):
            key = f"bm_{idx}_{bm_idx}"
            c.bookmarkPage(key)
            c.addOutlineEntry(title, key, level=0, closed=False)
    c.showPage()

c.save()
print(f"\nSuccessfully created PDF: {pdf_path} ({os.path.getsize(pdf_path)//1024} KB)")
