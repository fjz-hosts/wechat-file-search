"""抓 WeSeek 真实界面截图（1600x1000 @2x），用于宣传片素材。
运行前需先启动本地服务：python -m app.main --port 8710 --no-browser
注意：这个前端只认点击导航（hash 里没有 chat），所以一律用点 nav 的方式切换视图。
"""
import os

from playwright.sync_api import sync_playwright

BASE = 'http://127.0.0.1:8710'
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
OUT = os.path.join(ROOT, 'assets', 'shots')
os.makedirs(OUT, exist_ok=True)

MASK = r"""
(function(){
  const R=[
    [/wxid_[0-9a-zA-Z_]+/g,'wxid_local'],
    [/wxid_local[.…·]+\w*/g,'wxid_local'],
    [/方琎喆/g,'本机账号']
  ];
  function fix(){
    if(!document.body) return;
    const w=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT,null);
    const arr=[]; while(w.nextNode()) arr.push(w.currentNode);
    for(const n of arr){ let s=n.nodeValue; if(!s) continue; let o=s;
      for(const [re,v] of R) s=s.replace(re,v);
      if(s!==o) n.nodeValue=s; }
  }
  document.addEventListener('DOMContentLoaded',()=>{
    fix();
    new MutationObserver(()=>fix()).observe(document.body,{subtree:true,childList:true,characterData:true});
  });
})();
"""


def shot(pg, name, note='', blur=False):
    style = None
    if blur:
        style = pg.add_style_tag(content='#chatSessions,#chatMsgs,#chatHead{filter:blur(8px)}')
        pg.wait_for_timeout(400)
    pg.screenshot(path=os.path.join(OUT, name + '.png'))
    if style is not None:
        style.evaluate('e => e.remove()')
    print(f'  -> {name}.png  {note}', flush=True)


def nav(pg, view, wait=1600):
    pg.click(f'.nav-item[data-view="{view}"]')
    pg.wait_for_timeout(wait)


def main():
    with sync_playwright() as p:
        b = p.chromium.launch(args=['--force-device-scale-factor=1',
                                    '--font-render-hinting=none',
                                    '--hide-scrollbars'])
        ctx = b.new_context(viewport={'width': 1600, 'height': 1000}, device_scale_factor=2)
        ctx.add_init_script(MASK)
        pg = ctx.new_page()

        pg.goto(BASE + '/#/overview', wait_until='domcontentloaded')
        pg.wait_for_function("() => { const e=document.getElementById('statTotal'); return e && e.innerText.trim() !== '—'; }", timeout=30000)
        pg.wait_for_timeout(2500)
        shot(pg, '01-overview', '概览')

        # 检索
        nav(pg, 'search', 1200)
        pg.fill('#globalSearch', '闭环控制')
        pg.keyboard.press('Enter')
        pg.wait_for_timeout(2600)
        shot(pg, '02-search', '检索结果')

        # 图片网格（清空关键词 + 只看图片）
        pg.click('#clearSearch')
        pg.wait_for_timeout(1600)
        pg.click('button.chip[data-cat="图片"]')
        pg.wait_for_timeout(3000)
        shot(pg, '03-images', '图片筛选')

        # 重复文件
        nav(pg, 'dupes', 3200)
        shot(pg, '04-dupes', '重复文件')

        # 设置 · 图片与视频
        nav(pg, 'settings', 2600)
        pg.evaluate("""() => {
          const h = [...document.querySelectorAll('h2')].find(x => x.innerText.includes('图片与视频'));
          if (h) h.closest('.panel').scrollIntoView({block:'start'});
          window.scrollBy(0, -100);
        }""")
        pg.wait_for_timeout(1400)
        shot(pg, '05-settings', '设置·图片与视频')

        # 文档详情：正文命中段落（重新加载，避免上一次的「图片」筛选残留）
        pg.goto(BASE + '/', wait_until='domcontentloaded')
        pg.wait_for_function("() => { const e=document.getElementById('statTotal'); return e && e.innerText.trim() !== '—'; }", timeout=30000)
        pg.wait_for_timeout(1200)
        nav(pg, 'search', 1200)
        pg.fill('#globalSearch', '闭环控制')
        pg.keyboard.press('Enter')
        pg.wait_for_timeout(2400)
        cards = pg.query_selector_all('#resultList .result-card')
        print('  doc cards:', len(cards), flush=True)
        if cards:
            cards[0].click()
            pg.wait_for_timeout(3200)
        shot(pg, '06-detail', '文档详情·正文命中')

        ctx.close()
        b.close()
    print('shots done ->', OUT)


if __name__ == '__main__':
    main()
