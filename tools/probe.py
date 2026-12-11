"""Check candidate feeds: prints item count, newest date, sample titles."""
import sys, feedparser, requests, time
UA = "Mozilla/5.0 (compatible; GiveawayFinder/1.0; personal daily digest)"
for url in [l.strip() for l in open(sys.argv[1]) if l.strip() and not l.startswith("#")]:
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=25)
        f = feedparser.parse(r.content)
        dates = [e.get("published_parsed") or e.get("updated_parsed") for e in f.entries]
        dates = [time.strftime("%Y-%m-%d", d) for d in dates if d]
        print(f"PROBE {r.status_code} n={len(f.entries)} newest={max(dates) if dates else '-'} {url}")
        for e in f.entries[:3]:
            print("   |", e.get("title", "")[:90])
    except Exception as ex:
        print(f"PROBE ERR {type(ex).__name__} {url}")
