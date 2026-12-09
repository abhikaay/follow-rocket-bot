import asyncio
import time
import re
import base64
import urllib.parse
from playwright.async_api import async_playwright

try:
    from playwright_stealth import stealth_async
    async def apply_stealth(page):
        await stealth_async(page)
except ImportError:
    try:
        from playwright_stealth import Stealth
        async def apply_stealth(page):
            await Stealth().apply_stealth_async(page)
    except ImportError:
        async def apply_stealth(page):
            pass

# Known shortener, safelink, and ad popup domains to ignore as final destinations
AD_OR_POPUP_DOMAINS = [
    "gplinks.co", "gplinks.in", "gplinks.com", "skrresults.com",
    "droplink.co", "droplink.in",
    "shrinke.me", "shrinkme.click", "shrinkme.io",
    "arolinks.com", "pipefitter.in",
    "geniousguide.com", "vipshort.in", "link.vipshort.in", "m.vipshort.in",
    "vplink.in", "vplinks.in",
    "ouo.io", "ouo.press",
    "linkvertise.com", "linkvertise.net",
    "rocklinks.net", "rocklinks.in",
    "shareus.in", "shareus.io",
    "adfly.com", "adf.ly",
    "hai8g.com", "doubleclick.net", "googlesyndication.com",
    "googleadservices.com", "profitablecpmrate.com", "popads.net",
    "onclickalgo.com", "monetag.com", "adsterra.com", "about:blank",
    "challenges.cloudflare.com", "cloudflare.com", "clarity.ms",
    "google.com", "gstatic.com", "razorpay.com",
]


def is_ignored_domain(url: str) -> bool:
    """Return True if URL is a known shortener, safelink blog, or ad popup."""
    if not url or not url.startswith(("http://", "https://")):
        return True
    try:
        domain = urllib.parse.urlparse(url).netloc.lower().replace("www.", "")
        if not domain:
            return True
        return any(ad in domain for ad in AD_OR_POPUP_DOMAINS)
    except Exception:
        return True


def is_safelink_html(html: str) -> bool:
    """Detect if the current HTML is still an intermediate safelink/shortener page."""
    if not html:
        return False
    signatures = [
        'id="VerifyBtn"', 'id="NextBtn"', 'id="adsForm"',
        'id="tp-snp2"', 'id="tp-generate"', 'id="tp-wait1"',
        'id="btn6"', 'id="btn7"', 'id="go-link"', 'id="get-link"',
        'id="wpsafelink-landing"', 'id="wpsafelink-next"',
        'AroShield', 'cf-turnstile-response', 'ad_form_data',
        'specialActionHandler', 'learn_more.php', 'gate-btn-skip',
        'invisibleCaptchaShortlink', 'aro-ts', 'captchaShortlink',
    ]
    return any(sig in html for sig in signatures)


def extract_embedded_url(url: str) -> str:
    """Instant decode if destination URL is embedded in query params or base64."""
    try:
        parsed = urllib.parse.urlparse(url)
        params = urllib.parse.parse_qs(parsed.query)
        for key in ["url", "link", "go", "target", "destination", "r", "u", "redirect", "dest", "next"]:
            if key in params and params[key]:
                val = params[key][0]
                if val.startswith(("http://", "https://")) and not is_ignored_domain(val):
                    return val
                try:
                    padded = val + "=" * ((4 - len(val) % 4) % 4)
                    decoded = base64.b64decode(padded).decode("utf-8", errors="ignore")
                    if decoded.startswith(("http://", "https://")) and not is_ignored_domain(decoded):
                        return decoded
                except Exception:
                    pass
    except Exception:
        pass
    return ""


async def solve_iuam_via_cdp(url: str) -> dict:
    """Call local B00H0O/cloudflare-solver /iuam endpoint."""
    import aiohttp
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                "http://localhost:407/iuam",
                json={"url": url},
                timeout=aiohttp.ClientTimeout(total=35),
            ) as resp:
                if resp.status == 200:
                    return await resp.json()
    except Exception:
        pass
    return {}


async def solve_turnstile_via_cdp(url: str, sitekey: str, cdata: str = None, action: str = None) -> str:
    """Call local B00H0O/cloudflare-solver /turnstile endpoint."""
    import aiohttp
    payload = {"url": url, "sitekey": sitekey}
    if cdata:
        payload["cdata"] = cdata
    if action:
        payload["action"] = action
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                "http://localhost:407/turnstile",
                json=payload,
                timeout=aiohttp.ClientTimeout(total=35),
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    return data.get("token", "")
    except Exception:
        pass
    return ""


