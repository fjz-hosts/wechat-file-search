"""抓登录门禁页截图。

Electron 窗口在后台时常拿不到合成帧（captureScreenshot 会超时），
所以这里用同一份 auth.html 在 Chromium 里渲染，只把 IPC 桥换成等价桩：
cloud.status 返回真实后台地址，其余方法与桌面端一致。
"""
import os

from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'assets', 'shots')
AUTH = os.path.abspath(os.path.join(ROOT, '..', 'desktop', 'electron', 'src', 'auth.html'))

STUB = """
window.wxs = {
  auth: { done: () => { window.__gatePassed = true } },
  cloud: {
    status: async () => ({
      configured: true, loggedIn: false, user: null,
      telemetryEnabled: true, apiBase: 'https://37nvewto5of46tzkij0.traesite.cn'
    }),
    login: async () => ({ ok: false, message: '演示环境未连接账号服务' }),
    sendCode: async () => ({ ok: false, message: '演示环境未连接账号服务' }),
    register: async () => ({ ok: false, message: '演示环境未连接账号服务' }),
  },
}
"""


def main():
    with sync_playwright() as p:
        b = p.chromium.launch(args=['--force-device-scale-factor=2',
                                    '--font-render-hinting=none',
                                    '--hide-scrollbars'])
        ctx = b.new_context(viewport={'width': 900, 'height': 600}, device_scale_factor=2)
        ctx.add_init_script(STUB)
        pg = ctx.new_page()
        pg.goto('file:///' + AUTH.replace('\\', '/'))
        pg.wait_for_timeout(1200)
        pg.screenshot(path=os.path.join(OUT, '10-login.png'))
        print('saved 10-login.png')

        pg.click('#tabReg')
        pg.wait_for_timeout(600)
        pg.fill('#regEmail', 'teacher@example.com')
        pg.fill('#regUser', 'fjz')
        pg.wait_for_timeout(500)
        pg.screenshot(path=os.path.join(OUT, '11-register.png'))
        print('saved 11-register.png')
        ctx.close()
        b.close()


if __name__ == '__main__':
    main()
