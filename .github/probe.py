import collections, requests, trafilatura, sys
sys.path.insert(0, ".")
import articles
for url in ["https://huggingface.co/Qwen/Qwen4-35B-A3B", "https://axel-labs.com/"]:
    r = requests.get(url, headers=articles.UA, timeout=25)
    print(url, r.status_code, r.text.count("<pre"))
    for prec in (True, False):
        xml = trafilatura.extract(r.content, url=url, output_format="xml", include_comments=False, include_tables=True,
                                  include_formatting=True, include_images=False, favor_precision=prec, deduplicate=True) or ""
        b = articles.parse_blocks(xml)
        print(" precision", prec, dict(collections.Counter(x["k"] for x in b)), "chars", sum(map(articles.block_len, b)))
        for x in b:
            if x["k"] == "code":
                print("   CODE:", x["src"][:120].replace("\n", "⏎")); break
