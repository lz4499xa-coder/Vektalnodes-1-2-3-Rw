import hashlib
import os
import random
import re
import time
from dataclasses import dataclass
from patchright.sync_api import sync_playwright, Page

SITE_BASE = "https://vektalnodes.in"


@dataclass
class RenewResult:
    account_name: str
    exit_ip: str
    status: str          # RENEWED / ACTIVE / FAILED
    message: str
    screenshot_path: str | None = None


def human_sleep(min_s: float = 1.0, max_s: float = 2.6):
    time.sleep(random.uniform(min_s, max_s))


def _pick_viewport(identity: str) -> dict:
    """为同一账号固定同一桌面分辨率，不同账号错开分辨率，避免每次随机跳变"""
    pool = [
        {"width": 1366, "height": 768},
        {"width": 1440, "height": 900},
        {"width": 1536, "height": 864},
        {"width": 1600, "height": 900},
    ]
    idx = int(hashlib.sha256(identity.encode("utf-8")).hexdigest(), 16) % len(pool)
    return pool[idx]


def _safe_wait_networkidle(page: Page, timeout: int = 12000):
    """Dashboard 存在实时在线状态连接，networkidle 可能超时，需容错"""
    try:
        page.wait_for_load_state("networkidle", timeout=timeout)
    except Exception:
        pass


def _human_type(page: Page, locator, text: str):
    locator.scroll_into_view_if_needed()
    locator.click()
    human_sleep(0.25, 0.6)
    locator.fill("")
    for ch in text:
        page.keyboard.type(ch, delay=random.randint(45, 135))


def _sanitize_filename(name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_\-\u4e00-\u9fff]+", "_", name).strip("_") or "account"


def _check_confirm_checkbox(page: Page) -> bool:
    """
    勾选 'I confirm I am at least 13...' 复选框。
    只点击 checkbox 本身或标签左侧区域，避免误点末尾的 Terms / Privacy Policy 链接。
    """
    checkbox = page.locator('input[type="checkbox"]').first
    if checkbox.count() > 0:
        try:
            checkbox.scroll_into_view_if_needed()
            if checkbox.is_checked():
                return True
            if checkbox.is_visible():
                checkbox.check(timeout=5000)
                if checkbox.is_checked():
                    return True
        except Exception:
            pass

        # 若为自定义样式隐藏原生 input，尝试点击其外层容器最左侧（避开右侧文字链接）
        try:
            box = checkbox.bounding_box()
            if box and box["width"] > 0 and box["height"] > 0:
                page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                human_sleep(0.3, 0.6)
                if checkbox.is_checked():
                    return True
        except Exception:
            pass

        # 兜底：通过关联 label 左侧小方块位置点击
        try:
            label = page.locator('label:has(input[type="checkbox"]), label:has-text("I confirm")').first
            if label.count() > 0:
                lbox = label.bounding_box()
                if lbox:
                    page.mouse.click(lbox["x"] + 12, lbox["y"] + 14)
                    human_sleep(0.3, 0.6)
                    if checkbox.is_checked():
                        return True
        except Exception:
            pass

        # 最后兜底：强制勾选
        try:
            checkbox.check(force=True)
            return checkbox.is_checked()
        except Exception:
            pass

    # 若页面使用 role="checkbox" 自定义组件
    role_cb = page.locator('[role="checkbox"]').first
    if role_cb.count() > 0:
        role_cb.scroll_into_view_if_needed()
        if role_cb.get_attribute("aria-checked") != "true":
            role_cb.click()
            human_sleep(0.3, 0.6)
        return role_cb.get_attribute("aria-checked") == "true"

    return False


def _find_sign_in_button(page: Page):
    selectors = [
        'button[type="submit"]:has-text("Sign In")',
        'button:has-text("Sign In")',
        'button[type="submit"]',
    ]
    for sel in selectors:
        loc = page.locator(sel).first
        if loc.count() > 0:
            return loc
    return None


def _extract_next_renewal_hint(body_text: str) -> str:
    m = re.search(r"Next renewal\s+([0-9a-zA-Z\s]+?remaining)", body_text, re.IGNORECASE)
    if m:
        return f"下次续期剩余: {m.group(1).strip()}"
    m2 = re.search(r"Renewal window ends\s+([0-9a-zA-Z\s]+?remaining)", body_text, re.IGNORECASE)
    if m2:
        return f"恢复窗口剩余: {m2.group(1).strip()}"
    return ""


