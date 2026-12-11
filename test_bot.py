import datetime as dt, json, sys
import os; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bot
T=bot.TODAY; d=lambda n:(T+dt.timedelta(days=n))
rfc=lambda x: x.strftime('%a, %d %b %Y 10:00:00 +0000')
rss=f"""<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>
<item><title>$169 Sero Candles Set</title><link>https://contest-corner.com/a/?utm_source=rss</link><pubDate>{rfc(T)}</pubDate><description>Ends {d(10):%m/%d/%Y}. Open to USA residents.</description></item>
<item><title>Win a PS5 worldwide</title><link>https://giveawaybase.com/ps5/</link><pubDate>{rfc(T)}</pubDate><description>Enter now</description><category>Worldwide</category></item>
<item><title>Free crypto airdrop</title><link>https://scam.example/x</link><pubDate>{rfc(T)}</pubDate><description>claim</description></item>
<item><title>Old thing</title><link>https://x.example/old</link><pubDate>{rfc(d(-20))}</pubDate><description>hi</description></item>
<item><title>Expired comp</title><link>https://x.example/exp</link><pubDate>{rfc(T)}</pubDate><description>Closes 1st {d(-3):%B %Y}. UK only</description></item>
<item><title>UK hamper</title><link>https://x.example/uk</link><pubDate>{rfc(T)}</pubDate><description>Closes {d(2):%d/%m/%Y}. UK residents 18+</description></item>
<item><title>Short link thing</title><link>https://bit.ly/abc</link><pubDate>{rfc(T)}</pubDate><description>x</description></item>
<item><title>Aussie BBQ giveaway</title><link>https://x.example/au</link><pubDate>{rfc(T)}</pubDate><description>Open to Australian residents. Ends {d(5):%B %d, %Y}</description></item>
<item><title>Mystery prize</title><link>https://x.example/unk</link><pubDate>{rfc(T)}</pubDate><description>Enter by form</description></item>
</channel></rss>"""
gp=[{"title":"Free Game X (Steam)","worth":"$19.99","end_date":f"{d(4)} 23:59:00","open_giveaway_url":"https://gamerpower.com/open/x","type":"Game","platforms":"PC, Steam","description":"Free","published_date":f"{T} 10:00:00","status":"Active"},
    {"title":"Gone Game","worth":"N/A","end_date":f"{d(-1)} 23:59:00","open_giveaway_url":"https://gamerpower.com/open/y","type":"Game","platforms":"PC","description":"","published_date":f"{T}","status":"Active"}]
wp=[{"date":f"{T}T08:00:00","link":"https://www.freestufftimes.com/contests/1","title":{"rendered":"Pepsi &amp; Win $5,000"},"content":{"rendered":"<p>Open to legal residents of the 50 United States.</p>"},"end_date":str(d(20)),"fst_prize":"$5,000 cash"}]
class R:
    def __init__(s,b): s.b=b; s.content=b.encode() if isinstance(b,str) else b''
    def json(s): return s.b
    def raise_for_status(s): pass
def fake(url, **kw):
    if 'gamerpower' in url: return R(gp)
    if 'wp-json' in url: return R(wp)
    return R(rss)
bot.get=fake
cfg=bot.yaml.safe_load(open('config.yaml'))
bot.SEEN_PATH=bot.Path('seen_test.json'); bot.SEEN_PATH.unlink(missing_ok=True)
items,log=bot.collect(cfg)
g=bot.build_groups(items,cfg)
print(bot.render_text(g,log)); print(log)
titles={i.title for i in items}
assert 'Free crypto airdrop' not in titles and 'Old thing' not in titles and 'Expired comp' not in titles
assert 'Short link thing' not in titles and 'Gone Game' not in titles
assert 'Aussie BBQ giveaway' in g['Open to you'][0].title or any(i.title=='Aussie BBQ giveaway' for i in g['Open to you'])
uk=[i for i in items if i.title=='UK hamper'][0]; assert uk.end_date==d(2), uk.end_date
cc=[i for i in items if 'Sero' in i.title][0]; assert cc.end_date==d(10) and cc.countries=={'US'}
bot.mark_seen(items); items2,log2=bot.collect(cfg); assert not items2, items2
open('digest_test.html','w').write(bot.render_html(g,log))
print("ALL TESTS PASSED")