async def solve_shortlink_with_browser(target_url: str, progress_cb=None, log_cb=None, max_wait_sec: int = 160) -> dict:
    """
    Headless Chromium + Playwright Stealth solver for:
    - VPLink / AroLinks / Pipefitter fast-forward + AroShield Turnstile
    - GPLinks paywall skip + VerifyBtn / NextBtn safelinks
    - ShrinkMe Turnstile + link-view
    - General redirect / WP-Safelink chains
    """
    start_time = time.time()
    target_url = target_url.strip()
    if not target_url.startswith(("http://", "https://")):
        target_url = "https://" + target_url

    def log(msg: str):
        print(f"[Solver] {msg}", flush=True)
        if log_cb:
            try:
                log_cb(msg)
            except Exception:
                pass

    embedded = extract_embedded_url(target_url)
    if embedded:
        return {
            "status": "success",
            "destination_url": embedded,
            "elapsed_time": round(time.time() - start_time, 2),
            "method": "Instant Parameter Decode",
        }

    destination_url = None
    fail_reason = None
    last_status_text = ""

    async def report(msg: str):
        nonlocal last_status_text
        if progress_cb and msg != last_status_text:
            last_status_text = msg
            try:
                await progress_cb(msg)
            except Exception:
                pass

    async with async_playwright() as p:
        import os
        proxy_url = os.environ.get("PROXY_URL", "").strip()
        launch_kwargs = {
            "headless": True,
            "args": [
                "--no-sandbox",
                "--disable-setuid-sandbox",
                "--disable-dev-shm-usage",
                "--disable-blink-features=AutomationControlled",
                "--disable-gpu",
            ],
        }
        if proxy_url:
            parsed_p = urllib.parse.urlparse(proxy_url)
            proxy_cfg = {"server": f"{parsed_p.scheme}://{parsed_p.hostname}:{parsed_p.port}"}
            if parsed_p.username:
                proxy_cfg["username"] = urllib.parse.unquote(parsed_p.username)
            if parsed_p.password:
                proxy_cfg["password"] = urllib.parse.unquote(parsed_p.password)
            launch_kwargs["proxy"] = proxy_cfg
            log(f"Using PROXY_URL: {proxy_cfg['server']}")

        browser = await p.chromium.launch(**launch_kwargs)

        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 800},
            locale="en-US",
            timezone_id="Asia/Kolkata",
        )

        page = await context.new_page()
        await apply_stealth(page)

        # Close ad popups immediately unless they navigate to a clean destination
        async def on_new_page(new_page):
            try:
                await new_page.wait_for_load_state("domcontentloaded", timeout=5000)
                n_url = new_page.url
                if not is_ignored_domain(n_url) and n_url != target_url:
                    html = await new_page.content()
                    if not is_safelink_html(html):
                        nonlocal destination_url
                        destination_url = n_url
                        log(f"Captured destination from popup: {n_url}")
                await new_page.close()
            except Exception:
                try:
                    await new_page.close()
                except Exception:
                    pass

        context.on("page", on_new_page)

        # Capture /links/go JSON destination responses
        async def on_response(response):
            nonlocal destination_url
            try:
                if "/links/go" in response.url and response.status == 200:
                    data = await response.json()
                    cand = data.get("url")
                    log(f"/links/go response: {cand}")
                    if cand and not is_ignored_domain(cand):
                        destination_url = cand
            except Exception:
                pass

        page.on("response", on_response)

        try:
            await report("🌐 Opening link in Cloud Headless Chromium...")
            log(f"Navigating to {target_url}")
            await page.goto(target_url, wait_until="domcontentloaded", timeout=30000)

            clicked_turnstile_at = -10
            last_nav_url = ""
            safelink_hops = 0

            button_keywords = [
                "get link", "open link", "generate link", "unlock link",
                "continue", "verify", "i am not a robot", "click here to continue",
                "dual tap", "go to link", "proceed", "next step"
            ]

            for tick in range(max_wait_sec):
                if destination_url and not is_ignored_domain(destination_url):
                    break

                curr_url = page.url
                if curr_url != last_nav_url:
                    last_nav_url = curr_url
                    log(f"Current URL: {curr_url}")

                # Safely inspect HTML
                try:
                    html = await page.content()
                    if tick in (0, 5, 15, 30):
                        title = await page.title()
                        snippet = re.sub(r'\s+', ' ', await page.inner_text('body'))[:180]
                        log(f"tick={tick} title={title!r} text={snippet!r}")
                    if "VPN Detected" in html or "turn off/ Disable vpn" in html:
                        fail_reason = "🚫 Website ne Cloud Server IP ko VPN/Proxy detect karke block kiya hai."
                        log("VPN Detected block encountered — aborting fast.")
                        break
                    if tick in (2, 12) and "Performing security verification" in html and "Just a moment" in html:
                        log("Cloudflare IUAM detected — calling B00H0O/cloudflare-solver /iuam...")
                        await report("🛡️ Solving Cloudflare IUAM via CDP...")
                        iuam_res = await solve_iuam_via_cdp(curr_url)
                        cf_cookie_str = iuam_res.get("headers", {}).get("Cookie", "")
                        if "cf_clearance=" in cf_cookie_str:
                            cf_val = cf_cookie_str.split("cf_clearance=")[1].split(";")[0]
                            domain = urllib.parse.urlparse(curr_url).netloc
                            await context.add_cookies([{
                                "name": "cf_clearance",
                                "value": cf_val,
                                "domain": domain,
                                "path": "/",
                            }])
                            log("Injected cf_clearance from CDP solver! Reloading...")
                            await page.reload(wait_until="domcontentloaded", timeout=25000)
                            continue
                    if tick >= 25 and "Performing security verification" in html and "Just a moment" in html:
                        fail_reason = "🔒 Cloudflare interactive security check Cloud IP par block ho raha hai."
                        log("Stuck on Cloudflare Just a moment — aborting fast.")
                        break
                except Exception:
                    await page.wait_for_timeout(1000)
                    continue

                # Check if we actually reached a clean final destination!
                if not is_ignored_domain(curr_url) and curr_url != target_url and not is_safelink_html(html):
                    destination_url = curr_url
                    log(f"Clean destination reached: {curr_url}")
                    break

                # FAST PATH 0: Initial "Opening Link / click here" redirect page (e.g. vplink/arolinks -> pipefitter)
                if "Opening Link" in html and "click here" in html:
                    try:
                        m_open = re.search(r'<a[^>]*href=["\'](https?://[^"\']+)["\'][^>]*>\s*click here', html, re.I)
                        if m_open:
                            next_u = m_open.group(1).replace('&amp;', '&')
                            log(f"Following Opening Link anchor -> {next_u}")
                            await page.goto(next_u, referer=curr_url, wait_until="domcontentloaded", timeout=25000)
                            continue
                    except Exception:
                        pass

                # FAST PATH 1: GPLinks paywall skip (?skip_sub=1)
                if "gate-btn-skip" in html:
                    try:
                        skip_a = page.locator("a.gate-btn-skip[href*='skip_sub']")
                        if await skip_a.count() > 0:
                            href = await skip_a.first.get_attribute("href")
                            if href:
                                next_u = urllib.parse.urljoin(curr_url, href)
                                log(f"Skipping GPLinks paywall -> {next_u}")
                                await report("⚡ Skipping paywall screen...")
                                await page.goto(next_u, referer=curr_url, wait_until="domcontentloaded", timeout=25000)
                                continue
                    except Exception:
                        pass

                # FAST PATH 2: Pipefitter / WP-Safelink learn_more.php / /readmore direct jump
                # Skips 45s overlays and specialActionHandler traps!
                if safelink_hops < 5 and ("learn_more.php" in html or "/readmore" in html or "specialActionHandler" in html):
                    try:
                        m_href = (
                            re.search(r'<a[^>]*href=["\']([^"\']*learn_more\.php[^"\']*)["\']', html)
                            or re.search(r'<a[^>]*href=["\']([^"\']*readmore[^"\']*)["\']', html)
                        )
                        if m_href:
                            safelink_hops += 1
                            next_u = urllib.parse.urljoin(curr_url, m_href.group(1))
                            log(f"Fast-forwarding safelink hop #{safelink_hops} -> {next_u}")
                            await report(f"⚡ Fast-forwarding safelink step {safelink_hops}...")
                            await page.goto(next_u, referer=curr_url, wait_until="domcontentloaded", timeout=25000)
                            await page.wait_for_timeout(1500)
                            continue
                    except Exception as e:
                        log(f"Fast-forward error: {e}")

                # Remove blocking ad overlays if present
                try:
                    await page.evaluate("""
                        ['adOverlay', 'ggd-container', 'gcont'].forEach(id => {
                            const el = document.getElementById(id);
                            if (el) el.remove();
                        });
                    """)
                except Exception:
                    pass

                # FAST PATH 3: GPLinks / skrresults #VerifyBtn -> #NextBtn
                try:
                    vbtn = page.locator("#VerifyBtn")
                    if await vbtn.count() > 0 and await vbtn.first.is_visible():
                        log("Clicking #VerifyBtn")
                        await report("⚡ Clicking Verify button...")
                        await vbtn.first.click(timeout=3000)
                        await page.wait_for_timeout(800)
                except Exception:
                    pass

                try:
                    nbtn = page.locator("#NextBtn")
                    if await nbtn.count() > 0 and await nbtn.first.is_visible():
                        log("Clicking #NextBtn")
                        await report("⚡ Advancing to next checkpoint...")
                        await nbtn.first.click(timeout=3000)
                        await page.wait_for_timeout(2000)
                        continue
                except Exception:
                    pass

                # Scroll occasionally to trigger lazy timers
                if tick % 4 == 1:
                    try:
                        await page.evaluate("window.scrollBy(0, 450)")
                    except Exception:
                        pass

                # Turnstile widget click (works even for closed shadow DOM via container selector!)
                if tick - clicked_turnstile_at > 5:
                    try:
                        ts_token = await page.evaluate(
                            "document.querySelector('input[name=\"cf-turnstile-response\"]')?.value || ''"
                        )
                        if not ts_token:
                            ts_box_loc = page.locator(
                                "#aro-ts, #captchaShortlink, .cf-turnstile, [data-sitekey], iframe[src*='challenges.cloudflare.com'], iframe[src*='turnstile']"
                            )
                            if await ts_box_loc.count() > 0:
                                box = await ts_box_loc.first.bounding_box()
                                if box and box["width"] > 10 and box["height"] > 10:
                                    log(f"Clicking Turnstile box at ({box['x']+32}, {box['y']+box['height']/2})")
                                    await report("🛡️ Cloudflare Turnstile detected — Solving...")
                                    await page.mouse.click(box["x"] + 32, box["y"] + box["height"] / 2)
                                    clicked_turnstile_at = tick
                                    await page.wait_for_timeout(1500)
                    except Exception:
                        pass

                # Check final anchor links (#wpsafe-final-link, #get-link)
                try:
                    final_a = page.locator('#wpsafe-final-link, #get-link, a.get-link')
                    if await final_a.count() > 0:
                        href = await final_a.first.get_attribute("href")
                        cls = (await final_a.first.get_attribute("class") or "").lower()
                        if href and href.startswith(("http://", "https://")) and not is_ignored_domain(href):
                            destination_url = href
                            log(f"Found final href on button: {href}")
                            break
                        if "disabled" not in cls and await final_a.first.is_visible():
                            log("Clicking enabled #get-link button...")
                            await report("🚀 Opening final destination...")
                            await final_a.first.click(timeout=3000)
                            await page.wait_for_timeout(2500)
                            continue
                except Exception:
                    pass

                # Generic button scanner (e.g. ShrinkMe #invisibleCaptchaShortlink CONTINUE)
                try:
                    clicked_any = False
                    candidates = await page.locator("button, a.btn, input[type='submit'], input[type='button']").all()
                    for el in candidates[:40]:
                        try:
                            if not await el.is_visible():
                                continue
                            txt = (await el.inner_text() or await el.get_attribute("value") or "").strip().lower()
                            if not txt or len(txt) > 40:
                                continue
                            if any(kw in txt for kw in button_keywords):
                                is_disabled = await el.get_attribute("disabled")
                                cls = (await el.get_attribute("class") or "").lower()
                                if is_disabled is not None or "disabled" in cls:
                                    continue
                                # Avoid clicking Pay ₹5
                                if "pay" in txt or "₹" in txt:
                                    continue
                                href = await el.get_attribute("href")
                                if href and href.startswith(("http://", "https://")) and not is_ignored_domain(href):
                                    destination_url = href
                                    clicked_any = True
                                    break
                                log(f"Clicking button: {txt}")
                                await report(f"⚡ Clicking {txt[:20]}...")
                                await el.click(timeout=3000)
                                clicked_any = True
                                await page.wait_for_timeout(2000)
                                break
                        except Exception:
                            continue
                    if destination_url:
                        break
                    if clicked_any:
                        continue
                except Exception:
                    pass

                if tick in (10, 25, 45, 65):
                    await report(f"⏳ Solving verification & waiting timers ({tick}s)...")

                await page.wait_for_timeout(1000)

        except Exception as e:
            log(f"Exception: {e}")
        finally:
            await browser.close()

    elapsed = round(time.time() - start_time, 2)

    if destination_url and not is_ignored_domain(destination_url):
        return {
            "status": "success",
            "destination_url": destination_url,
            "elapsed_time": elapsed,
            "method": "Cloud Headless Chromium",
        }
    else:
        return {
            "status": "failed",
            "reason": fail_reason or f"Verification timeout ({elapsed}s) — Last URL: {last_nav_url}",
            "elapsed_time": elapsed,
        }
