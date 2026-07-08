"""
one-click search links for whatever text a clue contains - the "OCR the
sign, then Google it" step an analyst would do by hand anyway. this is
the actual capability gap between a plain vision-clue extraction and a
tool that also does live web search: it's not that a search-augmented
answer is smarter, it's that it can cross-reference extracted text
against the real world. rather than fake that by prompting the vision
model to sound more confident with nothing behind it, this hands the
analyst a direct link to do the real search themselves in one click.
"""

from urllib.parse import quote_plus


def build_text_search_links(text):
    q = quote_plus(text)
    return [
        {"engine": "Google", "url": f"https://www.google.com/search?q={q}"},
        {"engine": "Bing", "url": f"https://www.bing.com/search?q={q}"},
    ]
