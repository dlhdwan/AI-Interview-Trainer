import os
import re
import sys
import html as html_lib
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from PIL import Image
from reportlab.pdfgen import canvas

sys.stdout.reconfigure(encoding="utf-8")

base_dir = r"C:\Users\GIGABYTE\.gemini\antigravity\scratch\ai-engineer-interview-notes"
os.makedirs(base_dir, exist_ok=True)

HEADERS = {
    "User-Agent": "facebookexternalhit/1.1",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
}

def fetch_text(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="ignore")

def process_post(post_id, folder_name, pdf_filename, pdf_title, pdf_subject):
    print("=" * 65)
    print(f"Processing post {post_id} -> {pdf_filename}")
    img_dir = os.path.join(base_dir, folder_name)
    os.makedirs(img_dir, exist_ok=True)

    set_url = f"https://www.facebook.com/media/set/?set=pcb.{post_id}"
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

    print(f"Found {len(photo_ids)} photos in set pcb.{post_id}")

    def fetch_highres_photo(idx_pid_fallback):
        idx, (pid, fallback_uri) = idx_pid_fallback
        photo_page_url = f"https://www.facebook.com/photo/?fbid={pid}&set=pcb.{post_id}"
        phtml = fetch_text(photo_page_url)

        fname_match = re.search(r'/(\d+_\d+_\d+_n\.[a-zA-Z0-9]+)', fallback_uri)
        fname_token = fname_match.group(1) if fname_match else ""

        # Find viewer_image first
        best_url = None
        best_area = 0

        for m in re.finditer(
            r'"viewer_image":\{"height":(\d+),"width":(\d+),"uri":"([^"]+)"\}',
            phtml,
        ):
            vh, vw, vuri = int(m.group(1)), int(m.group(2)), html_lib.unescape(m.group(3).replace("\\/", "/"))
            if not fname_token or fname_token in vuri:
                if vh * vw > best_area:
                    best_area = vh * vw
                    best_url = vuri

        if not best_url:
            all_scontent = re.findall(r'https?:\\?/\\?/scontent[^"\'\s<>]+', phtml)
            for raw_u in all_scontent:
                u = html_lib.unescape(raw_u.replace("\\/", "/"))
                if fname_token and fname_token in u:
                    # Check ctp=sWxH or cstp=mxWxH
                    sm = re.search(r'ctp=[sp](\d+)x(\d+)', u)
                    area = int(sm.group(1)) * int(sm.group(2)) if sm else 1
                    if area > best_area:
                        best_area = area
                        best_url = u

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
        print(f"  Downloaded [{idx:02d}/{len(photo_ids)}] id={pid} -> {w}x{h} ({fmt}, {len(data)//1024} KB)")
        return idx, img_path, w, h

    with ThreadPoolExecutor(max_workers=6) as ex:
        results = list(ex.map(fetch_highres_photo, enumerate(photo_ids, start=1)))

    results.sort(key=lambda x: x[0])

    pdf_path = os.path.join(base_dir, pdf_filename)
    c = canvas.Canvas(pdf_path)
    c.setTitle(pdf_title)
    c.setAuthor("Việt Nguyễn AI")
    c.setSubject(pdf_subject)

    for idx, img_path, w, h in results:
        page_w = w * 72.0 / 150.0
        page_h = h * 72.0 / 150.0
        c.setPageSize((page_w, page_h))
        c.drawImage(img_path, 0, 0, width=page_w, height=page_h)
        c.showPage()

    c.save()
    print(f"Created PDF: {pdf_path} ({os.path.getsize(pdf_path)//1024} KB)")
    return results

if __name__ == "__main__":
    process_post(
        post_id="1693309318431536",
        folder_name="images_50_cau_hoi_ai_ml",
        pdf_filename="Cam_Nang_Phong_Van_AI_ML_50_Cau_Hoi.pdf",
        pdf_title="Cẩm Nang Phỏng Vấn AI/ML Tiếng Việt Với 50 Câu Hỏi & Khái Niệm Cốt Lõi",
        pdf_subject="Cẩm nang tổng hợp 50 câu hỏi phỏng vấn AI/ML thường gặp nhất",
    )
    process_post(
        post_id="1688695085559626",
        folder_name="images_26_cau_hoi_phong_van",
        pdf_filename="Top_26_Cau_Hoi_Phong_Van_Xin_Viec.pdf",
        pdf_title="Top 26 Câu Hỏi Phỏng Vấn Xin Việc Thường Gặp Và Câu Trả Lời Mẫu",
        pdf_subject="Bộ tài liệu tổng hợp 26 câu hỏi phỏng vấn xin việc thường gặp và câu trả lời mẫu",
    )
