# Cloud Browser (GitHub Actions, headed Chrome over CDP)

GitHub Actions par ek **headed Chrome** browser chalata hai aur uska DevTools
(CDP) endpoint ek public tunnel ke through expose karta hai — koi bhi AI agent
jo CDP bol sakta hai (Playwright, Puppeteer, browser-use, LangChain tools) seedha
connect kar sakta hai.

- Public repo → **unlimited free minutes**
- Har run max **300 minutes** (input se clamp hota hai)
- Browser headed mode me chalta hai (Xvfb virtual display par real Chrome UI)
- Endpoint token-protected hai (`CLOUD_BROWSER_TOKEN` repo secret)

## Kaise use karein

1. Ek baar repo secret set karo: `CLOUD_BROWSER_TOKEN` (koi lamba random string).
2. Actions → **cloud-browser** → *Run workflow* → `minutes` daalo (max 300).
3. Run ke log me `TUNNEL_URL=https://....trycloudflare.com` dhoondo.
4. Agent se connect karo:

```python
from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.connect_over_cdp(
        "https://<tunnel-url>", headers={"X-CB-Token": "<token>"}
    )
    page = browser.contexts[0].pages[0]
    page.goto("https://example.com")
```

## Architecture

```
AI Agent ──wss──▶ trycloudflare tunnel ──▶ cdp_proxy.py (:8080, token check)
                                              └──▶ Chrome CDP (:9222, headed, Xvfb)
```

- `cdp_proxy.py` — token ke bina koi request 403; websocket bidirectional pipe.
- Workflow khud self-test karta hai (example.com par jaake screenshot artifact).

## Notes

- Tunnel URL public hota hai, lekin token ke bina kaam nahi karega — token kabhi
  logs me print mat karo.
- Runner ka IP datacenter ka hota hai; kuch sites (Cloudflare/captcha) challenge
  de sakti hain.
- Har run fresh browser profile hota hai.