def _find_enabled_renew_buttons(page: Page):
    """查找页面主体中的 'Renew for FREE'（或可点击的 Renew）按钮，排除侧边栏导航"""
    buttons = []
    # 优先精确匹配 VektalNodes 续期按钮文案
    primary = page.locator('button:has-text("Renew for FREE")')
    count = primary.count()
    if count > 0:
        for i in range(count):
            btn = primary.nth(i)
            try:
                if btn.is_visible() and not btn.is_disabled():
                    buttons.append(btn)
            except Exception:
                pass
        return buttons

    # 兜底匹配主体区域内的 Renew 按钮（排除侧边栏和 disabled 状态）
    fallback = page.locator('main button:has-text("Renew"), [class*="content"] button:has-text("Renew")')
    for i in range(fallback.count()):
        btn = fallback.nth(i)
        try:
            txt = (btn.inner_text() or "").strip().lower()
            if "renewing" in txt:
                continue
            if btn.is_visible() and not btn.is_disabled():
                buttons.append(btn)
        except Exception:
            pass
    return buttons


def run_account_renew(
    account: dict,
    proxy_url: str,
    exit_ip: str,
    screenshot_dir: str = "screenshots",
) -> RenewResult:
    os.makedirs(screenshot_dir, exist_ok=True)
    email = (account.get("email") or account.get("username") or "").strip()
    password = account.get("password", "")
    name = (account.get("name") or email or "Account").strip()
    timezone_id = account.get("timezone", "Asia/Singapore")
    locale = account.get("locale", "en-US")
    safe_name = _sanitize_filename(name)

    if not email or not password:
        return RenewResult(name, exit_ip, "FAILED", "账号配置缺少 email/username 或 password", None)

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            proxy={"server": proxy_url},
            args=[
                "--disable-blink-features=AutomationControlled",
                "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                "--enforce-webrtc-ip-permission-check",
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ],
        )

        context = browser.new_context(
            viewport=_pick_viewport(email),
            locale=locale,
            timezone_id=timezone_id,
            device_scale_factor=1,
        )
        page = context.new_page()
        page.set_default_timeout(45000)

        try:
            # 1. 打开登录页
            page.goto(f"{SITE_BASE}/login", wait_until="domcontentloaded")
            _safe_wait_networkidle(page, timeout=12000)
            human_sleep(2.5, 4.5)

            # 检测是否遭遇 Cloudflare 拦截
            page_title = (page.title() or "").lower()
            if "just a moment" in page_title or "attention required" in page_title:
                human_sleep(6.0, 9.0)
                page_title = (page.title() or "").lower()
                if "just a moment" in page_title or "attention required" in page_title:
                    shot = os.path.join(screenshot_dir, f"{safe_name}_cf_blocked.png")
                    page.screenshot(path=shot, full_page=False)
                    return RenewResult(name, exit_ip, "FAILED", "触发 Cloudflare 盾拦截，建议更换纯净度更高的节点", shot)

            # 2. 填写邮箱和密码
            email_input = page.locator('input[type="email"], input[name="email"], input[placeholder*="email" i]').first
            pwd_input = page.locator('input[type="password"], input[name="password"]').first

            email_input.wait_for(state="visible", timeout=20000)
            _human_type(page, email_input, email)
            human_sleep(0.6, 1.3)

            pwd_input.wait_for(state="visible", timeout=10000)
            _human_type(page, pwd_input, password)
            human_sleep(0.7, 1.5)

            # 3. 必须先勾选 "I confirm..." 复选框，Sign In 按钮才会启用
            checked = _check_confirm_checkbox(page)
            if not checked:
                shot = os.path.join(screenshot_dir, f"{safe_name}_checkbox_failed.png")
                page.screenshot(path=shot, full_page=False)
                return RenewResult(name, exit_ip, "FAILED", "未能勾选年龄与条款确认复选框", shot)

            human_sleep(0.6, 1.4)

            # 4. 等待 Sign In 按钮激活后点击
            sign_in_btn = _find_sign_in_button(page)
            if sign_in_btn is None:
                shot = os.path.join(screenshot_dir, f"{safe_name}_signin_missing.png")
                page.screenshot(path=shot, full_page=False)
                return RenewResult(name, exit_ip, "FAILED", "未找到 Sign In 登录按钮", shot)

            # 最多等待 5 秒确认按钮已解锁
            for _ in range(10):
                if not sign_in_btn.is_disabled():
                    break
                time.sleep(0.5)

            if sign_in_btn.is_disabled():
                shot = os.path.join(screenshot_dir, f"{safe_name}_signin_disabled.png")
                page.screenshot(path=shot, full_page=False)
                return RenewResult(name, exit_ip, "FAILED", "勾选确认框后 Sign In 按钮仍处于禁用状态", shot)

            sign_in_btn.click()

            # 等待登录跳转到 Dashboard
            try:
                page.wait_for_url(lambda u: "/login" not in u, timeout=25000)
            except Exception:
                pass
            _safe_wait_networkidle(page, timeout=12000)
            human_sleep(2.5, 4.5)

            if "/login" in page.url:
                shot = os.path.join(screenshot_dir, f"{safe_name}_login_failed.png")
                page.screenshot(path=shot, full_page=False)
                return RenewResult(name, exit_ip, "FAILED", "登录失败（请检查邮箱密码或查看截图是否出现验证）", shot)

            # 5. 从 Dashboard 点击左侧 "Renew Server" 进入续期页（模拟真人点击路径）
            renew_nav = page.locator('a[href*="renewal"], a:has-text("Renew Server")').first
            if renew_nav.count() > 0 and renew_nav.is_visible():
                renew_nav.click()
                try:
                    page.wait_for_url(lambda u: "renewal" in u, timeout=20000)
                except Exception:
                    page.goto(f"{SITE_BASE}/renewal-costs", wait_until="domcontentloaded")
            else:
                page.goto(f"{SITE_BASE}/renewal-costs", wait_until="domcontentloaded")

            _safe_wait_networkidle(page, timeout=12000)
            human_sleep(3.5, 5.5)

            # 6. 检查是否存在可点击的 "Renew for FREE" 按钮
            renew_buttons = _find_enabled_renew_buttons(page)
            if renew_buttons:
                clicked_count = 0
                for _ in range(len(renew_buttons)):
                    current_btns = _find_enabled_renew_buttons(page)
                    if not current_btns:
                        break
                    target_btn = current_btns[0]
                    target_btn.scroll_into_view_if_needed()
                    human_sleep(0.8, 1.6)
                    target_btn.click()
                    clicked_count += 1

                    # 等待 "Renewing..." 变为成功或活跃状态（最长 25 秒）
                    deadline = time.time() + 25
                    while time.time() < deadline:
                        txt = page.locator("body").inner_text()
                        if (
                            "Renewal successful" in txt
                            or "Free renewal cycle is active" in txt
                            or ("Current" in txt and "Renewal required" not in txt)
                        ):
                            break
                        time.sleep(1.0)
                    human_sleep(2.5, 4.0)

                final_text = page.locator("body").inner_text()
                hint = _extract_next_renewal_hint(final_text)
                shot = os.path.join(screenshot_dir, f"{safe_name}_renewed.png")
                page.screenshot(path=shot, full_page=False)

                if (
                    "Renewal successful" in final_text
                    or "Free renewal cycle is active" in final_text
                    or ("Current" in final_text and "Renewal required" not in final_text)
                ):
                    detail = f"续期成功（已点击 {clicked_count} 台服务器，新 48 小时周期已开启）"
                    if hint:
                        detail += f"；{hint}"
                    return RenewResult(name, exit_ip, "RENEWED", detail, shot)

                return RenewResult(
                    name,
                    exit_ip,
                    "FAILED",
                    f"已点击续期按钮({clicked_count}次)，但页面未确认进入活跃状态，请查看截图",
                    shot,
                )

            # 7. 未出现可点击续期按钮 -> 判断是否处于 48 小时活跃期内
            body_text = page.locator("body").inner_text()
            hint = _extract_next_renewal_hint(body_text)
            if (
                "Free renewal cycle is active" in body_text
                or ("Current" in body_text and "active" in body_text.lower())
            ):
                shot = os.path.join(screenshot_dir, f"{safe_name}_active.png")
                page.screenshot(path=shot, full_page=False)
                detail = "服务器处于 48 小时免费活跃期内，暂无需续期"
                if hint:
                    detail += f"（{hint}）"
                return RenewResult(name, exit_ip, "ACTIVE", detail, shot)

            shot = os.path.join(screenshot_dir, f"{safe_name}_unknown.png")
            page.screenshot(path=shot, full_page=False)
            return RenewResult(name, exit_ip, "FAILED", "进入续期页但未识别到服务器状态或续期按钮，请查看截图", shot)

        except Exception as e:
            shot = os.path.join(screenshot_dir, f"{safe_name}_error.png")
            try:
                page.screenshot(path=shot, full_page=False)
            except Exception:
                shot = None
            return RenewResult(name, exit_ip, "FAILED", f"执行异常: {e}", shot)
        finally:
            context.close()
            browser.close()
