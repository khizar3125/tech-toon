# Cloud Browser (GitHub Actions, headed Chrome over CDP)

GitHub Actions par ek **headed Chrome** browser chalata hai aur uska DevTools
(CDP) endpoint ek public tunnel ke through expose karta hai — koi bhi AI agent
jo CDP bol sakta hai (Playwright, Puppeteer, browser-use, LangChain tools) seedha
connect kar sakta hai.

- Public repo → **unlimited free minutes**
- Har run max **300 minutes** (input se clamp hota hai)
- Browser headed mode me chalta hai (Xvfb virtual display par real Chrome UI)
- Koi secret setup nahi chahiye: auth **proof-of-write** hai — connect karne se
  pehle agent ek fresh branch push karta hai (`cb-proof-...`); proxy GitHub API
  se verify karta hai ki branch maujood hai, commit 2 minute se fresh hai, aur
  proof pehle use nahi hua (single-use). Sirf repo write access rakhne wala hi
  ye proof bana sakta hai. Workflow ka apna self-test per-run `github.token`
  (logs me auto-masked) se chalta hai.

## Kaise use karein

1. Actions → **cloud-browser** → *Run workflow* → `minutes` daalo (max 300).
2. Run ke log me `TUNNEL_URL=https://....trycloudflare.com` dhoondo.
3. Agent se connect karo:

   ```bash
   # ek fresh proof branch push karo (empty commit)
   git fetch origin main && git push origin origin/main:refs/heads/cb-proof-$(openssl rand -hex 8)
   ```

   ```python
   from playwright.sync_api import sync_playwright

   with sync_playwright() as p:
       browser = p.chromium.connect_over_cdp(
           "https://<tunnel-url>", headers={"X-CB-Proof": "<branch-name>"}
       )
       page = browser.contexts[0].pages[0]
       page.goto("https://example.com")
   ```

4. Session ke baad proof branch delete kar do.

## Architecture

```
AI Agent ──wss──▶ trycloudflare tunnel ──▶ cdp_proxy.py (:8080, auth check)
                │                            ├─ X-CB-Proof → GitHub API branch check
                │                            └─▶ Chrome CDP (:9222, headed, Xvfb)
```

- `cdp_proxy.py` — bina valid auth koi request 403; proof verify hone par proxy
  apna random session token issue karta hai jo CDP websocket URLs me embed hota
  hai; websocket bidirectional pipe.
- Workflow khud self-test karta hai (per-run `github.token` se) — example.com
  par jaake screenshot artifact banata hai.

## Notes

- Proof single-use hai: connection toot jaye to nayi branch push karke dobara
  connect karo.
- Runner ka IP datacenter ka hota hai; kuch sites (Cloudflare/captcha) challenge
  de sakti hain.
- Har run fresh browser profile hota hai.
