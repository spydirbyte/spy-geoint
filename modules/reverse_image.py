"""
reverse image search links - only works if you've got a public URL to the
image already (found it somewhere during the investigation), not for a
file sitting on your own disk. just constructs the URLs, doesn't scrape
or host anything.
"""

from urllib.parse import quote_plus


def build_reverse_image_links(image_url):
    q = quote_plus(image_url)
    return [
        {"engine": "Google Lens", "url": f"https://lens.google.com/uploadbyurl?url={q}"},
        {"engine": "Yandex", "url": f"https://yandex.com/images/search?rpt=imageview&url={q}"},
        {"engine": "TinEye", "url": f"https://tineye.com/search?url={q}"},
    ]
