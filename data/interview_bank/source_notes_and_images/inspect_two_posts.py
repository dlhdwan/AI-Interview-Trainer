import urllib.request
import re
import html as html_lib
import sys

sys.stdout.reconfigure(encoding="utf-8")

HEADERS = {
    "User-Agent": "facebookexternalhit/1.1",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
}

share_urls = [
    "https://www.facebook.com/share/p/1HBwfwYpzx/",
    "https://www.facebook.com/share/p/19bd5N7Udo/",
]

for s_url in share_urls:
    print("=" * 60)
    print("Share URL:", s_url)
    req = urllib.request.Request(s_url, headers=HEADERS)
    resp = urllib.request.urlopen(req, timeout=30)
    final_url = resp.geturl()
    raw = resp.read().decode("utf-8", errors="ignore")
    print("Final URL:", final_url, "Len:", len(raw))
    
    # Extract og:url, og:description
    for m in re.findall(r'<meta[^>]+>', raw):
        if any(k in m for k in ['og:url', 'og:description', 'og:title']):
            print("  META:", html_lib.unescape(m))
            
    # Find post_id from og:url or story id
    og_url_m = re.search(r'<meta property="og:url" content="([^"]+)"', raw)
    post_id = None
    if og_url_m:
        u = og_url_m.group(1)
        pid_m = re.search(r'/(\d+)/?$', u)
        if pid_m:
            post_id = pid_m.group(1)
    if not post_id:
        # try all_subattachments or story id
        sub_m = re.findall(r'"post_id":"(\d+)"', raw)
        if sub_m:
            post_id = sub_m[0]
    print("  Extracted post_id:", post_id)
    
    all_sub = re.findall(r'"all_subattachments":\{"count":(\d+)', raw)
    print("  all_subattachments count:", all_sub)
    
    if post_id:
        set_url = f"https://www.facebook.com/media/set/?set=pcb.{post_id}"
        sreq = urllib.request.Request(set_url, headers=HEADERS)
        sraw = urllib.request.urlopen(sreq, timeout=30).read().decode("utf-8", errors="ignore")
        matches = re.findall(
            r'\{"node":\{"__typename":"Photo","__isMedia":"Photo","image":\{"height":(\d+),"width":(\d+),"uri":"([^"]+)"\},"id":"(\d+)"',
            sraw,
        )
        print(f"  Media set {set_url} -> found {len(matches)} photo nodes")
